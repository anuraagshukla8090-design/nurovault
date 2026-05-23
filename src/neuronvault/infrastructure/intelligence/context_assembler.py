"""
NeuronVault — Context Assembler
=================================
Workspace-aware context gathering for a single file.

The ContextAssembler is the intelligence layer's equivalent of the
RetrievalOrchestrator — it is the primary coordination point for
gathering all available signals about a file's semantic position.

Assembly strategy (dual retrieval):
    1. Load file metadata from IFileNodeRepository.
    2. Embed the file name via IEmbeddingProvider (the name is a
       lightweight, stable semantic anchor — better than full content).
    3. Vector ANN search in IVectorStore → semantic neighbors.
    4. FTS keyword search in ISearchRepository using the name stem →
       lexical neighbors for cross-validation.
    5. Merge the two neighbor lists, deduplicate, classify source.
    6. Load own file chunks for representative content.
    7. Load all sibling file names for convention analysis.
    8. Build FileIntelligenceContext.

Why embed the file name (not the full content)?
    - File names are concise, stable semantic anchors.
    - A name like "auth_service.py" embeds close to "authentication.py"
      and "user_auth.py" — exactly the neighborhood we want.
    - Embedding full content risks retrieval noise from unrelated code.
    - This also means the assembler works even for files with no chunks
      (newly registered, not yet indexed) — it falls back to FTS only.

Context quality scoring:
    1.0  Embedded + 5+ strong semantic neighbors (cosine > 0.7)
    0.8  Embedded + some neighbors
    0.6  Indexed (FTS only) + lexical neighbors
    0.3  Registered, not indexed
    0.1  File not found or error state

Thread/async safety:
    Stateless after construction.  One instance per request is created
    by the Container.  All methods are async.
"""

from __future__ import annotations

import asyncio
from datetime import datetime, timezone
from pathlib import Path
from uuid import UUID

from neuronvault.core.exceptions import NotFoundError
from neuronvault.core.logging import get_logger
from neuronvault.domain.interfaces.file_node_repository import IFileNodeRepository
from neuronvault.domain.interfaces.search import (
    IEmbeddingProvider,
    ISearchRepository,
    IVectorStore,
)
from neuronvault.domain.models.intelligence import (
    DuplicateSignal,
    DuplicateSignalType,
    FileIntelligenceContext,
    NamingConvention,
    SemanticNeighbor,
)
from neuronvault.domain.value_objects.identifiers import FileId, WorkspaceId
from neuronvault.infrastructure.intelligence.naming_analyzer import NamingConventionAnalyzer

logger = get_logger(__name__)

# Cosine similarity thresholds for duplicate signal classification
_SEMANTIC_DUPLICATE_THRESHOLD = 0.95
_NEAR_DUPLICATE_THRESHOLD = 0.85


class ContextAssembler:
    """Assembles FileIntelligenceContext for a single file.

    Implements IContextAssembler (structural Protocol — no import needed).

    Dependencies injected at construction:
        file_repo:    For loading file metadata and workspace file lists.
        search_repo:  For FTS neighbor search and own-chunk retrieval.
        vector_store: For ANN semantic neighbor search.
        embedder:     For embedding the file name anchor query.
        naming_analyzer: For convention analysis over neighbor names.
    """

    def __init__(
        self,
        file_repo: IFileNodeRepository,
        search_repo: ISearchRepository,
        vector_store: IVectorStore,
        embedder: IEmbeddingProvider,
        naming_analyzer: NamingConventionAnalyzer,
    ) -> None:
        self._file_repo = file_repo
        self._search_repo = search_repo
        self._store = vector_store
        self._embedder = embedder
        self._naming_analyzer = naming_analyzer

    async def assemble(
        self,
        file_id: UUID,
        workspace_id: UUID,
        *,
        neighbor_limit: int = 10,
        chunk_limit: int = 3,
    ) -> FileIntelligenceContext:
        """Assemble intelligence context for the given file.

        Raises NotFoundError if the file is not found in the workspace.
        Returns a minimal context (low quality score) if the file is not
        indexed or embedded yet.
        """
        # ── 1. Load file metadata ──────────────────────────────────────────
        ws_id = WorkspaceId.from_str(str(workspace_id))
        fid = FileId.from_str(str(file_id))
        file_node = await self._file_repo.get_by_id(fid)
        if file_node is None or file_node.is_deleted:
            raise NotFoundError(
                f"File {file_id} not found in workspace.",
                details={"file_id": str(file_id), "workspace_id": str(workspace_id)},
            )

        path = Path(file_node.path)
        stem = path.stem
        extension = path.suffix

        logger.debug(
            "intelligence.context_assembler.start",
            file_id=str(file_id),
            workspace_id=str(workspace_id),
            file_name=file_node.name,
            is_embedded=file_node.is_embedded,
        )

        # ── 2. Dual retrieval — run in parallel ───────────────────────────
        semantic_task = self._get_semantic_neighbors(
            stem, workspace_id, limit=neighbor_limit + 1  # +1 to detect self
        )
        fts_task = self._get_fts_neighbors(
            stem, workspace_id, limit=neighbor_limit
        )
        own_chunks_task = self._search_repo.get_chunks_for_file(
            file_id, limit=chunk_limit
        )
        workspace_names_task = self._get_workspace_names(workspace_id)

        (
            raw_semantic_neighbors,
            raw_fts_neighbors,
            own_chunks,
            workspace_names,
        ) = await asyncio.gather(
            semantic_task,
            fts_task,
            own_chunks_task,
            workspace_names_task,
        )

        # ── 3. Enrich neighbors with file info ────────────────────────────
        all_neighbor_ids = list(
            {info["file_id"] for info in raw_semantic_neighbors + raw_fts_neighbors
             if info["file_id"] != file_id}
        )
        file_info_map = await self._file_repo.get_file_info_batch(all_neighbor_ids)

        # ── 4. Build SemanticNeighbor objects ────────────────────────────
        semantic_neighbors = self._build_neighbors(
            raw_semantic_neighbors,
            file_info_map,
            target_file_id=file_id,
        )

        # ── 5. Detect duplicate signals ───────────────────────────────────
        duplicate_signals = self._detect_duplicates(semantic_neighbors)

        # ── 6. Naming convention analysis ─────────────────────────────────
        # Use all workspace file name stems for convention analysis
        target_category = file_node.category.value if hasattr(file_node.category, "value") else str(file_node.category)
        same_category_names = [
            info["name_stem"]
            for info in workspace_names
            if info.get("category") == target_category and info["file_id"] != file_id
        ]
        all_workspace_stems = [
            info["name_stem"]
            for info in workspace_names
            if info["file_id"] != file_id
        ]
        naming_conventions = self._naming_analyzer.analyze_workspace_conventions(
            all_workspace_stems,
            same_category_names,
            target_category=target_category,
        )

        # ── 7. Representative chunks ──────────────────────────────────────
        representative_chunks = [c.text for c in own_chunks]

        # ── 8. Quality score ──────────────────────────────────────────────
        quality = self._compute_quality_score(
            is_embedded=file_node.is_embedded,
            is_indexed=file_node.is_indexed,
            neighbor_count=len(semantic_neighbors),
            top_similarity=(semantic_neighbors[0].similarity_score
                            if semantic_neighbors else 0.0),
        )

        logger.info(
            "intelligence.context_assembler.complete",
            file_id=str(file_id),
            neighbors=len(semantic_neighbors),
            quality_score=round(quality, 3),
            conventions=[c.style for c in naming_conventions],
        )

        return FileIntelligenceContext(
            file_id=file_id,
            workspace_id=workspace_id,
            file_name=file_node.name,
            file_path=str(file_node.path),
            name_stem=stem,
            name_extension=extension,
            category=target_category,
            representative_chunks=representative_chunks,
            semantic_neighbors=semantic_neighbors,
            naming_conventions=naming_conventions,
            duplicate_signals=duplicate_signals,
            context_quality_score=round(quality, 4),
            semantic_available=file_node.is_embedded,
            assembled_at=datetime.now(tz=timezone.utc),
        )

    # ── Private helpers ───────────────────────────────────────────────────────

    async def _get_semantic_neighbors(
        self,
        stem: str,
        workspace_id: UUID,
        limit: int,
    ) -> list[dict]:
        """Embed the file name stem and run ANN search."""
        try:
            embedding = await self._embedder.embed_query(stem)
            raw = await self._store.search_semantic(
                query_embedding=embedding,
                workspace_id=workspace_id,
                limit=limit,
            )
            return [
                {
                    "file_id": chunk.file_id,
                    "score": score,
                    "source": "vector",
                }
                for chunk, score in raw
            ]
        except Exception as exc:
            logger.warning(
                "intelligence.context_assembler.semantic_failed",
                error=str(exc),
            )
            return []

    async def _get_fts_neighbors(
        self,
        stem: str,
        workspace_id: UUID,
        limit: int,
    ) -> list[dict]:
        """FTS5 search on the file name stem for lexical neighbors."""
        if not stem:
            return []
        try:
            hits = await self._search_repo.search_keyword(
                stem, workspace_id, limit=limit
            )
            # Deduplicate by file_id — a file may have many matching chunks.
            # FTS5 BM25 scores are negative (more negative = better match).
            # Normalise to [0, 1]: treat as a fixed 0.5 similarity signal
            # for any file that appears in the FTS results.  The actual
            # ranking comes from the RRF-style deduplication below.
            seen: dict[UUID, float] = {}
            for hit in hits:
                fid = hit.chunk.file_id
                if fid not in seen:
                    seen[fid] = 0.5  # FTS presence = medium similarity
            return [
                {"file_id": fid, "score": score, "source": "fts"}
                for fid, score in seen.items()
            ]
        except Exception as exc:
            logger.warning(
                "intelligence.context_assembler.fts_failed",
                error=str(exc),
            )
            return []

    async def _get_workspace_names(self, workspace_id: UUID) -> list[dict]:
        """Load all non-deleted file names in the workspace for convention analysis."""
        ws_id = WorkspaceId.from_str(str(workspace_id))
        try:
            # Load up to 500 files for convention analysis — enough for real accuracy
            nodes = await self._file_repo.list_by_workspace(
                ws_id, limit=500, offset=0
            )
            result = []
            for node in nodes:
                p = Path(node.path)
                result.append({
                    "file_id": UUID(str(node.id)),
                    "name_stem": p.stem,
                    "category": (
                        node.category.value
                        if hasattr(node.category, "value")
                        else str(node.category)
                    ),
                })
            return result
        except Exception as exc:
            logger.warning(
                "intelligence.context_assembler.workspace_names_failed",
                error=str(exc),
            )
            return []

    def _build_neighbors(
        self,
        raw_results: list[dict],
        file_info_map: dict[UUID, tuple[str, str]],
        target_file_id: UUID,
    ) -> list[SemanticNeighbor]:
        """Build SemanticNeighbor objects, deduplicating by file_id."""
        seen: dict[UUID, dict] = {}
        for r in raw_results:
            fid = r["file_id"]
            if fid == target_file_id:
                continue  # exclude the file from its own neighborhood
            if fid not in file_info_map:
                continue  # deleted since indexing
            if fid not in seen or r["score"] > seen[fid]["score"]:
                seen[fid] = r

        ranked = sorted(seen.values(), key=lambda x: x["score"], reverse=True)
        neighbors = []
        for i, r in enumerate(ranked, start=1):
            fid = r["file_id"]
            name, path = file_info_map[fid]
            # Clamp score to [0, 1] — cosine similarity can produce tiny
            # negative values due to floating point; schema requires ge=0.
            clamped_score = max(0.0, min(1.0, r["score"]))
            neighbors.append(
                SemanticNeighbor(
                    file_id=fid,
                    file_name=name,
                    file_path=path,
                    similarity_score=round(clamped_score, 6),
                    retrieval_source=r["source"],
                    neighbor_rank=i,
                )
            )
        return neighbors

    def _detect_duplicates(
        self,
        neighbors: list[SemanticNeighbor],
    ) -> list[DuplicateSignal]:
        """Classify high-similarity neighbors as duplicate signals."""
        signals = []
        for neighbor in neighbors:
            if neighbor.similarity_score >= _SEMANTIC_DUPLICATE_THRESHOLD:
                signal_type = DuplicateSignalType.SEMANTIC_DUPLICATE
            elif neighbor.similarity_score >= _NEAR_DUPLICATE_THRESHOLD:
                signal_type = DuplicateSignalType.NEAR_DUPLICATE
            else:
                continue
            signals.append(
                DuplicateSignal(
                    file_id=neighbor.file_id,
                    file_name=neighbor.file_name,
                    file_path=neighbor.file_path,
                    similarity_score=neighbor.similarity_score,
                    signal_type=signal_type,
                )
            )
        return signals

    @staticmethod
    def _compute_quality_score(
        *,
        is_embedded: bool,
        is_indexed: bool,
        neighbor_count: int,
        top_similarity: float,
    ) -> float:
        """Compute context quality score in [0, 1].

        Components:
        - embedding_bonus:  0.4 if embedded, 0.2 if indexed, 0.0 if neither
        - neighbor_bonus:   0.4 × min(neighbor_count / 5, 1.0)
        - similarity_bonus: 0.2 × top_similarity
        """
        if is_embedded:
            embedding_bonus = 0.4
        elif is_indexed:
            embedding_bonus = 0.2
        else:
            embedding_bonus = 0.0

        neighbor_bonus = 0.4 * min(neighbor_count / 5.0, 1.0)
        similarity_bonus = 0.2 * top_similarity
        return min(embedding_bonus + neighbor_bonus + similarity_bonus, 1.0)

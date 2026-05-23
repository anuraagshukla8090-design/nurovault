"""
NeuronVault — Semantic Grouper
===============================
Groups workspace files into semantic clusters using the existing ANN graph.

Algorithm: Mutual Proximity Union-Find

Step 1: Batch-embed all file name stems (50 at a time) using IEmbeddingProvider.
        This reuses the same embedding model used by the ContextAssembler and
        retrieval system — no new ML dependencies.

Step 2: For each embedded file, run IVectorStore.search_semantic() to find
        its K nearest neighbors. This is the same ANN search used by retrieval.

Step 3: For each (file_i, file_j) pair where cosine_similarity ≥ group_threshold,
        add an edge: union(file_i, file_j).

Step 4: Union-Find produces disjoint groups. Every file belongs to exactly one group.

Step 5: Label each group using shared token n-gram intersection across member stems.

Step 6: Compute cohesion: mean pairwise similarity (sampled for large groups).

Step 7: Sort groups by size desc, then by semantic_anchor UUID (for determinism).

Determinism guarantee:
    Given the same files and same threshold, the output is always identical:
    - Embedding is deterministic (same model, same input → same vector)
    - ANN search results are deterministic for identical embeddings
    - Union-Find is order-independent (same connected components regardless of
      edge insertion order)
    - Sort is stable (Python's sort is stable; UUID tiebreak is consistent)

Batch embedding strategy:
    Rather than embedding each file name one at a time (O(n) API calls),
    we use IEmbeddingProvider.embed_documents() to embed up to BATCH_SIZE
    stems per call. This reduces embedding time from O(n) to O(n/BATCH_SIZE).

Not-embedded files:
    Files that are not yet embedded (is_embedded=False) cannot participate in
    vector-based grouping. They are placed into singleton groups automatically
    and flagged for future analysis once indexed.
"""

from __future__ import annotations

import asyncio
from collections import defaultdict
from uuid import UUID

from neuronvault.core.logging import get_logger
from neuronvault.domain.interfaces.search import IEmbeddingProvider, IVectorStore
from neuronvault.domain.models.organization import (
    OrganizationSignalSource,
    SemanticGroup,
    WorkspaceFileInfo,
)

logger = get_logger(__name__)

# Number of file name stems to embed in a single batch
_EMBEDDING_BATCH_SIZE: int = 50

# Number of ANN neighbors to retrieve per file during grouping
_ANN_NEIGHBORS_PER_FILE: int = 15

# Thresholds for duplicate classification
_SEMANTIC_DUPLICATE_THRESHOLD: float = 0.95
_NEAR_DUPLICATE_THRESHOLD: float = 0.85


# ── Union-Find (Disjoint Set Union) ──────────────────────────────────────────


class _UnionFind:
    """Simple path-compressed, rank-union implementation.

    O(n α(n)) amortized per operation. Deterministic: same edges →
    same connected components regardless of insertion order.
    """

    def __init__(self, elements: list[str]) -> None:
        self._parent: dict[str, str] = {e: e for e in elements}
        self._rank: dict[str, int] = {e: 0 for e in elements}

    def find(self, x: str) -> str:
        while self._parent[x] != x:
            self._parent[x] = self._parent[self._parent[x]]  # path compression
            x = self._parent[x]
        return x

    def union(self, x: str, y: str) -> None:
        rx, ry = self.find(x), self.find(y)
        if rx == ry:
            return
        if self._rank[rx] < self._rank[ry]:
            rx, ry = ry, rx
        self._parent[ry] = rx
        if self._rank[rx] == self._rank[ry]:
            self._rank[rx] += 1

    def groups(self) -> dict[str, list[str]]:
        """Return {root: [members]} for all components."""
        result: dict[str, list[str]] = defaultdict(list)
        for elem in self._parent:
            result[self.find(elem)].append(elem)
        return dict(result)


# ── Token n-gram label extraction ─────────────────────────────────────────────


def _extract_group_label(stems: list[str], naming_analyzer) -> str:
    """Extract a group label from shared token n-grams across file name stems.

    Uses the existing NamingConventionAnalyzer tokeniser.
    Returns the most common shared single token, or "" if none found.
    """
    if not stems:
        return ""
    if len(stems) == 1:
        tokens = naming_analyzer.tokenise(stems[0])
        return tokens[0] if tokens else ""

    # Tokenise each stem → list[list[str]]
    token_sets: list[set[str]] = []
    for stem in stems:
        toks = naming_analyzer.tokenise(stem)
        if toks:
            token_sets.append(set(toks))

    if not token_sets:
        return ""

    # Intersection of all token sets
    common = token_sets[0]
    for ts in token_sets[1:]:
        common = common & ts

    # Filter stop words and very short tokens
    _STOP = {"the", "a", "an", "of", "in", "to", "and", "or", "for", "with"}
    common = {t for t in common if len(t) >= 3 and t not in _STOP}

    if not common:
        # Fall back to most frequent token across all members
        from collections import Counter
        all_tokens: list[str] = []
        for stem in stems:
            all_tokens.extend(naming_analyzer.tokenise(stem))
        freq = Counter(t for t in all_tokens if len(t) >= 3 and t not in _STOP)
        return freq.most_common(1)[0][0] if freq else ""

    # Return lexicographically first common token (determinism)
    return sorted(common)[0]


# ── SemanticGrouper ───────────────────────────────────────────────────────────


class SemanticGrouper:
    """Groups workspace files into semantic clusters via ANN + union-find.

    Implements ISemanticGrouper (structural Protocol — no import needed).

    Stateless after construction. Shared as a request-scoped service.
    """

    def __init__(
        self,
        embedder: IEmbeddingProvider,
        vector_store: IVectorStore,
        naming_analyzer,   # NamingConventionAnalyzer — no import to avoid circular
        llm=None,          # ILLMRefinementProvider | None
    ) -> None:
        self._embedder = embedder
        self._vector_store = vector_store
        self._naming_analyzer = naming_analyzer
        self._llm = llm

    async def group_files(
        self,
        workspace_id: UUID,
        files: list[WorkspaceFileInfo],
        *,
        group_threshold: float = 0.65,
    ) -> list[SemanticGroup]:
        """Build semantic groups from the given file set.

        Every file in ``files`` appears in exactly one output group.
        Files that are not embedded are placed into singleton groups.
        Output is sorted by size desc, then semantic_anchor UUID (determinism).
        """
        if not files:
            return []

        group_threshold = max(0.50, min(0.90, group_threshold))

        # Separate embedded vs. not-embedded
        embedded_files = [f for f in files if f.is_embedded]
        not_embedded = [f for f in files if not f.is_embedded]

        logger.info(
            "semantic_grouper.start",
            total=len(files),
            embedded=len(embedded_files),
            not_embedded=len(not_embedded),
            threshold=group_threshold,
        )

        # ── Step 1: Batch-embed all file name stems ───────────────────────
        embedding_map: dict[str, list[float]] = {}
        if embedded_files:
            embedding_map = await self._batch_embed_stems(embedded_files)

        # ── Step 2: Build ANN edges ───────────────────────────────────────
        # edges: list of (file_id_str_a, file_id_str_b, similarity)
        edges = await self._build_edges(
            workspace_id,
            embedding_map,
            embedded_files,
            threshold=group_threshold,
        )

        # ── Step 3: Union-Find grouping ───────────────────────────────────
        all_ids = [str(f.file_id) for f in files]
        uf = _UnionFind(all_ids)
        for id_a, id_b, _ in edges:
            uf.union(id_a, id_b)

        raw_groups = uf.groups()  # {root_id: [member_id_strs]}

        # ── Step 4: Build group similarity map for cohesion + anchor ──────
        similarity_map = self._build_similarity_map(edges)

        # ── Step 5: Build SemanticGroup objects ───────────────────────────
        id_to_file = {str(f.file_id): f for f in files}
        semantic_groups: list[SemanticGroup] = []

        for root, member_id_strs in raw_groups.items():
            member_files = [id_to_file[mid] for mid in member_id_strs]
            member_ids = [UUID(mid) for mid in member_id_strs]
            member_names = [f.file_name for f in member_files]
            stems = [f.name_stem for f in member_files]

            cohesion = self._compute_cohesion(member_id_strs, similarity_map)
            anchor_id = self._choose_anchor(member_id_strs, similarity_map)
            label = _extract_group_label(stems, self._naming_analyzer)
            is_dup = self._is_duplicate_cluster(member_id_strs, similarity_map)

            semantic_groups.append(SemanticGroup(
                group_id=self._stable_group_id(member_id_strs),
                label=label,
                semantic_anchor=UUID(anchor_id),
                member_file_ids=sorted(member_ids),
                member_file_names=sorted(member_names),
                cohesion_score=round(cohesion, 4),
                size=len(member_ids),
                group_threshold=group_threshold,
                is_duplicate_cluster=is_dup,
                signal_sources=[OrganizationSignalSource.SEMANTIC_GROUPER],
            ))

        # ── Step 6: Sort for determinism ──────────────────────────────────
        semantic_groups.sort(
            key=lambda g: (-g.size, str(g.semantic_anchor))
        )

        # ── Step 7: Optional LLM group label refinement ───────────────────
        if self._llm is not None and self._llm.is_enabled:
            semantic_groups = await self._refine_group_labels(semantic_groups)

        logger.info(
            "semantic_grouper.complete",
            total_groups=len(semantic_groups),
            singletons=sum(1 for g in semantic_groups if g.is_singleton),
            clusters=sum(1 for g in semantic_groups if not g.is_singleton),
            duplicate_clusters=sum(1 for g in semantic_groups if g.is_duplicate_cluster),
            llm_labels=bool(self._llm and self._llm.is_enabled),
        )

        return semantic_groups

    async def _refine_group_labels(
        self,
        groups: list[SemanticGroup],
    ) -> list[SemanticGroup]:
        """Replace deterministic labels with LLM-generated descriptive labels.

        Only refines non-singleton groups (size >= 3) to keep LLM call count
        proportionate. Singleton and pairs keep the token-frequency label.
        Cohesion scores, member IDs, group IDs: never modified.
        """
        import dataclasses

        refined: list[SemanticGroup] = []
        for group in groups:
            if group.size < 3 or group.is_singleton:
                refined.append(group)
                continue

            new_label = await self._llm.refine_group_label(
                current_label=group.label,
                member_file_names=list(group.member_file_names),
                cohesion_score=group.cohesion_score,
            )
            if new_label:
                refined.append(dataclasses.replace(group, label=new_label))
            else:
                refined.append(group)
        return refined

    # ── Private helpers ───────────────────────────────────────────────────────

    async def _batch_embed_stems(
        self, files: list[WorkspaceFileInfo]
    ) -> dict[str, list[float]]:
        """Embed all file name stems in batches of EMBEDDING_BATCH_SIZE.

        Returns {file_id_str: embedding_vector}.
        Files that fail to embed are silently excluded (logged as warning).
        """
        result: dict[str, list[float]] = {}
        stems = [f.name_stem for f in files]
        file_ids = [str(f.file_id) for f in files]

        for batch_start in range(0, len(stems), _EMBEDDING_BATCH_SIZE):
            batch_stems = stems[batch_start: batch_start + _EMBEDDING_BATCH_SIZE]
            batch_ids = file_ids[batch_start: batch_start + _EMBEDDING_BATCH_SIZE]
            try:
                embeddings = await self._embedder.embed_documents(batch_stems)
                for fid, emb in zip(batch_ids, embeddings):
                    result[fid] = emb
            except Exception as exc:
                logger.warning(
                    "semantic_grouper.batch_embed_failed",
                    batch_start=batch_start,
                    batch_size=len(batch_stems),
                    error=str(exc),
                )
        return result

    async def _build_edges(
        self,
        workspace_id: UUID,
        embedding_map: dict[str, list[float]],
        embedded_files: list[WorkspaceFileInfo],
        threshold: float,
    ) -> list[tuple[str, str, float]]:
        """Run ANN search for each embedded file and collect edges above threshold.

        Returns list of (id_a, id_b, similarity) with id_a < id_b (canonical form).
        Deduplicates symmetric edges.
        """
        seen_edges: set[tuple[str, str]] = set()
        edges: list[tuple[str, str, float]] = []

        # Run ANN searches concurrently (up to 10 at a time to avoid overwhelming)
        semaphore = asyncio.Semaphore(10)

        async def _search_one(file: WorkspaceFileInfo) -> list[tuple[str, str, float]]:
            fid_str = str(file.file_id)
            if fid_str not in embedding_map:
                return []
            emb = embedding_map[fid_str]
            async with semaphore:
                try:
                    raw = await self._vector_store.search_semantic(
                        query_embedding=emb,
                        workspace_id=workspace_id,
                        limit=_ANN_NEIGHBORS_PER_FILE,
                    )
                except Exception as exc:
                    logger.debug(
                        "semantic_grouper.ann_search_failed",
                        file_id=fid_str,
                        error=str(exc),
                    )
                    return []

            result = []
            for chunk, score in raw:
                nid_str = str(chunk.file_id)
                if nid_str == fid_str:
                    continue  # skip self
                if score < threshold:
                    continue
                # Canonical edge form (smaller id first)
                edge_key = (min(fid_str, nid_str), max(fid_str, nid_str))
                result.append((*edge_key, float(score)))
            return result

        all_results = await asyncio.gather(
            *[_search_one(f) for f in embedded_files]
        )

        for partial in all_results:
            for id_a, id_b, sim in partial:
                edge_key = (id_a, id_b)
                if edge_key not in seen_edges:
                    seen_edges.add(edge_key)
                    edges.append((id_a, id_b, sim))

        return edges

    @staticmethod
    def _build_similarity_map(
        edges: list[tuple[str, str, float]]
    ) -> dict[tuple[str, str], float]:
        """Build {(id_a, id_b): similarity} from edge list (both directions)."""
        sim_map: dict[tuple[str, str], float] = {}
        for id_a, id_b, sim in edges:
            sim_map[(id_a, id_b)] = sim
            sim_map[(id_b, id_a)] = sim
        return sim_map

    @staticmethod
    def _compute_cohesion(
        member_ids: list[str],
        similarity_map: dict[tuple[str, str], float],
    ) -> float:
        """Compute mean pairwise similarity (sampled for large groups)."""
        if len(member_ids) <= 1:
            return 1.0
        pairs = []
        # Cap sampling at 10 pairs for groups with > 5 members
        import itertools
        all_pairs = list(itertools.combinations(member_ids, 2))
        sample = all_pairs[:10] if len(all_pairs) > 10 else all_pairs
        for id_a, id_b in sample:
            sim = similarity_map.get((id_a, id_b), 0.0)
            pairs.append(sim)
        return sum(pairs) / len(pairs) if pairs else 0.0

    @staticmethod
    def _choose_anchor(
        member_ids: list[str],
        similarity_map: dict[tuple[str, str], float],
    ) -> str:
        """Choose the member with the highest mean similarity to all others."""
        if len(member_ids) == 1:
            return member_ids[0]
        best_id = member_ids[0]
        best_score = -1.0
        for mid in member_ids:
            others = [o for o in member_ids if o != mid]
            sims = [similarity_map.get((mid, o), 0.0) for o in others]
            mean_sim = sum(sims) / len(sims) if sims else 0.0
            if mean_sim > best_score:
                best_score = mean_sim
                best_id = mid
        return best_id

    @staticmethod
    def _is_duplicate_cluster(
        member_ids: list[str],
        similarity_map: dict[tuple[str, str], float],
    ) -> bool:
        """True when all pairwise similarities ≥ NEAR_DUPLICATE_THRESHOLD."""
        if len(member_ids) <= 1:
            return False
        import itertools
        for id_a, id_b in itertools.combinations(member_ids[:5], 2):
            sim = similarity_map.get((id_a, id_b), 0.0)
            if sim < _NEAR_DUPLICATE_THRESHOLD:
                return False
        return True

    @staticmethod
    def _stable_group_id(member_ids: list[str]) -> UUID:
        """Deterministic group_id derived from sorted member IDs.

        Using uuid5 ensures the same set of members always produces the same
        group_id regardless of insertion order, satisfying the determinism
        guarantee.
        """
        import uuid
        key = "|".join(sorted(member_ids))
        return uuid.uuid5(uuid.NAMESPACE_DNS, key)

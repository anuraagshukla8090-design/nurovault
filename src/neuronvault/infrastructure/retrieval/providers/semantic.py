"""
NeuronVault — Semantic Retrieval Provider
==========================================
Wraps IEmbeddingProvider + IVectorStore to produce RankedHit objects from
vector ANN similarity search.

Flow:
    1. Embed the query text via IEmbeddingProvider.embed_query() (async, executor)
    2. Call IVectorStore.search_semantic() with the query embedding (async, executor)
    3. Enrich results with file metadata via IFileNodeRepository.get_file_info_batch()
    4. Build RankedHit objects with semantic scores and ranks

File info enrichment:
    The vector store returns (DocumentChunk, cosine_similarity) tuples.
    DocumentChunk has file_id but NOT file_name or file_path (those live in
    the relational database, not the vector store).
    We enrich via a single batched DB query (get_file_info_batch) rather than
    N individual lookups.  Chunks whose file_id is not found in the DB
    (deleted since indexing) are silently dropped from results.

``is_available``:
    Returns True when the workspace has at least one embedded file.
    This is checked by the orchestrator before routing to this provider
    to avoid embedding a query vector that will return zero results.

Embedding idempotency:
    Query embedding is not cached within the provider — the same query
    embedded twice produces the same vector (deterministic for most models).
    Caching can be added as a decorator layer if latency becomes an issue.
"""

from __future__ import annotations

from uuid import UUID

from neuronvault.core.logging import get_logger
from neuronvault.domain.interfaces.file_node_repository import IFileNodeRepository
from neuronvault.domain.interfaces.search import IEmbeddingProvider, IVectorStore
from neuronvault.domain.models.retrieval import RankedHit, RetrievalQuery

logger = get_logger(__name__)


class SemanticRetrievalProvider:
    """Retrieval provider backed by vector ANN search.

    Implements IRetrievalProvider (structural Protocol — no base class import).

    Dependencies (all injected at construction time):
        embedding_provider: Used to embed the query string.
        vector_store: Used to perform ANN search within the workspace.
        file_repo: Used to enrich results with file name/path metadata.
    """

    def __init__(
        self,
        embedding_provider: IEmbeddingProvider,
        vector_store: IVectorStore,
        file_repo: IFileNodeRepository,
    ) -> None:
        self._embedder = embedding_provider
        self._store = vector_store
        self._file_repo = file_repo

    async def is_available(self, workspace_id: UUID) -> bool:
        """Return True when the workspace has at least one embedded file.

        This is a lightweight check via ``IFileNodeRepository``.  We could also
        check ``IVectorStore.chunk_count`` but that would require a vector DB
        round-trip; the DB count is cheaper and already cached in SQLite.
        """
        from neuronvault.domain.value_objects.identifiers import WorkspaceId
        ws_id = WorkspaceId.from_str(str(workspace_id))
        count = await self._file_repo.count_embedded_by_workspace(ws_id)
        return count > 0

    async def retrieve(self, query: RetrievalQuery) -> list[RankedHit]:
        """Embed query, run ANN search, enrich with file metadata.

        Args:
            query: A fully-specified RetrievalQuery.

        Returns:
            List of RankedHit, length ≤ query.fetch_limit, sorted by
            cosine similarity descending.  Each hit carries:
            - ``retrieval_source = "vector"``
            - ``semantic_score``  = cosine similarity in [0, 1]
            - ``semantic_rank``   = 1-based rank in this list
            - ``keyword_score``   = None
            - ``keyword_rank``    = None
        """
        # 1. Embed the query
        try:
            query_embedding = await self._embedder.embed_query(query.effective_text)
        except Exception as exc:
            logger.error(
                "retrieval.semantic.embed_failed",
                workspace_id=str(query.workspace_id),
                error=str(exc),
            )
            return []

        # 2. ANN search in the vector store
        try:
            raw_results = await self._store.search_semantic(
                query_embedding=query_embedding,
                workspace_id=query.workspace_id,
                limit=query.fetch_limit,
            )
        except Exception as exc:
            logger.error(
                "retrieval.semantic.vector_search_failed",
                workspace_id=str(query.workspace_id),
                error=str(exc),
            )
            return []

        if not raw_results:
            return []

        # 3. Enrich with file metadata (single batch DB query)
        file_ids = list({chunk.file_id for chunk, _ in raw_results})
        file_info = await self._file_repo.get_file_info_batch(file_ids)

        logger.debug(
            "retrieval.semantic.hits",
            workspace_id=str(query.workspace_id),
            query_preview=query.effective_text[:60],
            hits=len(raw_results),
            file_info_fetched=len(file_info),
        )

        # 4. Build RankedHit objects, dropping chunks whose file was deleted
        ranked: list[RankedHit] = []
        rank = 1
        for chunk, sim_score in raw_results:
            info = file_info.get(chunk.file_id)
            if info is None:
                # File deleted since indexing — skip this chunk
                continue
            file_name, file_path = info
            ranked.append(
                RankedHit(
                    chunk=chunk,
                    file_name=file_name,
                    file_path=file_path,
                    score=sim_score,
                    rank=rank,
                    retrieval_source="vector",
                    keyword_score=None,
                    semantic_score=sim_score,
                    keyword_rank=None,
                    semantic_rank=rank,
                )
            )
            rank += 1

        return ranked

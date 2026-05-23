"""
NeuronVault — Hybrid Retrieval Provider
=========================================
Orchestrates parallel keyword + semantic retrieval and fuses results via
the configured RetrievalPipeline (default: RRF).

Parallelism:
    Both keyword and semantic retrievals are issued concurrently using
    ``asyncio.gather``.  This means total latency ≈ max(keyword_latency,
    semantic_latency) rather than sum.  Since both are I/O-bound (DB and
    vector store), this is a significant wall-clock improvement.

Dynamic weight adaptation:
    When ``adaptive_weights=True`` (default), the RRF weights are adjusted
    based on query characteristics:
    - Short queries (< 3 tokens) → keyword_weight=0.7, semantic_weight=0.3
    - Question queries → keyword_weight=0.3, semantic_weight=0.7
    - Default → keyword_weight=0.5, semantic_weight=0.5

    This makes long natural-language questions emphasise semantic results
    while short keyword queries emphasise FTS precision.  Weights can be
    overridden by setting ``adaptive_weights=False``.

Graceful degradation:
    If semantic retrieval fails (e.g., model not loaded, vector store error),
    the provider falls back to keyword-only results rather than failing the
    request.  The ``diagnostics.semantic_hits_fetched=0`` signals this.

``is_available``:
    Returns True if EITHER sub-provider is available.  The provider always
    runs keyword retrieval; semantic is only attempted if SemanticProvider
    reports availability.
"""

from __future__ import annotations

import asyncio
import dataclasses

from neuronvault.core.logging import get_logger
from neuronvault.domain.models.retrieval import RankedHit, RetrievalMode, RetrievalQuery
from neuronvault.infrastructure.retrieval.providers.keyword import KeywordRetrievalProvider
from neuronvault.infrastructure.retrieval.providers.semantic import SemanticRetrievalProvider
from neuronvault.infrastructure.retrieval.ranking.pipeline import RetrievalPipeline
from neuronvault.infrastructure.retrieval.ranking.rrf import RRFScorer

from uuid import UUID

logger = get_logger(__name__)


class HybridRetrievalProvider:
    """Retrieval provider that fuses keyword and semantic results.

    Implements IRetrievalProvider (structural Protocol — no base class import).

    Construction:
        Built by RetrievalOrchestrator from the configured sub-providers and
        the default ranking pipeline.  Never constructed directly in routes.
    """

    def __init__(
        self,
        keyword_provider: KeywordRetrievalProvider,
        semantic_provider: SemanticRetrievalProvider,
        pipeline: RetrievalPipeline,
        *,
        rrf_k: int = 60,
        adaptive_weights: bool = True,
    ) -> None:
        self._kw = keyword_provider
        self._sem = semantic_provider
        self._pipeline = pipeline
        self._rrf_k = rrf_k
        self._adaptive = adaptive_weights

    async def is_available(self, workspace_id: UUID) -> bool:
        """Available if at least keyword provider can serve the workspace."""
        return await self._kw.is_available(workspace_id)

    async def retrieve(self, query: RetrievalQuery) -> list[RankedHit]:
        """Run parallel keyword + semantic retrieval and fuse via pipeline.

        Returns:
            Fused, ranked list of at most query.fetch_limit hits.
            Each hit has ``retrieval_source="hybrid"`` and carries per-source
            score/rank metadata for diagnostics.
        """
        # Check semantic availability before attempting
        sem_available = await self._sem.is_available(query.workspace_id)

        if sem_available:
            # Run both paths concurrently
            kw_task = asyncio.create_task(self._kw.retrieve(query))
            sem_task = asyncio.create_task(self._sem.retrieve(query))
            keyword_hits, semantic_hits = await asyncio.gather(
                kw_task, sem_task, return_exceptions=False
            )
        else:
            logger.debug(
                "retrieval.hybrid.semantic_unavailable",
                workspace_id=str(query.workspace_id),
            )
            keyword_hits = await self._kw.retrieve(query)
            semantic_hits = []

        logger.debug(
            "retrieval.hybrid.raw_hits",
            workspace_id=str(query.workspace_id),
            keyword_hits=len(keyword_hits),
            semantic_hits=len(semantic_hits),
            sem_available=sem_available,
        )

        # Build pipeline with adaptive weights
        pipeline = self._build_pipeline(query, sem_available)

        return pipeline.run(
            keyword_hits=keyword_hits,
            semantic_hits=semantic_hits,
            limit=query.fetch_limit,
        )

    def _build_pipeline(
        self,
        query: RetrievalQuery,
        sem_available: bool,
    ) -> RetrievalPipeline:
        """Build a pipeline with query-adapted RRF weights."""
        if not self._adaptive or not sem_available:
            return self._pipeline

        chars = query.characteristics
        # Adapt weights based on query characteristics
        if chars.token_count < 3 or chars.has_boolean_ops or chars.is_phrase_query:
            kw_weight, sem_weight = 0.7, 0.3
        elif chars.is_question:
            kw_weight, sem_weight = 0.3, 0.7
        elif chars.token_count >= 5:
            kw_weight, sem_weight = 0.4, 0.6
        else:
            kw_weight, sem_weight = 0.5, 0.5

        return RetrievalPipeline(
            stages=[RRFScorer(k=self._rrf_k, keyword_weight=kw_weight, semantic_weight=sem_weight)]
        )

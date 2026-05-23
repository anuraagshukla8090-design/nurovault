"""
NeuronVault — Retrieval Orchestrator
=======================================
Top-level coordinator for workspace-scoped retrieval.

Responsibilities:
1. Accept a RetrievalQuery from the use case layer.
2. Analyse the query to detect characteristics (via QueryAnalyzer).
3. Resolve the effective retrieval mode:
   - AUTO → select based on query characteristics + workspace state
   - KEYWORD → route to KeywordRetrievalProvider
   - SEMANTIC → route to SemanticRetrievalProvider (or fall back)
   - HYBRID → route to HybridRetrievalProvider (or fall back)
4. Dispatch retrieval to the resolved provider.
5. Apply pagination (trim to limit, detect has_more).
6. Assign final 1-based ranks (offset-aware).
7. Build RetrievalDiagnostics with full execution trace.
8. Return a complete RetrievalResult.

What the orchestrator does NOT do:
- It does not know about HTTP, FastAPI, or Pydantic.
- It does not know about SQLAlchemy sessions (those are in providers).
- It does not contain retrieval algorithm logic (that is in providers/pipeline).
- It does not decide HOW to rank (that is in IRankingStage).

Lifecycle:
    One RetrievalOrchestrator is created per HTTP request by
    ``Container.workspace_search_use_case(session)``.  It is constructed
    with all three providers (keyword, semantic, hybrid) so the mode
    switch has zero latency.

Thread/async safety:
    All orchestrator methods are pure async.  No shared mutable state.
"""

from __future__ import annotations

import dataclasses
import time

from neuronvault.core.logging import get_logger
from neuronvault.domain.models.retrieval import (
    QueryCharacteristics,
    RankedHit,
    RetrievalDiagnostics,
    RetrievalMode,
    RetrievalQuery,
    RetrievalResult,
)
from neuronvault.infrastructure.retrieval.providers.hybrid import HybridRetrievalProvider
from neuronvault.infrastructure.retrieval.providers.keyword import KeywordRetrievalProvider
from neuronvault.infrastructure.retrieval.providers.semantic import SemanticRetrievalProvider
from neuronvault.infrastructure.retrieval.query.analyzer import QueryAnalyzer
from neuronvault.infrastructure.retrieval.ranking.rrf import RRFScorer

logger = get_logger(__name__)

# Shared stateless analyzer — safe to share across all requests
_DEFAULT_ANALYZER = QueryAnalyzer()


class RetrievalOrchestrator:
    """Coordinates query analysis, provider dispatch, and result assembly.

    Injected with provider instances at construction.  All three providers
    are always present so that AUTO mode can switch to any path at runtime
    without re-construction.
    """

    def __init__(
        self,
        keyword_provider: KeywordRetrievalProvider,
        semantic_provider: SemanticRetrievalProvider,
        hybrid_provider: HybridRetrievalProvider,
        *,
        analyzer: QueryAnalyzer | None = None,
        embedding_model_name: str | None = None,
        rrf_k: int = 60,
    ) -> None:
        self._kw = keyword_provider
        self._sem = semantic_provider
        self._hybrid = hybrid_provider
        self._analyzer = analyzer or _DEFAULT_ANALYZER
        self._embedding_model = embedding_model_name
        self._rrf_k = rrf_k
        self._rrf_scorer = RRFScorer(k=rrf_k)

    async def retrieve(self, query: RetrievalQuery) -> RetrievalResult:
        """Execute the full retrieval pipeline and return a RetrievalResult.

        Args:
            query: A fully-specified RetrievalQuery (mode may be AUTO).

        Returns:
            RetrievalResult with hits, diagnostics, and pagination metadata.
        """
        start = time.perf_counter()

        # 1. Analyse query characteristics
        characteristics = self._analyzer.analyze(query.effective_text)
        query = dataclasses.replace(query, characteristics=characteristics)

        # 2. Determine effective mode
        effective_mode, sem_available = await self._resolve_mode(query)

        logger.debug(
            "retrieval.orchestrator.mode_resolved",
            workspace_id=str(query.workspace_id),
            requested=query.mode.value,
            effective=effective_mode.value,
            sem_available=sem_available,
            suggested=characteristics.suggested_mode.value,
        )

        # 3. Dispatch to resolved provider
        provider_query = dataclasses.replace(query, mode=effective_mode)
        raw_hits = await self._dispatch(provider_query, effective_mode, sem_available)

        # 4. For single-source modes, normalise scores via RRF single-source
        if effective_mode == RetrievalMode.KEYWORD:
            raw_hits = self._rrf_scorer.score_single_source(
                raw_hits, "fts", limit=query.fetch_limit
            )
        elif effective_mode == RetrievalMode.SEMANTIC:
            raw_hits = self._rrf_scorer.score_single_source(
                raw_hits, "vector", limit=query.fetch_limit
            )

        # 5. Pagination: detect has_more, trim
        has_more = len(raw_hits) > query.limit
        trimmed = raw_hits[: query.limit]

        # 6. Assign final offset-aware ranks
        final_hits = [
            dataclasses.replace(h, rank=query.offset + i + 1)
            for i, h in enumerate(trimmed)
        ]

        # 7. Build diagnostics
        kw_count = sum(1 for h in final_hits if h.keyword_rank is not None)
        sem_count = sum(1 for h in final_hits if h.semantic_rank is not None)

        diagnostics = RetrievalDiagnostics(
            effective_mode=effective_mode,
            semantic_available=sem_available,
            keyword_hits_fetched=len(raw_hits) if effective_mode != RetrievalMode.SEMANTIC else 0,
            semantic_hits_fetched=len(raw_hits) if effective_mode == RetrievalMode.SEMANTIC else (
                sem_count if effective_mode == RetrievalMode.HYBRID else 0
            ),
            unique_chunks_after_fusion=len(final_hits),
            rrf_k=self._rrf_k if effective_mode == RetrievalMode.HYBRID else None,
            rrf_keyword_weight=0.5 if effective_mode == RetrievalMode.HYBRID else None,
            rrf_semantic_weight=0.5 if effective_mode == RetrievalMode.HYBRID else None,
            embedding_model=self._embedding_model if sem_available else None,
            query_token_count=characteristics.token_count,
            query_is_question=characteristics.is_question,
            query_suggested_mode=characteristics.suggested_mode,
        )

        total_ms = (time.perf_counter() - start) * 1000

        logger.info(
            "retrieval.orchestrator.complete",
            workspace_id=str(query.workspace_id),
            effective_mode=effective_mode.value,
            hits=len(final_hits),
            has_more=has_more,
            latency_ms=round(total_ms, 2),
        )

        return RetrievalResult(
            hits=final_hits,
            query=query,
            has_more=has_more,
            total_time_ms=round(total_ms, 2),
            diagnostics=diagnostics,
        )

    # ── Private helpers ───────────────────────────────────────────────────────

    async def _resolve_mode(
        self, query: RetrievalQuery
    ) -> tuple[RetrievalMode, bool]:
        """Resolve AUTO mode and check semantic availability.

        Returns:
            (effective_mode, semantic_available)
        """
        sem_available = await self._sem.is_available(query.workspace_id)

        if query.mode == RetrievalMode.AUTO:
            suggested = query.characteristics.suggested_mode
            if suggested in {RetrievalMode.HYBRID, RetrievalMode.SEMANTIC} and sem_available:
                return RetrievalMode.HYBRID, True
            return RetrievalMode.KEYWORD, sem_available

        if query.mode == RetrievalMode.SEMANTIC:
            if not sem_available:
                logger.debug(
                    "retrieval.orchestrator.fallback_to_keyword",
                    reason="semantic_unavailable",
                    workspace_id=str(query.workspace_id),
                )
                return RetrievalMode.KEYWORD, False
            return RetrievalMode.SEMANTIC, True

        if query.mode == RetrievalMode.HYBRID:
            if not sem_available:
                logger.debug(
                    "retrieval.orchestrator.fallback_to_keyword",
                    reason="semantic_unavailable_hybrid",
                    workspace_id=str(query.workspace_id),
                )
                return RetrievalMode.KEYWORD, False
            return RetrievalMode.HYBRID, True

        # KEYWORD — always available
        return RetrievalMode.KEYWORD, sem_available

    async def _dispatch(
        self,
        query: RetrievalQuery,
        effective_mode: RetrievalMode,
        sem_available: bool,
    ) -> list[RankedHit]:
        """Route to the correct provider."""
        if effective_mode == RetrievalMode.HYBRID:
            return await self._hybrid.retrieve(query)
        if effective_mode == RetrievalMode.SEMANTIC and sem_available:
            return await self._sem.retrieve(query)
        return await self._kw.retrieve(query)

"""
NeuronVault — Keyword Retrieval Provider
==========================================
Wraps ISearchRepository to produce RankedHit objects from FTS5 results.

Score normalisation:
    SQLite FTS5 BM25 scores are returned as negative values (lower = more
    relevant).  The raw score is negated (``-fts.rank``) in the SQL query,
    producing positive values where higher = more relevant.

    We do NOT further normalise to [0, 1] here because:
    1. BM25 scores have no well-defined maximum — they depend on corpus size,
       average document length, and term frequency.
    2. RRFScorer uses rank position, not raw score, for fusion.
    3. When running in keyword-only mode, RRFScorer.score_single_source()
       converts ranks to RRF scores, producing a consistent scale.

Pagination:
    The provider fetches ``query.fetch_limit`` rows (limit + 1) so the
    orchestrator can determine ``has_more`` without an extra COUNT query.
    The caller is responsible for trimming to ``query.limit``.

``is_available``:
    Always returns True — keyword search is available as long as at least
    one file has been indexed.  The orchestrator handles the case where no
    files are indexed (empty result set is a valid response).
"""

from __future__ import annotations

import dataclasses
from uuid import UUID

from neuronvault.core.logging import get_logger
from neuronvault.domain.interfaces.search import ISearchRepository
from neuronvault.domain.models.retrieval import RankedHit, RetrievalQuery

logger = get_logger(__name__)


class KeywordRetrievalProvider:
    """Retrieval provider backed by SQLite FTS5 full-text search.

    Implements IRetrievalProvider (structural Protocol — no base class import).

    Dependencies:
        search_repo: ISearchRepository bound to the current request's DB session.
                     Injected at construction time.
    """

    def __init__(self, search_repo: ISearchRepository) -> None:
        self._repo = search_repo

    async def is_available(self, workspace_id: UUID) -> bool:
        """Keyword search is always available — no embedding dependency."""
        return True

    async def retrieve(self, query: RetrievalQuery) -> list[RankedHit]:
        """Execute FTS5 search and convert SearchHit → RankedHit.

        Args:
            query: A fully-specified RetrievalQuery.

        Returns:
            List of RankedHit, length ≤ query.fetch_limit, sorted by BM25
            score descending.  Each hit carries:
            - ``retrieval_source = "fts"``
            - ``keyword_score``   = raw BM25 score (positive, higher = better)
            - ``keyword_rank``    = 1-based rank in this list
            - ``semantic_score``  = None (not from semantic path)
            - ``semantic_rank``   = None
        """
        raw_hits = await self._repo.search_keyword(
            query=query.effective_text,
            workspace_id=query.workspace_id,
            limit=query.fetch_limit,
            offset=query.offset,
        )

        logger.debug(
            "retrieval.keyword.hits",
            workspace_id=str(query.workspace_id),
            query_preview=query.effective_text[:60],
            hits=len(raw_hits),
        )

        return [
            RankedHit(
                chunk=hit.chunk,
                file_name=hit.file_name,
                file_path=hit.file_path,
                score=hit.score,
                rank=rank,
                retrieval_source="fts",
                keyword_score=hit.score,
                semantic_score=None,
                keyword_rank=rank,
                semantic_rank=None,
            )
            for rank, hit in enumerate(raw_hits, start=1)
        ]

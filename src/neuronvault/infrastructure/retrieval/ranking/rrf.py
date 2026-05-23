"""
NeuronVault — Reciprocal Rank Fusion (RRF) Scorer
====================================================
Implements the RRF algorithm for fusing keyword and semantic retrieval results.

Reference:
    Cormack, Clarke, and Buettcher (2009).
    "Reciprocal Rank Fusion Outperforms Condorcet and Individual Rank Learning Methods."
    SIGIR 2009.

Algorithm:
    For each document d across all result lists L:
        RRF_score(d) = Σ_{L} w_L / (k + rank(d, L))

    where:
        k       = smoothing constant (default 60, from the original paper)
        rank(d, L) = 1-based rank of d in list L
        w_L     = weight assigned to list L (keyword_weight or semantic_weight)

    If a document does not appear in list L, it receives rank
    ``len(L) + 1`` (effectively last-place in that list).

Score interpretation:
    Higher RRF score = better.  Scores are NOT probabilities.  For 2 lists
    of 20 items each with k=60, the maximum possible score is approximately
    2 * (1/61) ≈ 0.033.

Weight calibration:
    Default: keyword_weight=0.5, semantic_weight=0.5 (equal fusion).
    For long natural-language queries: increase semantic_weight to 0.7.
    For short exact-match queries: increase keyword_weight to 0.8.
    These can be tuned per-query by the HybridRetrievalProvider.

Thread-safety:
    RRFScorer is stateless — all state is in local variables.
    Safe to call from multiple coroutines concurrently.
"""

from __future__ import annotations

import dataclasses
from uuid import UUID

from neuronvault.domain.models.retrieval import RankedHit


class RRFScorer:
    """Reciprocal Rank Fusion implementation.

    Implements the IRankingStage protocol (structural duck-typing).

    Scoring is fully deterministic given the same input lists.  The algorithm
    handles the following edge cases cleanly:
    - Empty keyword list (semantic-only retrieval)
    - Empty semantic list (keyword-only retrieval)
    - Same chunk appearing in both lists (correctly boosted)
    - Chunks with identical RRF scores (stable sort by chunk ID for determinism)

    Usage::

        scorer = RRFScorer(k=60)
        ranked = scorer.rank(keyword_hits, semantic_hits, limit=20)
    """

    def __init__(
        self,
        k: int = 60,
        keyword_weight: float = 0.5,
        semantic_weight: float = 0.5,
    ) -> None:
        """
        Args:
            k: RRF smoothing constant.  k=60 is the value recommended in the
               original paper and widely adopted in production IR systems.
               Higher k makes scores less sensitive to rank differences.
            keyword_weight: Contribution weight for the keyword list.
            semantic_weight: Contribution weight for the semantic list.
        """
        if k <= 0:
            raise ValueError(f"RRF k must be positive, got {k}")
        if keyword_weight < 0 or semantic_weight < 0:
            raise ValueError("Weights must be non-negative")
        if keyword_weight + semantic_weight <= 0:
            raise ValueError("At least one weight must be positive")

        self._k = k
        self._kw_weight = keyword_weight
        self._sem_weight = semantic_weight

    @property
    def k(self) -> int:
        return self._k

    @property
    def keyword_weight(self) -> float:
        return self._kw_weight

    @property
    def semantic_weight(self) -> float:
        return self._sem_weight

    def rank(
        self,
        keyword_hits: list[RankedHit],
        semantic_hits: list[RankedHit],
        limit: int,
    ) -> list[RankedHit]:
        """Fuse two ranked lists using Reciprocal Rank Fusion.

        Args:
            keyword_hits: Hits from FTS5 keyword search, ranked by BM25.
            semantic_hits: Hits from vector ANN search, ranked by similarity.
            limit: Maximum number of hits to return.

        Returns:
            Merged list of RankedHit, length ≤ limit, sorted by RRF score
            descending.  Each hit's ``score`` is the RRF score.
            ``keyword_score``, ``semantic_score``, ``keyword_rank``, and
            ``semantic_rank`` are preserved from the input hits.
        """
        k = self._k
        kw_weight = self._kw_weight
        sem_weight = self._sem_weight
        n_kw = len(keyword_hits)
        n_sem = len(semantic_hits)

        # Build lookup: chunk_id → 1-based rank for each list
        kw_rank: dict[UUID, int] = {h.chunk.id: i + 1 for i, h in enumerate(keyword_hits)}
        sem_rank: dict[UUID, int] = {h.chunk.id: i + 1 for i, h in enumerate(semantic_hits)}

        # Build a unified mapping of chunk_id → best hit metadata
        all_hits: dict[UUID, RankedHit] = {}
        for h in keyword_hits:
            all_hits[h.chunk.id] = h
        for h in semantic_hits:
            if h.chunk.id not in all_hits:
                all_hits[h.chunk.id] = h

        # Compute RRF score for every unique chunk
        scored: list[tuple[float, UUID]] = []
        for chunk_id, hit in all_hits.items():
            # If not in keyword list, assign last-place rank
            rk = kw_rank.get(chunk_id, n_kw + 1)
            rs = sem_rank.get(chunk_id, n_sem + 1)

            rrf = (kw_weight / (k + rk)) + (sem_weight / (k + rs))
            scored.append((rrf, chunk_id))

        # Sort: higher score first; tie-break by chunk ID string for determinism
        scored.sort(key=lambda x: (-x[0], str(x[1])))

        results: list[RankedHit] = []
        for final_rank, (rrf_score, chunk_id) in enumerate(scored[:limit], start=1):
            original = all_hits[chunk_id]
            merged = dataclasses.replace(
                original,
                score=rrf_score,
                rank=final_rank,
                retrieval_source="hybrid",
                keyword_score=original.keyword_score,
                semantic_score=original.semantic_score,
                keyword_rank=kw_rank.get(chunk_id),
                semantic_rank=sem_rank.get(chunk_id),
            )
            results.append(merged)

        return results

    def score_single_source(
        self,
        hits: list[RankedHit],
        source: str,
        limit: int,
    ) -> list[RankedHit]:
        """Re-rank a single-source list using RRF scores (for consistency).

        When running in keyword-only or semantic-only mode, we still normalise
        scores through RRF so that the score column means the same thing
        across all modes.  The "missing" list is treated as empty.

        Args:
            hits: Ranked hits from a single retrieval source.
            source: "fts" or "vector".
            limit: Maximum hits to return.

        Returns:
            Hits with ``score`` replaced by RRF score for that rank.
        """
        is_keyword = source == "fts"
        k = self._k
        weight = self._kw_weight if is_keyword else self._sem_weight

        results: list[RankedHit] = []
        for final_rank, (i, hit) in enumerate(enumerate(hits[:limit]), start=1):
            rrf_score = weight / (k + i + 1)
            results.append(
                dataclasses.replace(
                    hit,
                    score=rrf_score,
                    rank=final_rank,
                    retrieval_source=hit.retrieval_source,
                    keyword_rank=(i + 1) if is_keyword else None,
                    semantic_rank=(i + 1) if not is_keyword else None,
                )
            )
        return results

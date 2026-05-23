"""
NeuronVault — RRF Scorer Unit Tests
======================================
Pure unit tests for RRFScorer — no fixtures, no I/O.

Coverage:
- Basic score ordering (higher rank = lower RRF score)
- Overlap boost: chunk in both lists should score higher than chunk in one
- Empty lists (single-source retrieval)
- Tie-breaking is deterministic (by chunk ID string)
- k parameter effect on score magnitudes
- Custom weights
- score_single_source produces consistent scale
- Limit is respected
- ValidationError on invalid k/weights
"""

from __future__ import annotations

import dataclasses
import uuid

import pytest

from neuronvault.domain.models.document import DocumentChunk
from neuronvault.domain.models.retrieval import RankedHit
from neuronvault.infrastructure.retrieval.ranking.rrf import RRFScorer


def _make_hit(
    text: str = "test",
    score: float = 1.0,
    rank: int = 1,
    source: str = "fts",
) -> RankedHit:
    """Helper to create a RankedHit with a fresh UUID."""
    chunk = DocumentChunk(
        file_id=uuid.uuid4(),
        text=text,
        index=0,
    )
    return RankedHit(
        chunk=chunk,
        file_name="test.txt",
        file_path="/ws/test.txt",
        score=score,
        rank=rank,
        retrieval_source=source,
        keyword_score=score if source == "fts" else None,
        semantic_score=score if source == "vector" else None,
        keyword_rank=rank if source == "fts" else None,
        semantic_rank=rank if source == "vector" else None,
    )


class TestRRFScorerBasics:

    def test_higher_rank_gets_lower_rrf_score(self) -> None:
        scorer = RRFScorer(k=60)
        hits = [_make_hit(rank=i, score=float(5 - i)) for i in range(1, 6)]
        result = scorer.rank(hits, [], limit=5)
        # All from keyword, semantic is empty
        scores = [h.score for h in result]
        # Scores should be descending
        assert scores == sorted(scores, reverse=True)

    def test_overlap_chunk_scores_higher(self) -> None:
        """A chunk appearing in both lists should score higher than one in only one."""
        scorer = RRFScorer(k=60)

        shared_chunk = DocumentChunk(file_id=uuid.uuid4(), text="shared", index=0)
        shared_hit_kw = RankedHit(
            chunk=shared_chunk, file_name="f.txt", file_path="/f.txt",
            score=1.0, rank=1, retrieval_source="fts",
            keyword_score=1.0, semantic_score=None, keyword_rank=1, semantic_rank=None,
        )
        shared_hit_sem = RankedHit(
            chunk=shared_chunk, file_name="f.txt", file_path="/f.txt",
            score=0.9, rank=1, retrieval_source="vector",
            keyword_score=None, semantic_score=0.9, keyword_rank=None, semantic_rank=1,
        )
        unique_hit = _make_hit(text="unique", rank=1, source="fts")

        result = scorer.rank([shared_hit_kw, unique_hit], [shared_hit_sem], limit=10)

        # Find positions
        ids = [h.chunk.id for h in result]
        shared_pos = ids.index(shared_chunk.id)
        unique_pos = ids.index(unique_hit.chunk.id)

        assert shared_pos < unique_pos, (
            "Chunk in both lists should rank above chunk in only one list"
        )

    def test_empty_keyword_list(self) -> None:
        """Semantic-only input: should still return ranked results."""
        scorer = RRFScorer(k=60)
        sem_hits = [_make_hit(text=f"s{i}", rank=i, source="vector") for i in range(1, 4)]
        result = scorer.rank([], sem_hits, limit=10)
        assert len(result) == 3
        assert result[0].rank == 1

    def test_empty_semantic_list(self) -> None:
        """Keyword-only input: should still return ranked results."""
        scorer = RRFScorer(k=60)
        kw_hits = [_make_hit(text=f"k{i}", rank=i, source="fts") for i in range(1, 4)]
        result = scorer.rank(kw_hits, [], limit=10)
        assert len(result) == 3
        assert result[0].rank == 1

    def test_both_empty(self) -> None:
        scorer = RRFScorer(k=60)
        assert scorer.rank([], [], limit=10) == []

    def test_limit_respected(self) -> None:
        scorer = RRFScorer(k=60)
        hits = [_make_hit(text=f"h{i}", rank=i, source="fts") for i in range(1, 11)]
        result = scorer.rank(hits, [], limit=5)
        assert len(result) == 5

    def test_result_source_is_hybrid(self) -> None:
        scorer = RRFScorer(k=60)
        kw = [_make_hit(rank=1, source="fts")]
        sem = [_make_hit(rank=1, source="vector")]
        result = scorer.rank(kw, sem, limit=10)
        for hit in result:
            assert hit.retrieval_source == "hybrid"

    def test_ranks_are_sequential(self) -> None:
        scorer = RRFScorer(k=60)
        hits = [_make_hit(text=f"h{i}", rank=i, source="fts") for i in range(1, 6)]
        result = scorer.rank(hits, [], limit=5)
        for i, hit in enumerate(result, start=1):
            assert hit.rank == i

    def test_deterministic_tie_breaking(self) -> None:
        """Two runs with the same input must produce the same ordering."""
        scorer = RRFScorer(k=60)
        # Create hits with identical scores (both at rank=1 in their respective lists)
        kw = [_make_hit(text="a", rank=1, source="fts")]
        sem = [_make_hit(text="b", rank=1, source="vector")]

        result1 = scorer.rank(kw, sem, limit=10)
        result2 = scorer.rank(kw, sem, limit=10)

        assert [h.chunk.id for h in result1] == [h.chunk.id for h in result2]

    def test_invalid_k_raises(self) -> None:
        with pytest.raises(ValueError, match="k must be positive"):
            RRFScorer(k=0)

    def test_invalid_weights_raise(self) -> None:
        with pytest.raises(ValueError, match="Weights must be non-negative"):
            RRFScorer(keyword_weight=-0.1, semantic_weight=1.0)


class TestRRFScorerWeights:

    def test_high_keyword_weight_favours_keyword_hits(self) -> None:
        """With keyword_weight=0.9, a rank-1 keyword hit should beat rank-1 semantic."""
        scorer = RRFScorer(k=60, keyword_weight=0.9, semantic_weight=0.1)
        kw_hit = _make_hit(text="kw", rank=1, source="fts")
        sem_hit = _make_hit(text="sem", rank=1, source="vector")
        result = scorer.rank([kw_hit], [sem_hit], limit=10)
        # The keyword hit should appear first
        assert result[0].chunk.text == "kw"

    def test_high_semantic_weight_favours_semantic_hits(self) -> None:
        scorer = RRFScorer(k=60, keyword_weight=0.1, semantic_weight=0.9)
        kw_hit = _make_hit(text="kw", rank=1, source="fts")
        sem_hit = _make_hit(text="sem", rank=1, source="vector")
        result = scorer.rank([kw_hit], [sem_hit], limit=10)
        assert result[0].chunk.text == "sem"

    def test_k_effect_on_score_magnitude(self) -> None:
        """Higher k should produce lower score differences between ranks."""
        scorer_low_k = RRFScorer(k=1)
        scorer_high_k = RRFScorer(k=100)
        hits = [_make_hit(text=f"h{i}", rank=i, source="fts") for i in range(1, 3)]

        result_low = scorer_low_k.rank(hits, [], limit=2)
        result_high = scorer_high_k.rank(hits, [], limit=2)

        score_diff_low = result_low[0].score - result_low[1].score
        score_diff_high = result_high[0].score - result_high[1].score

        assert score_diff_low > score_diff_high, (
            "Lower k should produce larger score differences between ranks"
        )


class TestRRFScorerSingleSource:

    def test_single_source_produces_rrf_scores(self) -> None:
        scorer = RRFScorer(k=60)
        hits = [_make_hit(text=f"h{i}", rank=i, source="fts") for i in range(1, 4)]
        result = scorer.score_single_source(hits, "fts", limit=3)
        assert len(result) == 3
        scores = [h.score for h in result]
        assert scores == sorted(scores, reverse=True)

    def test_single_source_preserves_source(self) -> None:
        scorer = RRFScorer(k=60)
        hits = [_make_hit(text="h", rank=1, source="fts")]
        result = scorer.score_single_source(hits, "fts", limit=1)
        assert result[0].retrieval_source == "fts"

    def test_single_source_ranks_sequential(self) -> None:
        scorer = RRFScorer(k=60)
        hits = [_make_hit(text=f"h{i}", rank=i, source="fts") for i in range(1, 6)]
        result = scorer.score_single_source(hits, "fts", limit=5)
        for i, hit in enumerate(result, start=1):
            assert hit.rank == i

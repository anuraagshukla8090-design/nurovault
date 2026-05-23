"""
NeuronVault — Retrieval Pipeline
==================================
Chains ranking stages to produce a final ordered result set.

Design:
    A RetrievalPipeline holds an ordered list of IRankingStage implementations.
    Each stage receives the full per-source hit lists and returns a fused list.
    Subsequent stages receive the output of the previous stage as both inputs
    (supporting further refinement like MMR or cross-encoder re-ranking).

    Currently the pipeline has one stage: RRFScorer.
    Adding a cross-encoder re-ranker in Phase 3 requires only:
        pipeline = RetrievalPipeline(stages=[rrf, cross_encoder])
    The rest of the system is untouched.

Future stages (planned):
    - CrossEncoderReranker: passes top-K pairs through a cross-encoder model
      for fine-grained relevance scoring.
    - MaxMarginalRelevanceFilter (MMR): diversifies results by penalising
      semantically similar consecutive hits.
    - DuplicateChunkFilter: removes near-identical chunks from the same file.

Thread-safety:
    Pipeline is stateless. All state lives in the stage implementations.
"""

from __future__ import annotations

from neuronvault.domain.interfaces.retrieval import IRankingStage
from neuronvault.domain.models.retrieval import RankedHit


class RetrievalPipeline:
    """Ordered chain of ranking stages applied to retrieval results.

    The first stage receives the raw per-source lists.
    Each subsequent stage receives the previous stage's output as a
    single list (with an empty list for the second argument).
    """

    def __init__(self, stages: list[IRankingStage]) -> None:
        if not stages:
            raise ValueError("RetrievalPipeline requires at least one stage.")
        self._stages = stages

    def run(
        self,
        keyword_hits: list[RankedHit],
        semantic_hits: list[RankedHit],
        limit: int,
    ) -> list[RankedHit]:
        """Execute all stages in order and return the final ranked list.

        Args:
            keyword_hits: Raw hits from keyword retrieval.
            semantic_hits: Raw hits from semantic retrieval.
            limit: Maximum results to return from the final stage.

        Returns:
            Ranked list of at most ``limit`` hits.
        """
        current_kw = keyword_hits
        current_sem = semantic_hits

        for i, stage in enumerate(self._stages):
            if i == 0:
                # First stage: receives both source lists
                result = stage.rank(current_kw, current_sem, limit)
            else:
                # Subsequent stages: receives previous output as keyword_hits
                # (semantic_hits is empty — stage sees a single merged list)
                result = stage.rank(result, [], limit)

        return result

    @classmethod
    def default(cls, k: int = 60) -> "RetrievalPipeline":
        """Construct the default production pipeline (RRF only)."""
        from neuronvault.infrastructure.retrieval.ranking.rrf import RRFScorer
        return cls(stages=[RRFScorer(k=k)])

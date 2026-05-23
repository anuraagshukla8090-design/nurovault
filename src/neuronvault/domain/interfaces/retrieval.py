"""
NeuronVault — Retrieval Interfaces
=====================================
Domain-layer protocols for the retrieval orchestration system.

Design rationale:
- IRetrievalProvider: Structural Protocol so provider implementations stay
  clean Python classes — no ABC coupling.  The orchestrator resolves the
  correct provider at construction time (not at request time) so there is
  no isinstance() dispatch in hot paths.

- IQueryAnalyzer: Stateless analysis.  Receives a RetrievalQuery with raw
  characteristics and returns an enriched copy with detected features and
  a suggested mode.  Pure function semantics — no side effects.

- IRankingStage: The ranking pipeline hook.  Each stage receives the raw
  per-source hits and returns a fused, ranked list.  Chaining multiple
  stages (RRF → cross-encoder → diversity filter) is handled by
  RetrievalPipeline in the infrastructure layer.

Future extensibility:
- Cross-encoder reranker: add another IRankingStage implementation.
  No changes to callers — just add to the pipeline chain in the container.
- Diversity / MMR filtering: add as a post-ranking stage.
- Query expansion: add as a pre-retrieval IQueryTransformer stage.
"""

from __future__ import annotations

from typing import TYPE_CHECKING, Protocol
from uuid import UUID

if TYPE_CHECKING:
    from neuronvault.domain.models.retrieval import (
        QueryCharacteristics,
        RankedHit,
        RetrievalQuery,
    )


class IRetrievalProvider(Protocol):
    """Protocol for a single retrieval path (keyword, semantic, or hybrid).

    All providers are async-first.  Sync-blocking operations (embedding
    inference, Chroma I/O) must be wrapped in run_in_executor.

    ``is_available`` is called once per request to determine whether a
    semantic-capable provider can actually serve the workspace (i.e., at
    least one file has been embedded).  Providers that do not depend on
    embedding availability always return True.
    """

    async def retrieve(
        self,
        query: "RetrievalQuery",
    ) -> list["RankedHit"]:
        """Execute the retrieval and return scored, ranked hits."""
        ...

    async def is_available(self, workspace_id: UUID) -> bool:
        """Return True when this provider can serve the given workspace.

        For keyword providers: always True.
        For semantic providers: True when the workspace has embedded files.
        For hybrid providers: delegates to sub-providers.
        """
        ...


class IQueryAnalyzer(Protocol):
    """Protocol for query characteristic analysis.

    Returns an enriched QueryCharacteristics object that the orchestrator
    uses to select the optimal retrieval mode when mode=AUTO.
    """

    def analyze(self, text: str) -> "QueryCharacteristics":
        """Analyse a query string and return its characteristics."""
        ...


class IRankingStage(Protocol):
    """Protocol for a single ranking pipeline stage.

    A stage receives the raw per-source hit lists and returns a single
    merged, re-ranked list truncated to ``limit`` hits.

    Design contract:
    - Stages must not mutate the input lists.
    - Stages may receive empty lists for either source (single-path retrieval).
    - The returned list must have ``rank`` values set to 1-based positions.
    """

    def rank(
        self,
        keyword_hits: list["RankedHit"],
        semantic_hits: list["RankedHit"],
        limit: int,
    ) -> list["RankedHit"]:
        """Fuse and rank results from multiple retrieval paths."""
        ...

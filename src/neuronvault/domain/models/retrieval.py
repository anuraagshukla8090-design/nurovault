"""
NeuronVault — Retrieval Domain Models
=======================================
Pure domain value objects representing the retrieval request/response lifecycle.

These live in the domain layer and carry NO infrastructure dependencies.
They are the lingua franca passed between:
- The API layer (constructs RetrievalQuery from HTTP params)
- The application layer (passes to RetrievalOrchestrator)
- The retrieval providers (produce RankedHit lists)
- The orchestrator (assembles RetrievalResult with diagnostics)

Design decisions:
- All are frozen dataclasses — immutable value objects, hashable, safe to pass
  across async boundaries without defensive copying.
- ``RetrievalMode.AUTO`` lets the QueryAnalyzer select the best mode at runtime
  based on query characteristics and workspace semantic readiness.  This decouples
  mode selection from the API contract (callers can always pass "auto" and get
  an appropriately selected result).
- ``RankedHit`` carries both the final fused score AND the raw per-source scores.
  This is required for client-side score inspection, A/B testing, and future
  reranking auditing.  Storing keyword_rank / semantic_rank enables faithful
  RRF score reconstruction for debugging.
- ``RetrievalResult.diagnostics_*`` fields are always populated, even for
  keyword-only queries (where semantic_hits_fetched=0, rrf_k=None).  This
  means clients and dashboards always have a consistent schema to read.
"""

from __future__ import annotations

import dataclasses
from enum import StrEnum
from uuid import UUID

from neuronvault.domain.models.document import DocumentChunk


class RetrievalMode(StrEnum):
    """Requested retrieval mode from the caller.

    KEYWORD:  FTS5 full-text search only.
    SEMANTIC: Vector ANN search only (requires embedded workspace).
    HYBRID:   Parallel FTS + ANN, fused via Reciprocal Rank Fusion.
    AUTO:     QueryAnalyzer selects the best mode for the given query
              and workspace state.  Resolved before retrieval begins.
    """

    KEYWORD = "keyword"
    SEMANTIC = "semantic"
    HYBRID = "hybrid"
    AUTO = "auto"

    @classmethod
    def from_api(cls, value: str) -> "RetrievalMode":
        """Coerce an API string to a mode, defaulting to KEYWORD."""
        try:
            return cls(value.lower())
        except ValueError:
            return cls.KEYWORD


@dataclasses.dataclass(frozen=True)
class QueryCharacteristics:
    """Linguistic analysis of the user query.

    Produced by QueryAnalyzer.  Immutable so it can be safely attached
    to a RetrievalQuery without risk of mutation by downstream code.
    """

    token_count: int = 0
    is_phrase_query: bool = False    # Surrounded by quotes: "exact phrase"
    has_boolean_ops: bool = False    # Contains AND / OR / NOT
    is_question: bool = False        # Starts with interrogative word
    has_special_chars: bool = False  # Contains regex-like chars: *, ?, ^
    suggested_mode: RetrievalMode = RetrievalMode.KEYWORD


@dataclasses.dataclass(frozen=True)
class RetrievalQuery:
    """A fully specified retrieval request, ready for dispatching.

    Constructed by the use case from HTTP parameters + QueryAnalyzer output.
    Passed unchanged through the provider stack.
    """

    text: str
    workspace_id: UUID
    mode: RetrievalMode
    limit: int
    offset: int
    characteristics: QueryCharacteristics = dataclasses.field(
        default_factory=QueryCharacteristics
    )

    @property
    def fetch_limit(self) -> int:
        """Internal fetch limit for pagination detection (limit + 1)."""
        return self.limit + 1

    @property
    def effective_text(self) -> str:
        """Normalised query text (stripped, collapsed whitespace)."""
        return " ".join(self.text.split())


@dataclasses.dataclass(frozen=True)
class RankedHit:
    """A single retrieval result with full provenance metadata.

    ``score`` is the final score after fusion/normalisation.
    ``keyword_score`` / ``semantic_score`` are the raw per-source scores
    before fusion, preserved for debugging and A/B analysis.
    ``keyword_rank`` / ``semantic_rank`` are the 1-based ranks within
    each source list (1 = best).  None when the source was not used.

    ``retrieval_source`` is one of:
      "fts"    — result came from FTS5 keyword search only
      "vector" — result came from vector ANN search only
      "hybrid" — result appeared in at least one source and was fused
    """

    chunk: DocumentChunk
    file_name: str
    file_path: str
    score: float
    rank: int                             # 1-based final rank in the result set
    retrieval_source: str                 # "fts" | "vector" | "hybrid"
    keyword_score: float | None = None
    semantic_score: float | None = None
    keyword_rank: int | None = None
    semantic_rank: int | None = None

    def with_rank(self, rank: int) -> "RankedHit":
        """Return a copy with an updated final rank (immutable pattern)."""
        return dataclasses.replace(self, rank=rank)


@dataclasses.dataclass(frozen=True)
class RetrievalDiagnostics:
    """Metadata about how a retrieval was executed.

    Always present in RetrievalResult — zero-values when a path was not used.
    Intended for developer dashboards, A/B testing, and latency observability.
    """

    effective_mode: RetrievalMode
    semantic_available: bool = False
    keyword_hits_fetched: int = 0
    semantic_hits_fetched: int = 0
    unique_chunks_after_fusion: int = 0
    rrf_k: int | None = None
    rrf_keyword_weight: float | None = None
    rrf_semantic_weight: float | None = None
    embedding_model: str | None = None
    query_token_count: int = 0
    query_is_question: bool = False
    query_suggested_mode: RetrievalMode = RetrievalMode.KEYWORD


@dataclasses.dataclass(frozen=True)
class RetrievalResult:
    """The complete output of a retrieval operation.

    ``hits`` is always sorted by score descending, with 1-based ranks assigned.
    ``has_more`` is True when the underlying fetch returned more than ``limit`` rows.
    ``diagnostics`` carries the full execution trace for observability.
    """

    hits: list[RankedHit]
    query: RetrievalQuery
    has_more: bool
    total_time_ms: float
    diagnostics: RetrievalDiagnostics

    @property
    def effective_mode(self) -> RetrievalMode:
        return self.diagnostics.effective_mode

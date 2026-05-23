"""
NeuronVault — Search DTOs
==========================
Data transfer objects for search results moving from Use Cases to the API layer.

Phase 2 update:
    SearchResultItemDTO gains per-source score/rank fields (keyword_score,
    semantic_score, keyword_rank, semantic_rank) so the API can expose
    retrieval diagnostics to clients.

    SearchResultDTO gains a ``diagnostics`` field (RetrievalDiagnosticsDTO)
    that carries the full execution trace: effective mode, hit counts, RRF
    parameters, and embedding model name.
"""

from __future__ import annotations

from dataclasses import dataclass, field
from uuid import UUID


@dataclass(frozen=True)
class SearchResultItemDTO:
    """A single matched chunk and its associated file context."""
    chunk_id: UUID
    file_id: UUID
    file_name: str
    file_path: str
    text: str
    score: float
    rank: int
    retrieval_source: str = "fts"
    # Per-source diagnostics (None when that path was not used)
    keyword_score: float | None = None
    semantic_score: float | None = None
    keyword_rank: int | None = None
    semantic_rank: int | None = None


@dataclass(frozen=True)
class RetrievalDiagnosticsDTO:
    """Execution trace for a retrieval operation."""
    effective_mode: str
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
    query_suggested_mode: str = "keyword"


@dataclass(frozen=True)
class SearchResultDTO:
    """A paginated list of search results."""
    items: list[SearchResultItemDTO]
    has_more: bool
    total_time_ms: float
    query: str
    workspace_id: str
    retrieval_mode: str = "keyword"
    semantic_ready: bool = False
    diagnostics: RetrievalDiagnosticsDTO = field(
        default_factory=lambda: RetrievalDiagnosticsDTO(effective_mode="keyword")
    )


@dataclass(frozen=True)
class WorkspaceSearchStatusDTO:
    """Workspace-scoped indexing/search readiness snapshot."""
    workspace_id: str
    total_files: int
    indexed_files: int
    embedded_files: int
    index_progress: float
    semantic_progress: float
    keyword_search_ready: bool
    semantic_search_ready: bool
    # Name of the active embedding model (None when using mock provider)
    embedding_model: str | None = None

"""
NeuronVault — Search API Schemas
==================================
Pydantic models for search requests and responses.

Phase 2 update:
    - SearchResultItemSchema gains per-source score/rank fields.
    - RetrievalDiagnosticsSchema added (new).
    - SearchResponseSchema gains ``diagnostics`` field.
    - SearchRequestQuery gains "auto" as a valid mode.
"""

from __future__ import annotations

from typing import Annotated, Literal
from uuid import UUID

from fastapi import Query
from pydantic import BaseModel, Field


class SearchRequestQuery(BaseModel):
    """Query parameters for the search endpoint."""
    q: Annotated[str, Query(..., description="The search query string", min_length=1)]
    limit: Annotated[int, Query(description="Maximum number of results to return", ge=1, le=100)] = 20
    offset: Annotated[int, Query(description="Pagination offset", ge=0)] = 0
    mode: Annotated[
        Literal["keyword", "semantic", "hybrid", "auto"],
        Query(
            description=(
                "Retrieval mode. "
                "'auto' lets the system select the optimal mode based on query analysis. "
                "'semantic' and 'hybrid' fall back to 'keyword' until a workspace has embedded files."
            )
        ),
    ] = "auto"


class SearchResultItemSchema(BaseModel):
    """A single matched search result with provenance metadata."""
    chunk_id: UUID = Field(..., description="ID of the document chunk")
    file_id: UUID = Field(..., description="ID of the file this chunk belongs to")
    file_name: str = Field(..., description="Name of the file")
    file_path: str = Field(..., description="Path of the file relative to the workspace root")
    text: str = Field(..., description="The matched text chunk")
    score: float = Field(..., description="Final relevance score (RRF-normalised)")
    rank: int = Field(..., description="One-based rank within the paginated result set")
    retrieval_source: str = Field(..., description="Source path: fts | vector | hybrid")
    # Per-source diagnostic fields (null when that path was not used)
    keyword_score: float | None = Field(None, description="Raw FTS5 BM25 score")
    semantic_score: float | None = Field(None, description="Cosine similarity score [0, 1]")
    keyword_rank: int | None = Field(None, description="Rank in the keyword result list")
    semantic_rank: int | None = Field(None, description="Rank in the semantic result list")


class RetrievalDiagnosticsSchema(BaseModel):
    """Execution trace for a retrieval operation."""
    effective_mode: str = Field(..., description="Mode actually used for retrieval")
    semantic_available: bool = Field(..., description="Whether semantic search was available")
    keyword_hits_fetched: int = Field(0, description="Raw hits from FTS5 before fusion")
    semantic_hits_fetched: int = Field(0, description="Raw hits from vector search before fusion")
    unique_chunks_after_fusion: int = Field(0, description="Unique chunks in final result")
    rrf_k: int | None = Field(None, description="RRF smoothing constant (hybrid mode only)")
    rrf_keyword_weight: float | None = Field(None, description="RRF keyword weight")
    rrf_semantic_weight: float | None = Field(None, description="RRF semantic weight")
    embedding_model: str | None = Field(None, description="Active embedding model name")
    query_token_count: int = Field(0, description="Number of tokens in the query")
    query_is_question: bool = Field(False, description="Whether the query was detected as a question")
    query_suggested_mode: str = Field("keyword", description="Mode suggested by query analysis")


class SearchResponseSchema(BaseModel):
    """The paginated search response with retrieval diagnostics."""
    query: str = Field(..., description="Normalized query that was executed")
    workspace_id: str = Field(..., description="Workspace UUID")
    retrieval_mode: str = Field(..., description="Effective retrieval mode")
    semantic_ready: bool = Field(..., description="True when semantic retrieval is available")
    items: list[SearchResultItemSchema] = Field(..., description="List of matched chunks")
    has_more: bool = Field(..., description="True if there are more results available")
    total_time_ms: float = Field(..., description="Time taken to execute the search in milliseconds")
    diagnostics: RetrievalDiagnosticsSchema = Field(
        ..., description="Detailed retrieval execution trace"
    )


class WorkerStatusSchema(BaseModel):
    running: bool
    queued: int
    active: int
    processed: int
    failed: int


class SearchStatusResponseSchema(BaseModel):
    """Workspace search/indexing readiness for dashboards."""
    workspace_id: str
    total_files: int
    indexed_files: int
    embedded_files: int
    index_progress: float
    semantic_progress: float
    keyword_search_ready: bool
    semantic_search_ready: bool
    indexing_worker: WorkerStatusSchema
    semantic_worker: WorkerStatusSchema
    # Active embedding model name; None when using the mock provider
    embedding_model: str | None = None

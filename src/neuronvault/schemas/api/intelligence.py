"""
NeuronVault — Intelligence API Schemas
========================================
Pydantic v2 response schemas for the intelligence endpoints.

All schemas are read-only response models.  Request bodies are minimal
(file_id + options) and validated inline in the route.
"""

from __future__ import annotations

from pydantic import BaseModel, Field


class SemanticNeighborSchema(BaseModel):
    file_id: str
    file_name: str
    file_path: str
    similarity_score: float = Field(ge=0.0, le=1.0)
    retrieval_source: str
    neighbor_rank: int = Field(ge=1)


class NamingConventionSchema(BaseModel):
    style: str
    confidence: float = Field(ge=0.0, le=1.0)
    examples: list[str]
    sample_size: int
    category_scope: str


class DuplicateSignalSchema(BaseModel):
    file_id: str
    file_name: str
    file_path: str
    similarity_score: float = Field(ge=0.0, le=1.0)
    signal_type: str


class RenameScoreBreakdownSchema(BaseModel):
    """Explainable decomposition of a rename suggestion's confidence.

    Allows future UI to render a 'why this rename' panel.
    """

    convention_score: float = Field(ge=0.0, le=1.0)
    convention_weight: float
    neighbor_score: float = Field(ge=0.0, le=1.0)
    neighbor_weight: float
    content_score: float = Field(ge=0.0, le=1.0)
    content_weight: float
    total: float = Field(ge=0.0, le=1.0)


class RenameSuggestionSchema(BaseModel):
    candidate_name: str
    full_name: str
    confidence: float = Field(ge=0.0, le=1.0)
    signal_sources: list[str]
    reasoning: str
    score_breakdown: RenameScoreBreakdownSchema
    convention_matched: str | None = None
    influencing_neighbors: list[str]


class FileIntelligenceContextSchema(BaseModel):
    file_id: str
    workspace_id: str
    file_name: str
    file_path: str
    name_stem: str
    name_extension: str
    category: str
    representative_chunks: list[str]
    semantic_neighbors: list[SemanticNeighborSchema]
    naming_conventions: list[NamingConventionSchema]
    duplicate_signals: list[DuplicateSignalSchema]
    context_quality_score: float = Field(ge=0.0, le=1.0)
    semantic_available: bool


class FileIntelligenceResponseSchema(BaseModel):
    """Full intelligence analysis response for a single file."""

    context: FileIntelligenceContextSchema
    rename_suggestions: list[RenameSuggestionSchema]
    analysis_time_ms: float


class WorkspaceConventionsResponseSchema(BaseModel):
    """Workspace-level naming convention summary."""

    workspace_id: str
    total_files_sampled: int
    dominant_style: str
    dominant_confidence: float = Field(ge=0.0, le=1.0)
    style_breakdown: dict[str, float]
    inconsistent_files: list[str]
    analysis_time_ms: float


class AnalyzeFileRequestSchema(BaseModel):
    """Request body for POST /intelligence/analyze."""

    file_id: str = Field(..., description="UUID of the file to analyse")
    neighbor_limit: int = Field(default=10, ge=1, le=50)
    max_suggestions: int = Field(default=5, ge=1, le=20)
    min_confidence: float = Field(default=0.30, ge=0.0, le=1.0)

"""
NeuronVault — Organization Intelligence API Schemas
====================================================
Pydantic v2 request/response schemas for the organization intelligence API.
"""

from __future__ import annotations

from typing import Annotated
from uuid import UUID

from pydantic import BaseModel, ConfigDict, Field


# ── Request schemas ───────────────────────────────────────────────────────────


class AnalyzeWorkspaceRequest(BaseModel):
    """Request body for POST /workspaces/{id}/organization/analyze."""

    group_threshold: Annotated[
        float,
        Field(
            default=0.65,
            ge=0.50,
            le=0.90,
            description=(
                "Cosine similarity threshold for semantic grouping. "
                "Higher = tighter, smaller groups. Default: 0.65."
            ),
        ),
    ] = 0.65

    min_embedded_files: Annotated[
        int,
        Field(
            default=5,
            ge=1,
            le=100,
            description="Minimum number of embedded files required for analysis.",
        ),
    ] = 5

    force_refresh: Annotated[
        bool,
        Field(
            default=False,
            description="If true, bypass the 30-minute analysis cache.",
        ),
    ] = False


# ── Sub-schemas ───────────────────────────────────────────────────────────────


class SemanticGroupSchema(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    group_id: str
    label: str
    semantic_anchor_file_id: str
    member_file_ids: list[str]
    member_file_names: list[str]
    cohesion_score: float
    size: int
    is_duplicate_cluster: bool
    is_singleton: bool
    group_threshold: float
    signal_sources: list[str]


class DuplicateClusterSchema(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    cluster_id: str
    member_file_ids: list[str]
    member_file_names: list[str]
    member_file_paths: list[str]
    max_similarity: float
    duplicate_type: str
    recommended_action: str
    member_count: int


class DirectoryCoherenceSchema(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    dir_path: str
    file_count: int
    coherence_score: float
    is_coherent: bool
    is_incoherent: bool
    isolated_file_count: int
    naming_style_count: int
    reasoning: str


class WorkspaceHealthScoreSchema(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    workspace_id: str
    overall_score: float
    health_tier: str
    naming_consistency_score: float
    directory_coherence_score: float
    duplicate_density_score: float
    semantic_coverage_score: float
    naming_offenders: list[str]
    incoherent_directories: list[str]
    duplicate_file_names: list[str]
    isolated_file_names: list[str]
    total_files_analysed: int
    embedded_files: int
    group_count: int
    duplicate_cluster_count: int
    # Score formula documentation (always present in response)
    score_formula: str = (
        "overall = 0.30×naming + 0.25×directory + 0.25×(1−duplicates) + 0.20×coverage"
    )


class OrganizationRecommendationSchema(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    recommendation_id: str
    recommendation_type: str
    priority: str
    title: str
    reasoning: str
    affected_file_ids: list[str]
    affected_file_names: list[str]
    estimated_impact: float
    action_type: str
    can_auto_apply: bool
    signal_sources: list[str]
    group_id: str | None
    created_at: str


class OrganizationInsightSchema(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    insight_id: str
    category: str
    headline: str
    detail: str
    severity: str
    affected_count: int
    signal_source: str


# ── Response schemas ──────────────────────────────────────────────────────────


class WorkspaceOrganizationReportResponse(BaseModel):
    """Response for POST /workspaces/{id}/organization/analyze."""
    model_config = ConfigDict(from_attributes=True)

    report_id: str
    workspace_id: str
    group_threshold: float
    semantic_groups: list[SemanticGroupSchema]
    duplicate_clusters: list[DuplicateClusterSchema]
    directory_coherences: list[DirectoryCoherenceSchema]
    health_score: WorkspaceHealthScoreSchema
    recommendations: list[OrganizationRecommendationSchema]
    total_files_analysed: int
    embedded_file_count: int
    analysis_time_ms: float
    is_cached: bool
    analysed_at: str
    # LLM enhancement (Phase 6) — None when LLM_PROVIDER=none
    workspace_summary: str | None = None
    # Summary counts
    group_count: int
    singleton_count: int
    duplicate_cluster_count: int
    high_priority_recommendation_count: int
    # Diagnostic: True when LLM refinement was applied to this report
    llm_enhanced: bool = False



class WorkspaceInsightsResponse(BaseModel):
    """Response for GET /workspaces/{id}/organization/insights."""

    workspace_id: str
    insights: list[OrganizationInsightSchema]
    insight_count: int


class SemanticGroupsResponse(BaseModel):
    """Response for GET /workspaces/{id}/organization/groups."""

    workspace_id: str
    groups: list[SemanticGroupSchema]
    total_count: int
    offset: int
    limit: int


class DuplicateClustersResponse(BaseModel):
    """Response for GET /workspaces/{id}/organization/duplicates."""

    workspace_id: str
    clusters: list[DuplicateClusterSchema]
    cluster_count: int


class CleanupRecommendationsResponse(BaseModel):
    """Response for GET /workspaces/{id}/organization/recommendations."""

    workspace_id: str
    recommendations: list[OrganizationRecommendationSchema]
    total_count: int
    auto_applicable_count: int

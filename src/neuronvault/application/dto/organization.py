"""
NeuronVault — Organization Intelligence DTOs
=============================================
Data transfer objects for the workspace organization intelligence layer.

DTOs map domain models to the application/API boundary. They are plain
dataclasses with no domain logic — all intelligence lives in the domain
and infrastructure layers.
"""

from __future__ import annotations

import dataclasses
from datetime import datetime
from uuid import UUID


@dataclasses.dataclass(frozen=True)
class SemanticGroupDTO:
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


@dataclasses.dataclass(frozen=True)
class DuplicateClusterDTO:
    cluster_id: str
    member_file_ids: list[str]
    member_file_names: list[str]
    member_file_paths: list[str]
    max_similarity: float
    duplicate_type: str
    recommended_action: str
    member_count: int


@dataclasses.dataclass(frozen=True)
class DirectoryCoherenceDTO:
    dir_path: str
    file_count: int
    coherence_score: float
    is_coherent: bool
    is_incoherent: bool
    isolated_file_count: int
    naming_style_count: int
    reasoning: str


@dataclasses.dataclass(frozen=True)
class WorkspaceHealthScoreDTO:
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


@dataclasses.dataclass(frozen=True)
class OrganizationRecommendationDTO:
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


@dataclasses.dataclass(frozen=True)
class OrganizationInsightDTO:
    insight_id: str
    category: str
    headline: str
    detail: str
    severity: str
    affected_count: int
    signal_source: str


@dataclasses.dataclass(frozen=True)
class WorkspaceOrganizationReportDTO:
    report_id: str
    workspace_id: str
    group_threshold: float
    semantic_groups: list[SemanticGroupDTO]
    duplicate_clusters: list[DuplicateClusterDTO]
    directory_coherences: list[DirectoryCoherenceDTO]
    health_score: WorkspaceHealthScoreDTO
    recommendations: list[OrganizationRecommendationDTO]
    total_files_analysed: int
    embedded_file_count: int
    analysis_time_ms: float
    is_cached: bool
    analysed_at: str
    # Diagnostics
    group_count: int
    singleton_count: int
    duplicate_cluster_count: int
    high_priority_recommendation_count: int
    # Phase 6 LLM enhancement — None when LLM_PROVIDER=none
    workspace_summary: str | None = None
    llm_enhanced: bool = False


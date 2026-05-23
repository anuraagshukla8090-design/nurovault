"""
NeuronVault — Organization Intelligence Domain Events
======================================================
Events emitted during workspace organization analysis and recommendation generation.

These events propagate via the existing EventBus and are automatically broadcast
to WebSocket clients via the 'workspace.organization.*' subscription pattern
(registered in main.py lifespan).

Event flow:
    WorkspaceAnalysisStarted  →  pipeline begins
    WorkspaceAnalysisComplete →  report ready (includes health score summary)
    DuplicateClusterDetected  →  emitted per cluster (UI can show live warnings)
    OrganizationRecommendationGenerated →  emitted per high-priority recommendation
"""

from __future__ import annotations

from typing import ClassVar

from neuronvault.domain.events.base import DomainEvent


class WorkspaceAnalysisStarted(DomainEvent):
    """Emitted when a workspace organization analysis pipeline begins."""
    topic: ClassVar[str] = "workspace.organization.analysis_started"
    workspace_id: str
    group_threshold: float
    total_files: int
    triggered_by: str   # "user" | "scheduled" | "post_rename"


class WorkspaceAnalysisComplete(DomainEvent):
    """Emitted when the full analysis pipeline completes successfully."""
    topic: ClassVar[str] = "workspace.organization.analysis_complete"
    workspace_id: str
    report_id: str
    overall_health_score: float
    health_tier: str
    group_count: int
    duplicate_cluster_count: int
    recommendation_count: int
    high_priority_count: int
    embedded_file_count: int
    total_files_analysed: int
    analysis_time_ms: float
    group_threshold: float


class WorkspaceAnalysisFailed(DomainEvent):
    """Emitted when the analysis pipeline fails (e.g. insufficient embeddings)."""
    topic: ClassVar[str] = "workspace.organization.analysis_failed"
    workspace_id: str
    error_code: str
    error_message: str
    embedded_file_count: int
    min_required: int


class DuplicateClusterDetected(DomainEvent):
    """Emitted for each duplicate cluster found during analysis.

    Separate from WorkspaceAnalysisComplete so the UI can show live
    duplicate warnings as they are discovered (future streaming use).
    """
    topic: ClassVar[str] = "workspace.organization.duplicate_detected"
    workspace_id: str
    cluster_id: str
    duplicate_type: str     # "semantic_duplicate" | "near_duplicate"
    member_count: int
    max_similarity: float
    member_file_names: list[str]


class OrganizationRecommendationGenerated(DomainEvent):
    """Emitted for each HIGH or CRITICAL priority recommendation."""
    topic: ClassVar[str] = "workspace.organization.recommendation_generated"
    workspace_id: str
    recommendation_id: str
    recommendation_type: str
    priority: str
    title: str
    affected_file_count: int
    estimated_impact: float
    can_auto_apply: bool

"""
NeuronVault — Rename Workflow Pydantic Schemas
===============================================
Request and response schemas for the rename workflow API endpoints.

All schemas are Pydantic v2 models. They mirror the application DTOs
but add input validation constraints for API safety.
"""

from __future__ import annotations

from typing import Any
from pydantic import BaseModel, ConfigDict, Field


# ── Request schemas ───────────────────────────────────────────────────────────


class CreateRenameSessionRequestSchema(BaseModel):
    """POST /workspaces/{id}/rename/sessions"""

    file_ids: list[str] = Field(
        ...,
        min_length=1,
        max_length=100,
        description="List of file UUIDs to generate rename suggestions for.",
    )
    min_confidence: float = Field(
        default=0.50,
        ge=0.0,
        le=1.0,
        description="Minimum confidence threshold for suggestions to be included.",
    )


class CommitRenameSessionRequestSchema(BaseModel):
    """POST /workspaces/{id}/rename/sessions/{session_id}/commit"""

    operation_ids: list[str] | None = Field(
        default=None,
        description=(
            "Optional subset of operation IDs to commit. "
            "If None, all PREVIEW_PASSED operations are committed."
        ),
    )


# ── Sub-schemas (nested) ──────────────────────────────────────────────────────


class ConflictInfoSchema(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    conflict_type: str
    conflicting_path: str | None
    message: str
    is_blocking: bool


class SuggestionSummarySchema(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    candidate_name: str
    full_name: str
    confidence: float
    confidence_tier: str
    signal_sources: list[str]
    reasoning: str
    convention_matched: str | None
    influencing_neighbors: list[str]
    convention_score: float
    neighbor_score: float
    content_score: float


class RenameOperationSchema(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    operation_id: str
    session_id: str
    file_id: str
    file_path: str
    original_name: str
    proposed_name: str
    proposed_path: str
    status: str
    confidence: float
    confidence_tier: str
    reasoning: str
    conflict_infos: list[ConflictInfoSchema]
    has_blocking_conflict: bool
    source_suggestion: SuggestionSummarySchema


# ── Response schemas ──────────────────────────────────────────────────────────


class RenameSessionResponseSchema(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    session_id: str
    workspace_id: str
    state: str
    operation_count: int
    ready_count: int
    conflict_count: int
    operations: list[RenameOperationSchema]
    created_at: str
    preview_at: str | None
    committed_at: str | None
    abandoned_at: str | None


class RenamePreviewResponseSchema(BaseModel):
    session_id: str
    total_operations: int
    ready_count: int
    skipped_count: int
    conflict_count: int
    warning_count: int
    operations_with_conflicts: list[str]
    has_blocking_conflicts: bool
    is_ready_to_commit: bool
    simulation_time_ms: float


class RenameCommitResponseSchema(BaseModel):
    session_id: str
    applied_count: int
    skipped_count: int
    failed_operations: list[dict[str, Any]]
    fully_successful: bool
    committed_at: str


class UndoResponseSchema(BaseModel):
    record_id: str
    operation_id: str
    reverted_to: str
    success: bool
    content_changed_warning: bool
    warning_message: str | None
    undone_at: str


class RenameHistoryRecordSchema(BaseModel):
    record_id: str
    session_id: str
    operation_id: str
    file_id: str
    original_path: str
    new_path: str
    original_name: str
    new_name: str
    content_hash_before: str | None
    committed_at: str


class RenameGroupSchema(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    group_key: str
    group_label: str
    group_type: str
    operation_count: int
    avg_confidence: float
    operations: list[RenameOperationSchema]


class GroupedRecommendationsResponseSchema(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    workspace_id: str
    groups: list[RenameGroupSchema]
    total_files_analysed: int
    total_suggestions: int
    analysis_time_ms: float

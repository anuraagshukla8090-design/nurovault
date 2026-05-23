"""
NeuronVault — Rename Workflow Application DTOs
================================================
Data Transfer Objects for the rename workflow API boundary.

These DTOs translate domain models to serialisable structures that the
API schema layer can consume. They carry full explainability data
(confidence, reasoning, score_breakdown) so the frontend can render
a "why this rename" panel without additional requests.

Design rules (same as all NeuronVault DTOs):
- Plain dataclasses — no domain logic.
- ``from_domain`` class methods do the domain → DTO translation.
- All fields are JSON-serialisable primitives or nested DTOs.
- The source_suggestion is always included so explainability is never lost.
"""

from __future__ import annotations

import dataclasses
from typing import Any
from uuid import UUID


# ── Conflict DTO ──────────────────────────────────────────────────────────────


@dataclasses.dataclass
class ConflictInfoDTO:
    conflict_type: str
    conflicting_path: str | None
    message: str
    is_blocking: bool

    @classmethod
    def from_domain(cls, conflict: Any) -> "ConflictInfoDTO":
        return cls(
            conflict_type=conflict.conflict_type,
            conflicting_path=conflict.conflicting_path,
            message=conflict.message,
            is_blocking=conflict.is_blocking,
        )


# ── Suggestion DTO (embedded in operation for explainability) ─────────────────


@dataclasses.dataclass
class SuggestionSummaryDTO:
    """Compact view of the RenameSuggestion that generated this operation."""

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

    @classmethod
    def from_domain(cls, suggestion: Any) -> "SuggestionSummaryDTO":
        bd = suggestion.score_breakdown
        return cls(
            candidate_name=suggestion.candidate_name,
            full_name=suggestion.full_name,
            confidence=round(suggestion.confidence, 4),
            confidence_tier=suggestion.confidence_tier,
            signal_sources=list(suggestion.signal_sources),
            reasoning=suggestion.reasoning,
            convention_matched=suggestion.convention_matched,
            influencing_neighbors=list(suggestion.influencing_neighbors),
            convention_score=round(bd.convention_score, 4),
            neighbor_score=round(bd.neighbor_score, 4),
            content_score=round(bd.content_score, 4),
        )


# ── Operation DTO ─────────────────────────────────────────────────────────────


@dataclasses.dataclass
class RenameOperationDTO:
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
    conflict_infos: list[ConflictInfoDTO]
    has_blocking_conflict: bool
    source_suggestion: SuggestionSummaryDTO

    @classmethod
    def from_domain(cls, op: Any) -> "RenameOperationDTO":
        return cls(
            operation_id=str(op.operation_id),
            session_id=str(op.session_id),
            file_id=str(op.file_id),
            file_path=str(op.file_path),
            original_name=op.original_name,
            proposed_name=op.proposed_name,
            proposed_path=str(op.proposed_path),
            status=op.status,
            confidence=round(op.confidence, 4),
            confidence_tier=op.source_suggestion.confidence_tier,
            reasoning=op.reasoning,
            conflict_infos=[ConflictInfoDTO.from_domain(c) for c in op.conflict_infos],
            has_blocking_conflict=op.has_blocking_conflict,
            source_suggestion=SuggestionSummaryDTO.from_domain(op.source_suggestion),
        )


# ── Session DTO ───────────────────────────────────────────────────────────────


@dataclasses.dataclass
class RenameSessionDTO:
    session_id: str
    workspace_id: str
    state: str
    operation_count: int
    ready_count: int
    conflict_count: int
    operations: list[RenameOperationDTO]
    created_at: str
    preview_at: str | None
    committed_at: str | None
    abandoned_at: str | None

    @classmethod
    def from_domain(cls, session: Any) -> "RenameSessionDTO":
        from neuronvault.domain.models.rename_workflow import RenameOperationStatus

        ready = sum(
            1 for op in session.operations
            if op.status == RenameOperationStatus.PREVIEW_PASSED
        )
        conflicts = sum(
            1 for op in session.operations
            if op.has_blocking_conflict
        )
        return cls(
            session_id=str(session.session_id),
            workspace_id=str(session.workspace_id),
            state=session.state,
            operation_count=session.operation_count,
            ready_count=ready,
            conflict_count=conflicts,
            operations=[RenameOperationDTO.from_domain(op) for op in session.operations],
            created_at=session.created_at.isoformat(),
            preview_at=session.preview_at.isoformat() if session.preview_at else None,
            committed_at=session.committed_at.isoformat() if session.committed_at else None,
            abandoned_at=session.abandoned_at.isoformat() if session.abandoned_at else None,
        )


# ── Preview result DTO ────────────────────────────────────────────────────────


@dataclasses.dataclass
class RenamePreviewResultDTO:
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

    @classmethod
    def from_domain(cls, result: Any) -> "RenamePreviewResultDTO":
        return cls(
            session_id=str(result.session_id),
            total_operations=result.total_operations,
            ready_count=result.ready_count,
            skipped_count=result.skipped_count,
            conflict_count=result.conflict_count,
            warning_count=result.warning_count,
            operations_with_conflicts=[str(oid) for oid in result.operations_with_conflicts],
            has_blocking_conflicts=result.has_blocking_conflicts,
            is_ready_to_commit=result.is_ready_to_commit,
            simulation_time_ms=result.simulation_time_ms,
        )


# ── Commit result DTO ─────────────────────────────────────────────────────────


@dataclasses.dataclass
class RenameCommitResultDTO:
    session_id: str
    applied_count: int
    skipped_count: int
    failed_operations: list[dict]   # [{"operation_id": str, "error": str}]
    fully_successful: bool
    committed_at: str

    @classmethod
    def from_domain(cls, result: Any) -> "RenameCommitResultDTO":
        return cls(
            session_id=str(result.session_id),
            applied_count=result.applied_count,
            skipped_count=result.skipped_count,
            failed_operations=[
                {"operation_id": str(oid), "error": err}
                for oid, err in result.failed_operations
            ],
            fully_successful=result.fully_successful,
            committed_at=result.committed_at.isoformat(),
        )


# ── Undo result DTO ───────────────────────────────────────────────────────────


@dataclasses.dataclass
class UndoResultDTO:
    record_id: str
    operation_id: str
    reverted_to: str
    success: bool
    content_changed_warning: bool
    warning_message: str | None
    undone_at: str

    @classmethod
    def from_domain(cls, result: Any) -> "UndoResultDTO":
        return cls(
            record_id=str(result.record_id),
            operation_id=str(result.operation_id),
            reverted_to=str(result.reverted_to),
            success=result.success,
            content_changed_warning=result.content_changed_warning,
            warning_message=result.warning_message,
            undone_at=result.undone_at.isoformat(),
        )


# ── History record DTO ────────────────────────────────────────────────────────


@dataclasses.dataclass
class RenameHistoryRecordDTO:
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

    @classmethod
    def from_domain(cls, record: Any) -> "RenameHistoryRecordDTO":
        return cls(
            record_id=str(record.record_id),
            session_id=str(record.session_id),
            operation_id=str(record.operation_id),
            file_id=str(record.file_id),
            original_path=str(record.original_path),
            new_path=str(record.new_path),
            original_name=record.original_name,
            new_name=record.new_name,
            content_hash_before=record.content_hash_before,
            committed_at=record.committed_at.isoformat(),
        )


# ── Grouped recommendations DTOs ──────────────────────────────────────────────


@dataclasses.dataclass
class RenameGroupDTO:
    group_key: str
    group_label: str
    group_type: str
    operation_count: int
    avg_confidence: float
    operations: list[RenameOperationDTO]

    @classmethod
    def from_domain(cls, group: Any) -> "RenameGroupDTO":
        return cls(
            group_key=group.group_key,
            group_label=group.group_label,
            group_type=group.group_type,
            operation_count=group.operation_count,
            avg_confidence=group.avg_confidence,
            operations=[RenameOperationDTO.from_domain(op) for op in group.operations],
        )


@dataclasses.dataclass
class GroupedRecommendationsDTO:
    workspace_id: str
    groups: list[RenameGroupDTO]
    total_files_analysed: int
    total_suggestions: int
    analysis_time_ms: float

    @classmethod
    def from_domain(cls, result: Any) -> "GroupedRecommendationsDTO":
        return cls(
            workspace_id=str(result.workspace_id),
            groups=[RenameGroupDTO.from_domain(g) for g in result.groups],
            total_files_analysed=result.total_files_analysed,
            total_suggestions=result.total_suggestions,
            analysis_time_ms=result.analysis_time_ms,
        )

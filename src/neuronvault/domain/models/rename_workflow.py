"""
NeuronVault — Rename Workflow Domain Models
============================================
Pure domain value objects for the interactive rename workflow system.

These models represent the *state* and *decisions* of a rename session —
from initial suggestion, through preview simulation, to committed history
and audit log entries. They have zero infrastructure dependencies.

Design principles:
- RenameSession and RenameOperation are mutable dataclasses — they evolve
  through the workflow lifecycle and are managed by their state machines.
- History and audit entries are frozen (immutable) once created — they are
  the permanent record of what happened.
- Every decision carries the full RenameSuggestion that originated it,
  preserving the score_breakdown and reasoning for full auditability.
- ConflictInfo objects are the safety gate — an operation with any
  conflict must be explicitly resolved before commit is allowed.

Batch size contract:
    Sessions are capped at RENAME_SESSION_MAX_OPERATIONS (100 by default).
    This is enforced at session creation, not here.

Path safety contract:
    All path validation (workspace-root containment) lives in
    SafeRenameExecutor. These models carry raw paths and trust
    the executor to validate them.
"""

from __future__ import annotations

import dataclasses
from datetime import datetime, timezone
from enum import StrEnum
from pathlib import Path
from typing import TYPE_CHECKING
from uuid import UUID, uuid4

if TYPE_CHECKING:
    from neuronvault.domain.models.intelligence import RenameSuggestion


def _utcnow() -> datetime:
    return datetime.now(tz=timezone.utc)


# ── State enumerations ────────────────────────────────────────────────────────


class RenameSessionState(StrEnum):
    """Valid lifecycle states for a RenameSession.

    Transitions enforced by RenameSessionStateMachine:
        DRAFT → PREVIEW_PENDING  (submit_for_preview)
        PREVIEW_PENDING → PREVIEW_READY   (preview completes, no blocking conflicts)
        PREVIEW_PENDING → DRAFT           (preview completes, has blocking conflicts)
        PREVIEW_READY → COMMITTED         (confirm_commit)
        PREVIEW_READY → DRAFT             (modify_operations — user revises)
        any → ABANDONED                   (abandon)
    """

    DRAFT = "draft"
    PREVIEW_PENDING = "preview_pending"
    PREVIEW_READY = "preview_ready"
    COMMITTED = "committed"
    ABANDONED = "abandoned"


class RenameOperationStatus(StrEnum):
    """Status of a single rename operation within a session."""

    PENDING = "pending"             # Proposed, not yet previewed
    PREVIEW_PASSED = "preview_passed"  # Simulation found no conflicts
    PREVIEW_FAILED = "preview_failed"  # Simulation found conflicts
    APPLIED = "applied"             # Successfully renamed on disk
    UNDONE = "undone"               # Undo applied — reverted to original
    SKIPPED = "skipped"             # User explicitly skipped this operation


class ConflictType(StrEnum):
    """Classification of a detected conflict.

    Used in ConflictInfo to explain what blocks an operation.
    Severity order (most to least severe):
        UNSAFE_PATH > NAME_EXISTS_ON_DISK > NAME_COLLISION_IN_BATCH
        > NAME_EXISTS_IN_WORKSPACE > DUPLICATE_DETECTED
    """

    NAME_COLLISION_IN_BATCH = "name_collision_in_batch"
    # Two operations in the same session propose the same target name.

    NAME_EXISTS_ON_DISK = "name_exists_on_disk"
    # A file already exists at the proposed target path.

    NAME_EXISTS_IN_WORKSPACE = "name_exists_in_workspace"
    # The workspace registry has a file with the proposed name
    # (may differ from disk if registry is stale).

    UNSAFE_PATH = "unsafe_path"
    # Target path would escape the workspace root.

    DUPLICATE_DETECTED = "duplicate_detected"
    # The source suggestion carried a DuplicateSignal for the target name.
    # This is a warning, not a hard block (still PREVIEW_PASSED if no other conflicts).


class RenameDecision(StrEnum):
    """User decision recorded in the audit log for each operation."""

    ACCEPTED = "accepted"     # Operation committed
    REJECTED = "rejected"     # User explicitly rejected the suggestion
    SKIPPED = "skipped"       # User skipped (deferred, not rejected)
    MODIFIED = "modified"     # User accepted a different name than suggested


# ── Conflict info ─────────────────────────────────────────────────────────────


@dataclasses.dataclass(frozen=True)
class ConflictInfo:
    """Details about a single detected conflict for an operation.

    An operation may have multiple conflicts (e.g. unsafe path AND
    name collision). All must be resolved for the operation to pass.

    ``is_blocking`` distinguishes hard errors (unsafe path, name collision)
    from warnings (duplicate signal). Blocking conflicts prevent commit;
    warnings are surfaced to the user but do not block.
    """

    conflict_type: ConflictType
    conflicting_path: str | None    # The path that caused the conflict (if applicable)
    message: str                    # Human-readable explanation

    @property
    def is_blocking(self) -> bool:
        return self.conflict_type != ConflictType.DUPLICATE_DETECTED


# ── Rename operation ──────────────────────────────────────────────────────────


@dataclasses.dataclass
class RenameOperation:
    """A single proposed rename within a session.

    ``source_suggestion`` is the RenameSuggestion from the intelligence
    pipeline that generated this operation. It is stored here so the
    full explainability data (score_breakdown, reasoning, signal_sources)
    is always available alongside the action.

    ``conflict_infos`` is populated by RenamePreviewEngine during simulation.
    An empty list means no conflicts — operation is PREVIEW_PASSED.

    Path contract:
        ``file_path``    — current absolute path of the file
        ``proposed_path`` — absolute path of the proposed renamed file
        Both are Path objects; SafeRenameExecutor validates workspace containment.
    """

    operation_id: UUID
    session_id: UUID
    file_id: UUID
    file_path: Path                     # Current absolute path
    original_name: str                  # Current file name (with extension)
    proposed_name: str                  # Proposed file name (with extension)
    proposed_path: Path                 # Absolute path of proposed target
    source_suggestion: "RenameSuggestion"  # The originating suggestion

    # Mutable lifecycle fields
    status: RenameOperationStatus = RenameOperationStatus.PENDING
    conflict_infos: list[ConflictInfo] = dataclasses.field(default_factory=list)
    applied_at: datetime | None = None
    undone_at: datetime | None = None

    @classmethod
    def create(
        cls,
        *,
        session_id: UUID,
        file_id: UUID,
        file_path: Path,
        original_name: str,
        proposed_name: str,
        source_suggestion: "RenameSuggestion",
    ) -> "RenameOperation":
        """Factory — the canonical way to create a RenameOperation."""
        return cls(
            operation_id=uuid4(),
            session_id=session_id,
            file_id=file_id,
            file_path=file_path,
            original_name=original_name,
            proposed_name=proposed_name,
            proposed_path=file_path.parent / proposed_name,
            source_suggestion=source_suggestion,
        )

    @property
    def has_blocking_conflict(self) -> bool:
        return any(c.is_blocking for c in self.conflict_infos)

    @property
    def confidence(self) -> float:
        return self.source_suggestion.confidence

    @property
    def reasoning(self) -> str:
        return self.source_suggestion.reasoning


# ── Preview result ────────────────────────────────────────────────────────────


@dataclasses.dataclass(frozen=True)
class RenamePreviewResult:
    """Summary of a completed batch simulation for a session.

    Returned by RenamePreviewEngine after simulating all operations.
    The session transitions based on ``has_blocking_conflicts``:
      - False → PREVIEW_READY (all ops passed or only warnings)
      - True  → stays DRAFT (user must resolve conflicts)
    """

    session_id: UUID
    total_operations: int
    ready_count: int            # Operations with PREVIEW_PASSED
    skipped_count: int          # Operations explicitly skipped
    conflict_count: int         # Operations with blocking conflicts
    warning_count: int          # Operations with non-blocking warnings only
    operations_with_conflicts: list[UUID]   # operation_ids with blocking conflicts
    simulation_time_ms: float

    @property
    def has_blocking_conflicts(self) -> bool:
        return self.conflict_count > 0

    @property
    def is_ready_to_commit(self) -> bool:
        """True if at least one operation can be committed."""
        return self.ready_count > 0 and not self.has_blocking_conflicts


# ── Rename session ────────────────────────────────────────────────────────────


@dataclasses.dataclass
class RenameSession:
    """A bounded workspace for rename decisions.

    Groups related RenameOperations into a single committable unit.
    One session = one Preview/Commit/Undo cycle.

    Lifecycle managed by RenameSessionStateMachine.

    ``operations`` is ordered: the commit phase applies them in order,
    which matters for directories and dependent renames.
    """

    session_id: UUID
    workspace_id: UUID
    state: RenameSessionState = RenameSessionState.DRAFT

    operations: list[RenameOperation] = dataclasses.field(default_factory=list)

    # Preview result — set after simulation completes
    last_preview: RenamePreviewResult | None = None

    # Lifecycle timestamps
    created_at: datetime = dataclasses.field(default_factory=_utcnow)
    preview_at: datetime | None = None
    committed_at: datetime | None = None
    abandoned_at: datetime | None = None

    @classmethod
    def create(cls, *, workspace_id: UUID) -> "RenameSession":
        """Factory — creates a new empty DRAFT session."""
        return cls(
            session_id=uuid4(),
            workspace_id=workspace_id,
        )

    def add_operation(self, operation: RenameOperation) -> None:
        """Append an operation (only valid in DRAFT state)."""
        self.operations.append(operation)

    def get_ready_operations(self) -> list[RenameOperation]:
        """Return operations that passed preview and can be committed."""
        return [
            op for op in self.operations
            if op.status == RenameOperationStatus.PREVIEW_PASSED
        ]

    def get_pending_operations(self) -> list[RenameOperation]:
        return [
            op for op in self.operations
            if op.status == RenameOperationStatus.PENDING
        ]

    def has_blocking_conflicts(self) -> bool:
        return any(
            op.has_blocking_conflict for op in self.operations
        )

    @property
    def operation_count(self) -> int:
        return len(self.operations)

    @property
    def is_terminal(self) -> bool:
        return self.state in {RenameSessionState.COMMITTED, RenameSessionState.ABANDONED}


# ── Commit result ─────────────────────────────────────────────────────────────


@dataclasses.dataclass(frozen=True)
class RenameCommitResult:
    """Outcome of committing a rename session.

    Contains both summary counts and per-operation details so the
    API response can explain exactly what happened.
    """

    session_id: UUID
    applied_count: int
    skipped_count: int
    failed_operations: list[tuple[UUID, str]]   # (operation_id, error_message)
    committed_at: datetime

    @property
    def fully_successful(self) -> bool:
        return not self.failed_operations


# ── History record ────────────────────────────────────────────────────────────


@dataclasses.dataclass(frozen=True)
class RenameHistoryRecord:
    """An immutable log entry for a successfully committed rename.

    This is the undo primitive: undo reads this record and performs
    the inverse rename (new_path → original_path).

    ``content_hash_before`` is read from disk immediately before the
    rename. Undo uses it to warn the user if the file was modified
    after the rename (different content at new_path than expected).
    """

    record_id: UUID
    session_id: UUID
    operation_id: UUID
    file_id: UUID
    original_path: Path
    new_path: Path
    original_name: str
    new_name: str
    content_hash_before: str | None     # SHA-256 of file before rename (or None if unreadable)
    committed_at: datetime

    @classmethod
    def create(
        cls,
        *,
        session_id: UUID,
        operation_id: UUID,
        file_id: UUID,
        original_path: Path,
        new_path: Path,
        content_hash_before: str | None,
    ) -> "RenameHistoryRecord":
        return cls(
            record_id=uuid4(),
            session_id=session_id,
            operation_id=operation_id,
            file_id=file_id,
            original_path=original_path,
            new_path=new_path,
            original_name=original_path.name,
            new_name=new_path.name,
            content_hash_before=content_hash_before,
            committed_at=_utcnow(),
        )


# ── Undo result ───────────────────────────────────────────────────────────────


@dataclasses.dataclass(frozen=True)
class UndoResult:
    """Outcome of an undo operation."""

    record_id: UUID
    operation_id: UUID
    reverted_to: Path
    success: bool
    content_changed_warning: bool   # True if hash mismatch (file changed post-rename)
    warning_message: str | None
    undone_at: datetime


# ── Audit entry ───────────────────────────────────────────────────────────────


@dataclasses.dataclass(frozen=True)
class RenameAuditEntry:
    """An immutable record of every rename decision, including rejections.

    This is the primary auditability primitive. Every decision — whether
    accepted, rejected, or skipped — is recorded here with full context.

    ``score_breakdown`` is stored as a dict (JSON-serialisable) rather than
    the domain object, so audit entries survive future schema changes to
    RenameScoreBreakdown without migration.
    """

    entry_id: UUID
    session_id: UUID
    file_id: UUID
    original_name: str
    suggested_name: str
    decision: RenameDecision
    confidence: float
    signal_sources: list[str]
    reasoning: str
    score_breakdown: dict[str, float]   # Serialised RenameScoreBreakdown
    influencing_neighbors: list[str]
    decided_at: datetime
    decided_by: str                     # "user" | "system" (future: user_id)

    @classmethod
    def create(
        cls,
        *,
        session_id: UUID,
        file_id: UUID,
        original_name: str,
        suggested_name: str,
        decision: RenameDecision,
        source_suggestion: "RenameSuggestion",
        decided_by: str = "user",
    ) -> "RenameAuditEntry":
        """Build an audit entry from a RenameSuggestion."""
        bd = source_suggestion.score_breakdown
        return cls(
            entry_id=uuid4(),
            session_id=session_id,
            file_id=file_id,
            original_name=original_name,
            suggested_name=suggested_name,
            decision=decision,
            confidence=source_suggestion.confidence,
            signal_sources=list(source_suggestion.signal_sources),
            reasoning=source_suggestion.reasoning,
            score_breakdown={
                "convention_score": bd.convention_score,
                "convention_weight": bd.convention_weight,
                "neighbor_score": bd.neighbor_score,
                "neighbor_weight": bd.neighbor_weight,
                "content_score": bd.content_score,
                "content_weight": bd.content_weight,
                "total": bd.total,
            },
            influencing_neighbors=list(source_suggestion.influencing_neighbors),
            decided_at=_utcnow(),
            decided_by=decided_by,
        )


# ── Grouped suggestions ───────────────────────────────────────────────────────


@dataclasses.dataclass(frozen=True)
class RenameGroup:
    """A labelled group of related rename operations for batch UI presentation.

    Groups are assembled by GetRenameSuggestionsGroupedUseCase.
    The group_key uniquely identifies the grouping dimension.
    """

    group_key: str      # e.g. "confidence:strong", "directory:/src/utils"
    group_label: str    # Human-readable: "Strong Suggestions (≥0.85)"
    group_type: str     # "confidence" | "directory" | "signal_source"
    operations: list[RenameOperation]

    @property
    def operation_count(self) -> int:
        return len(self.operations)

    @property
    def avg_confidence(self) -> float:
        if not self.operations:
            return 0.0
        return round(
            sum(op.confidence for op in self.operations) / len(self.operations), 4
        )


@dataclasses.dataclass(frozen=True)
class GroupedRenameRecommendations:
    """Top-level container for grouped rename recommendations.

    Returned by GetRenameSuggestionsGroupedUseCase.
    Frontend renders each group as a collapsible section.
    """

    workspace_id: UUID
    groups: list[RenameGroup]
    total_files_analysed: int
    total_suggestions: int
    analysis_time_ms: float

"""
NeuronVault — Rename Workflow Domain Events
============================================
Domain events emitted during the rename workflow lifecycle.

All events are published to the EventBus and automatically broadcast
to WebSocket clients via the existing /ws/events infrastructure.

Event topic taxonomy:
    rename.session.*   — session-level lifecycle events
    rename.operation.* — individual operation events
    rename.conflict.*  — conflict detection events

Consumers:
    - WebSocket broadcaster (automatic, via wildcard subscription "rename.*")
    - Future: desktop app integration hook
    - Future: audit log writer (subscribes to rename.session.committed)
"""

from __future__ import annotations

from typing import ClassVar

from neuronvault.domain.events.base import DomainEvent


# ── Session lifecycle events ──────────────────────────────────────────────────


class RenameSessionCreated(DomainEvent):
    """Emitted when a new rename session is initialised in DRAFT state."""

    topic: ClassVar[str] = "rename.session.created"
    session_id: str
    workspace_id: str
    operation_count: int        # Number of operations added on creation
    min_confidence: float       # Confidence threshold used to filter suggestions


class RenameSessionPreviewReady(DomainEvent):
    """Emitted when a session preview simulation completes.

    Clients can use this to refresh the session view without polling.
    ``has_blocking_conflicts`` determines whether commit is allowed.
    """

    topic: ClassVar[str] = "rename.session.preview_ready"
    session_id: str
    workspace_id: str
    ready_count: int            # Operations that passed preview
    conflict_count: int         # Operations with blocking conflicts
    warning_count: int          # Operations with non-blocking warnings
    has_blocking_conflicts: bool


class RenameSessionCommitted(DomainEvent):
    """Emitted when a session is successfully committed.

    ``applied_count`` is the number of renames actually applied to disk.
    ``skipped_count`` covers operations skipped or already in terminal state.
    """

    topic: ClassVar[str] = "rename.session.committed"
    session_id: str
    workspace_id: str
    applied_count: int
    skipped_count: int


class RenameSessionAbandoned(DomainEvent):
    """Emitted when a session is abandoned before commit."""

    topic: ClassVar[str] = "rename.session.abandoned"
    session_id: str
    workspace_id: str
    reason: str                 # e.g. "user_cancelled", "ttl_expired"


# ── Operation events ──────────────────────────────────────────────────────────


class RenameOperationApplied(DomainEvent):
    """Emitted after a single rename is successfully applied to disk.

    Consumers:
    - IndexingWorker subscribes to trigger re-indexing of the new path.
    - WebSocket broadcaster notifies connected clients.
    """

    topic: ClassVar[str] = "rename.operation.applied"
    operation_id: str
    session_id: str
    workspace_id: str
    file_id: str
    original_path: str
    new_path: str
    original_name: str
    new_name: str
    record_id: str              # RenameHistoryRecord.record_id for undo


class RenameOperationUndone(DomainEvent):
    """Emitted when an undo is applied for a committed rename."""

    topic: ClassVar[str] = "rename.operation.undone"
    operation_id: str
    record_id: str
    workspace_id: str
    file_id: str
    reverted_to: str            # Absolute path of restored original
    content_changed_warning: bool


# ── Conflict events ───────────────────────────────────────────────────────────


class RenameConflictDetected(DomainEvent):
    """Emitted for each blocking conflict found during preview simulation.

    One event per conflict (not per operation), so clients can react
    to individual conflicts without parsing the full preview result.
    """

    topic: ClassVar[str] = "rename.conflict.detected"
    operation_id: str
    session_id: str
    workspace_id: str
    conflict_type: str          # ConflictType string value
    conflicting_path: str | None
    message: str

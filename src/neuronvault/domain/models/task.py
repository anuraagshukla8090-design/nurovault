"""
NeuronVault — Task Domain Model
=================================
Represents a background unit of work in the system.

TaskState transitions are governed by the TaskStateMachine in
domain/state_machines/task_sm.py — this model only carries state,
never enforces it directly.
"""

from __future__ import annotations

import json
from dataclasses import dataclass, field
from datetime import datetime, timezone
from enum import StrEnum
from typing import Any, TYPE_CHECKING

if TYPE_CHECKING:
    from neuronvault.domain.value_objects.identifiers import TaskId, WorkspaceId


def _utcnow() -> datetime:
    return datetime.now(tz=timezone.utc)


class TaskState(StrEnum):
    """All possible states of a background task."""
    PENDING = "pending"
    QUEUED = "queued"
    RUNNING = "running"
    COMPLETED = "completed"
    FAILED = "failed"
    CANCELLED = "cancelled"
    RETRYING = "retrying"


class TaskPriority(StrEnum):
    LOW = "low"
    NORMAL = "normal"
    HIGH = "high"
    CRITICAL = "critical"


class TaskKind(StrEnum):
    """The type of work a task performs."""
    INDEX_FILE = "index_file"
    INDEX_DIRECTORY = "index_directory"
    EMBED_FILE = "embed_file"
    ORGANIZE_WORKSPACE = "organize_workspace"
    SCAN_WORKSPACE = "scan_workspace"
    AGENT_RUN = "agent_run"
    CUSTOM = "custom"


@dataclass
class TaskResult:
    """Structured result payload for a completed task."""
    success: bool
    data: dict[str, Any] = field(default_factory=dict)
    error_message: str | None = None
    error_code: str | None = None


@dataclass
class Task:
    """A unit of background work with full lifecycle tracking."""

    id: "TaskId"
    kind: TaskKind
    state: TaskState = TaskState.PENDING
    priority: TaskPriority = TaskPriority.NORMAL

    # ── Payload ───────────────────────────────────────────────────────────────
    payload: dict[str, Any] = field(default_factory=dict)
    result: TaskResult | None = None

    # ── Context ───────────────────────────────────────────────────────────────
    workspace_id: "WorkspaceId | None" = None
    correlation_id: str | None = None  # Links task to originating request

    # ── Progress ──────────────────────────────────────────────────────────────
    progress: float = 0.0           # 0.0 – 1.0
    progress_message: str | None = None

    # ── Retry ─────────────────────────────────────────────────────────────────
    attempt: int = 0
    max_attempts: int = 3

    # ── Lifecycle ─────────────────────────────────────────────────────────────
    created_at: datetime = field(default_factory=_utcnow)
    queued_at: datetime | None = None
    started_at: datetime | None = None
    completed_at: datetime | None = None
    error_at: datetime | None = None

    # ── Computed ──────────────────────────────────────────────────────────────

    @property
    def is_terminal(self) -> bool:
        return self.state in {TaskState.COMPLETED, TaskState.FAILED, TaskState.CANCELLED}

    @property
    def is_retryable(self) -> bool:
        return self.state == TaskState.FAILED and self.attempt < self.max_attempts

    @property
    def duration_seconds(self) -> float | None:
        if self.started_at is None:
            return None
        end = self.completed_at or self.error_at or _utcnow()
        return (end - self.started_at).total_seconds()

    def update_progress(self, progress: float, message: str | None = None) -> None:
        self.progress = max(0.0, min(1.0, progress))
        self.progress_message = message

    @classmethod
    def create(
        cls,
        *,
        task_id: "TaskId",
        kind: TaskKind,
        payload: dict[str, Any] | None = None,
        priority: TaskPriority = TaskPriority.NORMAL,
        workspace_id: "WorkspaceId | None" = None,
        correlation_id: str | None = None,
        max_attempts: int = 3,
    ) -> "Task":
        return cls(
            id=task_id,
            kind=kind,
            payload=payload or {},
            priority=priority,
            workspace_id=workspace_id,
            correlation_id=correlation_id,
            max_attempts=max_attempts,
        )

    def __repr__(self) -> str:
        return f"Task(id={self.id}, kind={self.kind}, state={self.state})"

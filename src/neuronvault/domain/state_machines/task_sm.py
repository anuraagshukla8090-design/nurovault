"""
NeuronVault — Task State Machine
===================================
Concretises the generic StateMachine for Task lifecycle management.

Valid transitions:
  PENDING  → QUEUED      (enqueue)
  QUEUED   → RUNNING     (worker picks up)
  QUEUED   → CANCELLED   (user cancels before start)
  RUNNING  → COMPLETED   (success)
  RUNNING  → FAILED      (unrecoverable error)
  RUNNING  → CANCELLED   (user cancels mid-run)
  FAILED   → RETRYING    (scheduler schedules retry)
  RETRYING → QUEUED      (retry attempt enqueued)

All other transitions raise InvalidTaskTransitionError.

Usage:
    task = Task.create(task_id=..., kind=TaskKind.INDEX_FILE)
    sm = TaskStateMachine.for_task(task)
    await sm.atrigger(TaskTrigger.ENQUEUE)
    task.state = sm.state   # caller updates the model
    task.queued_at = utcnow()
"""

from __future__ import annotations

from datetime import datetime, timezone
from enum import StrEnum
from typing import TYPE_CHECKING

from neuronvault.domain.models.task import TaskState
from neuronvault.domain.state_machines.base import StateMachine, TransitionTable

if TYPE_CHECKING:
    from neuronvault.domain.models.task import Task


def _utcnow() -> datetime:
    return datetime.now(tz=timezone.utc)


class TaskTrigger(StrEnum):
    """Valid triggers for the Task FSM."""
    ENQUEUE = "enqueue"
    START = "start"
    COMPLETE = "complete"
    FAIL = "fail"
    CANCEL = "cancel"
    SCHEDULE_RETRY = "schedule_retry"
    RETRY = "retry"


# Declarative transition table — the entire allowed lifecycle in one place.
_TASK_TRANSITIONS: TransitionTable = {
    (TaskState.PENDING,   TaskTrigger.ENQUEUE):        TaskState.QUEUED,
    (TaskState.PENDING,   TaskTrigger.CANCEL):         TaskState.CANCELLED,
    (TaskState.QUEUED,    TaskTrigger.START):          TaskState.RUNNING,
    (TaskState.QUEUED,    TaskTrigger.CANCEL):         TaskState.CANCELLED,
    (TaskState.RUNNING,   TaskTrigger.COMPLETE):       TaskState.COMPLETED,
    (TaskState.RUNNING,   TaskTrigger.FAIL):           TaskState.FAILED,
    (TaskState.RUNNING,   TaskTrigger.CANCEL):         TaskState.CANCELLED,
    (TaskState.FAILED,    TaskTrigger.SCHEDULE_RETRY): TaskState.RETRYING,
    (TaskState.RETRYING,  TaskTrigger.RETRY):          TaskState.QUEUED,
}


class TaskStateMachine(StateMachine[TaskState, TaskTrigger]):
    """Task lifecycle FSM with task-model synchronisation helpers."""

    def __init__(self, task: "Task") -> None:
        super().__init__(
            initial=task.state,
            transitions=_TASK_TRANSITIONS,
        )
        self._task = task

    @classmethod
    def for_task(cls, task: "Task") -> "TaskStateMachine":
        """Create a machine bound to an existing task."""
        return cls(task)

    async def enqueue(self) -> None:
        await self.atrigger(TaskTrigger.ENQUEUE)
        self._task.state = TaskState.QUEUED
        self._task.queued_at = _utcnow()

    async def start(self) -> None:
        await self.atrigger(TaskTrigger.START)
        self._task.state = TaskState.RUNNING
        self._task.started_at = _utcnow()
        self._task.attempt += 1

    async def complete(self) -> None:
        await self.atrigger(TaskTrigger.COMPLETE)
        self._task.state = TaskState.COMPLETED
        self._task.completed_at = _utcnow()
        self._task.progress = 1.0

    async def fail(self, error_message: str, error_code: str | None = None) -> None:
        from neuronvault.domain.models.task import TaskResult
        await self.atrigger(TaskTrigger.FAIL)
        self._task.state = TaskState.FAILED
        self._task.error_at = _utcnow()
        self._task.result = TaskResult(
            success=False,
            error_message=error_message,
            error_code=error_code,
        )

    async def cancel(self) -> None:
        await self.atrigger(TaskTrigger.CANCEL)
        self._task.state = TaskState.CANCELLED

    async def schedule_retry(self) -> None:
        await self.atrigger(TaskTrigger.SCHEDULE_RETRY)
        self._task.state = TaskState.RETRYING

    async def retry(self) -> None:
        await self.atrigger(TaskTrigger.RETRY)
        self._task.state = TaskState.QUEUED
        self._task.queued_at = _utcnow()
        self._task.result = None

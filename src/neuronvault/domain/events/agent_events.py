"""
NeuronVault — Agent Domain Events
===================================
Events emitted by the workspace agent layer during plan lifecycle.

Broadcast via EventBus → WebSocket to give the frontend real-time
visibility into agent planning and execution without polling.

Event flow:
    AgentPlanCreated   → plan drafted (not yet executable)
    AgentPlanApproved  → user approved, ready for execution
    AgentStepStarted   → executor began a step
    AgentStepCompleted → step finished successfully (undo_id recorded)
    AgentStepFailed    → step failed (plan may continue or halt)
    AgentPlanCompleted → all steps done, final undo_ids surfaced
    AgentPlanCancelled → user or system cancelled (completed steps still undoable)
    AgentPlanFailed    → fatal failure — plan halted
"""

from __future__ import annotations

from typing import ClassVar

from neuronvault.domain.events.base import DomainEvent


class AgentPlanCreated(DomainEvent):
    """Emitted when a new agent plan is drafted (before approval)."""

    topic: ClassVar[str] = "workspace.agent.plan_created"
    workspace_id: str
    plan_id: str
    goal_type: str
    step_count: int
    estimated_file_count: int
    goal: str  # truncated raw goal for display


class AgentPlanApproved(DomainEvent):
    """Emitted when the user approves a plan for execution."""

    topic: ClassVar[str] = "workspace.agent.plan_approved"
    workspace_id: str
    plan_id: str
    step_count: int


class AgentStepStarted(DomainEvent):
    """Emitted when the executor begins a plan step."""

    topic: ClassVar[str] = "workspace.agent.step_started"
    workspace_id: str
    plan_id: str
    step_id: str
    step_index: int
    tool_name: str
    description: str


class AgentStepCompleted(DomainEvent):
    """Emitted when a plan step completes successfully.

    ``undo_id`` is the token the user can pass to the undo API to
    reverse this step's action. May be None for read-only steps.
    """

    topic: ClassVar[str] = "workspace.agent.step_completed"
    workspace_id: str
    plan_id: str
    step_id: str
    step_index: int
    tool_name: str
    undo_id: str | None = None
    affected_file_count: int = 0


class AgentStepFailed(DomainEvent):
    """Emitted when a plan step fails."""

    topic: ClassVar[str] = "workspace.agent.step_failed"
    workspace_id: str
    plan_id: str
    step_id: str
    step_index: int
    tool_name: str
    error: str


class AgentPlanCompleted(DomainEvent):
    """Emitted when all plan steps have been executed successfully.

    ``undo_ids`` contains all undo tokens in step order —
    the frontend can offer a single "Undo all" action.
    """

    topic: ClassVar[str] = "workspace.agent.plan_completed"
    workspace_id: str
    plan_id: str
    steps_completed: int
    affected_file_count: int
    undo_ids: list[str]
    elapsed_ms: float


class AgentPlanCancelled(DomainEvent):
    """Emitted when a plan is cancelled (by user or system)."""

    topic: ClassVar[str] = "workspace.agent.plan_cancelled"
    workspace_id: str
    plan_id: str
    steps_completed_before_cancel: int
    reason: str
    undo_ids: list[str]  # Steps completed before cancel are still undoable


class AgentPlanFailed(DomainEvent):
    """Emitted when a plan fails mid-execution."""

    topic: ClassVar[str] = "workspace.agent.plan_failed"
    workspace_id: str
    plan_id: str
    failed_at_step: int
    tool_name: str
    error: str
    steps_completed: int
    undo_ids: list[str]  # Completed steps are still undoable

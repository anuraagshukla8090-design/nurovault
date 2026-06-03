"""
NeuronVault — Scheduler Domain Events
=======================================
Events emitted by the AgentScheduler and MonitoringEngine.

All events are broadcast via EventBus → WebSocket so the frontend
has real-time visibility into scheduled and background agent activity.

Event flow per job fire:
    JobTriggered     → scheduler decided to fire the job
    PlanReadyForApproval → DRAFT plan created, awaiting user (auto_execute=False)
    JobRunCompleted  → execution finished (success or skip)
    JobRunFailed     → execution failed

Monitoring events:
    RuleTriggered    → a workspace condition was met
    SuggestionCreated → proactive engine surfaced a new suggestion
"""

from __future__ import annotations

from typing import ClassVar

from neuronvault.domain.events.base import DomainEvent


class JobCreated(DomainEvent):
    """Emitted when a new scheduled job is created."""

    topic: ClassVar[str] = "workspace.scheduler.job_created"
    workspace_id: str
    job_id: str
    name: str
    schedule_type: str
    goal: str
    auto_execute: bool


class JobUpdated(DomainEvent):
    """Emitted when a scheduled job is modified (goal, schedule, enabled)."""

    topic: ClassVar[str] = "workspace.scheduler.job_updated"
    workspace_id: str
    job_id: str
    name: str
    enabled: bool
    status: str


class JobTriggered(DomainEvent):
    """Emitted when the scheduler decides to fire a job.

    The plan has not been created yet at this point — this is the
    intent notification. PlanReadyForApproval follows when planning completes.
    """

    topic: ClassVar[str] = "workspace.scheduler.job_triggered"
    workspace_id: str
    job_id: str
    run_id: str
    job_name: str
    trigger_type: str   # "schedule" | "event" | "manual" | "proactive"
    trigger_detail: str


class PlanReadyForApproval(DomainEvent):
    """Emitted when a scheduled job creates a DRAFT plan.

    auto_execute=False path: user must open AgentView and approve.
    The frontend should show a notification badge on the Agent nav item.
    """

    topic: ClassVar[str] = "workspace.scheduler.plan_ready"
    workspace_id: str
    job_id: str
    job_name: str
    run_id: str
    plan_id: str
    goal: str
    step_count: int
    estimated_file_count: int


class JobRunCompleted(DomainEvent):
    """Emitted when a job run finishes (completed or skipped).

    For auto_execute=True runs, undo_ids are preserved in the JobRun record.
    """

    topic: ClassVar[str] = "workspace.scheduler.run_completed"
    workspace_id: str
    job_id: str
    run_id: str
    job_name: str
    status: str         # "completed" | "skipped"
    affected_file_count: int
    undo_ids: list[str]
    elapsed_ms: float


class JobRunFailed(DomainEvent):
    """Emitted when a job run fails with an error."""

    topic: ClassVar[str] = "workspace.scheduler.run_failed"
    workspace_id: str
    job_id: str
    run_id: str
    job_name: str
    error: str
    trigger_type: str


class RuleTriggered(DomainEvent):
    """Emitted when a monitoring rule condition is met."""

    topic: ClassVar[str] = "workspace.scheduler.rule_triggered"
    workspace_id: str
    rule_id: str
    rule_name: str
    condition_type: str
    action: str
    detail: str     # Human-readable: "Found 7 duplicate files"


class SuggestionCreated(DomainEvent):
    """Emitted when the proactive engine creates a new suggestion."""

    topic: ClassVar[str] = "workspace.scheduler.suggestion_created"
    workspace_id: str
    suggestion_id: str
    title: str
    suggestion_type: str
    confidence: float
    evidence_file_count: int

"""
NeuronVault — Scheduler Domain Models
=======================================
Core domain types for the Long-Running Agent Runtime (Phase 15).

All models are pure dataclasses — no SQLAlchemy, no Pydantic.
Persistence is handled by AgentJobStore.

Type hierarchy:
    ScheduleType      — how a job fires: cron, interval, once, event_driven
    JobStatus         — lifecycle state of a scheduled job
    RunStatus         — lifecycle state of a single job run
    ScheduleSpec      — the when/trigger specification for a job
    ScheduledJob      — a persisted, recurrent agent goal definition
    JobRun            — a single execution record for a job
    MonitoringRule    — a workspace condition watch
    ProactiveSuggestion — agent-surfaced recommendation (pattern-based)

Safety contract:
    - ScheduledJob.auto_execute defaults to False
    - auto_execute=True is subject to AgentSafetyGuard (file count limits)
    - Every JobRun records undo_ids for auditability
    - Jobs with enabled=False NEVER fire (scheduler tick skips them)
"""

from __future__ import annotations

import json
from dataclasses import dataclass, field
from datetime import datetime, timezone
from enum import StrEnum
from typing import Any
from uuid import uuid4


def _utcnow() -> datetime:
    return datetime.now(tz=timezone.utc)


# ── Enumerations ──────────────────────────────────────────────────────────────


class ScheduleType(StrEnum):
    CRON = "cron"                   # "0 9 * * 0" — Sunday 9am
    INTERVAL = "interval"           # every N seconds
    ONCE = "once"                   # fire once at next_run_at, then disable
    EVENT_DRIVEN = "event_driven"   # fire on matching filesystem event


class JobStatus(StrEnum):
    ACTIVE = "active"       # enabled and will fire per schedule
    PAUSED = "paused"       # temporarily disabled (enabled=False, preserves schedule)
    COMPLETED = "completed" # once-type job that has fired
    CANCELLED = "cancelled" # permanently stopped, kept for history


class RunStatus(StrEnum):
    PENDING_APPROVAL = "pending_approval"  # DRAFT plan created, waiting for user
    APPROVED = "approved"                  # plan approved, not yet executing
    EXECUTING = "executing"                # plan currently running
    COMPLETED = "completed"                # run succeeded
    SKIPPED = "skipped"                    # safety guard blocked or no files matched
    FAILED = "failed"                      # execution error
    CANCELLED = "cancelled"                # user cancelled mid-run


# ── Schedule specification ────────────────────────────────────────────────────


@dataclass(frozen=True)
class ScheduleSpec:
    """Immutable specification for when and how a job fires.

    Only one of cron/interval_seconds/trigger_event is meaningful,
    depending on schedule_type.
    """

    schedule_type: ScheduleType
    # cron: "0 9 * * 0" = Sunday at 09:00 UTC
    cron: str | None = None
    # interval: fire every N seconds (e.g. 86400 = daily)
    interval_seconds: int | None = None
    # event_driven: the event topic to listen for
    trigger_event: str | None = None
    # file_pattern: glob filter applied to file.created/modified events
    file_pattern: str | None = None
    # Cooldown after firing: prevents rapid re-triggering for event-driven jobs
    cooldown_seconds: int = 300  # 5 minutes

    def to_dict(self) -> dict[str, Any]:
        return {
            "schedule_type": self.schedule_type,
            "cron": self.cron,
            "interval_seconds": self.interval_seconds,
            "trigger_event": self.trigger_event,
            "file_pattern": self.file_pattern,
            "cooldown_seconds": self.cooldown_seconds,
        }

    @classmethod
    def from_dict(cls, d: dict[str, Any]) -> "ScheduleSpec":
        return cls(
            schedule_type=ScheduleType(d["schedule_type"]),
            cron=d.get("cron"),
            interval_seconds=d.get("interval_seconds"),
            trigger_event=d.get("trigger_event"),
            file_pattern=d.get("file_pattern"),
            cooldown_seconds=d.get("cooldown_seconds", 300),
        )

    @classmethod
    def cron_spec(cls, expression: str) -> "ScheduleSpec":
        return cls(schedule_type=ScheduleType.CRON, cron=expression)

    @classmethod
    def interval_spec(cls, seconds: int) -> "ScheduleSpec":
        return cls(schedule_type=ScheduleType.INTERVAL, interval_seconds=seconds)

    @classmethod
    def event_spec(cls, event: str, pattern: str | None = None) -> "ScheduleSpec":
        return cls(
            schedule_type=ScheduleType.EVENT_DRIVEN,
            trigger_event=event,
            file_pattern=pattern,
        )

    @classmethod
    def once_spec(cls) -> "ScheduleSpec":
        return cls(schedule_type=ScheduleType.ONCE)


# ── Scheduled job ─────────────────────────────────────────────────────────────


@dataclass
class ScheduledJob:
    """A persisted, recurrent agent goal definition.

    Created by the user (or proactive engine) and stored permanently.
    The AgentScheduler evaluates all active jobs on every tick.

    Safety:
        - auto_execute=False (default): job creates a DRAFT plan, user approves
        - auto_execute=True (opt-in):   job auto-approves + executes if safe
          (AgentSafetyGuard still applies: blocks if estimated_file_count > 200)
    """

    job_id: str
    workspace_id: str
    name: str               # Human-readable: "Clean Downloads every Sunday"
    goal: str               # Raw goal text passed to WorkspaceAgent.plan()
    schedule: ScheduleSpec
    auto_execute: bool = False    # MUST default False — see safety contract
    enabled: bool = True
    status: JobStatus = JobStatus.ACTIVE
    next_run_at: datetime | None = None
    last_run_at: datetime | None = None
    last_plan_id: str | None = None
    last_run_status: RunStatus | None = None
    run_count: int = 0
    created_at: datetime = field(default_factory=_utcnow)
    created_by: str = "user"      # "user" | "proactive"
    description: str = ""         # Optional longer description

    @classmethod
    def create(
        cls,
        *,
        workspace_id: str,
        name: str,
        goal: str,
        schedule: ScheduleSpec,
        auto_execute: bool = False,
        description: str = "",
        created_by: str = "user",
    ) -> "ScheduledJob":
        return cls(
            job_id=str(uuid4()),
            workspace_id=workspace_id,
            name=name,
            goal=goal,
            schedule=schedule,
            auto_execute=auto_execute,
            description=description,
            created_by=created_by,
        )

    @property
    def is_active(self) -> bool:
        return self.enabled and self.status == JobStatus.ACTIVE

    def pause(self) -> None:
        self.enabled = False
        self.status = JobStatus.PAUSED
        self.next_run_at = None

    def resume(self) -> None:
        self.enabled = True
        self.status = JobStatus.ACTIVE

    def cancel(self) -> None:
        self.enabled = False
        self.status = JobStatus.CANCELLED
        self.next_run_at = None

    def complete(self) -> None:
        """For once-type jobs: disable after first fire."""
        self.enabled = False
        self.status = JobStatus.COMPLETED

    def record_run(self, plan_id: str, run_status: RunStatus) -> None:
        self.run_count += 1
        self.last_run_at = _utcnow()
        self.last_plan_id = plan_id
        self.last_run_status = run_status

    def schedule_to_json(self) -> str:
        return json.dumps(self.schedule.to_dict())

    def __repr__(self) -> str:
        return f"ScheduledJob(id={self.job_id[:8]}, name={self.name!r}, status={self.status})"


# ── Job run ───────────────────────────────────────────────────────────────────


@dataclass
class JobRun:
    """A single execution record for a ScheduledJob.

    Created each time a job fires, regardless of whether it succeeds.
    Preserved permanently for audit trail — never deleted when a job is deleted.
    """

    run_id: str
    job_id: str
    workspace_id: str
    trigger_type: str           # "schedule" | "event" | "manual" | "proactive"
    trigger_detail: str         # e.g. "cron:0 9 * * 0" | "file.created:*.pdf"
    plan_id: str | None = None
    status: RunStatus = RunStatus.PENDING_APPROVAL
    started_at: datetime = field(default_factory=_utcnow)
    completed_at: datetime | None = None
    error: str | None = None
    undo_ids: list[str] = field(default_factory=list)
    affected_file_count: int = 0

    @classmethod
    def create(
        cls,
        *,
        job_id: str,
        workspace_id: str,
        trigger_type: str,
        trigger_detail: str,
        plan_id: str | None = None,
    ) -> "JobRun":
        return cls(
            run_id=str(uuid4()),
            job_id=job_id,
            workspace_id=workspace_id,
            trigger_type=trigger_type,
            trigger_detail=trigger_detail,
            plan_id=plan_id,
        )

    def complete(self, undo_ids: list[str], affected_file_count: int) -> None:
        self.status = RunStatus.COMPLETED
        self.completed_at = _utcnow()
        self.undo_ids = undo_ids
        self.affected_file_count = affected_file_count

    def fail(self, error: str) -> None:
        self.status = RunStatus.FAILED
        self.completed_at = _utcnow()
        self.error = error

    def skip(self, reason: str) -> None:
        self.status = RunStatus.SKIPPED
        self.completed_at = _utcnow()
        self.error = reason  # reuse error field for skip reason

    def cancel(self) -> None:
        self.status = RunStatus.CANCELLED
        self.completed_at = _utcnow()

    def undo_ids_json(self) -> str:
        return json.dumps(self.undo_ids)

    def __repr__(self) -> str:
        return f"JobRun(id={self.run_id[:8]}, job={self.job_id[:8]}, status={self.status})"


# ── Monitoring rule ───────────────────────────────────────────────────────────


@dataclass
class MonitoringRule:
    """A workspace condition watch that fires when a condition is met.

    Condition types:
        "duplicate_count"  — fire when duplicate file count > threshold
        "file_pattern"     — fire when files matching pattern appear
        "folder_size_mb"   — fire when folder exceeds size limit
        "age_threshold"    — fire when files older than N days exist

    Actions:
        "notify"       — emit WS notification only (no plan)
        "create_job"   — create a new ScheduledJob triggered immediately
        "suggest"      — create a ProactiveSuggestion in the feed
    """

    rule_id: str
    workspace_id: str
    name: str
    condition_type: str
    condition_params: dict[str, Any]
    action: str                         # "notify" | "create_job" | "suggest"
    action_params: dict[str, Any] = field(default_factory=dict)
    enabled: bool = True
    last_checked_at: datetime | None = None
    last_triggered_at: datetime | None = None
    trigger_count: int = 0
    created_at: datetime = field(default_factory=_utcnow)

    @classmethod
    def create(
        cls,
        *,
        workspace_id: str,
        name: str,
        condition_type: str,
        condition_params: dict[str, Any],
        action: str,
        action_params: dict[str, Any] | None = None,
    ) -> "MonitoringRule":
        return cls(
            rule_id=str(uuid4()),
            workspace_id=workspace_id,
            name=name,
            condition_type=condition_type,
            condition_params=condition_params,
            action=action,
            action_params=action_params or {},
        )

    def record_check(self, triggered: bool) -> None:
        self.last_checked_at = _utcnow()
        if triggered:
            self.last_triggered_at = _utcnow()
            self.trigger_count += 1

    def __repr__(self) -> str:
        return f"MonitoringRule(id={self.rule_id[:8]}, condition={self.condition_type})"


# ── Proactive suggestion ──────────────────────────────────────────────────────


@dataclass
class ProactiveSuggestion:
    """An agent-surfaced recommendation based on workspace patterns.

    Created by the ProactiveEngine, not auto-executed.
    User can Accept (→ create ScheduledJob) or Dismiss.

    Phase 15: pattern-based only (no LLM inference).
    """

    suggestion_id: str
    workspace_id: str
    title: str          # "Archive old screenshots"
    description: str    # "Found 47 screenshots older than 90 days (3.2 GB)"
    goal: str           # Suggested goal text for ScheduledJob
    suggestion_type: str  # "archive_old" | "remove_duplicates" | "organize_folder"
    confidence: float = 0.7    # [0, 1]
    dismissed: bool = False
    accepted: bool = False
    created_at: datetime = field(default_factory=_utcnow)
    # Evidence fields (shown in UI for transparency)
    evidence_file_count: int = 0
    evidence_size_mb: float = 0.0
    evidence_detail: str = ""

    @classmethod
    def create(
        cls,
        *,
        workspace_id: str,
        title: str,
        description: str,
        goal: str,
        suggestion_type: str,
        confidence: float = 0.7,
        evidence_file_count: int = 0,
        evidence_size_mb: float = 0.0,
        evidence_detail: str = "",
    ) -> "ProactiveSuggestion":
        return cls(
            suggestion_id=str(uuid4()),
            workspace_id=workspace_id,
            title=title,
            description=description,
            goal=goal,
            suggestion_type=suggestion_type,
            confidence=confidence,
            evidence_file_count=evidence_file_count,
            evidence_size_mb=evidence_size_mb,
            evidence_detail=evidence_detail,
        )

    def dismiss(self) -> None:
        self.dismissed = True

    def accept(self) -> None:
        self.accepted = True

    def __repr__(self) -> str:
        return f"ProactiveSuggestion(id={self.suggestion_id[:8]}, type={self.suggestion_type})"

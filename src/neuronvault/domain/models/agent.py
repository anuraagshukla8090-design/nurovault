"""
NeuronVault — Agent Domain Models
===================================
Core domain types for the Semi-Autonomous Workspace Agent Layer.

All models are pure dataclasses (no SQLAlchemy, no Pydantic).
Persistence is handled by AgentSessionStore.

Type hierarchy:
    GoalType        — what the user wants to achieve
    PlanStatus      — lifecycle state of a plan
    StepStatus      — lifecycle state of a single step
    ParsedGoal      — output of GoalParser
    ToolCall        — a single agent tool invocation descriptor
    AgentStep       — a step in a plan (tool call + execution state)
    AgentPlan       — a complete plan (ordered steps + metadata)
    AgentResult     — post-execution summary
    GuardResult     — output of AgentSafetyGuard.validate()
"""

from __future__ import annotations

import json
from dataclasses import dataclass, field
from datetime import datetime, timezone
from enum import StrEnum
from typing import Any
from uuid import uuid4


# ── Enumerations ──────────────────────────────────────────────────────────────


class GoalType(StrEnum):
    ORGANIZE_FOLDER = "organize_folder"
    ARCHIVE_OLD = "archive_old"
    GROUP_BY_TOPIC = "group_by_topic"
    REMOVE_DUPLICATES = "remove_duplicates"
    PREPARE_FOR_SHARING = "prepare_for_sharing"
    RENAME_BATCH = "rename_batch"
    GENERAL_CLEANUP = "general_cleanup"
    UNKNOWN = "unknown"


class PlanStatus(StrEnum):
    DRAFT = "draft"
    APPROVED = "approved"
    EXECUTING = "executing"
    COMPLETED = "completed"
    CANCELLED = "cancelled"
    FAILED = "failed"


class StepStatus(StrEnum):
    PENDING = "pending"
    RUNNING = "running"
    COMPLETED = "completed"
    FAILED = "failed"
    SKIPPED = "skipped"


# ── Goal parsing ──────────────────────────────────────────────────────────────


@dataclass(frozen=True)
class ParsedGoal:
    """Result of GoalParser.parse(). Fully deterministic, no LLM."""

    goal_type: GoalType
    raw_goal: str
    # The target entity (e.g., "downloads", "screenshots", "invoices")
    scope: str | None
    # Temporal / type constraints extracted from the message
    constraints: dict[str, Any]
    confidence: float  # [0, 1]

    @property
    def is_known(self) -> bool:
        return self.goal_type != GoalType.UNKNOWN

    def summary(self) -> str:
        parts = [f"goal={self.goal_type}"]
        if self.scope:
            parts.append(f"scope={self.scope!r}")
        if self.constraints:
            c_str = ", ".join(f"{k}={v}" for k, v in self.constraints.items())
            parts.append(f"constraints=[{c_str}]")
        parts.append(f"conf={self.confidence:.2f}")
        return " | ".join(parts)


# ── Tool layer ────────────────────────────────────────────────────────────────


@dataclass(frozen=True)
class ToolCall:
    """Descriptor for a single agent tool invocation.

    Immutable by design — the planner produces these; the executor reads them.
    """

    tool_name: str
    params: dict[str, Any]
    description: str  # human-readable explanation for this specific call

    def to_dict(self) -> dict[str, Any]:
        return {
            "tool_name": self.tool_name,
            "params": self.params,
            "description": self.description,
        }

    @classmethod
    def from_dict(cls, data: dict[str, Any]) -> "ToolCall":
        return cls(
            tool_name=data["tool_name"],
            params=data.get("params", {}),
            description=data.get("description", ""),
        )


@dataclass
class ToolResult:
    """Result returned by a registered tool after execution."""

    success: bool
    data: dict[str, Any] = field(default_factory=dict)
    # Undo token — e.g., rename session ID or organization session ID
    undo_id: str | None = None
    # Files affected (for audit and display)
    affected_file_ids: list[str] = field(default_factory=list)
    affected_file_count: int = 0
    message: str = ""
    error: str | None = None

    def to_dict(self) -> dict[str, Any]:
        return {
            "success": self.success,
            "data": self.data,
            "undo_id": self.undo_id,
            "affected_file_ids": self.affected_file_ids[:50],  # cap for storage
            "affected_file_count": self.affected_file_count,
            "message": self.message,
            "error": self.error,
        }


# ── Step ─────────────────────────────────────────────────────────────────────


@dataclass
class AgentStep:
    """A single step in an AgentPlan.

    Mutable — status and result fields are updated during execution.
    """

    step_id: str
    step_index: int
    tool_call: ToolCall
    status: StepStatus = StepStatus.PENDING
    result: ToolResult | None = None
    undo_id: str | None = None
    error: str | None = None
    started_at: datetime | None = None
    completed_at: datetime | None = None

    @classmethod
    def create(cls, step_index: int, tool_call: ToolCall) -> "AgentStep":
        return cls(
            step_id=str(uuid4()),
            step_index=step_index,
            tool_call=tool_call,
        )

    def mark_running(self) -> None:
        self.status = StepStatus.RUNNING
        self.started_at = datetime.now(tz=timezone.utc)

    def mark_completed(self, result: ToolResult) -> None:
        self.status = StepStatus.COMPLETED
        self.result = result
        self.undo_id = result.undo_id
        self.completed_at = datetime.now(tz=timezone.utc)

    def mark_failed(self, error: str) -> None:
        self.status = StepStatus.FAILED
        self.error = error
        self.completed_at = datetime.now(tz=timezone.utc)

    def mark_skipped(self) -> None:
        self.status = StepStatus.SKIPPED
        self.completed_at = datetime.now(tz=timezone.utc)

    def to_dict(self) -> dict[str, Any]:
        return {
            "step_id": self.step_id,
            "step_index": self.step_index,
            "tool_call": self.tool_call.to_dict(),
            "status": self.status,
            "result": self.result.to_dict() if self.result else None,
            "undo_id": self.undo_id,
            "error": self.error,
            "started_at": self.started_at.isoformat() if self.started_at else None,
            "completed_at": self.completed_at.isoformat() if self.completed_at else None,
        }

    @classmethod
    def from_dict(cls, data: dict[str, Any]) -> "AgentStep":
        step = cls(
            step_id=data["step_id"],
            step_index=data["step_index"],
            tool_call=ToolCall.from_dict(data["tool_call"]),
            status=StepStatus(data.get("status", "pending")),
            undo_id=data.get("undo_id"),
            error=data.get("error"),
        )
        if data.get("started_at"):
            step.started_at = datetime.fromisoformat(data["started_at"])
        if data.get("completed_at"):
            step.completed_at = datetime.fromisoformat(data["completed_at"])
        return step


# ── Plan ─────────────────────────────────────────────────────────────────────


@dataclass
class AgentPlan:
    """A complete multi-step agent plan.

    Created by AgentPlanner, persisted by AgentSessionStore,
    executed by AgentExecutor.
    """

    plan_id: str
    workspace_id: str
    parsed_goal: ParsedGoal
    steps: list[AgentStep]
    rationale: str  # Human-readable explanation of the plan
    status: PlanStatus
    estimated_file_count: int = 0
    override_limit: bool = False
    agent_session_id: str | None = None
    created_at: datetime = field(default_factory=lambda: datetime.now(tz=timezone.utc))
    approved_at: datetime | None = None
    started_at: datetime | None = None
    completed_at: datetime | None = None
    cancelled_at: datetime | None = None
    cancel_reason: str | None = None

    @classmethod
    def create(
        cls,
        workspace_id: str,
        parsed_goal: ParsedGoal,
        steps: list[AgentStep],
        rationale: str,
        estimated_file_count: int = 0,
        agent_session_id: str | None = None,
    ) -> "AgentPlan":
        return cls(
            plan_id=str(uuid4()),
            workspace_id=workspace_id,
            parsed_goal=parsed_goal,
            steps=steps,
            rationale=rationale,
            status=PlanStatus.DRAFT,
            estimated_file_count=estimated_file_count,
            agent_session_id=agent_session_id,
        )

    @property
    def step_count(self) -> int:
        return len(self.steps)

    @property
    def is_executable(self) -> bool:
        return self.status == PlanStatus.APPROVED and len(self.steps) > 0

    @property
    def pending_steps(self) -> list[AgentStep]:
        return [s for s in self.steps if s.status == StepStatus.PENDING]

    @property
    def completed_steps(self) -> list[AgentStep]:
        return [s for s in self.steps if s.status == StepStatus.COMPLETED]

    @property
    def undo_ids(self) -> list[str]:
        return [s.undo_id for s in self.steps if s.undo_id]

    def approve(self) -> None:
        self.status = PlanStatus.APPROVED
        self.approved_at = datetime.now(tz=timezone.utc)

    def start(self) -> None:
        self.status = PlanStatus.EXECUTING
        self.started_at = datetime.now(tz=timezone.utc)

    def complete(self) -> None:
        self.status = PlanStatus.COMPLETED
        self.completed_at = datetime.now(tz=timezone.utc)

    def fail(self) -> None:
        self.status = PlanStatus.FAILED
        self.completed_at = datetime.now(tz=timezone.utc)

    def cancel(self, reason: str = "") -> None:
        self.status = PlanStatus.CANCELLED
        self.cancelled_at = datetime.now(tz=timezone.utc)
        self.cancel_reason = reason

    def steps_to_json(self) -> str:
        return json.dumps([s.to_dict() for s in self.steps])

    @classmethod
    def steps_from_json(cls, json_str: str) -> list[AgentStep]:
        try:
            data = json.loads(json_str)
            return [AgentStep.from_dict(d) for d in data]
        except Exception:
            return []


# ── Result ────────────────────────────────────────────────────────────────────


@dataclass(frozen=True)
class AgentResult:
    """Post-execution summary of an agent plan run."""

    plan_id: str
    workspace_id: str
    steps_completed: int
    steps_failed: int
    steps_skipped: int
    undo_ids: tuple[str, ...]  # All undo tokens — in order
    affected_file_count: int
    elapsed_ms: float
    final_status: PlanStatus
    error_summary: str | None = None

    @property
    def success(self) -> bool:
        return self.final_status == PlanStatus.COMPLETED

    def to_dict(self) -> dict[str, Any]:
        return {
            "plan_id": self.plan_id,
            "workspace_id": self.workspace_id,
            "steps_completed": self.steps_completed,
            "steps_failed": self.steps_failed,
            "steps_skipped": self.steps_skipped,
            "undo_ids": list(self.undo_ids),
            "affected_file_count": self.affected_file_count,
            "elapsed_ms": self.elapsed_ms,
            "final_status": self.final_status,
            "success": self.success,
            "error_summary": self.error_summary,
        }


# ── Safety ────────────────────────────────────────────────────────────────────


@dataclass(frozen=True)
class GuardResult:
    """Output of AgentSafetyGuard.validate()."""

    allowed: bool
    violations: tuple[str, ...]  # Human-readable violation descriptions

    @classmethod
    def ok(cls) -> "GuardResult":
        return cls(allowed=True, violations=())

    @classmethod
    def reject(cls, *reasons: str) -> "GuardResult":
        return cls(allowed=False, violations=tuple(reasons))

    def to_dict(self) -> dict[str, Any]:
        return {
            "allowed": self.allowed,
            "violations": list(self.violations),
        }

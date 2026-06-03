"""
NeuronVault — Agent Session Store
====================================
SQLite-backed persistence for agent plans, steps, and sessions.

Tables used (created by migration d2e3f4a5b6c7):
    agent_sessions — conversation-level session grouping plans
    agent_plans    — one row per plan
    agent_steps    — one row per step (child of plan)

All writes use upsert-like patterns (INSERT OR REPLACE for SQLite).
The store is stateless — one instance shared application-wide.
"""

from __future__ import annotations

import json
from datetime import datetime, timezone
from typing import Any
from uuid import uuid4

from sqlalchemy import text
from sqlalchemy.ext.asyncio import AsyncSession

from neuronvault.core.logging import get_logger
from neuronvault.domain.models.agent import (
    AgentPlan,
    AgentStep,
    GoalType,
    ParsedGoal,
    PlanStatus,
    StepStatus,
    ToolCall,
    ToolResult,
)

logger = get_logger(__name__)

_NOW = lambda: datetime.now(tz=timezone.utc).isoformat()


class AgentSessionStore:
    """Persist and retrieve agent plans, steps, and sessions.

    All methods accept a SQLAlchemy AsyncSession and commit at the end
    of each write operation.
    """

    # ── Session management ────────────────────────────────────────────────────

    async def create_session(
        self,
        session: AsyncSession,
        *,
        workspace_id: str,
    ) -> str:
        """Create a new agent session and return its ID."""
        sid = str(uuid4())
        now = _NOW()
        await session.execute(text("""
            INSERT INTO agent_sessions (id, workspace_id, created_at, last_active_at, goal_history)
            VALUES (:id, :wid, :now, :now, '[]')
        """), {"id": sid, "wid": workspace_id, "now": now})
        await session.commit()
        return sid

    async def touch_session(
        self,
        session: AsyncSession,
        *,
        session_id: str,
        goal: str | None = None,
    ) -> None:
        """Update last_active_at and optionally append a goal to history."""
        now = _NOW()
        if goal:
            # Fetch existing history and append
            row = await session.execute(
                text("SELECT goal_history FROM agent_sessions WHERE id = :id"),
                {"id": session_id},
            )
            r = row.fetchone()
            history = json.loads(r[0]) if r and r[0] else []
            history.append({"goal": goal[:200], "at": now})
            await session.execute(text("""
                UPDATE agent_sessions SET last_active_at = :now, goal_history = :history
                WHERE id = :id
            """), {"now": now, "history": json.dumps(history[-20:]), "id": session_id})
        else:
            await session.execute(
                text("UPDATE agent_sessions SET last_active_at = :now WHERE id = :id"),
                {"now": now, "id": session_id},
            )
        await session.commit()

    # ── Plan persistence ──────────────────────────────────────────────────────

    async def save_plan(self, session: AsyncSession, plan: AgentPlan) -> None:
        """Insert or replace a plan row and all its steps."""
        constraints = plan.parsed_goal.constraints
        scope = plan.parsed_goal.scope

        await session.execute(text("""
            INSERT OR REPLACE INTO agent_plans
                (id, workspace_id, agent_session_id, goal, goal_type, status,
                 rationale, plan_json, goal_confidence, scope,
                 estimated_file_count, override_limit,
                 created_at, approved_at, started_at, completed_at,
                 cancelled_at, cancel_reason)
            VALUES
                (:id, :wid, :sid, :goal, :goal_type, :status,
                 :rationale, :plan_json, :goal_confidence, :scope,
                 :est_files, :override,
                 :created_at, :approved_at, :started_at, :completed_at,
                 :cancelled_at, :cancel_reason)
        """), {
            "id": plan.plan_id,
            "wid": plan.workspace_id,
            "sid": plan.agent_session_id,
            "goal": plan.parsed_goal.raw_goal[:500],
            "goal_type": plan.parsed_goal.goal_type,
            "status": plan.status,
            "rationale": plan.rationale,
            "plan_json": plan.steps_to_json(),
            "goal_confidence": plan.parsed_goal.confidence,
            "scope": scope,
            "est_files": plan.estimated_file_count,
            "override": int(plan.override_limit),
            "created_at": plan.created_at.isoformat(),
            "approved_at": plan.approved_at.isoformat() if plan.approved_at else None,
            "started_at": plan.started_at.isoformat() if plan.started_at else None,
            "completed_at": plan.completed_at.isoformat() if plan.completed_at else None,
            "cancelled_at": plan.cancelled_at.isoformat() if plan.cancelled_at else None,
            "cancel_reason": plan.cancel_reason,
        })
        await session.commit()

        # Upsert each step
        for step in plan.steps:
            await self._save_step(session, plan.plan_id, plan.workspace_id, step)
        await session.commit()

    async def _save_step(
        self,
        session: AsyncSession,
        plan_id: str,
        workspace_id: str,
        step: AgentStep,
    ) -> None:
        result_json = json.dumps(step.result.to_dict()) if step.result else None
        await session.execute(text("""
            INSERT OR REPLACE INTO agent_steps
                (id, plan_id, workspace_id, step_index, tool_name, tool_params,
                 description, status, result_json, undo_id, error,
                 started_at, completed_at)
            VALUES
                (:id, :plan_id, :wid, :idx, :tool_name, :tool_params,
                 :description, :status, :result_json, :undo_id, :error,
                 :started_at, :completed_at)
        """), {
            "id": step.step_id,
            "plan_id": plan_id,
            "wid": workspace_id,
            "idx": step.step_index,
            "tool_name": step.tool_call.tool_name,
            "tool_params": json.dumps(step.tool_call.params),
            "description": step.tool_call.description,
            "status": step.status,
            "result_json": result_json,
            "undo_id": step.undo_id,
            "error": step.error,
            "started_at": step.started_at.isoformat() if step.started_at else None,
            "completed_at": step.completed_at.isoformat() if step.completed_at else None,
        })

    async def update_plan_status(
        self,
        session: AsyncSession,
        *,
        plan_id: str,
        status: PlanStatus,
        approved_at: datetime | None = None,
        started_at: datetime | None = None,
        completed_at: datetime | None = None,
        cancelled_at: datetime | None = None,
        cancel_reason: str | None = None,
    ) -> None:
        """Update plan lifecycle fields without rewriting all steps."""
        await session.execute(text("""
            UPDATE agent_plans
            SET status = :status,
                approved_at = COALESCE(:approved_at, approved_at),
                started_at  = COALESCE(:started_at, started_at),
                completed_at = COALESCE(:completed_at, completed_at),
                cancelled_at = COALESCE(:cancelled_at, cancelled_at),
                cancel_reason = COALESCE(:cancel_reason, cancel_reason)
            WHERE id = :id
        """), {
            "id": plan_id,
            "status": status,
            "approved_at": approved_at.isoformat() if approved_at else None,
            "started_at": started_at.isoformat() if started_at else None,
            "completed_at": completed_at.isoformat() if completed_at else None,
            "cancelled_at": cancelled_at.isoformat() if cancelled_at else None,
            "cancel_reason": cancel_reason,
        })
        await session.commit()

    async def update_step(
        self,
        session: AsyncSession,
        step: AgentStep,
    ) -> None:
        """Persist updated step state (status, result, undo_id, error, timing)."""
        result_json = json.dumps(step.result.to_dict()) if step.result else None
        await session.execute(text("""
            UPDATE agent_steps
            SET status = :status,
                result_json = :result_json,
                undo_id = :undo_id,
                error = :error,
                started_at = COALESCE(:started_at, started_at),
                completed_at = COALESCE(:completed_at, completed_at)
            WHERE id = :id
        """), {
            "id": step.step_id,
            "status": step.status,
            "result_json": result_json,
            "undo_id": step.undo_id,
            "error": step.error,
            "started_at": step.started_at.isoformat() if step.started_at else None,
            "completed_at": step.completed_at.isoformat() if step.completed_at else None,
        })
        await session.commit()

    # ── Plan retrieval ────────────────────────────────────────────────────────

    async def get_plan(
        self,
        session: AsyncSession,
        plan_id: str,
    ) -> AgentPlan | None:
        """Load a plan with its steps from the database."""
        row = await session.execute(
            text("SELECT * FROM agent_plans WHERE id = :id"),
            {"id": plan_id},
        )
        r = row.mappings().fetchone()
        if r is None:
            return None
        return self._row_to_plan(r)

    async def list_plans(
        self,
        session: AsyncSession,
        *,
        workspace_id: str,
        status: str | None = None,
        limit: int = 20,
        offset: int = 0,
    ) -> list[AgentPlan]:
        """List plans for a workspace, optionally filtered by status."""
        if status:
            rows = await session.execute(text("""
                SELECT * FROM agent_plans
                WHERE workspace_id = :wid AND status = :status
                ORDER BY created_at DESC
                LIMIT :limit OFFSET :offset
            """), {"wid": workspace_id, "status": status, "limit": limit, "offset": offset})
        else:
            rows = await session.execute(text("""
                SELECT * FROM agent_plans
                WHERE workspace_id = :wid
                ORDER BY created_at DESC
                LIMIT :limit OFFSET :offset
            """), {"wid": workspace_id, "limit": limit, "offset": offset})
        return [self._row_to_plan(r) for r in rows.mappings().fetchall()]

    async def get_steps(
        self,
        session: AsyncSession,
        plan_id: str,
    ) -> list[AgentStep]:
        """Load all steps for a plan ordered by step_index."""
        rows = await session.execute(text("""
            SELECT * FROM agent_steps WHERE plan_id = :plan_id ORDER BY step_index
        """), {"plan_id": plan_id})
        return [self._row_to_step(r) for r in rows.mappings().fetchall()]

    # ── Deserialisation ───────────────────────────────────────────────────────

    def _row_to_plan(self, r: Any) -> AgentPlan:
        steps_json = r.get("plan_json", "[]") or "[]"
        steps = AgentPlan.steps_from_json(steps_json)

        constraints: dict = {}
        scope = r.get("scope")

        parsed_goal = ParsedGoal(
            goal_type=GoalType(r.get("goal_type", "unknown")),
            raw_goal=r.get("goal", ""),
            scope=scope,
            constraints=constraints,
            confidence=float(r.get("goal_confidence", 0.0)),
        )

        plan = AgentPlan(
            plan_id=r["id"],
            workspace_id=r["workspace_id"],
            agent_session_id=r.get("agent_session_id"),
            parsed_goal=parsed_goal,
            steps=steps,
            rationale=r.get("rationale", ""),
            status=PlanStatus(r.get("status", "draft")),
            estimated_file_count=int(r.get("estimated_file_count", 0)),
            override_limit=bool(r.get("override_limit", 0)),
            created_at=self._parse_dt(r.get("created_at")),
            approved_at=self._parse_dt(r.get("approved_at")),
            started_at=self._parse_dt(r.get("started_at")),
            completed_at=self._parse_dt(r.get("completed_at")),
            cancelled_at=self._parse_dt(r.get("cancelled_at")),
            cancel_reason=r.get("cancel_reason"),
        )
        return plan

    def _row_to_step(self, r: Any) -> AgentStep:
        params = json.loads(r.get("tool_params", "{}") or "{}")
        tool_call = ToolCall(
            tool_name=r.get("tool_name", ""),
            params=params,
            description=r.get("description", ""),
        )
        result = None
        result_json = r.get("result_json")
        if result_json:
            try:
                rd = json.loads(result_json)
                result = ToolResult(
                    success=rd.get("success", False),
                    data=rd.get("data", {}),
                    undo_id=rd.get("undo_id"),
                    affected_file_ids=rd.get("affected_file_ids", []),
                    affected_file_count=rd.get("affected_file_count", 0),
                    message=rd.get("message", ""),
                    error=rd.get("error"),
                )
            except Exception:
                pass

        step = AgentStep(
            step_id=r["id"],
            step_index=int(r.get("step_index", 0)),
            tool_call=tool_call,
            status=StepStatus(r.get("status", "pending")),
            result=result,
            undo_id=r.get("undo_id"),
            error=r.get("error"),
            started_at=self._parse_dt(r.get("started_at")),
            completed_at=self._parse_dt(r.get("completed_at")),
        )
        return step

    @staticmethod
    def _parse_dt(value: str | None) -> datetime | None:
        if not value:
            return None
        try:
            dt = datetime.fromisoformat(value)
            if dt.tzinfo is None:
                dt = dt.replace(tzinfo=timezone.utc)
            return dt
        except Exception:
            return None

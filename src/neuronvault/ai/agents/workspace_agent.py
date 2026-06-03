"""
NeuronVault — WorkspaceAgent
==============================
Top-level facade for the semi-autonomous workspace agent layer.

The WorkspaceAgent is the single entry point for all agent operations.
It wires together GoalParser → AgentPlanner → AgentSessionStore
→ AgentSafetyGuard → AgentExecutor into a clean high-level API.

Public interface:
    plan(...)    — parse goal, build plan, persist as DRAFT, return plan
    approve(...) — mark a DRAFT plan as APPROVED
    execute(...) — run an APPROVED plan, return AgentResult
    cancel(...)  — cancel a DRAFT or APPROVED plan
    get_plan(...)— load a plan by ID
    list_plans() — list plans for a workspace

Architectural guarantees:
    - plan() never executes filesystem mutations.
    - execute() requires the plan to be in APPROVED status (guard enforced).
    - Every step result carries an undo_id for reversal via existing APIs.
    - All state transitions are persisted to SQLite before events fire.
"""

from __future__ import annotations

import time
from typing import Any

from sqlalchemy.ext.asyncio import AsyncSession

from neuronvault.core.logging import get_logger
from neuronvault.core.exceptions import NotFoundError
from neuronvault.domain.models.agent import (
    AgentPlan,
    AgentResult,
    PlanStatus,
)
from neuronvault.ai.planning.goal_parser import GoalParser
from neuronvault.ai.planning.agent_planner import AgentPlanner
from neuronvault.ai.runtime.agent_session_store import AgentSessionStore
from neuronvault.ai.runtime.agent_executor import AgentExecutor, AgentExecutorError
from neuronvault.ai.safety.guard import AgentSafetyGuard

logger = get_logger(__name__)


class WorkspaceAgent:
    """High-level agent facade for workspace goal orchestration.

    One instance per application (registered as a singleton in Container).
    """

    def __init__(
        self,
        goal_parser: GoalParser,
        planner: AgentPlanner,
        session_store: AgentSessionStore,
        executor: AgentExecutor,
        safety_guard: AgentSafetyGuard,
        *,
        memory_store: Any | None = None,
    ) -> None:
        self._parser = goal_parser
        self._planner = planner
        self._store = session_store
        self._executor = executor
        self._guard = safety_guard
        self._memory_store = memory_store

    # ── Plan creation ─────────────────────────────────────────────────────────

    async def plan(
        self,
        session: AsyncSession,
        *,
        workspace_id: str,
        goal: str,
        agent_session_id: str | None = None,
    ) -> AgentPlan:
        """Parse the goal, build a multi-step plan, persist as DRAFT.

        Never executes any actions. Returns the plan for preview.
        """
        start = time.perf_counter()

        # 1. Parse goal
        parsed_goal = self._parser.parse(goal)

        # 2. Load workspace memory for context-aware planning (optional)
        snapshot = None
        if self._memory_store is not None:
            try:
                snapshot = await self._memory_store.get_project_snapshot(
                    session, workspace_id=workspace_id
                )
            except Exception as exc:
                logger.warning(
                    "workspace_agent.memory_load_failed",
                    workspace_id=workspace_id,
                    error=str(exc),
                )

        # 3. Build the plan
        plan = self._planner.build(
            workspace_id=workspace_id,
            parsed_goal=parsed_goal,
            workspace_snapshot=snapshot,
            agent_session_id=agent_session_id,
        )

        # 4. Persist
        await self._store.save_plan(session, plan)

        # 5. Touch session history
        if agent_session_id:
            try:
                await self._store.touch_session(
                    session, session_id=agent_session_id, goal=goal
                )
            except Exception:
                pass  # Session touch is non-critical

        elapsed_ms = round((time.perf_counter() - start) * 1000, 2)
        logger.info(
            "workspace_agent.plan_created",
            workspace_id=workspace_id,
            plan_id=plan.plan_id,
            goal_type=parsed_goal.goal_type,
            step_count=plan.step_count,
            elapsed_ms=elapsed_ms,
        )
        return plan

    # ── Plan approval ─────────────────────────────────────────────────────────

    async def approve(
        self,
        session: AsyncSession,
        *,
        plan_id: str,
        workspace_id: str,
        override_limit: bool = False,
    ) -> AgentPlan:
        """Mark a DRAFT plan as APPROVED.

        Optionally set override_limit=True to bypass the 200-file safety cap.
        Returns the updated plan.
        Raises NotFoundError if the plan doesn't exist.
        Raises ValueError if the plan is not in DRAFT status.
        """
        plan = await self._store.get_plan(session, plan_id)
        if plan is None or plan.workspace_id != workspace_id:
            raise NotFoundError(f"Agent plan {plan_id!r} not found.", details={"plan_id": plan_id})

        if plan.status != PlanStatus.DRAFT:
            raise ValueError(
                f"Plan {plan_id!r} cannot be approved (current status: {plan.status!r}). "
                f"Only DRAFT plans can be approved."
            )

        if override_limit:
            plan.override_limit = True

        plan.approve()
        await self._store.update_plan_status(
            session,
            plan_id=plan_id,
            status=PlanStatus.APPROVED,
            approved_at=plan.approved_at,
        )

        logger.info(
            "workspace_agent.plan_approved",
            plan_id=plan_id,
            step_count=plan.step_count,
            override_limit=override_limit,
        )
        return plan

    # ── Plan execution ────────────────────────────────────────────────────────

    async def execute(
        self,
        session: AsyncSession,
        *,
        plan_id: str,
        workspace_id: str,
        analysis_pipeline: Any | None = None,
        retrieval_orchestrator: Any | None = None,
        file_repo: Any | None = None,
        memory_store: Any | None = None,
        llm: Any | None = None,
    ) -> AgentResult:
        """Execute an APPROVED plan.

        Raises NotFoundError if the plan is not found.
        Raises AgentExecutorError if the safety guard rejects execution.
        """
        plan = await self._store.get_plan(session, plan_id)
        if plan is None or plan.workspace_id != workspace_id:
            raise NotFoundError(f"Agent plan {plan_id!r} not found.", details={"plan_id": plan_id})

        logger.info(
            "workspace_agent.execute_start",
            plan_id=plan_id,
            workspace_id=workspace_id,
            step_count=plan.step_count,
        )

        result = await self._executor.execute(
            plan,
            session,
            analysis_pipeline=analysis_pipeline,
            retrieval_orchestrator=retrieval_orchestrator,
            file_repo=file_repo,
            memory_store=memory_store or self._memory_store,
            llm=llm,
        )

        logger.info(
            "workspace_agent.execute_done",
            plan_id=plan_id,
            final_status=result.final_status,
            steps_completed=result.steps_completed,
            undo_ids=list(result.undo_ids),
        )
        return result

    # ── Plan cancellation ─────────────────────────────────────────────────────

    async def cancel(
        self,
        session: AsyncSession,
        *,
        plan_id: str,
        workspace_id: str,
        reason: str = "user_cancelled",
    ) -> AgentPlan:
        """Cancel a DRAFT or APPROVED plan.

        If the plan is EXECUTING, cancellation is recorded in the DB;
        the executor will detect it before the next step begins.

        Raises NotFoundError if plan is not found.
        """
        plan = await self._store.get_plan(session, plan_id)
        if plan is None or plan.workspace_id != workspace_id:
            raise NotFoundError(f"Agent plan {plan_id!r} not found.", details={"plan_id": plan_id})

        if plan.status in (PlanStatus.COMPLETED, PlanStatus.FAILED, PlanStatus.CANCELLED):
            raise ValueError(
                f"Plan {plan_id!r} cannot be cancelled (status: {plan.status!r})."
            )

        plan.cancel(reason)
        await self._store.update_plan_status(
            session,
            plan_id=plan_id,
            status=PlanStatus.CANCELLED,
            cancelled_at=plan.cancelled_at,
            cancel_reason=reason,
        )

        logger.info(
            "workspace_agent.plan_cancelled",
            plan_id=plan_id,
            reason=reason,
        )
        return plan

    # ── Plan retrieval ────────────────────────────────────────────────────────

    async def get_plan(
        self,
        session: AsyncSession,
        *,
        plan_id: str,
        workspace_id: str,
    ) -> AgentPlan:
        """Load a plan by ID.

        Raises NotFoundError if not found or workspace mismatch.
        """
        plan = await self._store.get_plan(session, plan_id)
        if plan is None or plan.workspace_id != workspace_id:
            raise NotFoundError(f"Agent plan {plan_id!r} not found.", details={"plan_id": plan_id})
        return plan

    async def list_plans(
        self,
        session: AsyncSession,
        *,
        workspace_id: str,
        status: str | None = None,
        limit: int = 20,
        offset: int = 0,
    ) -> list[AgentPlan]:
        """List plans for a workspace."""
        return await self._store.list_plans(
            session,
            workspace_id=workspace_id,
            status=status,
            limit=limit,
            offset=offset,
        )

    async def create_session(
        self,
        session: AsyncSession,
        *,
        workspace_id: str,
    ) -> str:
        """Create a new agent session and return its ID."""
        return await self._store.create_session(session, workspace_id=workspace_id)

"""
NeuronVault — AgentExecutor
==============================
Sequential step-by-step executor for approved agent plans.

Design:
    - Runs one step at a time (sequential, not parallel) for auditability.
    - Before each step, checks if the plan has been cancelled in the DB.
    - On step failure: marks step FAILED, stops execution, marks plan FAILED.
    - Records all undo_ids from completed steps even on failure.
    - Emits domain events per step and at plan completion.
    - All undo_ids are surfaced in AgentResult so the user can reverse
      completed work even if the plan fails partway through.

Execution state machine:
    APPROVED
       │  start()
       ▼
    EXECUTING
       │  for each step:
       │    step.mark_running()
       │    result = tool_registry.execute(step.tool_call)
       │    step.mark_completed(result) or step.mark_failed(error)
       │    persist step
       ▼
    COMPLETED | FAILED | CANCELLED
"""

from __future__ import annotations

import time
from typing import Any

from sqlalchemy.ext.asyncio import AsyncSession

from neuronvault.core.logging import get_logger
from neuronvault.domain.events.agent_events import (
    AgentPlanCancelled,
    AgentPlanCompleted,
    AgentPlanFailed,
    AgentStepCompleted,
    AgentStepFailed,
    AgentStepStarted,
)
from neuronvault.domain.models.agent import (
    AgentPlan,
    AgentResult,
    AgentStep,
    PlanStatus,
    StepStatus,
)
from neuronvault.ai.tools.registry import ToolContext, ToolRegistry
from neuronvault.ai.safety.guard import AgentSafetyGuard
from neuronvault.ai.runtime.agent_session_store import AgentSessionStore

logger = get_logger(__name__)


class AgentExecutorError(Exception):
    """Raised for non-recoverable executor errors (bad state, guard rejection)."""


class AgentExecutor:
    """Executes an approved AgentPlan step by step.

    Usage::
        result = await executor.execute(plan, session, context_overrides)
    """

    def __init__(
        self,
        tool_registry: ToolRegistry,
        safety_guard: AgentSafetyGuard,
        session_store: AgentSessionStore,
        event_bus: Any | None = None,
    ) -> None:
        self._registry = tool_registry
        self._guard = safety_guard
        self._store = session_store
        self._bus = event_bus  # optional — safe to omit in tests

    async def execute(
        self,
        plan: AgentPlan,
        session: AsyncSession,
        *,
        analysis_pipeline: Any | None = None,
        retrieval_orchestrator: Any | None = None,
        file_repo: Any | None = None,
        memory_store: Any | None = None,
        llm: Any | None = None,
    ) -> AgentResult:
        """Execute an approved plan and return an AgentResult.

        Steps are run in step_index order. On any step failure the executor
        stops and marks the plan as FAILED. All prior completed steps surface
        their undo_ids in the result.

        Raises AgentExecutorError if the safety guard rejects the plan.
        """
        # 1. Safety gate
        guard_result = self._guard.validate(plan)
        if not guard_result.allowed:
            raise AgentExecutorError(
                f"Safety guard rejected plan {plan.plan_id}: "
                + "; ".join(guard_result.violations)
            )

        # 2. Mark plan as executing
        plan.start()
        await self._store.update_plan_status(
            session,
            plan_id=plan.plan_id,
            status=PlanStatus.EXECUTING,
            started_at=plan.started_at,
        )
        await session.commit()

        # 3. Build tool context (shared across all steps in this execution)
        ctx = ToolContext(
            session=session,
            workspace_id=plan.workspace_id,
            analysis_pipeline=analysis_pipeline,
            retrieval_orchestrator=retrieval_orchestrator,
            file_repo=file_repo,
            memory_store=memory_store,
            llm=llm,
        )

        start_time = time.perf_counter()
        undo_ids: list[str] = []
        total_affected = 0
        steps_completed = 0
        steps_failed = 0
        steps_skipped = 0
        error_summary: str | None = None

        # 4. Execute steps in order
        sorted_steps = sorted(plan.steps, key=lambda s: s.step_index)

        for step in sorted_steps:
            # Check for cancellation before each step
            latest = await self._store.get_plan(session, plan.plan_id)
            if latest and latest.status == PlanStatus.CANCELLED:
                logger.info(
                    "agent_executor.cancelled_mid_flight",
                    plan_id=plan.plan_id,
                    at_step=step.step_index,
                )
                steps_skipped += sum(
                    1 for s in sorted_steps
                    if s.step_index > step.step_index and s.status == StepStatus.PENDING
                )
                # Mark remaining pending steps as skipped
                for remaining in sorted_steps:
                    if remaining.step_index >= step.step_index and remaining.status == StepStatus.PENDING:
                        remaining.mark_skipped()
                        await self._store.update_step(session, remaining)
                break

            # Emit step started event
            self._emit(AgentStepStarted(
                workspace_id=plan.workspace_id,
                plan_id=plan.plan_id,
                step_id=step.step_id,
                step_index=step.step_index,
                tool_name=step.tool_call.tool_name,
                description=step.tool_call.description,
            ))

            # Mark running + persist
            step.mark_running()
            await self._store.update_step(session, step)

            logger.info(
                "agent_executor.step_started",
                plan_id=plan.plan_id,
                step_index=step.step_index,
                tool=step.tool_call.tool_name,
            )

            # Execute tool
            result = await self._registry.execute(
                step.tool_call.tool_name,
                step.tool_call.params,
                ctx,
            )

            if result.success:
                step.mark_completed(result)
                await self._store.update_step(session, step)
                steps_completed += 1
                total_affected += result.affected_file_count
                if step.undo_id:
                    undo_ids.append(step.undo_id)

                self._emit(AgentStepCompleted(
                    workspace_id=plan.workspace_id,
                    plan_id=plan.plan_id,
                    step_id=step.step_id,
                    step_index=step.step_index,
                    tool_name=step.tool_call.tool_name,
                    undo_id=step.undo_id,
                    affected_file_count=result.affected_file_count,
                ))
                logger.info(
                    "agent_executor.step_completed",
                    plan_id=plan.plan_id,
                    step_index=step.step_index,
                    tool=step.tool_call.tool_name,
                    files=result.affected_file_count,
                )
            else:
                error = result.error or "Unknown tool error"
                step.mark_failed(error)
                await self._store.update_step(session, step)
                steps_failed += 1
                error_summary = f"Step {step.step_index} ({step.tool_call.tool_name}) failed: {error}"

                self._emit(AgentStepFailed(
                    workspace_id=plan.workspace_id,
                    plan_id=plan.plan_id,
                    step_id=step.step_id,
                    step_index=step.step_index,
                    tool_name=step.tool_call.tool_name,
                    error=error,
                ))
                logger.warning(
                    "agent_executor.step_failed",
                    plan_id=plan.plan_id,
                    step_index=step.step_index,
                    tool=step.tool_call.tool_name,
                    error=error,
                )

                # Mark remaining steps skipped + stop execution
                for remaining in sorted_steps:
                    if remaining.step_index > step.step_index and remaining.status == StepStatus.PENDING:
                        remaining.mark_skipped()
                        await self._store.update_step(session, remaining)
                        steps_skipped += 1
                break

        # 5. Finalize plan status
        elapsed_ms = round((time.perf_counter() - start_time) * 1000, 2)
        latest = await self._store.get_plan(session, plan.plan_id)
        if latest and latest.status == PlanStatus.CANCELLED:
            # Was cancelled mid-flight
            plan.cancel("cancelled_mid_execution")
            final_status = PlanStatus.CANCELLED
            self._emit(AgentPlanCancelled(
                workspace_id=plan.workspace_id,
                plan_id=plan.plan_id,
                steps_completed_before_cancel=steps_completed,
                reason="cancelled_mid_execution",
                undo_ids=undo_ids,
            ))
        elif steps_failed > 0:
            plan.fail()
            final_status = PlanStatus.FAILED
            await self._store.update_plan_status(
                session, plan_id=plan.plan_id, status=PlanStatus.FAILED,
                completed_at=plan.completed_at,
            )
            failed_step = next((s for s in sorted_steps if s.status == StepStatus.FAILED), None)
            self._emit(AgentPlanFailed(
                workspace_id=plan.workspace_id,
                plan_id=plan.plan_id,
                failed_at_step=failed_step.step_index if failed_step else -1,
                tool_name=failed_step.tool_call.tool_name if failed_step else "",
                error=error_summary or "",
                steps_completed=steps_completed,
                undo_ids=undo_ids,
            ))
        else:
            plan.complete()
            final_status = PlanStatus.COMPLETED
            await self._store.update_plan_status(
                session, plan_id=plan.plan_id, status=PlanStatus.COMPLETED,
                completed_at=plan.completed_at,
            )
            self._emit(AgentPlanCompleted(
                workspace_id=plan.workspace_id,
                plan_id=plan.plan_id,
                steps_completed=steps_completed,
                affected_file_count=total_affected,
                undo_ids=undo_ids,
                elapsed_ms=elapsed_ms,
            ))

        logger.info(
            "agent_executor.plan_finished",
            plan_id=plan.plan_id,
            status=final_status,
            steps_completed=steps_completed,
            steps_failed=steps_failed,
            elapsed_ms=elapsed_ms,
            undo_ids=undo_ids,
        )

        return AgentResult(
            plan_id=plan.plan_id,
            workspace_id=plan.workspace_id,
            steps_completed=steps_completed,
            steps_failed=steps_failed,
            steps_skipped=steps_skipped,
            undo_ids=tuple(undo_ids),
            affected_file_count=total_affected,
            elapsed_ms=elapsed_ms,
            final_status=final_status,
            error_summary=error_summary,
        )

    def _emit(self, event: Any) -> None:
        """Fire-and-forget event emission. Silently skips if bus is absent."""
        if self._bus is None:
            return
        try:
            import asyncio
            if asyncio.get_event_loop().is_running():
                asyncio.get_event_loop().create_task(self._bus.publish(event))
        except Exception:
            pass  # Events are optional — never fail execution because of them

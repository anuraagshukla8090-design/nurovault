"""
NeuronVault — Agent REST API
==============================
8 endpoints for the semi-autonomous workspace agent layer.

All endpoints are workspace-scoped (/workspaces/{workspace_id}/agent/...).

Endpoints:
    POST   /agent/sessions           — create an agent session
    POST   /agent/plan               — parse goal + create plan (no execution)
    GET    /agent/plans              — list plans (paginated, filterable by status)
    GET    /agent/plans/{plan_id}    — get a specific plan
    POST   /agent/plans/{plan_id}/approve  — approve a draft plan for execution
    POST   /agent/plans/{plan_id}/execute  — execute an approved plan
    POST   /agent/plans/{plan_id}/cancel   — cancel a draft/approved plan
    GET    /agent/tools              — list all registered tools (observability)

Design constraints:
    - plan endpoint never executes filesystem mutations.
    - execute endpoint requires APPROVED status (enforced by guard).
    - All responses include full step details for frontend transparency.
    - Infrastructure injected via FastAPI dependency on Container.
"""

from __future__ import annotations

from typing import Annotated
from uuid import UUID

from fastapi import APIRouter, Depends, HTTPException, Query
from sqlalchemy.ext.asyncio import AsyncSession

from neuronvault.api.dependencies import get_db_session
from neuronvault.core.exceptions import NotFoundError
from neuronvault.core.logging import get_logger
from neuronvault.domain.models.agent import AgentPlan, AgentResult, PlanStatus, StepStatus
from neuronvault.schemas.api.agent import (
    AgentApproveRequest,
    AgentCancelRequest,
    AgentReplanRequest,
    AgentPlanListResponse,
    AgentPlanRequest,
    AgentPlanResponse,
    AgentResultResponse,
    AgentSessionResponse,
    AgentStepSchema,
    AgentToolsResponse,
    AgentUndoListResponse,
    AgentUndoStepResponse,
    ParsedGoalSchema,
    ToolDefinitionSchema,
    UndoableStepSchema,
)

logger = get_logger(__name__)

router = APIRouter(
    prefix="/workspaces/{workspace_id}/agent",
    tags=["agent"],
)


# ── Container dependency ──────────────────────────────────────────────────────


def _get_agent(workspace_id: str):
    """FastAPI dependency: resolve WorkspaceAgent from DI container."""
    from neuronvault.core.container import Container
    return Container.instance().workspace_agent()


def _get_registry(workspace_id: str):
    """FastAPI dependency: resolve ToolRegistry from DI container."""
    from neuronvault.core.container import Container
    return Container.instance().tool_registry()


def _get_infra(workspace_id: str):
    """FastAPI dependency: resolve infrastructure singletons for tool execution."""
    from neuronvault.core.container import Container
    c = Container.instance()
    return {
        "analysis_pipeline": c.analysis_pipeline(),
        "retrieval_orchestrator": c.retrieval_orchestrator(),
        "file_repo": c.file_node_repo(),
        "memory_store": c.memory_store(),
    }


# ── Serialisation helpers ─────────────────────────────────────────────────────


def _plan_to_response(plan: AgentPlan) -> AgentPlanResponse:
    steps = []
    for s in sorted(plan.steps, key=lambda x: x.step_index):
        file_count = 0
        if s.result:
            file_count = s.result.affected_file_count
        steps.append(AgentStepSchema(
            step_id=s.step_id,
            step_index=s.step_index,
            tool_name=s.tool_call.tool_name,
            params=s.tool_call.params,
            description=s.tool_call.description,
            status=s.status,
            undo_id=s.undo_id,
            affected_file_count=file_count,
            error=s.error,
            started_at=s.started_at.isoformat() if s.started_at else None,
            completed_at=s.completed_at.isoformat() if s.completed_at else None,
        ))

    return AgentPlanResponse(
        plan_id=plan.plan_id,
        workspace_id=plan.workspace_id,
        goal=plan.parsed_goal.raw_goal,
        parsed_goal=ParsedGoalSchema(
            goal_type=plan.parsed_goal.goal_type,
            scope=plan.parsed_goal.scope,
            constraints=plan.parsed_goal.constraints,
            confidence=plan.parsed_goal.confidence,
        ),
        status=plan.status,
        rationale=plan.rationale,
        steps=steps,
        step_count=plan.step_count,
        estimated_file_count=plan.estimated_file_count,
        override_limit=plan.override_limit,
        agent_session_id=plan.agent_session_id,
        created_at=plan.created_at.isoformat(),
        approved_at=plan.approved_at.isoformat() if plan.approved_at else None,
        started_at=plan.started_at.isoformat() if plan.started_at else None,
        completed_at=plan.completed_at.isoformat() if plan.completed_at else None,
        cancelled_at=plan.cancelled_at.isoformat() if plan.cancelled_at else None,
        cancel_reason=plan.cancel_reason,
    )


def _result_to_response(result: AgentResult, plan: AgentPlan | None = None) -> AgentResultResponse:
    return AgentResultResponse(
        plan_id=result.plan_id,
        workspace_id=result.workspace_id,
        final_status=result.final_status,
        success=result.success,
        steps_completed=result.steps_completed,
        steps_failed=result.steps_failed,
        steps_skipped=result.steps_skipped,
        affected_file_count=result.affected_file_count,
        elapsed_ms=result.elapsed_ms,
        undo_ids=list(result.undo_ids),
        error_summary=result.error_summary,
        plan=_plan_to_response(plan) if plan else None,
    )


# ── Endpoints ─────────────────────────────────────────────────────────────────


@router.post(
    "/sessions",
    response_model=AgentSessionResponse,
    summary="Create a new agent session",
)
async def create_agent_session(
    workspace_id: str,
    session: AsyncSession = Depends(get_db_session),
    agent=Depends(_get_agent),
) -> AgentSessionResponse:
    """Create a new agent session for grouping related plans."""
    _validate_workspace_id(workspace_id)
    sid = await agent.create_session(session, workspace_id=workspace_id)
    return AgentSessionResponse(session_id=sid, workspace_id=workspace_id)


@router.post(
    "/plan",
    response_model=AgentPlanResponse,
    status_code=201,
    summary="Create an agent plan (no execution)",
)
async def create_agent_plan(
    workspace_id: str,
    body: AgentPlanRequest,
    session: AsyncSession = Depends(get_db_session),
    agent=Depends(_get_agent),
) -> AgentPlanResponse:
    """Parse a natural language goal and build a multi-step plan.

    This endpoint NEVER executes filesystem mutations.
    The returned plan is in DRAFT status and must be approved before execution.
    """
    _validate_workspace_id(workspace_id)
    logger.info(
        "agent_api.plan_requested",
        workspace_id=workspace_id,
        goal_len=len(body.goal),
    )
    plan = await agent.plan(
        session,
        workspace_id=workspace_id,
        goal=body.goal,
        agent_session_id=body.agent_session_id,
    )
    return _plan_to_response(plan)


@router.get(
    "/plans",
    response_model=AgentPlanListResponse,
    summary="List agent plans for a workspace",
)
async def list_agent_plans(
    workspace_id: str,
    status: Annotated[str | None, Query(description="Filter by status")] = None,
    limit: Annotated[int, Query(ge=1, le=100)] = 20,
    offset: Annotated[int, Query(ge=0)] = 0,
    session: AsyncSession = Depends(get_db_session),
    agent=Depends(_get_agent),
) -> AgentPlanListResponse:
    """List all agent plans for a workspace, paginated and optionally filtered by status."""
    _validate_workspace_id(workspace_id)
    plans = await agent.list_plans(
        session,
        workspace_id=workspace_id,
        status=status,
        limit=limit,
        offset=offset,
    )
    return AgentPlanListResponse(
        workspace_id=workspace_id,
        plans=[_plan_to_response(p) for p in plans],
        total=len(plans),
        offset=offset,
        limit=limit,
    )


@router.get(
    "/plans/{plan_id}",
    response_model=AgentPlanResponse,
    summary="Get a specific agent plan",
)
async def get_agent_plan(
    workspace_id: str,
    plan_id: str,
    session: AsyncSession = Depends(get_db_session),
    agent=Depends(_get_agent),
) -> AgentPlanResponse:
    """Retrieve a specific plan by ID."""
    _validate_workspace_id(workspace_id)
    try:
        plan = await agent.get_plan(session, plan_id=plan_id, workspace_id=workspace_id)
    except NotFoundError as e:
        raise HTTPException(status_code=404, detail=str(e))
    return _plan_to_response(plan)


@router.post(
    "/plans/{plan_id}/approve",
    response_model=AgentPlanResponse,
    summary="Approve a draft plan for execution",
)
async def approve_agent_plan(
    workspace_id: str,
    plan_id: str,
    body: AgentApproveRequest,
    session: AsyncSession = Depends(get_db_session),
    agent=Depends(_get_agent),
) -> AgentPlanResponse:
    """Mark a DRAFT plan as APPROVED.

    After this call, the plan can be executed via POST /plans/{id}/execute.
    Set override_limit=true to approve plans affecting more than 200 files.
    """
    _validate_workspace_id(workspace_id)
    try:
        plan = await agent.approve(
            session,
            plan_id=plan_id,
            workspace_id=workspace_id,
            override_limit=body.override_limit,
        )
    except NotFoundError as e:
        raise HTTPException(status_code=404, detail=str(e))
    except ValueError as e:
        raise HTTPException(status_code=409, detail=str(e))
    return _plan_to_response(plan)


@router.post(
    "/plans/{plan_id}/execute",
    response_model=AgentResultResponse,
    summary="Execute an approved plan",
)
async def execute_agent_plan(
    workspace_id: str,
    plan_id: str,
    session: AsyncSession = Depends(get_db_session),
    agent=Depends(_get_agent),
    infra: dict = Depends(_get_infra),
) -> AgentResultResponse:
    """Execute an APPROVED agent plan step by step.

    Requires the plan to be in APPROVED status (call /approve first).
    Returns a full execution result with per-step outcomes and all undo_ids.
    """
    _validate_workspace_id(workspace_id)
    from neuronvault.ai.runtime.agent_executor import AgentExecutorError

    try:
        result = await agent.execute(
            session,
            plan_id=plan_id,
            workspace_id=workspace_id,
            **infra,
        )
    except NotFoundError as e:
        raise HTTPException(status_code=404, detail=str(e))
    except AgentExecutorError as e:
        raise HTTPException(status_code=422, detail=str(e))

    # Reload plan for response
    try:
        plan = await agent.get_plan(session, plan_id=plan_id, workspace_id=workspace_id)
    except Exception:
        plan = None

    return _result_to_response(result, plan)


@router.post(
    "/plans/{plan_id}/cancel",
    response_model=AgentPlanResponse,
    summary="Cancel a draft or approved plan",
)
async def cancel_agent_plan(
    workspace_id: str,
    plan_id: str,
    body: AgentCancelRequest,
    session: AsyncSession = Depends(get_db_session),
    agent=Depends(_get_agent),
) -> AgentPlanResponse:
    """Cancel a DRAFT or APPROVED plan.

    If the plan is EXECUTING, cancellation is flagged — the executor
    will detect it before the next step. Already-completed steps
    remain individually undoable via their undo_ids.
    """
    _validate_workspace_id(workspace_id)
    try:
        plan = await agent.cancel(
            session,
            plan_id=plan_id,
            workspace_id=workspace_id,
            reason=body.reason,
        )
    except NotFoundError as e:
        raise HTTPException(status_code=404, detail=str(e))
    except ValueError as e:
        raise HTTPException(status_code=409, detail=str(e))
    return _plan_to_response(plan)


@router.get(
    "/tools",
    response_model=AgentToolsResponse,
    summary="List all registered agent tools",
)
async def list_agent_tools(
    workspace_id: str,
    registry=Depends(_get_registry),
) -> AgentToolsResponse:
    """Return all registered agent tools with their schemas.

    This endpoint is for observability and debugging — it shows exactly
    which tools the agent can call and what parameters they accept.
    """
    _validate_workspace_id(workspace_id)
    tools = [
        ToolDefinitionSchema(
            name=td.name,
            description=td.description,
            params_schema=td.params_schema,
            is_mutating=td.is_mutating,
            is_reversible=td.is_reversible,
        )
        for td in registry.all_definitions()
    ]
    return AgentToolsResponse(tools=tools, total=len(tools))


# ── Validation ───────────────────────────────────────────────────────────────────


@router.post(
    "/plans/{plan_id}/replan",
    response_model=AgentPlanResponse,
    status_code=201,
    summary="Cancel current plan and create a new one with an adjusted goal",
)
async def replan_agent_goal(
    workspace_id: str,
    plan_id: str,
    body: AgentReplanRequest,
    session: AsyncSession = Depends(get_db_session),
    agent=Depends(_get_agent),
) -> AgentPlanResponse:
    """Cancel the given plan and create a new DRAFT plan from the updated goal.

    Useful for refining a failed or cancelled plan without losing session context.
    The new plan is in DRAFT status and requires explicit approval before execution.
    """
    _validate_workspace_id(workspace_id)

    # 1. Fetch the existing plan to get session_id
    try:
        existing = await agent.get_plan(session, plan_id=plan_id, workspace_id=workspace_id)
    except NotFoundError as e:
        raise HTTPException(status_code=404, detail=str(e))

    agent_session_id = existing.agent_session_id

    # 2. Cancel the existing plan (best effort — it may already be terminal)
    try:
        await agent.cancel(
            session,
            plan_id=plan_id,
            workspace_id=workspace_id,
            reason="replan_requested",
        )
    except (NotFoundError, ValueError):
        pass  # Already terminal — continue

    # 3. Create new plan from updated goal
    logger.info(
        "agent_api.replan_requested",
        workspace_id=workspace_id,
        original_plan_id=plan_id,
        new_goal_len=len(body.updated_goal),
    )
    new_plan = await agent.plan(
        session,
        workspace_id=workspace_id,
        goal=body.updated_goal,
        agent_session_id=agent_session_id,
    )
    return _plan_to_response(new_plan)


@router.get(
    "/plans/{plan_id}/undo",
    response_model=AgentUndoListResponse,
    summary="List all undoable steps for a completed plan",
)
async def list_undoable_steps(
    workspace_id: str,
    plan_id: str,
    session: AsyncSession = Depends(get_db_session),
    agent=Depends(_get_agent),
) -> AgentUndoListResponse:
    """Return all steps with non-null undo_ids for the given plan.

    These are steps that successfully executed a reversible action.
    Each undo_id can be passed to POST /undo/{step_id} to reverse it.
    """
    _validate_workspace_id(workspace_id)
    try:
        plan = await agent.get_plan(session, plan_id=plan_id, workspace_id=workspace_id)
    except NotFoundError as e:
        raise HTTPException(status_code=404, detail=str(e))

    undoable = []
    for step in sorted(plan.steps, key=lambda s: s.step_index):
        if step.undo_id:
            file_count = step.result.affected_file_count if step.result else 0
            undoable.append(UndoableStepSchema(
                step_id=step.step_id,
                step_index=step.step_index,
                tool_name=step.tool_call.tool_name,
                description=step.tool_call.description,
                undo_id=step.undo_id,
                affected_file_count=file_count,
            ))

    return AgentUndoListResponse(
        plan_id=plan_id,
        workspace_id=workspace_id,
        undoable_steps=undoable,
        total=len(undoable),
    )


@router.post(
    "/plans/{plan_id}/undo/{step_id}",
    response_model=AgentUndoStepResponse,
    summary="Undo a single step from a completed plan",
)
async def undo_plan_step(
    workspace_id: str,
    plan_id: str,
    step_id: str,
    session: AsyncSession = Depends(get_db_session),
    agent=Depends(_get_agent),
) -> AgentUndoStepResponse:
    """Reverse a single executed step by its undo_id.

    Routes to the appropriate domain undo API based on the step's undo_id.
    Currently supports: rename session undo (undo_id prefix: 'rename:').
    Returns success/failure without mutating the plan record.
    """
    _validate_workspace_id(workspace_id)
    try:
        plan = await agent.get_plan(session, plan_id=plan_id, workspace_id=workspace_id)
    except NotFoundError as e:
        raise HTTPException(status_code=404, detail=str(e))

    # Find the step
    target_step = next((s for s in plan.steps if s.step_id == step_id), None)
    if not target_step:
        raise HTTPException(status_code=404, detail=f"Step {step_id!r} not found in plan {plan_id!r}")

    if not target_step.undo_id:
        raise HTTPException(status_code=409, detail="This step has no undo token (it was read-only or did not complete successfully).")

    undo_id = target_step.undo_id

    # ── Route undo by prefix ────────────────────────────────────────────
    # Currently only rename session undo is wired; future: organization undo, etc.
    try:
        if undo_id.startswith("rename:"):
            rename_record_id = undo_id.removeprefix("rename:")
            from neuronvault.core.container import Container
            rename_uc = Container.instance().rename_workflow_use_case()
            await rename_uc.undo(session, record_id=rename_record_id, workspace_id=workspace_id)
            message = f"Rename operation reversed ({rename_record_id[:8]}…)"
        else:
            # Unknown undo_id format — log and inform frontend
            logger.warning(
                "agent_api.undo_unknown_prefix",
                plan_id=plan_id,
                step_id=step_id,
                undo_id=undo_id,
            )
            return AgentUndoStepResponse(
                step_id=step_id,
                plan_id=plan_id,
                undo_id=undo_id,
                success=False,
                message=f"Undo not supported for token prefix: {undo_id.split(':')[0]!r}",
            )
    except Exception as exc:
        logger.error(
            "agent_api.undo_failed",
            plan_id=plan_id, step_id=step_id,
            undo_id=undo_id, error=str(exc),
        )
        raise HTTPException(status_code=500, detail=f"Undo failed: {exc}")

    return AgentUndoStepResponse(
        step_id=step_id,
        plan_id=plan_id,
        undo_id=undo_id,
        success=True,
        message=message,
    )


# ── Validation ────────────────────────────────────────────────────────────────


def _validate_workspace_id(workspace_id: str) -> None:
    try:
        UUID(workspace_id)
    except ValueError:
        raise HTTPException(status_code=422, detail=f"Invalid workspace_id: {workspace_id!r}")

"""
NeuronVault — Scheduler API Router
=====================================
REST endpoints for the Long-Running Agent Runtime (Phase 15).

All routes are workspace-scoped:
    /workspaces/{workspace_id}/scheduler/...

Prefix: /api/v1
Tag:    scheduler

Endpoints:
    POST   /jobs               — create scheduled job
    GET    /jobs               — list jobs (filter by status)
    GET    /jobs/{job_id}      — get job detail
    PUT    /jobs/{job_id}      — update job
    DELETE /jobs/{job_id}      — delete job
    POST   /jobs/{job_id}/pause   — pause job
    POST   /jobs/{job_id}/resume  — resume job
    POST   /jobs/{job_id}/trigger — manual trigger
    GET    /jobs/{job_id}/runs — list run history
    GET    /runs               — all recent runs for workspace
    POST   /rules              — create monitoring rule
    GET    /rules              — list rules
    DELETE /rules/{rule_id}    — delete rule
    GET    /suggestions        — list proactive suggestions
    POST   /suggestions/{id}/dismiss — dismiss suggestion
    POST   /suggestions/{id}/accept  — accept → create scheduled job
"""

from __future__ import annotations

from datetime import datetime, timezone
from typing import Annotated

from fastapi import APIRouter, Depends, HTTPException, status

from neuronvault.api.dependencies import (
    get_container,
    get_workspace_id,
)
from neuronvault.core.container import Container
from neuronvault.domain.models.scheduler import (
    MonitoringRule,
    ScheduledJob,
    ScheduleSpec,
    ScheduleType,
)
from neuronvault.schemas.api.scheduler import (
    CreateJobRequest,
    CreateRuleRequest,
    JobRunListResponse,
    JobRunResponse,
    MonitoringRuleListResponse,
    MonitoringRuleResponse,
    ProactiveSuggestionListResponse,
    ProactiveSuggestionResponse,
    ScheduleSpecSchema,
    ScheduledJobListResponse,
    ScheduledJobResponse,
    TriggerJobResponse,
    UpdateJobRequest,
)

router = APIRouter(
    prefix="/workspaces/{workspace_id}/scheduler",
    tags=["scheduler"],
)


# ── Helpers ───────────────────────────────────────────────────────────────────


def _job_to_response(job: ScheduledJob) -> ScheduledJobResponse:
    return ScheduledJobResponse(
        job_id=job.job_id,
        workspace_id=job.workspace_id,
        name=job.name,
        goal=job.goal,
        schedule=ScheduleSpecSchema(
            schedule_type=job.schedule.schedule_type.value,
            cron=job.schedule.cron,
            interval_seconds=job.schedule.interval_seconds,
            trigger_event=job.schedule.trigger_event,
            file_pattern=job.schedule.file_pattern,
            cooldown_seconds=job.schedule.cooldown_seconds,
        ),
        auto_execute=job.auto_execute,
        enabled=job.enabled,
        status=job.status.value,
        next_run_at=job.next_run_at.isoformat() if job.next_run_at else None,
        last_run_at=job.last_run_at.isoformat() if job.last_run_at else None,
        last_plan_id=job.last_plan_id,
        last_run_status=job.last_run_status.value if job.last_run_status else None,
        run_count=job.run_count,
        created_at=job.created_at.isoformat(),
        created_by=job.created_by,
        description=job.description,
    )


def _spec_from_request(req_sched: "CreateJobRequest.schedule | UpdateJobRequest.schedule") -> ScheduleSpec:  # type: ignore[name-defined]
    return ScheduleSpec(
        schedule_type=ScheduleType(req_sched.schedule_type),
        cron=req_sched.cron,
        interval_seconds=req_sched.interval_seconds,
        trigger_event=req_sched.trigger_event,
        file_pattern=req_sched.file_pattern,
        cooldown_seconds=req_sched.cooldown_seconds,
    )


# ── Scheduled Jobs ────────────────────────────────────────────────────────────


@router.post(
    "/jobs",
    response_model=ScheduledJobResponse,
    status_code=status.HTTP_201_CREATED,
    summary="Create a scheduled agent job",
)
async def create_job(
    workspace_id: Annotated[str, Depends(get_workspace_id)],
    body: CreateJobRequest,
    container: Annotated[Container, Depends(get_container)],
) -> ScheduledJobResponse:
    """Create a new scheduled agent job.

    The job is created with enabled=True and will fire per the given schedule.
    auto_execute defaults to False: the agent creates a DRAFT plan that requires
    user approval before anything executes.
    """
    try:
        job = ScheduledJob.create(
            workspace_id=workspace_id,
            name=body.name,
            goal=body.goal,
            schedule=_spec_from_request(body.schedule),
            auto_execute=body.auto_execute,
            description=body.description,
        )
        saved = await container.agent_scheduler.create_job(job, workspace_id)
        return _job_to_response(saved)
    except ValueError as exc:
        raise HTTPException(status_code=status.HTTP_422_UNPROCESSABLE_ENTITY, detail=str(exc))


@router.get(
    "/jobs",
    response_model=ScheduledJobListResponse,
    summary="List scheduled jobs for workspace",
)
async def list_jobs(
    workspace_id: Annotated[str, Depends(get_workspace_id)],
    container: Annotated[Container, Depends(get_container)],
    job_status: str | None = None,
    limit: int = 50,
    offset: int = 0,
) -> ScheduledJobListResponse:
    store = container.agent_job_store
    jobs = await store.list_jobs(workspace_id, status=job_status, limit=limit, offset=offset)
    return ScheduledJobListResponse(
        workspace_id=workspace_id,
        jobs=[_job_to_response(j) for j in jobs],
        total=len(jobs),
    )


@router.get(
    "/jobs/{job_id}",
    response_model=ScheduledJobResponse,
    summary="Get a scheduled job by ID",
)
async def get_job(
    workspace_id: Annotated[str, Depends(get_workspace_id)],
    job_id: str,
    container: Annotated[Container, Depends(get_container)],
) -> ScheduledJobResponse:
    job = await container.agent_job_store.get_job(job_id)
    if not job or job.workspace_id != workspace_id:
        raise HTTPException(status_code=404, detail="Job not found")
    return _job_to_response(job)


@router.put(
    "/jobs/{job_id}",
    response_model=ScheduledJobResponse,
    summary="Update a scheduled job",
)
async def update_job(
    workspace_id: Annotated[str, Depends(get_workspace_id)],
    job_id: str,
    body: UpdateJobRequest,
    container: Annotated[Container, Depends(get_container)],
) -> ScheduledJobResponse:
    job = await container.agent_job_store.get_job(job_id)
    if not job or job.workspace_id != workspace_id:
        raise HTTPException(status_code=404, detail="Job not found")

    if body.name is not None:
        job.name = body.name
    if body.goal is not None:
        job.goal = body.goal
    if body.auto_execute is not None:
        job.auto_execute = body.auto_execute
    if body.description is not None:
        job.description = body.description
    if body.schedule is not None:
        job.schedule = _spec_from_request(body.schedule)  # type: ignore[arg-type]
        # Recalculate next_run_at for cron/interval
        now = datetime.now(timezone.utc)
        if job.schedule.schedule_type == ScheduleType.CRON and job.schedule.cron:
            from neuronvault.infrastructure.scheduler.cron_parser import CronExpression
            job.next_run_at = CronExpression.parse(job.schedule.cron).next_occurrence(now)
        elif job.schedule.schedule_type == ScheduleType.INTERVAL and job.schedule.interval_seconds:
            from datetime import timedelta
            job.next_run_at = now + timedelta(seconds=job.schedule.interval_seconds)

    await container.agent_job_store.update_job(job)
    return _job_to_response(job)


@router.delete(
    "/jobs/{job_id}",
    status_code=status.HTTP_204_NO_CONTENT,
    summary="Delete (cancel) a scheduled job",
)
async def delete_job(
    workspace_id: Annotated[str, Depends(get_workspace_id)],
    job_id: str,
    container: Annotated[Container, Depends(get_container)],
) -> None:
    """Soft-delete: cancels the job but preserves all run history."""
    job = await container.agent_job_store.get_job(job_id)
    if not job or job.workspace_id != workspace_id:
        raise HTTPException(status_code=404, detail="Job not found")
    await container.agent_job_store.delete_job(job_id)


@router.post(
    "/jobs/{job_id}/pause",
    response_model=ScheduledJobResponse,
    summary="Pause a scheduled job",
)
async def pause_job(
    workspace_id: Annotated[str, Depends(get_workspace_id)],
    job_id: str,
    container: Annotated[Container, Depends(get_container)],
) -> ScheduledJobResponse:
    job = await container.agent_job_store.get_job(job_id)
    if not job or job.workspace_id != workspace_id:
        raise HTTPException(status_code=404, detail="Job not found")
    job.pause()
    await container.agent_job_store.update_job(job)
    return _job_to_response(job)


@router.post(
    "/jobs/{job_id}/resume",
    response_model=ScheduledJobResponse,
    summary="Resume a paused scheduled job",
)
async def resume_job(
    workspace_id: Annotated[str, Depends(get_workspace_id)],
    job_id: str,
    container: Annotated[Container, Depends(get_container)],
) -> ScheduledJobResponse:
    job = await container.agent_job_store.get_job(job_id)
    if not job or job.workspace_id != workspace_id:
        raise HTTPException(status_code=404, detail="Job not found")
    job.resume()
    # Recalculate next_run_at
    now = datetime.now(timezone.utc)
    if job.schedule.schedule_type == ScheduleType.CRON and job.schedule.cron:
        from neuronvault.infrastructure.scheduler.cron_parser import CronExpression
        job.next_run_at = CronExpression.parse(job.schedule.cron).next_occurrence(now)
    elif job.schedule.schedule_type == ScheduleType.INTERVAL and job.schedule.interval_seconds:
        from datetime import timedelta
        job.next_run_at = now + timedelta(seconds=job.schedule.interval_seconds)
    await container.agent_job_store.update_job(job)
    return _job_to_response(job)


@router.post(
    "/jobs/{job_id}/trigger",
    response_model=TriggerJobResponse,
    summary="Manually trigger a scheduled job now",
)
async def trigger_job(
    workspace_id: Annotated[str, Depends(get_workspace_id)],
    job_id: str,
    container: Annotated[Container, Depends(get_container)],
) -> TriggerJobResponse:
    try:
        run = await container.agent_scheduler.trigger_job_manually(job_id, workspace_id)
        return TriggerJobResponse(
            job_id=job_id,
            run_id=run.run_id,
            message="Job triggered. A draft plan will be created shortly.",
            plan_will_be_created=True,
        )
    except ValueError as exc:
        raise HTTPException(status_code=status.HTTP_422_UNPROCESSABLE_ENTITY, detail=str(exc))


# ── Job Runs ──────────────────────────────────────────────────────────────────


@router.get(
    "/jobs/{job_id}/runs",
    response_model=JobRunListResponse,
    summary="List run history for a job",
)
async def list_job_runs(
    workspace_id: Annotated[str, Depends(get_workspace_id)],
    job_id: str,
    container: Annotated[Container, Depends(get_container)],
    limit: int = 50,
    offset: int = 0,
) -> JobRunListResponse:
    runs = await container.agent_job_store.list_runs(
        job_id=job_id, workspace_id=workspace_id, limit=limit, offset=offset
    )
    return JobRunListResponse(
        job_id=job_id,
        runs=[_run_to_response(r) for r in runs],
        total=len(runs),
    )


@router.get(
    "/runs",
    response_model=JobRunListResponse,
    summary="List all recent runs across all jobs in workspace",
)
async def list_all_runs(
    workspace_id: Annotated[str, Depends(get_workspace_id)],
    container: Annotated[Container, Depends(get_container)],
    limit: int = 50,
) -> JobRunListResponse:
    runs = await container.agent_job_store.list_runs(workspace_id=workspace_id, limit=limit)
    return JobRunListResponse(
        job_id="",
        runs=[_run_to_response(r) for r in runs],
        total=len(runs),
    )


def _run_to_response(run: "JobRun") -> JobRunResponse:  # noqa: F821
    from neuronvault.domain.models.scheduler import JobRun
    assert isinstance(run, JobRun)
    return JobRunResponse(
        run_id=run.run_id,
        job_id=run.job_id,
        workspace_id=run.workspace_id,
        trigger_type=run.trigger_type,
        trigger_detail=run.trigger_detail,
        plan_id=run.plan_id,
        status=run.status.value,
        started_at=run.started_at.isoformat(),
        completed_at=run.completed_at.isoformat() if run.completed_at else None,
        error=run.error,
        undo_ids=run.undo_ids,
        affected_file_count=run.affected_file_count,
    )


# ── Monitoring Rules ──────────────────────────────────────────────────────────


@router.post(
    "/rules",
    response_model=MonitoringRuleResponse,
    status_code=status.HTTP_201_CREATED,
    summary="Create a workspace monitoring rule",
)
async def create_rule(
    workspace_id: Annotated[str, Depends(get_workspace_id)],
    body: CreateRuleRequest,
    container: Annotated[Container, Depends(get_container)],
) -> MonitoringRuleResponse:
    rule = MonitoringRule.create(
        workspace_id=workspace_id,
        name=body.name,
        condition_type=body.condition_type,
        condition_params=body.condition_params,
        action=body.action,
        action_params=body.action_params,
    )
    saved = await container.agent_job_store.create_rule(rule)
    return _rule_to_response(saved)


@router.get(
    "/rules",
    response_model=MonitoringRuleListResponse,
    summary="List monitoring rules for workspace",
)
async def list_rules(
    workspace_id: Annotated[str, Depends(get_workspace_id)],
    container: Annotated[Container, Depends(get_container)],
) -> MonitoringRuleListResponse:
    rules = await container.agent_job_store.list_rules(workspace_id)
    return MonitoringRuleListResponse(
        rules=[_rule_to_response(r) for r in rules],
        total=len(rules),
    )


@router.delete(
    "/rules/{rule_id}",
    status_code=status.HTTP_204_NO_CONTENT,
    summary="Delete a monitoring rule",
)
async def delete_rule(
    workspace_id: Annotated[str, Depends(get_workspace_id)],
    rule_id: str,
    container: Annotated[Container, Depends(get_container)],
) -> None:
    await container.agent_job_store.delete_rule(rule_id)


def _rule_to_response(rule: MonitoringRule) -> MonitoringRuleResponse:
    return MonitoringRuleResponse(
        rule_id=rule.rule_id,
        workspace_id=rule.workspace_id,
        name=rule.name,
        condition_type=rule.condition_type,
        condition_params=rule.condition_params,
        action=rule.action,
        action_params=rule.action_params,
        enabled=rule.enabled,
        last_checked_at=rule.last_checked_at.isoformat() if rule.last_checked_at else None,
        last_triggered_at=rule.last_triggered_at.isoformat() if rule.last_triggered_at else None,
        trigger_count=rule.trigger_count,
        created_at=rule.created_at.isoformat(),
    )


# ── Proactive Suggestions ─────────────────────────────────────────────────────


@router.get(
    "/suggestions",
    response_model=ProactiveSuggestionListResponse,
    summary="List proactive suggestions for workspace",
)
async def list_suggestions(
    workspace_id: Annotated[str, Depends(get_workspace_id)],
    container: Annotated[Container, Depends(get_container)],
    include_dismissed: bool = False,
    limit: int = 20,
) -> ProactiveSuggestionListResponse:
    suggestions = await container.agent_job_store.list_suggestions(
        workspace_id, include_dismissed=include_dismissed, limit=limit
    )
    return ProactiveSuggestionListResponse(
        suggestions=[_suggestion_to_response(s) for s in suggestions],
        total=len(suggestions),
    )


@router.post(
    "/suggestions/{suggestion_id}/dismiss",
    response_model=ProactiveSuggestionResponse,
    summary="Dismiss a proactive suggestion",
)
async def dismiss_suggestion(
    workspace_id: Annotated[str, Depends(get_workspace_id)],
    suggestion_id: str,
    container: Annotated[Container, Depends(get_container)],
) -> ProactiveSuggestionResponse:
    s = await container.agent_job_store.get_suggestion(suggestion_id)
    if not s or s.workspace_id != workspace_id:
        raise HTTPException(status_code=404, detail="Suggestion not found")
    s.dismiss()
    await container.agent_job_store.update_suggestion(s)
    return _suggestion_to_response(s)


@router.post(
    "/suggestions/{suggestion_id}/accept",
    response_model=ScheduledJobResponse,
    status_code=status.HTTP_201_CREATED,
    summary="Accept suggestion → create scheduled job",
)
async def accept_suggestion(
    workspace_id: Annotated[str, Depends(get_workspace_id)],
    suggestion_id: str,
    container: Annotated[Container, Depends(get_container)],
) -> ScheduledJobResponse:
    """Accept a proactive suggestion: marks it accepted and creates a manual-trigger job."""
    s = await container.agent_job_store.get_suggestion(suggestion_id)
    if not s or s.workspace_id != workspace_id:
        raise HTTPException(status_code=404, detail="Suggestion not found")

    s.accept()
    await container.agent_job_store.update_suggestion(s)

    # Create a once-type job from the suggestion's goal
    job = ScheduledJob.create(
        workspace_id=workspace_id,
        name=s.title,
        goal=s.goal,
        schedule=ScheduleSpec.once_spec(),
        auto_execute=False,
        description=f"Created from proactive suggestion: {s.description}",
        created_by="proactive",
    )
    from datetime import datetime, timezone, timedelta
    job.next_run_at = datetime.now(timezone.utc) + timedelta(seconds=5)  # fire soon
    saved = await container.agent_job_store.create_job(job)
    return _job_to_response(saved)


def _suggestion_to_response(s: "ProactiveSuggestion") -> ProactiveSuggestionResponse:  # noqa: F821
    from neuronvault.domain.models.scheduler import ProactiveSuggestion
    assert isinstance(s, ProactiveSuggestion)
    return ProactiveSuggestionResponse(
        suggestion_id=s.suggestion_id,
        workspace_id=s.workspace_id,
        title=s.title,
        description=s.description,
        goal=s.goal,
        suggestion_type=s.suggestion_type,
        confidence=s.confidence,
        dismissed=s.dismissed,
        accepted=s.accepted,
        evidence_file_count=s.evidence_file_count,
        evidence_size_mb=s.evidence_size_mb,
        evidence_detail=s.evidence_detail,
        created_at=s.created_at.isoformat(),
    )

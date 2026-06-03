"""
NeuronVault — Agent Scheduler
==============================
The core asyncio scheduler loop for the Long-Running Agent Runtime.

Design:
    - Same pattern as CognitionScheduler (debounce + asyncio.sleep)
    - Wakes every TICK_SECONDS (60s) to evaluate all active jobs
    - Fires due cron/interval jobs → creates DRAFT agent plan
    - auto_execute=True: auto-approve + execute if AgentSafetyGuard allows
    - auto_execute=False (default): plan stays DRAFT, WS notification sent
    - Event-driven jobs subscribed via EventBus (not polled)
    - Graceful shutdown: cancels background tasks, does NOT kill running plans

Safety invariants (enforced here, NOT assumed from callers):
    - active job limit: MAX_JOBS_PER_WORKSPACE (10)
    - auto_execute only fires if safety guard allows (file count < 200)
    - All DRAFT plans broadcast PlanReadyForApproval WS event
    - All runs create a JobRun record regardless of outcome
    - cancel_flag checked before each step via AgentExecutor
"""

from __future__ import annotations

import asyncio
import fnmatch
import time
from datetime import datetime, timezone
from typing import TYPE_CHECKING, Any

from neuronvault.core.logging import get_logger
from neuronvault.domain.events.scheduler_events import (
    JobCreated,
    JobRunCompleted,
    JobRunFailed,
    JobTriggered,
    PlanReadyForApproval,
)
from neuronvault.domain.models.scheduler import (
    JobRun,
    JobStatus,
    RunStatus,
    ScheduleType,
    ScheduledJob,
)
from neuronvault.infrastructure.scheduler.cron_parser import CronExpression
from neuronvault.infrastructure.scheduler.job_store import AgentJobStore

if TYPE_CHECKING:
    from neuronvault.ai.agents.workspace_agent import WorkspaceAgent
    from neuronvault.events.bus import EventBus
    from neuronvault.infrastructure.scheduler.monitoring_engine import MonitoringEngine
    from neuronvault.infrastructure.scheduler.proactive_engine import ProactiveEngine


logger = get_logger(__name__)

# How often the scheduler tick runs (seconds)
TICK_SECONDS = 60
# Max active jobs per workspace
MAX_JOBS_PER_WORKSPACE = 10


class AgentScheduler:
    """Asyncio-native agent scheduler.

    Evaluates all enabled ScheduledJobs on every TICK_SECONDS interval.
    For event-driven jobs, subscribes to the EventBus at startup.

    Lifecycle:
        start() → runs _tick_loop() as background asyncio task
        stop()  → cancels tick loop, waits for cleanup, unsubscribes events
    """

    def __init__(
        self,
        job_store: AgentJobStore,
        workspace_agent: "WorkspaceAgent",
        event_bus: "EventBus",
        monitoring_engine: "MonitoringEngine",
        proactive_engine: "ProactiveEngine",
        db_path: str,
    ) -> None:
        self._store = job_store
        self._agent = workspace_agent
        self._bus = event_bus
        self._monitoring = monitoring_engine
        self._proactive = proactive_engine
        self._db_path = db_path
        self._tick_task: asyncio.Task[None] | None = None
        self._running = False
        # Track in-flight auto-execute tasks per plan_id to avoid double-firing
        self._inflight: set[str] = set()
        # Cooldown tracker for event-driven jobs: job_id → last_fired_ts
        self._event_cooldowns: dict[str, float] = {}

    # ── Lifecycle ─────────────────────────────────────────────────────────────

    async def start(self) -> None:
        if self._running:
            return
        self._running = True
        self._tick_task = asyncio.create_task(
            self._tick_loop(), name="agent_scheduler_tick"
        )
        # Subscribe to file events for event-driven jobs
        self._bus.subscribe("file.created", self._on_file_event)
        self._bus.subscribe("file.modified", self._on_file_event)
        # Subscribe to cognition completion for monitoring/proactive
        self._bus.subscribe("workspace.cognition.completed", self._on_cognition_completed)
        logger.info("agent_scheduler.started", tick_seconds=TICK_SECONDS)

    async def stop(self) -> None:
        self._running = False
        if self._tick_task and not self._tick_task.done():
            self._tick_task.cancel()
            try:
                await self._tick_task
            except asyncio.CancelledError:
                pass
        logger.info("agent_scheduler.stopped")

    # ── Tick loop ─────────────────────────────────────────────────────────────

    async def _tick_loop(self) -> None:
        """Main scheduler loop — wakes every TICK_SECONDS."""
        while self._running:
            try:
                await self._tick()
            except Exception as exc:
                logger.error(
                    "agent_scheduler.tick_error",
                    error=str(exc),
                    exc_info=True,
                )
            await asyncio.sleep(TICK_SECONDS)

    async def _tick(self) -> None:
        """Single scheduler tick: evaluate all active jobs."""
        now = datetime.now(timezone.utc)
        jobs = await self._store.list_active_jobs_all_workspaces()
        if not jobs:
            return

        logger.debug("agent_scheduler.tick", active_jobs=len(jobs), ts=now.isoformat())

        for job in jobs:
            try:
                await self._evaluate_job(job, now)
            except Exception as exc:
                logger.error(
                    "agent_scheduler.job_eval_error",
                    job_id=job.job_id,
                    error=str(exc),
                    exc_info=True,
                )

        # Run monitoring rules evaluation
        try:
            await self._monitoring.evaluate_all(now)
        except Exception as exc:
            logger.error(
                "agent_scheduler.monitoring_error",
                error=str(exc),
                exc_info=True,
            )

    async def _evaluate_job(self, job: ScheduledJob, now: datetime) -> None:
        """Decide if this job should fire now."""
        sched = job.schedule

        if sched.schedule_type == ScheduleType.CRON:
            if not job.next_run_at:
                # Compute first occurrence and persist
                job.next_run_at = CronExpression.parse(sched.cron or "0 0 * * *").next_occurrence(now)
                await self._store.update_job(job)
                return
            if now >= job.next_run_at:
                trigger_detail = f"cron:{sched.cron}"
                await self._fire_job(job, "schedule", trigger_detail)
                # Schedule next occurrence
                job.next_run_at = CronExpression.parse(sched.cron or "0 0 * * *").next_occurrence(now)
                await self._store.update_job(job)

        elif sched.schedule_type == ScheduleType.INTERVAL:
            interval = sched.interval_seconds or 86400
            if not job.next_run_at:
                from datetime import timedelta
                job.next_run_at = now + timedelta(seconds=interval)
                await self._store.update_job(job)
                return
            if now >= job.next_run_at:
                from datetime import timedelta
                trigger_detail = f"interval:{interval}s"
                await self._fire_job(job, "schedule", trigger_detail)
                job.next_run_at = now + timedelta(seconds=interval)
                await self._store.update_job(job)

        elif sched.schedule_type == ScheduleType.ONCE:
            if job.next_run_at and now >= job.next_run_at:
                await self._fire_job(job, "schedule", "once")
                job.complete()
                await self._store.update_job(job)

        # EVENT_DRIVEN: handled by _on_file_event, not polled

    # ── Event-driven triggers ─────────────────────────────────────────────────

    async def _on_file_event(self, event: Any) -> None:
        """Handle file.created / file.modified events for event-driven jobs."""
        if not self._running:
            return

        workspace_id = getattr(event, "workspace_id", None) or (
            event.get("workspace_id") if isinstance(event, dict) else None
        )
        file_path = getattr(event, "file_path", None) or (
            event.get("file_path") if isinstance(event, dict) else ""
        ) or ""
        event_topic = getattr(event, "topic", "file.created")

        if not workspace_id:
            return

        jobs = await self._store.list_active_jobs_all_workspaces()
        for job in jobs:
            if job.workspace_id != workspace_id:
                continue
            sched = job.schedule
            if sched.schedule_type != ScheduleType.EVENT_DRIVEN:
                continue
            if sched.trigger_event and sched.trigger_event != event_topic:
                continue
            # Apply file_pattern filter
            if sched.file_pattern:
                import os
                fname = os.path.basename(file_path)
                if not fnmatch.fnmatch(fname, sched.file_pattern):
                    continue
            # Enforce cooldown
            last_fired = self._event_cooldowns.get(job.job_id, 0.0)
            cooldown = sched.cooldown_seconds
            if time.monotonic() - last_fired < cooldown:
                logger.debug(
                    "agent_scheduler.event_cooldown",
                    job_id=job.job_id,
                    remaining=cooldown - (time.monotonic() - last_fired),
                )
                continue

            self._event_cooldowns[job.job_id] = time.monotonic()
            trigger_detail = f"{event_topic}:{sched.file_pattern or '*'}"
            asyncio.create_task(
                self._fire_job(job, "event", trigger_detail),
                name=f"agent_scheduler_event_fire_{job.job_id[:8]}",
            )

    async def _on_cognition_completed(self, event: Any) -> None:
        """Run proactive engine after each cognition cycle."""
        workspace_id = getattr(event, "workspace_id", None)
        if workspace_id:
            try:
                await self._proactive.run_for_workspace(workspace_id)
            except Exception as exc:
                logger.error(
                    "agent_scheduler.proactive_error",
                    workspace_id=workspace_id,
                    error=str(exc),
                )

    # ── Job firing ────────────────────────────────────────────────────────────

    async def _fire_job(
        self, job: ScheduledJob, trigger_type: str, trigger_detail: str
    ) -> None:
        """Core firing logic:

        1. Create JobRun record (PENDING_APPROVAL)
        2. Emit JobTriggered WS event
        3. Create DRAFT agent plan
        4. If auto_execute=False → emit PlanReadyForApproval, done
        5. If auto_execute=True → run safety check → approve + execute
        """
        logger.info(
            "agent_scheduler.job_firing",
            job_id=job.job_id,
            job_name=job.name,
            trigger_type=trigger_type,
            auto_execute=job.auto_execute,
        )

        # Create run record
        run = JobRun.create(
            job_id=job.job_id,
            workspace_id=job.workspace_id,
            trigger_type=trigger_type,
            trigger_detail=trigger_detail,
        )
        await self._store.create_run(run)

        # Emit triggered event
        await self._bus.emit(JobTriggered(
            workspace_id=job.workspace_id,
            job_id=job.job_id,
            run_id=run.run_id,
            job_name=job.name,
            trigger_type=trigger_type,
            trigger_detail=trigger_detail,
        ))

        # Create agent plan (always DRAFT)
        try:
            from neuronvault.infrastructure.database.engine import get_session
            async with get_session() as session:
                plan = await self._agent.plan(
                    session,
                    workspace_id=job.workspace_id,
                    goal=job.goal,
                    agent_session_id=None,
                )
        except Exception as exc:
            logger.error(
                "agent_scheduler.plan_failed",
                job_id=job.job_id,
                error=str(exc),
            )
            run.fail(str(exc))
            await self._store.update_run(run)
            job.record_run(run.run_id, RunStatus.FAILED)
            await self._store.update_job(job)
            await self._bus.emit(JobRunFailed(
                workspace_id=job.workspace_id,
                job_id=job.job_id,
                run_id=run.run_id,
                job_name=job.name,
                error=str(exc),
                trigger_type=trigger_type,
            ))
            return

        run.plan_id = plan.plan_id
        await self._store.update_run(run)
        job.record_run(plan.plan_id, RunStatus.PENDING_APPROVAL)
        await self._store.update_job(job)

        if not job.auto_execute:
            # Default path: notify user, wait for manual approval in AgentView
            run.status = RunStatus.PENDING_APPROVAL
            await self._store.update_run(run)
            await self._bus.emit(PlanReadyForApproval(
                workspace_id=job.workspace_id,
                job_id=job.job_id,
                job_name=job.name,
                run_id=run.run_id,
                plan_id=plan.plan_id,
                goal=job.goal,
                step_count=plan.step_count,
                estimated_file_count=plan.estimated_file_count,
            ))
            logger.info(
                "agent_scheduler.plan_ready_for_approval",
                job_id=job.job_id,
                plan_id=plan.plan_id,
            )
            return

        # auto_execute=True path — safety check before proceeding
        if plan.estimated_file_count > 200:
            logger.warning(
                "agent_scheduler.auto_execute_blocked_by_guard",
                job_id=job.job_id,
                plan_id=plan.plan_id,
                estimated_file_count=plan.estimated_file_count,
            )
            run.skip(
                f"auto_execute blocked: estimated_file_count={plan.estimated_file_count} > 200"
            )
            await self._store.update_run(run)
            # Still notify so user can manually approve the DRAFT
            await self._bus.emit(PlanReadyForApproval(
                workspace_id=job.workspace_id,
                job_id=job.job_id,
                job_name=job.name,
                run_id=run.run_id,
                plan_id=plan.plan_id,
                goal=job.goal,
                step_count=plan.step_count,
                estimated_file_count=plan.estimated_file_count,
            ))
            return

        # Execute the plan
        t0 = time.monotonic()
        run.status = RunStatus.EXECUTING
        await self._store.update_run(run)

        try:
            from neuronvault.infrastructure.database.engine import get_session
            async with get_session() as session:
                # Approve
                await self._agent.approve(
                    session,
                    plan_id=plan.plan_id,
                    workspace_id=job.workspace_id,
                )
                # Execute
                result = await self._agent.execute(
                    session,
                    plan_id=plan.plan_id,
                    workspace_id=job.workspace_id,
                )

            elapsed_ms = (time.monotonic() - t0) * 1000
            run.complete(
                undo_ids=list(result.undo_ids),
                affected_file_count=result.affected_file_count,
            )
            await self._store.update_run(run)
            job.record_run(plan.plan_id, RunStatus.COMPLETED)
            await self._store.update_job(job)

            await self._bus.emit(JobRunCompleted(
                workspace_id=job.workspace_id,
                job_id=job.job_id,
                run_id=run.run_id,
                job_name=job.name,
                status="completed",
                affected_file_count=result.affected_file_count,
                undo_ids=list(result.undo_ids),
                elapsed_ms=elapsed_ms,
            ))
            logger.info(
                "agent_scheduler.job_completed",
                job_id=job.job_id,
                plan_id=plan.plan_id,
                elapsed_ms=round(elapsed_ms, 1),
            )

        except Exception as exc:
            elapsed_ms = (time.monotonic() - t0) * 1000
            logger.error(
                "agent_scheduler.auto_execute_failed",
                job_id=job.job_id,
                plan_id=plan.plan_id,
                error=str(exc),
                exc_info=True,
            )
            run.fail(str(exc))
            await self._store.update_run(run)
            job.record_run(plan.plan_id, RunStatus.FAILED)
            await self._store.update_job(job)
            await self._bus.emit(JobRunFailed(
                workspace_id=job.workspace_id,
                job_id=job.job_id,
                run_id=run.run_id,
                job_name=job.name,
                error=str(exc),
                trigger_type=trigger_type,
            ))

    # ── Public API ────────────────────────────────────────────────────────────

    async def create_job(
        self, job: ScheduledJob, workspace_id: str
    ) -> ScheduledJob:
        """Persist a new job and compute its first next_run_at."""
        # Enforce per-workspace job limit
        count = await self._store.count_active_jobs(workspace_id)
        if count >= MAX_JOBS_PER_WORKSPACE:
            raise ValueError(
                f"Workspace {workspace_id!r} has reached the maximum of "
                f"{MAX_JOBS_PER_WORKSPACE} active scheduled jobs."
            )

        # Pre-compute next_run_at for cron and interval jobs
        now = datetime.now(timezone.utc)
        sched = job.schedule
        if sched.schedule_type == ScheduleType.CRON and sched.cron:
            job.next_run_at = CronExpression.parse(sched.cron).next_occurrence(now)
        elif sched.schedule_type == ScheduleType.INTERVAL and sched.interval_seconds:
            from datetime import timedelta
            job.next_run_at = now + timedelta(seconds=sched.interval_seconds)

        saved = await self._store.create_job(job)
        await self._bus.emit(JobCreated(
            workspace_id=job.workspace_id,
            job_id=job.job_id,
            name=job.name,
            schedule_type=job.schedule.schedule_type.value,
            goal=job.goal,
            auto_execute=job.auto_execute,
        ))
        return saved

    async def trigger_job_manually(self, job_id: str, workspace_id: str) -> JobRun:
        """Manually trigger a job now (regardless of schedule)."""
        job = await self._store.get_job(job_id)
        if not job or job.workspace_id != workspace_id:
            raise ValueError(f"Job {job_id!r} not found")
        if not job.is_active:
            raise ValueError(f"Job {job_id!r} is not active (status={job.status})")

        asyncio.create_task(
            self._fire_job(job, "manual", "manual_trigger"),
            name=f"agent_scheduler_manual_{job_id[:8]}",
        )
        # Return a placeholder run — the real run is created inside _fire_job
        return JobRun.create(
            job_id=job_id,
            workspace_id=workspace_id,
            trigger_type="manual",
            trigger_detail="manual_trigger",
        )

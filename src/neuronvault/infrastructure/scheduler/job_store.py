"""
NeuronVault — Agent Job Store
==============================
SQLite-backed repository for ScheduledJob, JobRun, MonitoringRule,
and ProactiveSuggestion domain models.

Uses raw SQLite via aiosqlite (same engine as the rest of the platform).
Tables are created by Alembic migration 20260603_scheduler_tables.

Pattern: async repository with synchronous row ↔ domain model mapping.
No SQLAlchemy ORM — uses raw SQL for simplicity and full control.
"""

from __future__ import annotations

import json
import logging
from datetime import datetime, timezone
from typing import Any

import aiosqlite

from neuronvault.domain.models.scheduler import (
    JobRun,
    JobStatus,
    MonitoringRule,
    ProactiveSuggestion,
    RunStatus,
    ScheduleSpec,
    ScheduledJob,
)

logger = logging.getLogger(__name__)

_ISO = "%Y-%m-%dT%H:%M:%S.%f+00:00"


def _parse_dt(s: str | None) -> datetime | None:
    if not s:
        return None
    try:
        return datetime.fromisoformat(s)
    except ValueError:
        return None


def _fmt_dt(dt: datetime | None) -> str | None:
    if dt is None:
        return None
    if dt.tzinfo is None:
        dt = dt.replace(tzinfo=timezone.utc)
    return dt.isoformat()


# ── Scheduled Job repository ──────────────────────────────────────────────────


def _row_to_job(row: dict[str, Any]) -> ScheduledJob:
    schedule_data = json.loads(row["schedule_json"])
    return ScheduledJob(
        job_id=row["job_id"],
        workspace_id=row["workspace_id"],
        name=row["name"],
        goal=row["goal"],
        schedule=ScheduleSpec.from_dict(schedule_data),
        auto_execute=bool(row["auto_execute"]),
        enabled=bool(row["enabled"]),
        status=JobStatus(row["status"]),
        next_run_at=_parse_dt(row.get("next_run_at")),
        last_run_at=_parse_dt(row.get("last_run_at")),
        last_plan_id=row.get("last_plan_id"),
        last_run_status=RunStatus(row["last_run_status"]) if row.get("last_run_status") else None,
        run_count=row.get("run_count", 0),
        created_at=_parse_dt(row["created_at"]) or datetime.now(timezone.utc),
        created_by=row.get("created_by", "user"),
        description=row.get("description", ""),
    )


class AgentJobStore:
    """SQLite-backed repository for all scheduler domain models."""

    def __init__(self, db_path: str) -> None:
        self._db_path = db_path

    # ── ScheduledJob ──────────────────────────────────────────────────────────

    async def create_job(self, job: ScheduledJob) -> ScheduledJob:
        async with aiosqlite.connect(self._db_path) as db:
            await db.execute(
                """INSERT INTO scheduled_jobs (
                    job_id, workspace_id, name, goal, schedule_json,
                    auto_execute, enabled, status, next_run_at, last_run_at,
                    last_plan_id, last_run_status, run_count, created_at,
                    created_by, description
                ) VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?)""",
                (
                    job.job_id, job.workspace_id, job.name, job.goal,
                    job.schedule_to_json(),
                    int(job.auto_execute), int(job.enabled),
                    job.status.value,
                    _fmt_dt(job.next_run_at), _fmt_dt(job.last_run_at),
                    job.last_plan_id,
                    job.last_run_status.value if job.last_run_status else None,
                    job.run_count,
                    _fmt_dt(job.created_at), job.created_by, job.description,
                ),
            )
            await db.commit()
        return job

    async def get_job(self, job_id: str) -> ScheduledJob | None:
        async with aiosqlite.connect(self._db_path) as db:
            db.row_factory = aiosqlite.Row
            async with db.execute(
                "SELECT * FROM scheduled_jobs WHERE job_id = ?", (job_id,)
            ) as cursor:
                row = await cursor.fetchone()
                if row is None:
                    return None
                return _row_to_job(dict(row))

    async def list_jobs(
        self,
        workspace_id: str,
        status: str | None = None,
        limit: int = 50,
        offset: int = 0,
    ) -> list[ScheduledJob]:
        sql = "SELECT * FROM scheduled_jobs WHERE workspace_id = ?"
        params: list[Any] = [workspace_id]
        if status:
            sql += " AND status = ?"
            params.append(status)
        sql += " ORDER BY created_at DESC LIMIT ? OFFSET ?"
        params.extend([limit, offset])

        async with aiosqlite.connect(self._db_path) as db:
            db.row_factory = aiosqlite.Row
            async with db.execute(sql, params) as cursor:
                rows = await cursor.fetchall()
                return [_row_to_job(dict(r)) for r in rows]

    async def list_active_jobs_all_workspaces(self) -> list[ScheduledJob]:
        """Load all enabled=True jobs for the scheduler tick."""
        async with aiosqlite.connect(self._db_path) as db:
            db.row_factory = aiosqlite.Row
            async with db.execute(
                "SELECT * FROM scheduled_jobs WHERE enabled = 1 AND status = 'active'"
            ) as cursor:
                rows = await cursor.fetchall()
                return [_row_to_job(dict(r)) for r in rows]

    async def update_job(self, job: ScheduledJob) -> None:
        async with aiosqlite.connect(self._db_path) as db:
            await db.execute(
                """UPDATE scheduled_jobs SET
                    name=?, goal=?, schedule_json=?, auto_execute=?, enabled=?,
                    status=?, next_run_at=?, last_run_at=?, last_plan_id=?,
                    last_run_status=?, run_count=?, description=?
                WHERE job_id=?""",
                (
                    job.name, job.goal, job.schedule_to_json(),
                    int(job.auto_execute), int(job.enabled),
                    job.status.value,
                    _fmt_dt(job.next_run_at), _fmt_dt(job.last_run_at),
                    job.last_plan_id,
                    job.last_run_status.value if job.last_run_status else None,
                    job.run_count, job.description,
                    job.job_id,
                ),
            )
            await db.commit()

    async def delete_job(self, job_id: str) -> None:
        """Cancel + soft-delete: preserves run history."""
        async with aiosqlite.connect(self._db_path) as db:
            await db.execute(
                "UPDATE scheduled_jobs SET status='cancelled', enabled=0 WHERE job_id=?",
                (job_id,),
            )
            await db.commit()

    async def count_active_jobs(self, workspace_id: str) -> int:
        async with aiosqlite.connect(self._db_path) as db:
            async with db.execute(
                "SELECT COUNT(*) FROM scheduled_jobs WHERE workspace_id=? AND status='active'",
                (workspace_id,),
            ) as cursor:
                row = await cursor.fetchone()
                return int(row[0]) if row else 0

    # ── JobRun ────────────────────────────────────────────────────────────────

    async def create_run(self, run: JobRun) -> JobRun:
        async with aiosqlite.connect(self._db_path) as db:
            await db.execute(
                """INSERT INTO job_runs (
                    run_id, job_id, workspace_id, trigger_type, trigger_detail,
                    plan_id, status, started_at, completed_at, error,
                    undo_ids, affected_file_count
                ) VALUES (?,?,?,?,?,?,?,?,?,?,?,?)""",
                (
                    run.run_id, run.job_id, run.workspace_id,
                    run.trigger_type, run.trigger_detail,
                    run.plan_id, run.status.value,
                    _fmt_dt(run.started_at), _fmt_dt(run.completed_at),
                    run.error, run.undo_ids_json(), run.affected_file_count,
                ),
            )
            await db.commit()
        return run

    async def update_run(self, run: JobRun) -> None:
        async with aiosqlite.connect(self._db_path) as db:
            await db.execute(
                """UPDATE job_runs SET
                    plan_id=?, status=?, completed_at=?, error=?,
                    undo_ids=?, affected_file_count=?
                WHERE run_id=?""",
                (
                    run.plan_id, run.status.value,
                    _fmt_dt(run.completed_at), run.error,
                    run.undo_ids_json(), run.affected_file_count,
                    run.run_id,
                ),
            )
            await db.commit()

    async def list_runs(
        self,
        job_id: str | None = None,
        workspace_id: str | None = None,
        limit: int = 50,
        offset: int = 0,
    ) -> list[JobRun]:
        sql = "SELECT * FROM job_runs WHERE 1=1"
        params: list[Any] = []
        if job_id:
            sql += " AND job_id=?"
            params.append(job_id)
        if workspace_id:
            sql += " AND workspace_id=?"
            params.append(workspace_id)
        sql += " ORDER BY started_at DESC LIMIT ? OFFSET ?"
        params.extend([limit, offset])

        async with aiosqlite.connect(self._db_path) as db:
            db.row_factory = aiosqlite.Row
            async with db.execute(sql, params) as cursor:
                rows = await cursor.fetchall()
                return [self._row_to_run(dict(r)) for r in rows]

    @staticmethod
    def _row_to_run(row: dict[str, Any]) -> JobRun:
        return JobRun(
            run_id=row["run_id"],
            job_id=row["job_id"],
            workspace_id=row["workspace_id"],
            trigger_type=row["trigger_type"],
            trigger_detail=row.get("trigger_detail", ""),
            plan_id=row.get("plan_id"),
            status=RunStatus(row["status"]),
            started_at=_parse_dt(row["started_at"]) or datetime.now(timezone.utc),
            completed_at=_parse_dt(row.get("completed_at")),
            error=row.get("error"),
            undo_ids=json.loads(row.get("undo_ids") or "[]"),
            affected_file_count=row.get("affected_file_count", 0),
        )

    # ── MonitoringRule ────────────────────────────────────────────────────────

    async def create_rule(self, rule: MonitoringRule) -> MonitoringRule:
        async with aiosqlite.connect(self._db_path) as db:
            await db.execute(
                """INSERT INTO monitoring_rules (
                    rule_id, workspace_id, name, condition_type,
                    condition_params, action, action_params, enabled,
                    last_checked_at, last_triggered_at, trigger_count, created_at
                ) VALUES (?,?,?,?,?,?,?,?,?,?,?,?)""",
                (
                    rule.rule_id, rule.workspace_id, rule.name,
                    rule.condition_type,
                    json.dumps(rule.condition_params),
                    rule.action,
                    json.dumps(rule.action_params),
                    int(rule.enabled),
                    _fmt_dt(rule.last_checked_at),
                    _fmt_dt(rule.last_triggered_at),
                    rule.trigger_count,
                    _fmt_dt(rule.created_at),
                ),
            )
            await db.commit()
        return rule

    async def list_rules(self, workspace_id: str) -> list[MonitoringRule]:
        async with aiosqlite.connect(self._db_path) as db:
            db.row_factory = aiosqlite.Row
            async with db.execute(
                "SELECT * FROM monitoring_rules WHERE workspace_id=? ORDER BY created_at DESC",
                (workspace_id,),
            ) as cursor:
                rows = await cursor.fetchall()
                return [self._row_to_rule(dict(r)) for r in rows]

    async def list_active_rules_all_workspaces(self) -> list[MonitoringRule]:
        async with aiosqlite.connect(self._db_path) as db:
            db.row_factory = aiosqlite.Row
            async with db.execute(
                "SELECT * FROM monitoring_rules WHERE enabled = 1"
            ) as cursor:
                rows = await cursor.fetchall()
                return [self._row_to_rule(dict(r)) for r in rows]

    async def update_rule(self, rule: MonitoringRule) -> None:
        async with aiosqlite.connect(self._db_path) as db:
            await db.execute(
                """UPDATE monitoring_rules SET
                    enabled=?, last_checked_at=?, last_triggered_at=?, trigger_count=?
                WHERE rule_id=?""",
                (
                    int(rule.enabled),
                    _fmt_dt(rule.last_checked_at),
                    _fmt_dt(rule.last_triggered_at),
                    rule.trigger_count,
                    rule.rule_id,
                ),
            )
            await db.commit()

    async def delete_rule(self, rule_id: str) -> None:
        async with aiosqlite.connect(self._db_path) as db:
            await db.execute("DELETE FROM monitoring_rules WHERE rule_id=?", (rule_id,))
            await db.commit()

    @staticmethod
    def _row_to_rule(row: dict[str, Any]) -> MonitoringRule:
        return MonitoringRule(
            rule_id=row["rule_id"],
            workspace_id=row["workspace_id"],
            name=row["name"],
            condition_type=row["condition_type"],
            condition_params=json.loads(row.get("condition_params") or "{}"),
            action=row["action"],
            action_params=json.loads(row.get("action_params") or "{}"),
            enabled=bool(row.get("enabled", 1)),
            last_checked_at=_parse_dt(row.get("last_checked_at")),
            last_triggered_at=_parse_dt(row.get("last_triggered_at")),
            trigger_count=row.get("trigger_count", 0),
            created_at=_parse_dt(row["created_at"]) or datetime.now(timezone.utc),
        )

    # ── ProactiveSuggestion ───────────────────────────────────────────────────

    async def create_suggestion(self, s: ProactiveSuggestion) -> ProactiveSuggestion:
        async with aiosqlite.connect(self._db_path) as db:
            await db.execute(
                """INSERT INTO proactive_suggestions (
                    suggestion_id, workspace_id, title, description, goal,
                    suggestion_type, confidence, dismissed, accepted,
                    evidence_file_count, evidence_size_mb, evidence_detail, created_at
                ) VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?)""",
                (
                    s.suggestion_id, s.workspace_id, s.title, s.description,
                    s.goal, s.suggestion_type, s.confidence,
                    int(s.dismissed), int(s.accepted),
                    s.evidence_file_count, s.evidence_size_mb, s.evidence_detail,
                    _fmt_dt(s.created_at),
                ),
            )
            await db.commit()
        return s

    async def list_suggestions(
        self,
        workspace_id: str,
        include_dismissed: bool = False,
        limit: int = 20,
    ) -> list[ProactiveSuggestion]:
        sql = "SELECT * FROM proactive_suggestions WHERE workspace_id=?"
        params: list[Any] = [workspace_id]
        if not include_dismissed:
            sql += " AND dismissed=0"
        sql += " ORDER BY created_at DESC LIMIT ?"
        params.append(limit)

        async with aiosqlite.connect(self._db_path) as db:
            db.row_factory = aiosqlite.Row
            async with db.execute(sql, params) as cursor:
                rows = await cursor.fetchall()
                return [self._row_to_suggestion(dict(r)) for r in rows]

    async def update_suggestion(self, s: ProactiveSuggestion) -> None:
        async with aiosqlite.connect(self._db_path) as db:
            await db.execute(
                "UPDATE proactive_suggestions SET dismissed=?, accepted=? WHERE suggestion_id=?",
                (int(s.dismissed), int(s.accepted), s.suggestion_id),
            )
            await db.commit()

    async def get_suggestion(self, suggestion_id: str) -> ProactiveSuggestion | None:
        async with aiosqlite.connect(self._db_path) as db:
            db.row_factory = aiosqlite.Row
            async with db.execute(
                "SELECT * FROM proactive_suggestions WHERE suggestion_id=?",
                (suggestion_id,),
            ) as cursor:
                row = await cursor.fetchone()
                if row is None:
                    return None
                return self._row_to_suggestion(dict(row))

    @staticmethod
    def _row_to_suggestion(row: dict[str, Any]) -> ProactiveSuggestion:
        return ProactiveSuggestion(
            suggestion_id=row["suggestion_id"],
            workspace_id=row["workspace_id"],
            title=row["title"],
            description=row["description"],
            goal=row["goal"],
            suggestion_type=row["suggestion_type"],
            confidence=row.get("confidence", 0.7),
            dismissed=bool(row.get("dismissed", 0)),
            accepted=bool(row.get("accepted", 0)),
            created_at=_parse_dt(row["created_at"]) or datetime.now(timezone.utc),
            evidence_file_count=row.get("evidence_file_count", 0),
            evidence_size_mb=row.get("evidence_size_mb", 0.0),
            evidence_detail=row.get("evidence_detail", ""),
        )

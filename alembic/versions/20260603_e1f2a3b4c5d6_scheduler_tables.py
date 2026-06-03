"""scheduler_tables

Revision ID: e1f2a3b4c5d6
Revises: d2e3f4a5b6c7
Create Date: 2026-06-03 16:00:00.000000

Adds 4 tables for Phase 15 Long-Running Agent Runtime:
    scheduled_jobs, job_runs, monitoring_rules, proactive_suggestions
"""

from __future__ import annotations

from alembic import op


revision: str = "e1f2a3b4c5d6"
down_revision: str | None = "d2e3f4a5b6c7"
branch_labels: str | tuple[str, ...] | None = None
depends_on: str | tuple[str, ...] | None = None


def upgrade() -> None:
    op.execute("""
        CREATE TABLE IF NOT EXISTS scheduled_jobs (
            job_id          TEXT PRIMARY KEY,
            workspace_id    TEXT NOT NULL,
            name            TEXT NOT NULL,
            goal            TEXT NOT NULL,
            schedule_json   TEXT NOT NULL,
            auto_execute    INTEGER NOT NULL DEFAULT 0,
            enabled         INTEGER NOT NULL DEFAULT 1,
            status          TEXT NOT NULL DEFAULT 'active',
            next_run_at     TEXT,
            last_run_at     TEXT,
            last_plan_id    TEXT,
            last_run_status TEXT,
            run_count       INTEGER NOT NULL DEFAULT 0,
            created_at      TEXT NOT NULL,
            created_by      TEXT NOT NULL DEFAULT 'user',
            description     TEXT NOT NULL DEFAULT ''
        )
    """)
    op.execute("CREATE INDEX IF NOT EXISTS idx_scheduled_jobs_workspace ON scheduled_jobs (workspace_id)")
    op.execute("CREATE INDEX IF NOT EXISTS idx_scheduled_jobs_status ON scheduled_jobs (status, enabled)")

    op.execute("""
        CREATE TABLE IF NOT EXISTS job_runs (
            run_id              TEXT PRIMARY KEY,
            job_id              TEXT NOT NULL,
            workspace_id        TEXT NOT NULL,
            trigger_type        TEXT NOT NULL,
            trigger_detail      TEXT,
            plan_id             TEXT,
            status              TEXT NOT NULL DEFAULT 'pending_approval',
            started_at          TEXT NOT NULL,
            completed_at        TEXT,
            error               TEXT,
            undo_ids            TEXT NOT NULL DEFAULT '[]',
            affected_file_count INTEGER NOT NULL DEFAULT 0
        )
    """)
    op.execute("CREATE INDEX IF NOT EXISTS idx_job_runs_job_id ON job_runs (job_id)")
    op.execute("CREATE INDEX IF NOT EXISTS idx_job_runs_workspace ON job_runs (workspace_id, started_at)")

    op.execute("""
        CREATE TABLE IF NOT EXISTS monitoring_rules (
            rule_id            TEXT PRIMARY KEY,
            workspace_id       TEXT NOT NULL,
            name               TEXT NOT NULL,
            condition_type     TEXT NOT NULL,
            condition_params   TEXT NOT NULL DEFAULT '{}',
            action             TEXT NOT NULL,
            action_params      TEXT NOT NULL DEFAULT '{}',
            enabled            INTEGER NOT NULL DEFAULT 1,
            last_checked_at    TEXT,
            last_triggered_at  TEXT,
            trigger_count      INTEGER NOT NULL DEFAULT 0,
            created_at         TEXT NOT NULL
        )
    """)
    op.execute("CREATE INDEX IF NOT EXISTS idx_monitoring_rules_workspace ON monitoring_rules (workspace_id)")

    op.execute("""
        CREATE TABLE IF NOT EXISTS proactive_suggestions (
            suggestion_id       TEXT PRIMARY KEY,
            workspace_id        TEXT NOT NULL,
            title               TEXT NOT NULL,
            description         TEXT NOT NULL,
            goal                TEXT NOT NULL,
            suggestion_type     TEXT NOT NULL,
            confidence          REAL NOT NULL DEFAULT 0.7,
            dismissed           INTEGER NOT NULL DEFAULT 0,
            accepted            INTEGER NOT NULL DEFAULT 0,
            evidence_file_count INTEGER NOT NULL DEFAULT 0,
            evidence_size_mb    REAL NOT NULL DEFAULT 0.0,
            evidence_detail     TEXT NOT NULL DEFAULT '',
            created_at          TEXT NOT NULL
        )
    """)
    op.execute("CREATE INDEX IF NOT EXISTS idx_suggestions_workspace ON proactive_suggestions (workspace_id, dismissed)")


def downgrade() -> None:
    op.execute("DROP TABLE IF EXISTS proactive_suggestions")
    op.execute("DROP TABLE IF EXISTS monitoring_rules")
    op.execute("DROP TABLE IF EXISTS job_runs")
    op.execute("DROP TABLE IF EXISTS scheduled_jobs")

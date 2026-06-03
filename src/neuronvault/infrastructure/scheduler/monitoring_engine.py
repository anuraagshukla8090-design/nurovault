"""
NeuronVault — Monitoring Engine
================================
Evaluates MonitoringRule conditions against current workspace state.
Runs on every scheduler tick + CognitionCompleted event.

Condition types (Phase 15 — pattern-based, read-only):
    "duplicate_count"  — fire when duplicate file count > threshold
    "file_pattern"     — fire when files matching glob pattern exist
    "folder_size_mb"   — fire when total workspace size exceeds limit
    "age_threshold"    — fire when files older than N days exist

Actions:
    "notify"   — emit RuleTriggered WS event only
    "suggest"  — create ProactiveSuggestion
    "create_job" — reserved for Phase 16

All conditions are read-only workspace queries — no filesystem mutations.
"""

from __future__ import annotations

import fnmatch
from datetime import datetime, timedelta, timezone
from typing import TYPE_CHECKING, Any

from neuronvault.core.logging import get_logger
from neuronvault.domain.events.scheduler_events import RuleTriggered, SuggestionCreated
from neuronvault.domain.models.scheduler import MonitoringRule, ProactiveSuggestion
from neuronvault.infrastructure.scheduler.job_store import AgentJobStore

if TYPE_CHECKING:
    from neuronvault.events.bus import EventBus

logger = get_logger(__name__)

# Minimum seconds between rule evaluations (per rule)
RULE_CHECK_COOLDOWN = 300  # 5 minutes


class MonitoringEngine:
    """Evaluates workspace monitoring rules."""

    def __init__(
        self, job_store: AgentJobStore, event_bus: "EventBus", db_path: str
    ) -> None:
        self._store = job_store
        self._bus = event_bus
        self._db_path = db_path

    async def evaluate_all(self, now: datetime) -> None:
        """Evaluate all enabled monitoring rules. Called from scheduler tick."""
        rules = await self._store.list_active_rules_all_workspaces()
        if not rules:
            return

        for rule in rules:
            # Per-rule cooldown
            if rule.last_checked_at:
                elapsed = (now - rule.last_checked_at).total_seconds()
                if elapsed < RULE_CHECK_COOLDOWN:
                    continue
            try:
                triggered, detail = await self._evaluate_rule(rule, now)
                rule.record_check(triggered)
                await self._store.update_rule(rule)

                if triggered:
                    await self._handle_action(rule, detail)
            except Exception as exc:
                logger.error(
                    "monitoring_engine.rule_error",
                    rule_id=rule.rule_id,
                    error=str(exc),
                    exc_info=True,
                )

    async def _evaluate_rule(
        self, rule: MonitoringRule, now: datetime
    ) -> tuple[bool, str]:
        ct = rule.condition_type
        params = rule.condition_params

        if ct == "duplicate_count":
            return await self._check_duplicate_count(rule.workspace_id, params)
        elif ct == "file_pattern":
            return await self._check_file_pattern(rule.workspace_id, params)
        elif ct == "folder_size_mb":
            return await self._check_folder_size(rule.workspace_id, params)
        elif ct == "age_threshold":
            return await self._check_age_threshold(rule.workspace_id, params, now)
        else:
            logger.warning(
                "monitoring_engine.unknown_condition",
                condition_type=ct, rule_id=rule.rule_id,
            )
            return False, ""

    async def _check_duplicate_count(
        self, workspace_id: str, params: dict[str, Any]
    ) -> tuple[bool, str]:
        import aiosqlite
        threshold = int(params.get("threshold", 5))
        async with aiosqlite.connect(self._db_path) as db:
            async with db.execute(
                """
                SELECT COUNT(*) FROM file_nodes
                WHERE workspace_id = ?
                  AND content_hash IS NOT NULL
                  AND content_hash IN (
                      SELECT content_hash FROM file_nodes
                      WHERE workspace_id = ? AND content_hash IS NOT NULL
                      GROUP BY content_hash HAVING COUNT(*) > 1
                  )
                """,
                (workspace_id, workspace_id),
            ) as cursor:
                row = await cursor.fetchone()
                count = row[0] if row else 0

        if count > threshold:
            return True, f"Found {count} duplicate files (threshold: {threshold})"
        return False, ""

    async def _check_file_pattern(
        self, workspace_id: str, params: dict[str, Any]
    ) -> tuple[bool, str]:
        import aiosqlite
        pattern = params.get("pattern", "")
        min_count = int(params.get("min_count", 1))
        if not pattern:
            return False, ""

        async with aiosqlite.connect(self._db_path) as db:
            async with db.execute(
                "SELECT name FROM file_nodes WHERE workspace_id = ? AND is_directory = 0",
                (workspace_id,),
            ) as cursor:
                rows = await cursor.fetchall()

        matching = [r[0] for r in rows if fnmatch.fnmatch(r[0], pattern)]
        if len(matching) >= min_count:
            return True, f"Found {len(matching)} files matching '{pattern}'"
        return False, ""

    async def _check_folder_size(
        self, workspace_id: str, params: dict[str, Any]
    ) -> tuple[bool, str]:
        import aiosqlite
        limit_mb = float(params.get("limit_mb", 1024))
        folder = params.get("folder", "")
        sql = (
            "SELECT COALESCE(SUM(size_bytes), 0) FROM file_nodes "
            "WHERE workspace_id = ? AND is_directory = 0"
        )
        args: list[Any] = [workspace_id]
        if folder:
            sql += " AND path LIKE ?"
            args.append(f"%{folder}%")

        async with aiosqlite.connect(self._db_path) as db:
            async with db.execute(sql, args) as cursor:
                row = await cursor.fetchone()
                total_bytes = row[0] if row else 0

        total_mb = total_bytes / (1024 * 1024)
        if total_mb > limit_mb:
            return True, f"Size {total_mb:.1f} MB exceeds limit {limit_mb:.0f} MB"
        return False, ""

    async def _check_age_threshold(
        self, workspace_id: str, params: dict[str, Any], now: datetime
    ) -> tuple[bool, str]:
        import aiosqlite
        days = int(params.get("days", 90))
        pattern = params.get("pattern", "")
        cutoff = (now - timedelta(days=days)).isoformat()
        sql = (
            "SELECT COUNT(*) FROM file_nodes "
            "WHERE workspace_id = ? AND is_directory = 0 AND modified_at < ?"
        )
        args: list[Any] = [workspace_id, cutoff]
        if pattern:
            sql += " AND name LIKE ?"
            args.append(f"%{pattern.lstrip('*').rstrip('*')}%")

        async with aiosqlite.connect(self._db_path) as db:
            async with db.execute(sql, args) as cursor:
                row = await cursor.fetchone()
                count = row[0] if row else 0

        if count > 0:
            return True, f"Found {count} files older than {days} days"
        return False, ""

    async def _handle_action(self, rule: MonitoringRule, detail: str) -> None:
        await self._bus.emit(RuleTriggered(
            workspace_id=rule.workspace_id,
            rule_id=rule.rule_id,
            rule_name=rule.name,
            condition_type=rule.condition_type,
            action=rule.action,
            detail=detail,
        ))

        if rule.action == "suggest":
            goal = rule.action_params.get("goal", f"Fix: {rule.name}")
            s = ProactiveSuggestion.create(
                workspace_id=rule.workspace_id,
                title=rule.name,
                description=detail,
                goal=goal,
                suggestion_type=rule.condition_type,
                confidence=0.85,
                evidence_detail=detail,
            )
            await self._store.create_suggestion(s)
            await self._bus.emit(SuggestionCreated(
                workspace_id=s.workspace_id,
                suggestion_id=s.suggestion_id,
                title=s.title,
                suggestion_type=s.suggestion_type,
                confidence=s.confidence,
                evidence_file_count=s.evidence_file_count,
            ))
        logger.info(
            "monitoring_engine.rule_triggered",
            rule_id=rule.rule_id,
            action=rule.action,
            detail=detail,
        )

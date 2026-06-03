"""
NeuronVault — Proactive Engine
================================
Pattern-based proactive suggestion generator.
Phase 15: no LLM — purely driven by workspace file statistics.

Suggestion triggers (read-only observations):
    1. Old files cluster  — many files older than 90 days
    2. Duplicate spike    — duplicate count > threshold
    3. Bulk arrival       — many new files in last 7 days

Deduplication: same suggestion_type not repeated within DEDUP_WINDOW_DAYS (7).
"""

from __future__ import annotations

import aiosqlite
from datetime import datetime, timedelta, timezone
from typing import TYPE_CHECKING

from neuronvault.core.logging import get_logger
from neuronvault.domain.events.scheduler_events import SuggestionCreated
from neuronvault.domain.models.scheduler import ProactiveSuggestion
from neuronvault.infrastructure.scheduler.job_store import AgentJobStore

if TYPE_CHECKING:
    from neuronvault.events.bus import EventBus

logger = get_logger(__name__)

DEDUP_WINDOW_DAYS = 7
MIN_FILES = 5


class ProactiveEngine:
    """Pattern-based proactive suggestion generator."""

    def __init__(
        self, job_store: AgentJobStore, event_bus: "EventBus", db_path: str
    ) -> None:
        self._store = job_store
        self._bus = event_bus
        self._db_path = db_path

    async def run_for_workspace(self, workspace_id: str) -> None:
        try:
            stats = await self._gather_stats(workspace_id)
            if stats["total_files"] < MIN_FILES:
                return
            await self._check_old_files(workspace_id, stats)
            await self._check_duplicates(workspace_id, stats)
            await self._check_bulk_arrival(workspace_id, stats)
        except Exception as exc:
            logger.error(
                "proactive_engine.error",
                workspace_id=workspace_id,
                error=str(exc),
                exc_info=True,
            )

    async def _gather_stats(self, workspace_id: str) -> dict:
        now = datetime.now(timezone.utc)
        cutoff_90 = (now - timedelta(days=90)).isoformat()
        cutoff_7 = (now - timedelta(days=7)).isoformat()

        async with aiosqlite.connect(self._db_path) as db:
            async with db.execute(
                "SELECT COUNT(*) FROM file_nodes WHERE workspace_id=? AND is_directory=0",
                (workspace_id,),
            ) as c:
                total_files = (await c.fetchone() or [0])[0]

            async with db.execute(
                "SELECT COUNT(*) FROM file_nodes WHERE workspace_id=? AND is_directory=0 AND modified_at < ?",
                (workspace_id, cutoff_90),
            ) as c:
                old_files = (await c.fetchone() or [0])[0]

            async with db.execute(
                """
                SELECT COUNT(*) FROM file_nodes
                WHERE workspace_id=? AND is_directory=0
                  AND content_hash IN (
                    SELECT content_hash FROM file_nodes
                    WHERE workspace_id=? AND content_hash IS NOT NULL
                    GROUP BY content_hash HAVING COUNT(*)>1
                  )
                """,
                (workspace_id, workspace_id),
            ) as c:
                duplicate_files = (await c.fetchone() or [0])[0]

            async with db.execute(
                "SELECT COUNT(*) FROM file_nodes WHERE workspace_id=? AND is_directory=0 AND modified_at > ?",
                (workspace_id, cutoff_7),
            ) as c:
                recent_files = (await c.fetchone() or [0])[0]

            async with db.execute(
                "SELECT COALESCE(SUM(size_bytes),0) FROM file_nodes WHERE workspace_id=? AND is_directory=0",
                (workspace_id,),
            ) as c:
                total_bytes = (await c.fetchone() or [0])[0]

        return {
            "total_files": total_files,
            "old_files": old_files,
            "duplicate_files": duplicate_files,
            "recent_files": recent_files,
            "total_size_mb": (total_bytes or 0) / (1024 * 1024),
        }

    async def _check_old_files(self, workspace_id: str, stats: dict) -> None:
        old = stats["old_files"]
        if old < 10:
            return
        if await self._already_suggested(workspace_id, "archive_old"):
            return
        size_mb = stats["total_size_mb"] * (old / max(stats["total_files"], 1))
        s = ProactiveSuggestion.create(
            workspace_id=workspace_id,
            title=f"Archive {old} old files",
            description=f"Found {old} files not modified in 90+ days ({size_mb:.1f} MB).",
            goal="Archive files older than 90 days",
            suggestion_type="archive_old",
            confidence=0.8,
            evidence_file_count=old,
            evidence_size_mb=round(size_mb, 1),
            evidence_detail=f"{old} files older than 90 days",
        )
        await self._emit_suggestion(s)

    async def _check_duplicates(self, workspace_id: str, stats: dict) -> None:
        dupes = stats["duplicate_files"]
        if dupes < 5:
            return
        if await self._already_suggested(workspace_id, "remove_duplicates"):
            return
        s = ProactiveSuggestion.create(
            workspace_id=workspace_id,
            title=f"Remove {dupes} duplicate files",
            description=f"Found {dupes} files that appear to be duplicates.",
            goal="Find and remove duplicate files",
            suggestion_type="remove_duplicates",
            confidence=0.85,
            evidence_file_count=dupes,
            evidence_detail=f"{dupes} duplicate files detected",
        )
        await self._emit_suggestion(s)

    async def _check_bulk_arrival(self, workspace_id: str, stats: dict) -> None:
        recent = stats["recent_files"]
        if recent < 20:
            return
        if await self._already_suggested(workspace_id, "organize_folder"):
            return
        s = ProactiveSuggestion.create(
            workspace_id=workspace_id,
            title=f"Organize {recent} recently added files",
            description=f"{recent} new files arrived in the last 7 days.",
            goal="Organize recently added files",
            suggestion_type="organize_folder",
            confidence=0.7,
            evidence_file_count=recent,
            evidence_detail=f"{recent} files added in last 7 days",
        )
        await self._emit_suggestion(s)

    async def _already_suggested(self, workspace_id: str, suggestion_type: str) -> bool:
        cutoff = (datetime.now(timezone.utc) - timedelta(days=DEDUP_WINDOW_DAYS)).isoformat()
        async with aiosqlite.connect(self._db_path) as db:
            async with db.execute(
                """
                SELECT COUNT(*) FROM proactive_suggestions
                WHERE workspace_id=? AND suggestion_type=?
                  AND dismissed=0 AND created_at > ?
                """,
                (workspace_id, suggestion_type, cutoff),
            ) as cursor:
                row = await cursor.fetchone()
                return bool(row and row[0] > 0)

    async def _emit_suggestion(self, s: ProactiveSuggestion) -> None:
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
            "proactive_engine.suggestion_created",
            workspace_id=s.workspace_id,
            suggestion_type=s.suggestion_type,
            evidence_count=s.evidence_file_count,
        )

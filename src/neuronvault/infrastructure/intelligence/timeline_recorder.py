"""
NeuronVault — Timeline Recorder
=================================
Writes time-ordered workspace events to the ``workspace_timeline`` SQLite table
and emits ``TimelineEntryRecorded`` domain events for WebSocket broadcasting.

Purpose:
    Builds the semantic memory of "what changed when" in a workspace.
    Enables queries like:
        - "what changed last week?"
        - "when did the auth module grow?"
        - "what files were renamed in the last 24h?"

Event types recorded:
    file.created         — a new file appeared in the workspace
    file.modified        — an existing file was changed
    file.deleted         — a file was removed
    rename.committed     — a rename workflow session completed
    cognition.summary    — end-of-cognition workspace state snapshot

Summary generation is deterministic and rule-based:
    "3 Python files created in src/auth/"
    "Renamed 5 files: auth_svc.py → auth_service.py, ..."
    "Workspace cognition: 12 groups, health 0.82 (+0.05)"

Design:
    - TimelineRecorder is stateless — one app-scoped singleton.
    - Every recorded entry is committed immediately (write-through).
    - EventBus is optional — if not provided, no domain event is emitted.
    - All DB errors are caught and logged; timeline failures never crash callers.
"""

from __future__ import annotations

import json
import uuid
from datetime import datetime, timezone, timedelta
from typing import TYPE_CHECKING, Any

from sqlalchemy import text
from sqlalchemy.ext.asyncio import AsyncSession

from neuronvault.core.logging import get_logger
from neuronvault.domain.events.cognition_events import TimelineEntryRecorded
from neuronvault.domain.models.memory import TimelineEntry

if TYPE_CHECKING:
    from neuronvault.events.bus import EventBus

logger = get_logger(__name__)

_DEFAULT_QUERY_LIMIT = 100


class TimelineRecorder:
    """Records workspace events as timeline entries in SQLite.

    One instance is held as an application-scoped singleton by Container.
    Requires an async session passed per-call for SQLAlchemy compatibility.

    The optional ``event_bus`` is used to broadcast ``TimelineEntryRecorded``
    events for WebSocket clients. Pass ``None`` to disable broadcasting.
    """

    def __init__(self, event_bus: "EventBus | None" = None) -> None:
        self._bus = event_bus

    # ── Public recording API ───────────────────────────────────────────────────

    async def record_file_event(
        self,
        session: AsyncSession,
        *,
        workspace_id: str,
        event_type: str,          # "file.created" | "file.modified" | "file.deleted"
        file_id: str,
        file_name: str,
        file_path: str,
        health_score: float | None = None,
        group_count: int | None = None,
    ) -> TimelineEntry | None:
        """Record a single file event on the timeline.

        Returns the created TimelineEntry, or None if persistence failed.
        """
        verb_map = {
            "file.created": "created",
            "file.modified": "modified",
            "file.deleted": "deleted",
            "file.embedded": "embedded",
        }
        verb = verb_map.get(event_type, event_type)
        summary = f"File {verb}: {file_name}"
        return await self._write_entry(
            session,
            workspace_id=workspace_id,
            event_type=event_type,
            file_ids=[file_id],
            summary=summary,
            health_score=health_score,
            group_count=group_count,
        )

    async def record_batch_file_events(
        self,
        session: AsyncSession,
        *,
        workspace_id: str,
        event_type: str,
        file_infos: list[dict[str, str]],  # list of {id, name, path}
        health_score: float | None = None,
        group_count: int | None = None,
    ) -> TimelineEntry | None:
        """Record a batch of file events as a single compressed timeline entry.

        Used when multiple files are created/modified in the same cognition
        cycle — avoids flooding the timeline with individual entries.
        """
        if not file_infos:
            return None
        count = len(file_infos)
        names = [fi["name"] for fi in file_infos[:3]]
        name_preview = ", ".join(names)
        if count > 3:
            name_preview += f" and {count - 3} more"

        verb_map = {
            "file.created": "created",
            "file.modified": "modified",
            "file.deleted": "deleted",
        }
        verb = verb_map.get(event_type, event_type)
        summary = f"{count} file(s) {verb}: {name_preview}"
        file_ids = [fi["id"] for fi in file_infos]
        return await self._write_entry(
            session,
            workspace_id=workspace_id,
            event_type=event_type,
            file_ids=file_ids,
            summary=summary,
            health_score=health_score,
            group_count=group_count,
        )

    async def record_rename(
        self,
        session: AsyncSession,
        *,
        workspace_id: str,
        renamed_pairs: list[tuple[str, str]],  # [(old_name, new_name), ...]
        file_ids: list[str],
        health_score: float | None = None,
        group_count: int | None = None,
    ) -> TimelineEntry | None:
        """Record a committed rename session on the timeline."""
        count = len(renamed_pairs)
        if count == 0:
            return None
        examples = [f"{old} → {new}" for old, new in renamed_pairs[:2]]
        suffix = f" and {count - 2} more" if count > 2 else ""
        summary = f"Renamed {count} file(s): {', '.join(examples)}{suffix}"
        return await self._write_entry(
            session,
            workspace_id=workspace_id,
            event_type="rename.committed",
            file_ids=file_ids,
            summary=summary,
            health_score=health_score,
            group_count=group_count,
        )

    async def record_cognition_summary(
        self,
        session: AsyncSession,
        *,
        workspace_id: str,
        health_score: float,
        group_count: int,
        previous_health: float | None = None,
        file_count: int = 0,
    ) -> TimelineEntry | None:
        """Record a cognition completion as a workspace state snapshot entry."""
        delta_str = ""
        if previous_health is not None:
            delta = health_score - previous_health
            sign = "+" if delta >= 0 else ""
            delta_str = f" ({sign}{delta:.2f})"

        summary = (
            f"Workspace analysis: {group_count} semantic groups, "
            f"health {health_score:.2f}{delta_str}, {file_count} files"
        )
        return await self._write_entry(
            session,
            workspace_id=workspace_id,
            event_type="cognition.summary",
            file_ids=[],
            summary=summary,
            health_score=health_score,
            group_count=group_count,
        )

    # ── Query API ─────────────────────────────────────────────────────────────

    async def get_recent(
        self,
        session: AsyncSession,
        *,
        workspace_id: str,
        days: int = 7,
        event_types: list[str] | None = None,
        limit: int = _DEFAULT_QUERY_LIMIT,
    ) -> list[TimelineEntry]:
        """Return timeline entries from the last N days for a workspace.

        Ordered chronologically descending (most recent first).
        Optionally filtered by event_type list.
        """
        try:
            since = (datetime.now(tz=timezone.utc) - timedelta(days=days)).isoformat()
            conditions = [
                "workspace_id = :wid",
                "occurred_at >= :since",
            ]
            params: dict[str, Any] = {"wid": workspace_id, "since": since, "limit": limit}

            if event_types:
                placeholders = ",".join(f":et{i}" for i in range(len(event_types)))
                conditions.append(f"event_type IN ({placeholders})")
                for i, et in enumerate(event_types):
                    params[f"et{i}"] = et

            where = " AND ".join(conditions)
            result = await session.execute(
                text(f"""
                    SELECT id, workspace_id, event_type, file_ids, summary,
                           health_score_at, group_count_at, occurred_at
                    FROM workspace_timeline
                    WHERE {where}
                    ORDER BY occurred_at DESC
                    LIMIT :limit
                """),
                params,
            )
            return [_row_to_entry(row) for row in result.fetchall()]
        except Exception as exc:
            logger.warning(
                "timeline_recorder.get_recent_failed",
                workspace_id=workspace_id,
                error=str(exc),
            )
            return []

    async def get_around_file(
        self,
        session: AsyncSession,
        *,
        workspace_id: str,
        file_id: str,
        window_hours: int = 24,
    ) -> list[TimelineEntry]:
        """Return timeline entries that reference a specific file within a time window.

        Useful for "what else happened when this file was last touched?"
        """
        try:
            # SQLite JSON search — file_ids is a JSON array
            result = await session.execute(
                text("""
                    SELECT id, workspace_id, event_type, file_ids, summary,
                           health_score_at, group_count_at, occurred_at
                    FROM workspace_timeline
                    WHERE workspace_id = :wid
                      AND file_ids LIKE :file_pattern
                    ORDER BY occurred_at DESC
                    LIMIT 20
                """),
                {"wid": workspace_id, "file_pattern": f"%{file_id}%"},
            )
            return [_row_to_entry(row) for row in result.fetchall()]
        except Exception as exc:
            logger.warning(
                "timeline_recorder.get_around_file_failed",
                workspace_id=workspace_id,
                file_id=file_id,
                error=str(exc),
            )
            return []

    # ── Private helpers ───────────────────────────────────────────────────────

    async def _write_entry(
        self,
        session: AsyncSession,
        *,
        workspace_id: str,
        event_type: str,
        file_ids: list[str],
        summary: str,
        health_score: float | None,
        group_count: int | None,
    ) -> TimelineEntry | None:
        entry_id = str(uuid.uuid4())
        now = datetime.now(tz=timezone.utc)
        file_ids_json = json.dumps(file_ids)
        try:
            await session.execute(
                text("""
                    INSERT INTO workspace_timeline
                        (id, workspace_id, event_type, file_ids, summary,
                         health_score_at, group_count_at, occurred_at)
                    VALUES
                        (:id, :wid, :et, :fids, :summary,
                         :health, :groups, :occurred_at)
                """),
                {
                    "id": entry_id,
                    "wid": workspace_id,
                    "et": event_type,
                    "fids": file_ids_json,
                    "summary": summary,
                    "health": health_score,
                    "groups": group_count,
                    "occurred_at": now.isoformat(),
                },
            )
            await session.commit()

            entry = TimelineEntry(
                id=entry_id,
                workspace_id=workspace_id,
                event_type=event_type,
                file_ids=file_ids_json,
                summary=summary,
                health_score_at=health_score,
                group_count_at=group_count,
                occurred_at=now,
            )

            # Emit domain event for WebSocket broadcast
            if self._bus is not None:
                try:
                    await self._bus.emit(TimelineEntryRecorded(
                        workspace_id=workspace_id,
                        entry_id=entry_id,
                        event_type=event_type,
                        summary=summary,
                    ))
                except Exception:
                    pass  # Non-critical — timeline entry was already persisted

            logger.debug(
                "timeline_recorder.entry_written",
                workspace_id=workspace_id,
                event_type=event_type,
                entry_id=entry_id,
            )
            return entry

        except Exception as exc:
            logger.warning(
                "timeline_recorder.write_failed",
                workspace_id=workspace_id,
                event_type=event_type,
                error=str(exc),
            )
            return None


def _row_to_entry(row: Any) -> TimelineEntry:
    id_, wid, et, fids, summary, health, groups, occurred_at = row
    return TimelineEntry(
        id=id_,
        workspace_id=wid,
        event_type=et,
        file_ids=fids,
        summary=summary,
        health_score_at=health,
        group_count_at=groups,
        occurred_at=datetime.fromisoformat(occurred_at),
    )

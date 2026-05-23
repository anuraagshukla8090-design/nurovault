"""
NeuronVault — SQLite Rename History Store
==========================================
Implements IRenameHistoryStore using the existing SQLAlchemy async engine.

Design decisions:
- Append-only: no UPDATE statements. Records are immutable once written.
  Undo creates new records; it never modifies existing ones.
- Schema: two tables (rename_history, rename_audit_log) managed via
  Alembic migration `20260518_add_rename_history`.
- All primary keys are UUID strings (TEXT). Foreign keys to file_nodes
  use ON DELETE SET NULL so history is preserved if a file is deleted.
- JSON serialisation: list fields (signal_sources, influencing_neighbors,
  score_breakdown) stored as JSON text strings.

Retrieval consistency:
- After a committed rename, the file_id remains the same but the path
  changes. History records track both original_path and new_path, so
  undo can always find the correct source regardless of subsequent renames.
"""

from __future__ import annotations

import json
from datetime import datetime, timezone
from pathlib import Path
from uuid import UUID

from sqlalchemy import text
from sqlalchemy.ext.asyncio import AsyncSession

from neuronvault.core.logging import get_logger
from neuronvault.domain.models.rename_workflow import (
    RenameAuditEntry,
    RenameHistoryRecord,
)

logger = get_logger(__name__)


def _parse_datetime(s: str) -> datetime:
    """Parse ISO datetime string from SQLite TEXT column."""
    dt = datetime.fromisoformat(s)
    if dt.tzinfo is None:
        dt = dt.replace(tzinfo=timezone.utc)
    return dt


def _row_to_history_record(row) -> RenameHistoryRecord:
    """Convert a SQLAlchemy Row to a RenameHistoryRecord."""
    return RenameHistoryRecord(
        record_id=UUID(row.record_id),
        session_id=UUID(row.session_id),
        operation_id=UUID(row.operation_id),
        file_id=UUID(row.file_id),
        original_path=Path(row.original_path),
        new_path=Path(row.new_path),
        original_name=row.original_name,
        new_name=row.new_name,
        content_hash_before=row.content_hash_before,
        committed_at=_parse_datetime(row.committed_at),
    )


class SQLiteRenameHistoryStore:
    """Persistent rename history store backed by the application SQLite database.

    Satisfies IRenameHistoryStore (structural protocol — no import needed).

    One instance is created per request (bound to a session), consistent
    with the repository pattern used throughout the application.
    Unlike the session store (application-scoped), the history store is
    request-scoped because it needs a DB session.
    """

    def __init__(self, session: AsyncSession) -> None:
        self._session = session

    async def append(self, record: RenameHistoryRecord) -> None:
        """Append a new rename history record."""
        await self._session.execute(
            text("""
                INSERT INTO rename_history
                    (record_id, session_id, operation_id, file_id,
                     original_path, new_path, original_name, new_name,
                     content_hash_before, committed_at)
                VALUES
                    (:record_id, :session_id, :operation_id, :file_id,
                     :original_path, :new_path, :original_name, :new_name,
                     :content_hash_before, :committed_at)
            """),
            {
                "record_id": str(record.record_id),
                "session_id": str(record.session_id),
                "operation_id": str(record.operation_id),
                "file_id": str(record.file_id),
                "original_path": str(record.original_path),
                "new_path": str(record.new_path),
                "original_name": record.original_name,
                "new_name": record.new_name,
                "content_hash_before": record.content_hash_before,
                "committed_at": record.committed_at.isoformat(),
            },
        )
        await self._session.commit()
        logger.debug(
            "rename_history.appended",
            record_id=str(record.record_id),
            operation_id=str(record.operation_id),
            original_name=record.original_name,
            new_name=record.new_name,
        )

    async def get(self, record_id: UUID) -> RenameHistoryRecord | None:
        """Return a history record by record_id."""
        result = await self._session.execute(
            text("SELECT * FROM rename_history WHERE record_id = :rid"),
            {"rid": str(record_id)},
        )
        row = result.fetchone()
        if row is None:
            return None
        return _row_to_history_record(row)

    async def get_by_operation(self, operation_id: UUID) -> RenameHistoryRecord | None:
        """Return the history record for a given operation_id."""
        result = await self._session.execute(
            text("SELECT * FROM rename_history WHERE operation_id = :oid"),
            {"oid": str(operation_id)},
        )
        row = result.fetchone()
        if row is None:
            return None
        return _row_to_history_record(row)

    async def list_by_session(self, session_id: UUID) -> list[RenameHistoryRecord]:
        """Return all history records for a committed session, oldest first."""
        result = await self._session.execute(
            text(
                "SELECT * FROM rename_history WHERE session_id = :sid "
                "ORDER BY committed_at ASC"
            ),
            {"sid": str(session_id)},
        )
        return [_row_to_history_record(row) for row in result.fetchall()]

    async def list_by_file(
        self, file_id: UUID, *, limit: int = 20
    ) -> list[RenameHistoryRecord]:
        """Return rename history for a file, newest first."""
        result = await self._session.execute(
            text(
                "SELECT * FROM rename_history WHERE file_id = :fid "
                "ORDER BY committed_at DESC LIMIT :lim"
            ),
            {"fid": str(file_id), "lim": limit},
        )
        return [_row_to_history_record(row) for row in result.fetchall()]

    async def append_audit_entry(self, entry: RenameAuditEntry) -> None:
        """Append a rename audit log entry."""
        await self._session.execute(
            text("""
                INSERT INTO rename_audit_log
                    (entry_id, session_id, file_id, original_name, suggested_name,
                     decision, confidence, signal_sources, reasoning,
                     score_breakdown, influencing_neighbors, decided_at, decided_by)
                VALUES
                    (:entry_id, :session_id, :file_id, :original_name, :suggested_name,
                     :decision, :confidence, :signal_sources, :reasoning,
                     :score_breakdown, :influencing_neighbors, :decided_at, :decided_by)
            """),
            {
                "entry_id": str(entry.entry_id),
                "session_id": str(entry.session_id),
                "file_id": str(entry.file_id),
                "original_name": entry.original_name,
                "suggested_name": entry.suggested_name,
                "decision": entry.decision,
                "confidence": entry.confidence,
                "signal_sources": json.dumps(entry.signal_sources),
                "reasoning": entry.reasoning,
                "score_breakdown": json.dumps(entry.score_breakdown),
                "influencing_neighbors": json.dumps(entry.influencing_neighbors),
                "decided_at": entry.decided_at.isoformat(),
                "decided_by": entry.decided_by,
            },
        )
        await self._session.commit()
        logger.debug(
            "rename_audit.appended",
            entry_id=str(entry.entry_id),
            decision=entry.decision,
            original_name=entry.original_name,
        )

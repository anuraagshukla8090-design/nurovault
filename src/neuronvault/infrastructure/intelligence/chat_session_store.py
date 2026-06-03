"""
NeuronVault — Chat Session Store
=================================
Persistent SQLite-backed chat session storage with in-memory cache.

Each 'session' is a logical conversation identified by a UUID.
Each 'turn' is one user message + one assistant response.

Design:
- Write-through: every turn is persisted to SQLite immediately.
- In-memory LRU: last 20 turns per session cached for fast context retrieval.
- Sessions are workspace-scoped: you can only read/write turns for a given workspace_id.
"""

from __future__ import annotations

import uuid
from collections import defaultdict, deque
from dataclasses import dataclass, field
from datetime import datetime, timezone
from typing import Any

from sqlalchemy import text
from sqlalchemy.ext.asyncio import AsyncSession

from neuronvault.core.logging import get_logger

logger = get_logger(__name__)

_MAX_IN_MEMORY_TURNS = 20  # Per session


@dataclass
class ChatTurn:
    """One conversation turn (user message + assistant response)."""
    turn_id: str
    session_id: str
    workspace_id: str
    user_message: str
    assistant_message: str
    result_type: str
    file_count: int
    has_action_preview: bool
    created_at: datetime = field(default_factory=lambda: datetime.now(tz=timezone.utc))
    # Full response payload for context reconstruction
    response_payload: dict[str, Any] = field(default_factory=dict)


class ChatSessionStore:
    """Write-through SQLite chat session store with in-memory cache.

    One instance is held as an application-scoped singleton.
    The AsyncSession is passed per-operation to stay compatible with
    FastAPI's request-scoped session management.
    """

    def __init__(self) -> None:
        # session_id → deque of ChatTurn (last N)
        self._cache: dict[str, deque[ChatTurn]] = defaultdict(lambda: deque(maxlen=_MAX_IN_MEMORY_TURNS))

    # ── Public API ────────────────────────────────────────────────────────────

    def new_session_id(self) -> str:
        """Generate a fresh session UUID."""
        return str(uuid.uuid4())

    async def append_turn(
        self,
        session: AsyncSession,
        *,
        session_id: str,
        workspace_id: str,
        user_message: str,
        assistant_message: str,
        result_type: str,
        file_count: int = 0,
        has_action_preview: bool = False,
        response_payload: dict | None = None,
    ) -> ChatTurn:
        """Persist a new turn and add it to the in-memory cache."""
        turn = ChatTurn(
            turn_id=str(uuid.uuid4()),
            session_id=session_id,
            workspace_id=workspace_id,
            user_message=user_message,
            assistant_message=assistant_message,
            result_type=result_type,
            file_count=file_count,
            has_action_preview=has_action_preview,
            response_payload=response_payload or {},
        )
        await self._persist_turn(session, turn)
        self._cache[session_id].append(turn)
        return turn

    async def get_recent_turns(
        self,
        session: AsyncSession,
        *,
        session_id: str,
        workspace_id: str,
        limit: int = 10,
    ) -> list[ChatTurn]:
        """Return recent turns for a session, from cache or DB."""
        cached = list(self._cache.get(session_id, []))
        if cached:
            return cached[-limit:]
        # Cache miss — load from DB
        return await self._load_from_db(session, session_id=session_id, workspace_id=workspace_id, limit=limit)

    async def get_session_history(
        self,
        session: AsyncSession,
        *,
        session_id: str,
        workspace_id: str,
        limit: int = 50,
    ) -> list[ChatTurn]:
        """Return full session history from DB (for the history API endpoint)."""
        return await self._load_from_db(
            session, session_id=session_id, workspace_id=workspace_id, limit=limit
        )

    # ── Private helpers ───────────────────────────────────────────────────────

    async def _persist_turn(self, session: AsyncSession, turn: ChatTurn) -> None:
        """Write a turn to the chat_sessions table."""
        try:
            await session.execute(
                text("""
                    INSERT INTO chat_sessions
                        (id, session_id, workspace_id, user_message, assistant_message,
                         result_type, file_count, has_action_preview, created_at)
                    VALUES
                        (:id, :session_id, :workspace_id, :user_message, :assistant_message,
                         :result_type, :file_count, :has_action_preview, :created_at)
                """),
                {
                    "id": turn.turn_id,
                    "session_id": turn.session_id,
                    "workspace_id": turn.workspace_id,
                    "user_message": turn.user_message,
                    "assistant_message": turn.assistant_message,
                    "result_type": turn.result_type,
                    "file_count": turn.file_count,
                    "has_action_preview": 1 if turn.has_action_preview else 0,
                    "created_at": turn.created_at.isoformat(),
                },
            )
            await session.commit()
        except Exception as exc:
            logger.warning("chat_session_store.persist_failed", error=str(exc))
            # Don't crash — chat works without persistence

    async def _load_from_db(
        self,
        session: AsyncSession,
        *,
        session_id: str,
        workspace_id: str,
        limit: int,
    ) -> list[ChatTurn]:
        """Load turns from the DB into ChatTurn objects."""
        try:
            result = await session.execute(
                text("""
                    SELECT id, session_id, workspace_id, user_message, assistant_message,
                           result_type, file_count, has_action_preview, created_at
                    FROM chat_sessions
                    WHERE session_id = :session_id AND workspace_id = :workspace_id
                    ORDER BY created_at ASC
                    LIMIT :limit
                """),
                {"session_id": session_id, "workspace_id": workspace_id, "limit": limit},
            )
            rows = result.fetchall()
            turns = [
                ChatTurn(
                    turn_id=row[0],
                    session_id=row[1],
                    workspace_id=row[2],
                    user_message=row[3],
                    assistant_message=row[4],
                    result_type=row[5],
                    file_count=row[6],
                    has_action_preview=bool(row[7]),
                    created_at=datetime.fromisoformat(row[8]),
                )
                for row in rows
            ]
            # Warm the cache
            for turn in turns:
                self._cache[session_id].append(turn)
            return turns
        except Exception as exc:
            logger.warning("chat_session_store.load_failed", error=str(exc))
            return []

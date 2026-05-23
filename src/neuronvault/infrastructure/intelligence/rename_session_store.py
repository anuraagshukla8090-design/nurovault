"""
NeuronVault — In-Memory Rename Session Store
=============================================
Implements IRenameSessionStore using an asyncio-safe in-memory dict.

Design decisions:
- Single-process asyncio: no locks needed (cooperative multitasking).
  If multi-worker deployment is added, wrap operations with asyncio.Lock.
- TTL-based cleanup: sessions older than `ttl_seconds` (default: 7200 = 2h)
  are evicted on the next list/get operation, preventing memory leaks.
  TTL is not an active task — cleanup is lazy and triggered by access.
- Session identity: keyed by session_id (UUID). Workspace filtering is
  a linear scan (acceptable for small session counts per server instance).

Phase 5 path:
  Swap this for SQLiteRenameSessionStore by changing the container binding.
  The interface (IRenameSessionStore) is unchanged.
"""

from __future__ import annotations

import asyncio
from datetime import datetime, timezone, timedelta
from uuid import UUID

from neuronvault.core.exceptions import ConflictError, NotFoundError
from neuronvault.core.logging import get_logger
from neuronvault.domain.models.rename_workflow import RenameSession, RenameSessionState

logger = get_logger(__name__)

# Default session TTL: 2 hours.  Sessions older than this are lazily evicted.
_DEFAULT_TTL_SECONDS: int = 7200


class InMemoryRenameSessionStore:
    """In-memory store for active rename sessions.

    Satisfies IRenameSessionStore (structural protocol — no import needed).

    Lifecycle:
        Created once at container init.
        Shared across all requests (application-scoped singleton).
        No state persists across server restarts.
    """

    def __init__(self, *, ttl_seconds: int = _DEFAULT_TTL_SECONDS) -> None:
        self._sessions: dict[str, RenameSession] = {}
        self._ttl = timedelta(seconds=ttl_seconds)
        # asyncio.Lock for safety if used in multi-threaded test contexts
        self._lock: asyncio.Lock = asyncio.Lock()

    async def create(self, session: RenameSession) -> None:
        """Store a new session.

        Raises:
            ConflictError: If a session with the same session_id already exists.
        """
        sid = str(session.session_id)
        async with self._lock:
            if sid in self._sessions:
                raise ConflictError(
                    f"Rename session {sid!r} already exists.",
                    details={"session_id": sid},
                )
            self._sessions[sid] = session
            logger.debug(
                "rename_session_store.created",
                session_id=sid,
                workspace_id=str(session.workspace_id),
            )

    async def get(self, session_id: UUID) -> RenameSession | None:
        """Return the session, or None if not found or expired."""
        sid = str(session_id)
        async with self._lock:
            session = self._sessions.get(sid)
            if session is None:
                return None
            if self._is_expired(session):
                del self._sessions[sid]
                logger.info(
                    "rename_session_store.evicted_expired",
                    session_id=sid,
                )
                return None
            return session

    async def update(self, session: RenameSession) -> None:
        """Persist mutations to an existing session.

        Raises:
            NotFoundError: If session_id is not in the store.
        """
        sid = str(session.session_id)
        async with self._lock:
            if sid not in self._sessions:
                raise NotFoundError(
                    f"Rename session {sid!r} not found.",
                    details={"session_id": sid},
                )
            self._sessions[sid] = session
            logger.debug(
                "rename_session_store.updated",
                session_id=sid,
                state=session.state,
            )

    async def delete(self, session_id: UUID) -> None:
        """Remove a session (terminal state cleanup)."""
        sid = str(session_id)
        async with self._lock:
            removed = self._sessions.pop(sid, None)
            if removed is not None:
                logger.debug("rename_session_store.deleted", session_id=sid)

    async def list_by_workspace(self, workspace_id: UUID) -> list[RenameSession]:
        """Return all active (non-expired, non-terminal) sessions for a workspace."""
        wid = str(workspace_id)
        now = datetime.now(tz=timezone.utc)
        result: list[RenameSession] = []
        to_evict: list[str] = []

        async with self._lock:
            for sid, session in self._sessions.items():
                if str(session.workspace_id) != wid:
                    continue
                if self._is_expired(session):
                    to_evict.append(sid)
                    continue
                if session.is_terminal:
                    continue
                result.append(session)

            for sid in to_evict:
                del self._sessions[sid]
                logger.info("rename_session_store.evicted_expired", session_id=sid)

        return result

    @property
    def active_count(self) -> int:
        """Current number of stored sessions (includes terminal, excludes expired)."""
        return len(self._sessions)

    def _is_expired(self, session: RenameSession) -> bool:
        """Return True if the session is older than the TTL."""
        now = datetime.now(tz=timezone.utc)
        created = session.created_at
        # Ensure timezone-aware comparison
        if created.tzinfo is None:
            created = created.replace(tzinfo=timezone.utc)
        return (now - created) > self._ttl

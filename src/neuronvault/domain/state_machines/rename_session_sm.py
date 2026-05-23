"""
NeuronVault — Rename Session State Machine
==========================================
Concretises the generic StateMachine for RenameSession lifecycle.

Valid transitions:
  DRAFT           → PREVIEW_PENDING  (submit_for_preview)
  PREVIEW_PENDING → PREVIEW_READY    (preview_complete_ok — no blocking conflicts)
  PREVIEW_PENDING → DRAFT            (preview_complete_conflicts — has blocking conflicts)
  PREVIEW_READY   → COMMITTED        (confirm_commit)
  PREVIEW_READY   → DRAFT            (modify_operations — user revises session)
  DRAFT           → ABANDONED        (abandon)
  PREVIEW_PENDING → ABANDONED        (abandon)
  PREVIEW_READY   → ABANDONED        (abandon)

All other transitions raise InvalidTaskTransitionError.

Determinism guarantee:
    The state machine only performs transitions via explicit trigger calls.
    No implicit state mutation. Audit timestamps are set by the caller
    (use case layer) after the machine confirms the transition — same
    pattern as TaskStateMachine.
"""

from __future__ import annotations

from datetime import datetime, timezone
from enum import StrEnum

from neuronvault.domain.models.rename_workflow import RenameSessionState
from neuronvault.domain.state_machines.base import StateMachine, TransitionTable

from typing import TYPE_CHECKING

if TYPE_CHECKING:
    from neuronvault.domain.models.rename_workflow import RenameSession


def _utcnow() -> datetime:
    return datetime.now(tz=timezone.utc)


class RenameSessionTrigger(StrEnum):
    """Valid triggers for the RenameSession FSM."""

    SUBMIT_FOR_PREVIEW = "submit_for_preview"
    PREVIEW_COMPLETE_OK = "preview_complete_ok"
    PREVIEW_COMPLETE_CONFLICTS = "preview_complete_conflicts"
    CONFIRM_COMMIT = "confirm_commit"
    MODIFY_OPERATIONS = "modify_operations"
    ABANDON = "abandon"


# Declarative transition table — the entire allowed lifecycle in one place.
_RENAME_SESSION_TRANSITIONS: TransitionTable = {
    # DRAFT transitions
    (RenameSessionState.DRAFT, RenameSessionTrigger.SUBMIT_FOR_PREVIEW):
        RenameSessionState.PREVIEW_PENDING,
    (RenameSessionState.DRAFT, RenameSessionTrigger.ABANDON):
        RenameSessionState.ABANDONED,

    # PREVIEW_PENDING transitions
    (RenameSessionState.PREVIEW_PENDING, RenameSessionTrigger.PREVIEW_COMPLETE_OK):
        RenameSessionState.PREVIEW_READY,
    (RenameSessionState.PREVIEW_PENDING, RenameSessionTrigger.PREVIEW_COMPLETE_CONFLICTS):
        RenameSessionState.DRAFT,
    (RenameSessionState.PREVIEW_PENDING, RenameSessionTrigger.ABANDON):
        RenameSessionState.ABANDONED,

    # PREVIEW_READY transitions
    (RenameSessionState.PREVIEW_READY, RenameSessionTrigger.CONFIRM_COMMIT):
        RenameSessionState.COMMITTED,
    (RenameSessionState.PREVIEW_READY, RenameSessionTrigger.MODIFY_OPERATIONS):
        RenameSessionState.DRAFT,
    (RenameSessionState.PREVIEW_READY, RenameSessionTrigger.ABANDON):
        RenameSessionState.ABANDONED,
}


class RenameSessionStateMachine(StateMachine[RenameSessionState, RenameSessionTrigger]):
    """RenameSession lifecycle FSM with session-model synchronisation helpers.

    Usage:
        session = RenameSession.create(workspace_id=ws_id)
        sm = RenameSessionStateMachine(session)
        await sm.submit_for_preview()
        # ... run preview engine ...
        if preview_result.has_blocking_conflicts:
            await sm.preview_complete_conflicts()
        else:
            await sm.preview_complete_ok()
        await sm.confirm_commit()
    """

    def __init__(self, session: "RenameSession") -> None:
        super().__init__(
            initial=session.state,
            transitions=_RENAME_SESSION_TRANSITIONS,
        )
        self._session = session

    @classmethod
    def for_session(cls, session: "RenameSession") -> "RenameSessionStateMachine":
        """Create a machine bound to an existing session."""
        return cls(session)

    async def submit_for_preview(self) -> None:
        """Transition DRAFT → PREVIEW_PENDING."""
        await self.atrigger(RenameSessionTrigger.SUBMIT_FOR_PREVIEW)
        self._session.state = RenameSessionState.PREVIEW_PENDING
        self._session.preview_at = _utcnow()

    async def preview_complete_ok(self) -> None:
        """Transition PREVIEW_PENDING → PREVIEW_READY (no blocking conflicts)."""
        await self.atrigger(RenameSessionTrigger.PREVIEW_COMPLETE_OK)
        self._session.state = RenameSessionState.PREVIEW_READY

    async def preview_complete_conflicts(self) -> None:
        """Transition PREVIEW_PENDING → DRAFT (blocking conflicts found)."""
        await self.atrigger(RenameSessionTrigger.PREVIEW_COMPLETE_CONFLICTS)
        self._session.state = RenameSessionState.DRAFT

    async def confirm_commit(self) -> None:
        """Transition PREVIEW_READY → COMMITTED."""
        await self.atrigger(RenameSessionTrigger.CONFIRM_COMMIT)
        self._session.state = RenameSessionState.COMMITTED
        self._session.committed_at = _utcnow()

    async def modify_operations(self) -> None:
        """Transition PREVIEW_READY → DRAFT (user revises session)."""
        await self.atrigger(RenameSessionTrigger.MODIFY_OPERATIONS)
        self._session.state = RenameSessionState.DRAFT
        self._session.last_preview = None   # Preview is stale after modification

    async def abandon(self) -> None:
        """Transition any → ABANDONED."""
        await self.atrigger(RenameSessionTrigger.ABANDON)
        self._session.state = RenameSessionState.ABANDONED
        self._session.abandoned_at = _utcnow()

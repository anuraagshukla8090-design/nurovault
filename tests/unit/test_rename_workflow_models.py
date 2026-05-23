"""
Unit tests for rename workflow domain models and state machine.

Tests:
- RenameSessionState transitions via RenameSessionStateMachine
- ConflictInfo blocking semantics
- RenameOperation status lifecycle and computed properties
- RenameHistoryRecord immutability
- RenameAuditEntry.create() from a suggestion
- RenamePreviewResult.has_blocking_conflicts and is_ready_to_commit
- RenameSession add_operation, get_ready_operations, has_blocking_conflicts
- confidence_tier tiers on RenameSuggestion
"""

from __future__ import annotations

import pytest
from datetime import datetime, timezone
from pathlib import Path
from uuid import uuid4

from neuronvault.core.exceptions import InvalidTaskTransitionError
from neuronvault.domain.models.rename_workflow import (
    ConflictInfo,
    ConflictType,
    RenameAuditEntry,
    RenameCommitResult,
    RenameDecision,
    RenameHistoryRecord,
    RenameOperation,
    RenameOperationStatus,
    RenamePreviewResult,
    RenameSession,
    RenameSessionState,
    UndoResult,
)
from neuronvault.domain.state_machines.rename_session_sm import (
    RenameSessionStateMachine,
    RenameSessionTrigger,
)


# ── Helpers ───────────────────────────────────────────────────────────────────


def _make_suggestion(confidence: float = 0.80):
    """Create a minimal RenameSuggestion for test use."""
    from neuronvault.domain.models.intelligence import RenameSuggestion, RenameScoreBreakdown
    breakdown = RenameScoreBreakdown(
        convention_score=confidence,
        convention_weight=0.5,
        neighbor_score=confidence,
        neighbor_weight=0.3,
        content_score=confidence,
        content_weight=0.2,
    )
    return RenameSuggestion(
        candidate_name="new_file",
        full_name="new_file.py",
        confidence=confidence,
        signal_sources=["convention", "neighbor"],
        reasoning="Matches workspace snake_case convention.",
        score_breakdown=breakdown,
        convention_matched="snake_case",
        influencing_neighbors=["utils.py", "helpers.py"],
    )


def _make_operation(
    session_id=None,
    confidence: float = 0.80,
) -> RenameOperation:
    sid = session_id or uuid4()
    suggestion = _make_suggestion(confidence)
    return RenameOperation.create(
        session_id=sid,
        file_id=uuid4(),
        file_path=Path("/workspace/myFile.py"),
        original_name="myFile.py",
        proposed_name="my_file.py",
        source_suggestion=suggestion,
    )


def _make_session() -> RenameSession:
    return RenameSession.create(workspace_id=uuid4())


# ── ConflictInfo tests ────────────────────────────────────────────────────────


class TestConflictInfo:
    def test_unsafe_path_is_blocking(self):
        c = ConflictInfo(
            conflict_type=ConflictType.UNSAFE_PATH,
            conflicting_path="/evil/path",
            message="escape attempt",
        )
        assert c.is_blocking is True

    def test_name_exists_on_disk_is_blocking(self):
        c = ConflictInfo(
            conflict_type=ConflictType.NAME_EXISTS_ON_DISK,
            conflicting_path="/ws/target.py",
            message="exists",
        )
        assert c.is_blocking is True

    def test_intra_batch_collision_is_blocking(self):
        c = ConflictInfo(
            conflict_type=ConflictType.NAME_COLLISION_IN_BATCH,
            conflicting_path=None,
            message="collision",
        )
        assert c.is_blocking is True

    def test_duplicate_detected_is_not_blocking(self):
        c = ConflictInfo(
            conflict_type=ConflictType.DUPLICATE_DETECTED,
            conflicting_path=None,
            message="possible duplicate",
        )
        assert c.is_blocking is False

    def test_name_exists_in_workspace_is_blocking(self):
        c = ConflictInfo(
            conflict_type=ConflictType.NAME_EXISTS_IN_WORKSPACE,
            conflicting_path=None,
            message="registered",
        )
        assert c.is_blocking is True


# ── RenameOperation tests ─────────────────────────────────────────────────────


class TestRenameOperation:
    def test_factory_sets_defaults(self):
        op = _make_operation()
        assert op.status == RenameOperationStatus.PENDING
        assert op.conflict_infos == []
        assert op.applied_at is None

    def test_proposed_path_derived_correctly(self):
        op = _make_operation()
        assert op.proposed_path == Path("/workspace/my_file.py")
        assert op.proposed_path.parent == Path("/workspace")

    def test_has_blocking_conflict_false_when_no_conflicts(self):
        op = _make_operation()
        assert op.has_blocking_conflict is False

    def test_has_blocking_conflict_true_with_blocking_conflict(self):
        op = _make_operation()
        op.conflict_infos = [
            ConflictInfo(
                conflict_type=ConflictType.NAME_EXISTS_ON_DISK,
                conflicting_path="/ws/my_file.py",
                message="exists",
            )
        ]
        assert op.has_blocking_conflict is True

    def test_has_blocking_conflict_false_with_only_warning(self):
        op = _make_operation()
        op.conflict_infos = [
            ConflictInfo(
                conflict_type=ConflictType.DUPLICATE_DETECTED,
                conflicting_path=None,
                message="possible dupe",
            )
        ]
        assert op.has_blocking_conflict is False

    def test_confidence_delegates_to_suggestion(self):
        op = _make_operation(confidence=0.91)
        assert op.confidence == pytest.approx(0.91)

    def test_reasoning_delegates_to_suggestion(self):
        op = _make_operation()
        assert "convention" in op.reasoning.lower()


# ── RenameSession tests ───────────────────────────────────────────────────────


class TestRenameSession:
    def test_create_starts_as_draft(self):
        session = _make_session()
        assert session.state == RenameSessionState.DRAFT

    def test_add_operation_increments_count(self):
        session = _make_session()
        op = _make_operation(session_id=session.session_id)
        session.add_operation(op)
        assert session.operation_count == 1

    def test_get_ready_operations_filters_by_status(self):
        session = _make_session()
        op1 = _make_operation(session_id=session.session_id)
        op2 = _make_operation(session_id=session.session_id)
        op1.status = RenameOperationStatus.PREVIEW_PASSED
        op2.status = RenameOperationStatus.PREVIEW_FAILED
        session.add_operation(op1)
        session.add_operation(op2)
        ready = session.get_ready_operations()
        assert len(ready) == 1
        assert ready[0].operation_id == op1.operation_id

    def test_has_blocking_conflicts_true(self):
        session = _make_session()
        op = _make_operation(session_id=session.session_id)
        op.conflict_infos = [
            ConflictInfo(
                conflict_type=ConflictType.UNSAFE_PATH,
                conflicting_path=None,
                message="unsafe",
            )
        ]
        session.add_operation(op)
        assert session.has_blocking_conflicts() is True

    def test_has_blocking_conflicts_false_when_clear(self):
        session = _make_session()
        op = _make_operation(session_id=session.session_id)
        session.add_operation(op)
        assert session.has_blocking_conflicts() is False

    def test_is_terminal_for_committed(self):
        session = _make_session()
        session.state = RenameSessionState.COMMITTED
        assert session.is_terminal is True

    def test_is_not_terminal_for_draft(self):
        session = _make_session()
        assert session.is_terminal is False


# ── RenameSessionStateMachine tests ──────────────────────────────────────────


class TestRenameSessionStateMachine:
    @pytest.mark.asyncio
    async def test_draft_to_preview_pending(self):
        session = _make_session()
        sm = RenameSessionStateMachine.for_session(session)
        await sm.submit_for_preview()
        assert session.state == RenameSessionState.PREVIEW_PENDING
        assert session.preview_at is not None

    @pytest.mark.asyncio
    async def test_preview_pending_to_ready_no_conflicts(self):
        session = _make_session()
        sm = RenameSessionStateMachine.for_session(session)
        await sm.submit_for_preview()
        await sm.preview_complete_ok()
        assert session.state == RenameSessionState.PREVIEW_READY

    @pytest.mark.asyncio
    async def test_preview_pending_back_to_draft_with_conflicts(self):
        session = _make_session()
        sm = RenameSessionStateMachine.for_session(session)
        await sm.submit_for_preview()
        await sm.preview_complete_conflicts()
        assert session.state == RenameSessionState.DRAFT

    @pytest.mark.asyncio
    async def test_preview_ready_to_committed(self):
        session = _make_session()
        sm = RenameSessionStateMachine.for_session(session)
        await sm.submit_for_preview()
        await sm.preview_complete_ok()
        await sm.confirm_commit()
        assert session.state == RenameSessionState.COMMITTED
        assert session.committed_at is not None

    @pytest.mark.asyncio
    async def test_preview_ready_back_to_draft_on_modify(self):
        session = _make_session()
        sm = RenameSessionStateMachine.for_session(session)
        await sm.submit_for_preview()
        await sm.preview_complete_ok()
        await sm.modify_operations()
        assert session.state == RenameSessionState.DRAFT
        assert session.last_preview is None

    @pytest.mark.asyncio
    async def test_abandon_from_draft(self):
        session = _make_session()
        sm = RenameSessionStateMachine.for_session(session)
        await sm.abandon()
        assert session.state == RenameSessionState.ABANDONED
        assert session.abandoned_at is not None

    @pytest.mark.asyncio
    async def test_abandon_from_preview_ready(self):
        session = _make_session()
        sm = RenameSessionStateMachine.for_session(session)
        await sm.submit_for_preview()
        await sm.preview_complete_ok()
        await sm.abandon()
        assert session.state == RenameSessionState.ABANDONED

    @pytest.mark.asyncio
    async def test_invalid_transition_raises(self):
        session = _make_session()
        sm = RenameSessionStateMachine.for_session(session)
        with pytest.raises(InvalidTaskTransitionError):
            # Cannot commit from DRAFT
            await sm.atrigger(RenameSessionTrigger.CONFIRM_COMMIT)

    @pytest.mark.asyncio
    async def test_cannot_commit_from_preview_pending(self):
        session = _make_session()
        sm = RenameSessionStateMachine.for_session(session)
        await sm.submit_for_preview()
        with pytest.raises(InvalidTaskTransitionError):
            await sm.atrigger(RenameSessionTrigger.CONFIRM_COMMIT)

    def test_can_trigger_returns_correct_allowed(self):
        session = _make_session()
        sm = RenameSessionStateMachine.for_session(session)
        assert sm.can_trigger(RenameSessionTrigger.SUBMIT_FOR_PREVIEW) is True
        assert sm.can_trigger(RenameSessionTrigger.CONFIRM_COMMIT) is False


# ── RenamePreviewResult tests ─────────────────────────────────────────────────


class TestRenamePreviewResult:
    def _make(self, **kwargs) -> RenamePreviewResult:
        defaults = dict(
            session_id=uuid4(),
            total_operations=5,
            ready_count=4,
            skipped_count=0,
            conflict_count=0,
            warning_count=1,
            operations_with_conflicts=[],
            simulation_time_ms=12.5,
        )
        defaults.update(kwargs)
        return RenamePreviewResult(**defaults)

    def test_has_blocking_conflicts_false(self):
        r = self._make(conflict_count=0)
        assert r.has_blocking_conflicts is False

    def test_has_blocking_conflicts_true(self):
        r = self._make(conflict_count=2)
        assert r.has_blocking_conflicts is True

    def test_is_ready_to_commit_when_no_conflicts(self):
        r = self._make(ready_count=3, conflict_count=0)
        assert r.is_ready_to_commit is True

    def test_not_ready_to_commit_when_conflicts(self):
        r = self._make(ready_count=3, conflict_count=1)
        assert r.is_ready_to_commit is False

    def test_not_ready_to_commit_when_no_ready_ops(self):
        r = self._make(ready_count=0, conflict_count=0)
        assert r.is_ready_to_commit is False


# ── RenameHistoryRecord tests ─────────────────────────────────────────────────


class TestRenameHistoryRecord:
    def test_create_populates_all_fields(self):
        session_id = uuid4()
        op_id = uuid4()
        file_id = uuid4()
        orig = Path("/ws/old_name.py")
        new = Path("/ws/new_name.py")

        record = RenameHistoryRecord.create(
            session_id=session_id,
            operation_id=op_id,
            file_id=file_id,
            original_path=orig,
            new_path=new,
            content_hash_before="abc123",
        )

        assert record.session_id == session_id
        assert record.operation_id == op_id
        assert record.original_name == "old_name.py"
        assert record.new_name == "new_name.py"
        assert record.content_hash_before == "abc123"
        assert record.committed_at is not None

    def test_record_is_frozen(self):
        record = RenameHistoryRecord.create(
            session_id=uuid4(),
            operation_id=uuid4(),
            file_id=uuid4(),
            original_path=Path("/ws/a.py"),
            new_path=Path("/ws/b.py"),
            content_hash_before=None,
        )
        with pytest.raises((AttributeError, TypeError)):
            record.new_name = "changed"  # type: ignore[misc]


# ── RenameSuggestion.confidence_tier tests ────────────────────────────────────


class TestConfidenceTier:
    def test_strong_tier(self):
        s = _make_suggestion(confidence=0.90)
        assert s.confidence_tier == "strong"

    def test_good_tier(self):
        s = _make_suggestion(confidence=0.72)
        assert s.confidence_tier == "good"

    def test_fair_tier(self):
        s = _make_suggestion(confidence=0.55)
        assert s.confidence_tier == "fair"

    def test_speculative_tier(self):
        s = _make_suggestion(confidence=0.30)
        assert s.confidence_tier == "speculative"

    def test_boundary_85_is_strong(self):
        s = _make_suggestion(confidence=0.85)
        assert s.confidence_tier == "strong"

    def test_boundary_just_below_85_is_good(self):
        s = _make_suggestion(confidence=0.84)
        assert s.confidence_tier == "good"


# ── RenameAuditEntry tests ────────────────────────────────────────────────────


class TestRenameAuditEntry:
    def test_create_from_suggestion(self):
        s = _make_suggestion(confidence=0.80)
        entry = RenameAuditEntry.create(
            session_id=uuid4(),
            file_id=uuid4(),
            original_name="myFile.py",
            suggested_name="my_file.py",
            decision=RenameDecision.ACCEPTED,
            source_suggestion=s,
        )
        assert entry.decision == RenameDecision.ACCEPTED
        assert entry.confidence == pytest.approx(0.80)
        assert "convention" in entry.signal_sources
        assert "convention_score" in entry.score_breakdown
        assert entry.decided_by == "user"
        assert entry.decided_at is not None

    def test_entry_is_frozen(self):
        s = _make_suggestion()
        entry = RenameAuditEntry.create(
            session_id=uuid4(),
            file_id=uuid4(),
            original_name="a.py",
            suggested_name="b.py",
            decision=RenameDecision.REJECTED,
            source_suggestion=s,
        )
        with pytest.raises((AttributeError, TypeError)):
            entry.decision = RenameDecision.ACCEPTED  # type: ignore[misc]

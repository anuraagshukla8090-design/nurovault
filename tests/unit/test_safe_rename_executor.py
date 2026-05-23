"""
Unit tests for SafeRenameExecutor (simulation mode only).

Tests:
- simulate() detects unsafe path (path traversal)
- simulate() detects missing source file
- simulate() detects existing target file
- simulate() returns empty list for a valid rename
- execute() raises UnsafePathError for path traversal
- undo() raises RenameUndoError when source (new_path) missing

All disk I/O is mocked. No real filesystem changes.
"""

from __future__ import annotations

import pytest
from pathlib import Path
from unittest.mock import AsyncMock, MagicMock, patch
from uuid import uuid4

from neuronvault.domain.models.rename_workflow import (
    ConflictType,
    RenameOperation,
    RenameOperationStatus,
)
from neuronvault.core.exceptions import RenameConflictError, RenameUndoError, UnsafePathError
from neuronvault.infrastructure.intelligence.safe_rename_executor import SafeRenameExecutor


# ── Helpers ───────────────────────────────────────────────────────────────────

WORKSPACE_ROOT = Path("/workspace")


def _make_executor() -> SafeRenameExecutor:
    event_bus = MagicMock()
    event_bus.emit = AsyncMock()
    return SafeRenameExecutor(event_bus=event_bus)


def _make_suggestion(confidence: float = 0.80):
    from neuronvault.domain.models.intelligence import RenameSuggestion, RenameScoreBreakdown
    bd = RenameScoreBreakdown(
        convention_score=0.8, convention_weight=0.5,
        neighbor_score=0.8, neighbor_weight=0.3,
        content_score=0.8, content_weight=0.2,
    )
    return RenameSuggestion(
        candidate_name="new_file",
        full_name="new_file.py",
        confidence=confidence,
        signal_sources=["convention"],
        reasoning="Matches convention.",
        score_breakdown=bd,
        convention_matched="snake_case",
        influencing_neighbors=[],
    )


def _make_operation(
    source: str = "/workspace/myFile.py",
    target_name: str = "my_file.py",
) -> RenameOperation:
    suggestion = _make_suggestion()
    return RenameOperation.create(
        session_id=uuid4(),
        file_id=uuid4(),
        file_path=Path(source),
        original_name=Path(source).name,
        proposed_name=target_name,
        source_suggestion=suggestion,
    )


# ── simulate() tests ──────────────────────────────────────────────────────────


class TestSimulate:
    @pytest.mark.asyncio
    async def test_returns_empty_for_valid_rename(self, tmp_path):
        """A file that exists with a non-conflicting target → no conflicts."""
        src = tmp_path / "myFile.py"
        src.write_text("content")
        op = _make_operation(source=str(src), target_name="my_file.py")
        executor = _make_executor()
        conflicts = await executor.simulate(op, workspace_root=tmp_path)
        assert conflicts == []

    @pytest.mark.asyncio
    async def test_detects_unsafe_path(self, tmp_path):
        """Target outside workspace root → UNSAFE_PATH conflict."""
        src = tmp_path / "myFile.py"
        src.write_text("content")
        # Craft an op whose proposed_path escapes the workspace
        suggestion = _make_suggestion()
        op = RenameOperation(
            operation_id=uuid4(),
            session_id=uuid4(),
            file_id=uuid4(),
            file_path=src,
            original_name="myFile.py",
            proposed_name="../evil.py",
            proposed_path=tmp_path.parent / "evil.py",  # outside workspace
            source_suggestion=suggestion,
        )
        executor = _make_executor()
        conflicts = await executor.simulate(op, workspace_root=tmp_path)
        assert len(conflicts) == 1
        assert conflicts[0].conflict_type == ConflictType.UNSAFE_PATH
        assert conflicts[0].is_blocking is True

    @pytest.mark.asyncio
    async def test_detects_missing_source(self, tmp_path):
        """Source file does not exist → NAME_EXISTS_ON_DISK conflict on source."""
        op = _make_operation(
            source=str(tmp_path / "nonexistent.py"),
            target_name="target.py",
        )
        executor = _make_executor()
        conflicts = await executor.simulate(op, workspace_root=tmp_path)
        # At least one conflict about the missing source
        types = [c.conflict_type for c in conflicts]
        assert ConflictType.NAME_EXISTS_ON_DISK in types

    @pytest.mark.asyncio
    async def test_detects_existing_target(self, tmp_path):
        """Target already exists on disk → NAME_EXISTS_ON_DISK conflict."""
        src = tmp_path / "myFile.py"
        src.write_text("content")
        target = tmp_path / "my_file.py"
        target.write_text("already here")
        op = _make_operation(source=str(src), target_name="my_file.py")
        executor = _make_executor()
        conflicts = await executor.simulate(op, workspace_root=tmp_path)
        types = [c.conflict_type for c in conflicts]
        assert ConflictType.NAME_EXISTS_ON_DISK in types

    @pytest.mark.asyncio
    async def test_unsafe_path_stops_further_checks(self, tmp_path):
        """An UNSAFE_PATH conflict causes early return — no further checks run."""
        suggestion = _make_suggestion()
        op = RenameOperation(
            operation_id=uuid4(),
            session_id=uuid4(),
            file_id=uuid4(),
            file_path=tmp_path / "src.py",
            original_name="src.py",
            proposed_name="../evil.py",
            proposed_path=tmp_path.parent / "evil.py",
            source_suggestion=suggestion,
        )
        executor = _make_executor()
        conflicts = await executor.simulate(op, workspace_root=tmp_path)
        # Should be exactly 1 conflict — early exit after UNSAFE_PATH
        assert len(conflicts) == 1
        assert conflicts[0].conflict_type == ConflictType.UNSAFE_PATH


# ── execute() safety guard tests ─────────────────────────────────────────────


class TestExecuteSafetyGuards:
    @pytest.mark.asyncio
    async def test_raises_unsafe_path_error_on_traversal(self, tmp_path):
        """execute() must raise UnsafePathError before touching disk."""
        suggestion = _make_suggestion()
        op = RenameOperation(
            operation_id=uuid4(),
            session_id=uuid4(),
            file_id=uuid4(),
            file_path=tmp_path / "src.py",
            original_name="src.py",
            proposed_name="../evil.py",
            proposed_path=tmp_path.parent / "evil.py",
            source_suggestion=suggestion,
        )
        executor = _make_executor()
        with pytest.raises(UnsafePathError):
            await executor.execute(op, workspace_root=tmp_path)

    @pytest.mark.asyncio
    async def test_raises_conflict_error_when_source_missing(self, tmp_path):
        """execute() raises RenameConflictError if source no longer exists."""
        op = _make_operation(
            source=str(tmp_path / "ghost.py"),
            target_name="new.py",
        )
        executor = _make_executor()
        with pytest.raises(RenameConflictError):
            await executor.execute(op, workspace_root=tmp_path)

    @pytest.mark.asyncio
    async def test_raises_conflict_error_when_target_exists(self, tmp_path):
        """execute() raises RenameConflictError if target already exists."""
        src = tmp_path / "src.py"
        src.write_text("content")
        target = tmp_path / "target.py"
        target.write_text("already here")
        op = _make_operation(source=str(src), target_name="target.py")
        executor = _make_executor()
        with pytest.raises(RenameConflictError):
            await executor.execute(op, workspace_root=tmp_path)

    @pytest.mark.asyncio
    async def test_successful_execute_renames_file(self, tmp_path):
        """execute() performs the rename atomically and updates operation status."""
        src = tmp_path / "myFile.py"
        src.write_text("hello world")
        op = _make_operation(source=str(src), target_name="my_file.py")
        executor = _make_executor()

        record = await executor.execute(op, workspace_root=tmp_path)

        assert (tmp_path / "my_file.py").exists()
        assert not src.exists()
        assert record.original_name == "myFile.py"
        assert record.new_name == "my_file.py"
        assert record.content_hash_before is not None
        assert op.status == RenameOperationStatus.APPLIED
        assert op.applied_at is not None


# ── undo() tests ──────────────────────────────────────────────────────────────


class TestUndo:
    @pytest.mark.asyncio
    async def test_raises_undo_error_when_new_path_missing(self, tmp_path):
        """undo() raises RenameUndoError if the renamed file no longer exists."""
        from neuronvault.domain.models.rename_workflow import RenameHistoryRecord
        record = RenameHistoryRecord.create(
            session_id=uuid4(),
            operation_id=uuid4(),
            file_id=uuid4(),
            original_path=tmp_path / "original.py",
            new_path=tmp_path / "renamed.py",  # Does not exist
            content_hash_before=None,
        )
        executor = _make_executor()
        with pytest.raises(RenameUndoError):
            await executor.undo(record, workspace_root=tmp_path)

    @pytest.mark.asyncio
    async def test_raises_undo_error_when_original_exists(self, tmp_path):
        """undo() raises RenameUndoError if original_path already exists."""
        from neuronvault.domain.models.rename_workflow import RenameHistoryRecord
        renamed = tmp_path / "renamed.py"
        renamed.write_text("content")
        original = tmp_path / "original.py"
        original.write_text("conflict!")  # Already exists

        record = RenameHistoryRecord.create(
            session_id=uuid4(),
            operation_id=uuid4(),
            file_id=uuid4(),
            original_path=original,
            new_path=renamed,
            content_hash_before=None,
        )
        executor = _make_executor()
        with pytest.raises(RenameUndoError):
            await executor.undo(record, workspace_root=tmp_path)

    @pytest.mark.asyncio
    async def test_successful_undo_reverts_rename(self, tmp_path):
        """undo() renames new_path → original_path successfully."""
        from neuronvault.domain.models.rename_workflow import RenameHistoryRecord
        import hashlib
        renamed = tmp_path / "renamed.py"
        renamed.write_text("content")
        content_hash = hashlib.sha256(b"content").hexdigest()

        record = RenameHistoryRecord.create(
            session_id=uuid4(),
            operation_id=uuid4(),
            file_id=uuid4(),
            original_path=tmp_path / "original.py",
            new_path=renamed,
            content_hash_before=content_hash,
        )
        executor = _make_executor()
        result = await executor.undo(record, workspace_root=tmp_path)

        assert (tmp_path / "original.py").exists()
        assert not renamed.exists()
        assert result.success is True
        assert result.content_changed_warning is False

    @pytest.mark.asyncio
    async def test_undo_warns_on_content_change(self, tmp_path):
        """undo() sets content_changed_warning if hash differs."""
        from neuronvault.domain.models.rename_workflow import RenameHistoryRecord
        renamed = tmp_path / "renamed.py"
        renamed.write_text("modified content")  # Different from what was hashed

        record = RenameHistoryRecord.create(
            session_id=uuid4(),
            operation_id=uuid4(),
            file_id=uuid4(),
            original_path=tmp_path / "original.py",
            new_path=renamed,
            content_hash_before="original_hash_that_wont_match",
        )
        executor = _make_executor()
        result = await executor.undo(record, workspace_root=tmp_path)

        assert result.content_changed_warning is True
        assert result.warning_message is not None
        assert result.success is True  # Undo still completes

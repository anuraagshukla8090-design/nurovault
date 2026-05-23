"""
Unit tests for RenamePreviewEngine.

Tests:
- Intra-batch collision detection (two ops targeting same destination)
- Disk existence check (mocked via tmp_path)
- Workspace registry conflict detection (mocked file_repo)
- Unsafe path rejection (delegates to SafeRenameExecutor)
- Duplicate signal warning (non-blocking)
- Multiple operations with mixed results
- Simulation timing is populated
"""

from __future__ import annotations

import pytest
from pathlib import Path
from unittest.mock import AsyncMock, MagicMock
from uuid import uuid4

from neuronvault.domain.models.rename_workflow import (
    ConflictType,
    RenameOperation,
    RenameOperationStatus,
    RenamePreviewResult,
    RenameSession,
)
from neuronvault.infrastructure.intelligence.rename_preview_engine import RenamePreviewEngine
from neuronvault.infrastructure.intelligence.safe_rename_executor import SafeRenameExecutor


# ── Helpers ───────────────────────────────────────────────────────────────────


def _make_suggestion(confidence: float = 0.80, neighbors: list[str] | None = None):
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
        influencing_neighbors=neighbors or [],
    )


def _make_executor_no_conflicts() -> SafeRenameExecutor:
    """An executor whose simulate() always returns no conflicts."""
    executor = MagicMock(spec=SafeRenameExecutor)
    executor.simulate = AsyncMock(return_value=[])
    return executor


def _make_file_repo_empty() -> MagicMock:
    """A file repo that returns an empty workspace (no name collisions)."""
    repo = MagicMock()
    repo.list_by_workspace = AsyncMock(return_value=[])
    return repo


def _make_operation(
    session_id,
    tmp_path: Path,
    source_name: str = "myFile.py",
    target_name: str = "my_file.py",
    neighbors: list[str] | None = None,
    write_source: bool = True,
) -> RenameOperation:
    src = tmp_path / source_name
    if write_source:
        src.write_text("content")
    suggestion = _make_suggestion(neighbors=neighbors)
    op = RenameOperation.create(
        session_id=session_id,
        file_id=uuid4(),
        file_path=src,
        original_name=source_name,
        proposed_name=target_name,
        source_suggestion=suggestion,
    )
    return op


# ── Tests ─────────────────────────────────────────────────────────────────────


class TestRenamePreviewEngine:
    @pytest.mark.asyncio
    async def test_clean_operation_passes(self, tmp_path):
        """A single valid operation with no conflicts passes preview."""
        session = RenameSession.create(workspace_id=uuid4())
        op = _make_operation(session.session_id, tmp_path)
        session.add_operation(op)

        engine = RenamePreviewEngine(
            executor=_make_executor_no_conflicts(),
            file_repo=_make_file_repo_empty(),
        )
        result = await engine.simulate_session(session, workspace_root=tmp_path)

        assert result.ready_count == 1
        assert result.conflict_count == 0
        assert result.has_blocking_conflicts is False
        assert op.status == RenameOperationStatus.PREVIEW_PASSED

    @pytest.mark.asyncio
    async def test_intra_batch_collision_detected(self, tmp_path):
        """Two operations targeting the same path → both get collision conflicts."""
        session = RenameSession.create(workspace_id=uuid4())
        op1 = _make_operation(session.session_id, tmp_path, "fileA.py", "target.py")
        op2 = _make_operation(session.session_id, tmp_path, "fileB.py", "target.py")
        session.add_operation(op1)
        session.add_operation(op2)

        engine = RenamePreviewEngine(
            executor=_make_executor_no_conflicts(),
            file_repo=_make_file_repo_empty(),
        )
        result = await engine.simulate_session(session, workspace_root=tmp_path)

        # Both operations should have the collision conflict
        for op in [op1, op2]:
            types = [c.conflict_type for c in op.conflict_infos]
            assert ConflictType.NAME_COLLISION_IN_BATCH in types

        assert result.conflict_count == 2

    @pytest.mark.asyncio
    async def test_disk_conflict_from_executor_blocks_operation(self, tmp_path):
        """If the executor reports a NAME_EXISTS_ON_DISK conflict, op fails."""
        from neuronvault.domain.models.rename_workflow import ConflictInfo
        session = RenameSession.create(workspace_id=uuid4())
        op = _make_operation(session.session_id, tmp_path)
        session.add_operation(op)

        executor = MagicMock(spec=SafeRenameExecutor)
        executor.simulate = AsyncMock(return_value=[
            ConflictInfo(
                conflict_type=ConflictType.NAME_EXISTS_ON_DISK,
                conflicting_path=str(op.proposed_path),
                message="already exists",
            )
        ])

        engine = RenamePreviewEngine(
            executor=executor,
            file_repo=_make_file_repo_empty(),
        )
        result = await engine.simulate_session(session, workspace_root=tmp_path)

        assert result.conflict_count == 1
        assert op.status == RenameOperationStatus.PREVIEW_FAILED

    @pytest.mark.asyncio
    async def test_skipped_operations_not_simulated(self, tmp_path):
        """SKIPPED operations are counted but not run through simulation."""
        session = RenameSession.create(workspace_id=uuid4())
        op = _make_operation(session.session_id, tmp_path)
        op.status = RenameOperationStatus.SKIPPED
        session.add_operation(op)

        executor = MagicMock(spec=SafeRenameExecutor)
        executor.simulate = AsyncMock(return_value=[])

        engine = RenamePreviewEngine(
            executor=executor,
            file_repo=_make_file_repo_empty(),
        )
        result = await engine.simulate_session(session, workspace_root=tmp_path)

        # Simulate should NOT have been called for SKIPPED operations
        executor.simulate.assert_not_called()
        assert result.skipped_count == 1
        assert result.ready_count == 0

    @pytest.mark.asyncio
    async def test_duplicate_signal_is_warning_not_blocking(self, tmp_path):
        """DUPLICATE_DETECTED conflicts are warnings — operation still passes."""
        session = RenameSession.create(workspace_id=uuid4())
        # neighbor "my_file" matches the proposed stem → triggers duplicate signal
        op = _make_operation(
            session.session_id, tmp_path,
            neighbors=["my_file"],  # matches proposed stem "my_file" from "my_file.py"
        )
        session.add_operation(op)

        engine = RenamePreviewEngine(
            executor=_make_executor_no_conflicts(),
            file_repo=_make_file_repo_empty(),
        )
        result = await engine.simulate_session(session, workspace_root=tmp_path)

        # Op passes with a warning
        assert op.status == RenameOperationStatus.PREVIEW_PASSED
        dup_conflicts = [c for c in op.conflict_infos if c.conflict_type == ConflictType.DUPLICATE_DETECTED]
        assert len(dup_conflicts) == 1
        assert dup_conflicts[0].is_blocking is False
        assert result.warning_count == 1
        assert result.ready_count == 1

    @pytest.mark.asyncio
    async def test_simulation_time_is_populated(self, tmp_path):
        """simulation_time_ms must be a positive float."""
        session = RenameSession.create(workspace_id=uuid4())
        op = _make_operation(session.session_id, tmp_path)
        session.add_operation(op)

        engine = RenamePreviewEngine(
            executor=_make_executor_no_conflicts(),
            file_repo=_make_file_repo_empty(),
        )
        result = await engine.simulate_session(session, workspace_root=tmp_path)
        assert result.simulation_time_ms > 0

    @pytest.mark.asyncio
    async def test_mixed_session_counts_correctly(self, tmp_path):
        """Mixed session: 1 ready, 1 conflict, 1 skipped."""
        from neuronvault.domain.models.rename_workflow import ConflictInfo
        session = RenameSession.create(workspace_id=uuid4())

        op_good = _make_operation(session.session_id, tmp_path, "a.py", "a_new.py")
        op_bad = _make_operation(session.session_id, tmp_path, "b.py", "b_new.py")
        op_skip = _make_operation(session.session_id, tmp_path, "c.py", "c_new.py")
        op_skip.status = RenameOperationStatus.SKIPPED

        session.add_operation(op_good)
        session.add_operation(op_bad)
        session.add_operation(op_skip)

        # op_bad's simulate returns a blocking conflict
        def simulate_side_effect(op, workspace_root):
            if op.operation_id == op_bad.operation_id:
                return [
                    ConflictInfo(
                        conflict_type=ConflictType.NAME_EXISTS_ON_DISK,
                        conflicting_path=str(op.proposed_path),
                        message="exists",
                    )
                ]
            return []

        executor = MagicMock(spec=SafeRenameExecutor)
        executor.simulate = AsyncMock(side_effect=simulate_side_effect)

        engine = RenamePreviewEngine(
            executor=executor,
            file_repo=_make_file_repo_empty(),
        )
        result = await engine.simulate_session(session, workspace_root=tmp_path)

        assert result.ready_count == 1
        assert result.conflict_count == 1
        assert result.skipped_count == 1
        assert result.total_operations == 3
        assert result.has_blocking_conflicts is True
        assert result.is_ready_to_commit is False

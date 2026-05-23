"""
NeuronVault — Workspace Domain Unit Tests
==========================================
Pure unit tests for domain models and value objects.
No I/O, no database, no async — only domain logic.
"""

from __future__ import annotations

from pathlib import Path

import pytest

from neuronvault.domain.models.workspace import (
    WatchConfiguration,
    Workspace,
    WorkspaceStatus,
)
from neuronvault.domain.value_objects.identifiers import WorkspaceId


# ── WatchConfiguration ────────────────────────────────────────────────────────


class TestWatchConfiguration:
    def test_defaults(self):
        cfg = WatchConfiguration()
        assert cfg.recursive is True
        assert cfg.include_hidden is False
        assert cfg.extensions_filter == set()
        assert "__pycache__" in cfg.ignore_patterns
        assert cfg.debounce_ms == 500

    def test_custom_values(self):
        cfg = WatchConfiguration(
            recursive=False,
            include_hidden=True,
            extensions_filter={".py", ".ts"},
            debounce_ms=200,
        )
        assert cfg.recursive is False
        assert ".py" in cfg.extensions_filter
        assert cfg.debounce_ms == 200


# ── WorkspaceId ───────────────────────────────────────────────────────────────


class TestWorkspaceId:
    def test_generate_produces_unique_ids(self):
        id1 = WorkspaceId.generate()
        id2 = WorkspaceId.generate()
        assert id1 != id2

    def test_from_str_round_trips(self):
        ws_id = WorkspaceId.generate()
        recovered = WorkspaceId.from_str(str(ws_id))
        assert recovered == ws_id

    def test_str_returns_uuid_string(self):
        ws_id = WorkspaceId.generate()
        s = str(ws_id)
        assert len(s) == 36  # UUID4 format: 8-4-4-4-12
        assert s.count("-") == 4

    def test_from_str_invalid_raises(self):
        with pytest.raises(ValueError):
            WorkspaceId.from_str("not-a-uuid")


# ── Workspace domain model ────────────────────────────────────────────────────


class TestWorkspace:
    def _make_workspace(self, name: str = "Test", path: str = "/tmp/test") -> Workspace:
        return Workspace.create(
            workspace_id=WorkspaceId.generate(),
            name=name,
            root_path=Path(path),
        )

    def test_create_factory_sets_defaults(self):
        ws = self._make_workspace()
        assert ws.status == WorkspaceStatus.ACTIVE
        assert ws.total_files == 0
        assert ws.total_size_bytes == 0
        assert ws.indexed_files == 0
        assert ws.description is None
        assert ws.last_scanned_at is None

    def test_is_active_true_when_status_active(self):
        ws = self._make_workspace()
        assert ws.is_active is True

    def test_pause_changes_status(self):
        ws = self._make_workspace()
        ws.pause()
        assert ws.status == WorkspaceStatus.PAUSED
        assert ws.is_active is False
        assert ws.last_modified_at is not None

    def test_resume_restores_active(self):
        ws = self._make_workspace()
        ws.pause()
        ws.resume()
        assert ws.status == WorkspaceStatus.ACTIVE
        assert ws.is_active is True

    def test_mark_error_sets_error_status(self):
        ws = self._make_workspace()
        ws.mark_error()
        assert ws.status == WorkspaceStatus.ERROR

    def test_index_progress_zero_files(self):
        ws = self._make_workspace()
        # 0 files → 100% progress (nothing to index)
        assert ws.index_progress == 1.0

    def test_index_progress_partial(self):
        ws = self._make_workspace()
        ws.total_files = 10
        ws.indexed_files = 4
        assert ws.index_progress == pytest.approx(0.4)

    def test_record_scan_updates_stats(self):
        ws = self._make_workspace()
        ws.record_scan(total_files=100, total_size_bytes=1024 * 1024)
        assert ws.total_files == 100
        assert ws.total_size_bytes == 1024 * 1024
        assert ws.last_scanned_at is not None

    def test_total_size_mb_property(self):
        ws = self._make_workspace()
        ws.total_size_bytes = 2 * 1024 * 1024
        assert ws.total_size_mb == pytest.approx(2.0)

    def test_root_path_resolved(self):
        ws = Workspace.create(
            workspace_id=WorkspaceId.generate(),
            name="x",
            root_path=Path("/some/path/../resolved"),
        )
        # Path.resolve() is called inside Workspace.create
        assert ".." not in str(ws.root_path)

    def test_repr_contains_id_and_name(self):
        ws = self._make_workspace(name="MyWorkspace")
        r = repr(ws)
        assert "MyWorkspace" in r

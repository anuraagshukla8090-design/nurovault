"""
NeuronVault — WatcherService / WatcherWorker Unit Tests
=========================================================
Unit tests for watcher infrastructure logic.

Strategy:
- Mock watchfiles.awatch() — no real filesystem watching needed.
- Verify: registration, idempotency, inactive workspace skipping,
  stop/stop_all lifecycle, ignore-filter logic.
- No database access — use mocked use cases.
"""

from __future__ import annotations

import asyncio
from pathlib import Path
from unittest.mock import AsyncMock, MagicMock, patch

import pytest

from neuronvault.domain.models.workspace import WatchConfiguration, Workspace, WorkspaceStatus
from neuronvault.domain.value_objects.identifiers import WorkspaceId
from neuronvault.infrastructure.filesystem.watcher import (
    WatcherService,
    WatcherWorker,
    _build_ignore_fn,
    _change_type_str,
)
from watchfiles import Change


# ── Helpers ────────────────────────────────────────────────────────────────────


def _make_workspace(
    *,
    status: WorkspaceStatus = WorkspaceStatus.ACTIVE,
    root_path: Path | None = None,
) -> Workspace:
    ws_id = WorkspaceId.generate()
    return Workspace(
        id=ws_id,
        name="test-ws",
        root_path=root_path or Path("."),  # CWD always exists
        status=status,
        watch_config=WatchConfiguration(),
    )


def _make_event_bus() -> MagicMock:
    bus = MagicMock()
    bus.emit = AsyncMock()
    return bus


# ── _change_type_str ───────────────────────────────────────────────────────────


class TestChangeTypeStr:
    def test_added(self):
        assert _change_type_str(Change.added) == "added"

    def test_modified(self):
        assert _change_type_str(Change.modified) == "modified"

    def test_deleted(self):
        assert _change_type_str(Change.deleted) == "deleted"


# ── _build_ignore_fn ───────────────────────────────────────────────────────────


class TestBuildIgnoreFn:
    def _make_cfg(self, **kwargs) -> WatchConfiguration:
        return WatchConfiguration(**kwargs)

    def test_ignores_pycache(self):
        cfg = self._make_cfg()
        fn = _build_ignore_fn(cfg)
        # __pycache__ directory
        assert fn(Change.added, "/project/__pycache__/module.cpython-311.pyc") is False

    def test_ignores_git(self):
        cfg = self._make_cfg()
        fn = _build_ignore_fn(cfg)
        assert fn(Change.added, "/project/.git/COMMIT_EDITMSG") is False

    def test_ignores_pyc_pattern(self):
        cfg = self._make_cfg()
        fn = _build_ignore_fn(cfg)
        assert fn(Change.added, "/project/src/module.pyc") is False

    def test_allows_python_file(self):
        cfg = self._make_cfg()
        fn = _build_ignore_fn(cfg)
        assert fn(Change.modified, "/project/src/main.py") is True

    def test_extension_filter_excludes_non_matching(self):
        cfg = self._make_cfg(extensions_filter={"py", "md"})
        fn = _build_ignore_fn(cfg)
        assert fn(Change.added, "/project/file.txt") is False

    def test_extension_filter_allows_matching(self):
        cfg = self._make_cfg(extensions_filter={"py", "md"})
        fn = _build_ignore_fn(cfg)
        assert fn(Change.added, "/project/README.md") is True

    def test_empty_extension_filter_allows_all(self):
        cfg = self._make_cfg(extensions_filter=set())
        fn = _build_ignore_fn(cfg)
        assert fn(Change.added, "/project/file.txt") is True
        assert fn(Change.added, "/project/data.csv") is True


# ── WatcherService ─────────────────────────────────────────────────────────────


@pytest.mark.asyncio
class TestWatcherService:
    async def test_start_workspace_registers_task(self):
        bus = _make_event_bus()
        service = WatcherService(event_bus=bus)
        ws = _make_workspace()

        with patch(
            "neuronvault.infrastructure.filesystem.watcher.awatch",
            return_value=_awatch_that_never_yields(),
        ):
            await service.start_workspace(ws)
            await asyncio.sleep(0.05)  # Let task start

        assert service.is_watching(str(ws.id))
        await service.stop_all()

    async def test_start_workspace_idempotent(self):
        bus = _make_event_bus()
        service = WatcherService(event_bus=bus)
        ws = _make_workspace()

        with patch(
            "neuronvault.infrastructure.filesystem.watcher.awatch",
            return_value=_awatch_that_never_yields(),
        ):
            await service.start_workspace(ws)
            await service.start_workspace(ws)  # Second call — idempotent
            await asyncio.sleep(0.05)

        # Only one task per workspace
        assert len(service.active_workspace_ids) == 1
        await service.stop_all()

    async def test_skip_inactive_workspace(self):
        bus = _make_event_bus()
        service = WatcherService(event_bus=bus)
        ws = _make_workspace(status=WorkspaceStatus.PAUSED)

        await service.start_workspace(ws)
        await asyncio.sleep(0.05)

        assert not service.is_watching(str(ws.id))
        assert service.active_workspace_ids == []

    async def test_skip_nonexistent_root(self):
        bus = _make_event_bus()
        service = WatcherService(event_bus=bus)
        ws = _make_workspace(root_path=Path("/nonexistent/path/xyz"))

        await service.start_workspace(ws)
        await asyncio.sleep(0.05)

        assert not service.is_watching(str(ws.id))

    async def test_stop_workspace(self):
        bus = _make_event_bus()
        service = WatcherService(event_bus=bus)
        ws = _make_workspace()

        with patch(
            "neuronvault.infrastructure.filesystem.watcher.awatch",
            return_value=_awatch_that_never_yields(),
        ):
            await service.start_workspace(ws)
            await asyncio.sleep(0.05)
            assert service.is_watching(str(ws.id))

            await service.stop_workspace(str(ws.id))

        assert not service.is_watching(str(ws.id))

    async def test_stop_all_clears_all_workers(self):
        bus = _make_event_bus()
        service = WatcherService(event_bus=bus)
        ws1 = _make_workspace()
        ws2 = _make_workspace()

        with patch(
            "neuronvault.infrastructure.filesystem.watcher.awatch",
            return_value=_awatch_that_never_yields(),
        ):
            await service.start_workspace(ws1)
            await service.start_workspace(ws2)
            await asyncio.sleep(0.05)

        await service.stop_all()

        assert service.active_workspace_ids == []

    async def test_stop_all_on_empty_service(self):
        """stop_all on empty service should not raise."""
        bus = _make_event_bus()
        service = WatcherService(event_bus=bus)
        await service.stop_all()  # Should not raise


# ── Helpers for mocking awatch ─────────────────────────────────────────────────


async def _awatch_that_never_yields():
    """Async generator that blocks until cancelled — simulates idle watcher."""
    try:
        await asyncio.sleep(3600)
    except asyncio.CancelledError:
        pass
    # Never yields any changes
    return
    yield  # Make it an async generator

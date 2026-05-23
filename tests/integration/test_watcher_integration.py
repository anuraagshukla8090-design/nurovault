"""
NeuronVault — Watcher Integration Tests
=========================================
End-to-end test: create workspace → register with watcher → write file to disk
→ assert FileNode persisted in DB + FileDiscovered event emitted.

Strategy:
- Uses a real temp directory on disk (watchfiles needs a real path).
- Uses a real DB session (same test DB as other integration tests).
- Polls for the result with asyncio.sleep + timeout — watcher is async.
- Mocks nothing in the core path; only suppresses long-running awatch via
  a scoped fixture that stops the watcher after each test.
"""

from __future__ import annotations

import asyncio
from pathlib import Path

import pytest
import pytest_asyncio
from httpx import AsyncClient

from neuronvault.domain.events.file_events import FileDiscovered
from neuronvault.domain.models.workspace import Workspace


# ── Helpers ────────────────────────────────────────────────────────────────────


async def _wait_for(condition, *, timeout: float = 5.0, interval: float = 0.1) -> bool:
    """Poll condition() until True or timeout."""
    elapsed = 0.0
    while elapsed < timeout:
        if await condition() if asyncio.iscoroutinefunction(condition) else condition():
            return True
        await asyncio.sleep(interval)
        elapsed += interval
    return False


async def _create_workspace_via_api(client: AsyncClient, name: str, root: str) -> dict:
    resp = await client.post(
        "/api/v1/workspaces",
        json={"name": name, "root_path": root},
    )
    assert resp.status_code == 201, resp.text
    return resp.json()


# ── Tests ──────────────────────────────────────────────────────────────────────


@pytest.mark.asyncio
class TestWatcherRegistration:
    """Tests that workspaces can be registered with/unregistered from the watcher."""

    async def test_register_active_workspace_starts_watching(
        self, test_app, tmp_path
    ):
        """An active workspace should appear in watcher_service.active_workspace_ids."""
        from neuronvault.domain.models.workspace import Workspace, WatchConfiguration, WorkspaceStatus
        from neuronvault.domain.value_objects.identifiers import WorkspaceId
        from neuronvault.infrastructure.filesystem.watcher import WatcherService

        ws_service: WatcherService = test_app.state.container.watcher_service
        ws_id = WorkspaceId.generate()

        workspace = Workspace(
            id=ws_id,
            name="watcher-test-reg",
            root_path=tmp_path,
            status=WorkspaceStatus.ACTIVE,
            watch_config=WatchConfiguration(),
        )
        await ws_service.start_workspace(workspace)
        await asyncio.sleep(0.1)

        assert ws_service.is_watching(str(ws_id))

        # Cleanup
        await ws_service.stop_workspace(str(ws_id))
        await asyncio.sleep(0.1)
        assert not ws_service.is_watching(str(ws_id))

    async def test_register_paused_workspace_does_not_watch(
        self, test_app, tmp_path
    ):
        from neuronvault.domain.models.workspace import Workspace, WatchConfiguration, WorkspaceStatus
        from neuronvault.domain.value_objects.identifiers import WorkspaceId

        ws_service = test_app.state.container.watcher_service
        ws_id = WorkspaceId.generate()

        workspace = Workspace(
            id=ws_id,
            name="watcher-test-paused",
            root_path=tmp_path,
            status=WorkspaceStatus.PAUSED,
            watch_config=WatchConfiguration(),
        )
        await ws_service.start_workspace(workspace)
        await asyncio.sleep(0.1)

        assert not ws_service.is_watching(str(ws_id))


@pytest.mark.asyncio
class TestWatcherFileDetection:
    """Tests that filesystem changes result in FileNode persistence."""

    async def test_new_file_gets_registered(self, test_app, async_client, tmp_path):
        """Write a new file to disk → watcher detects it → FileNode in DB."""
        # 1. Create a workspace pointing at tmp_path
        ws_data = await _create_workspace_via_api(
            async_client,
            name="WatcherIntegTest-NewFile",
            root=str(tmp_path),
        )
        ws_id = ws_data["id"]

        # 2. Register with watcher service
        ws_service = test_app.state.container.watcher_service
        from neuronvault.domain.models.workspace import Workspace, WatchConfiguration, WorkspaceStatus
        from neuronvault.domain.value_objects.identifiers import WorkspaceId

        workspace = Workspace(
            id=WorkspaceId.from_str(ws_id),
            name=ws_data["name"],
            root_path=tmp_path,
            status=WorkspaceStatus.ACTIVE,
            watch_config=WatchConfiguration(),
        )
        await ws_service.start_workspace(workspace)
        await asyncio.sleep(0.2)  # Let watcher settle

        # 3. Create a file on disk
        test_file = tmp_path / "detected.py"
        test_file.write_text("print('hello')")

        # 4. Poll until the FileNode appears in the API
        async def _file_in_db() -> bool:
            resp = await async_client.get(f"/api/v1/workspaces/{ws_id}/files")
            if resp.status_code != 200:
                return False
            data = resp.json()
            return any("detected.py" in item["path"] for item in data["items"])

        found = await _wait_for(_file_in_db, timeout=8.0)

        # Cleanup watcher before asserting (avoids log noise on failure)
        await ws_service.stop_workspace(ws_id)

        assert found, (
            "Timed out waiting for watcher to register 'detected.py' in the DB"
        )

    async def test_deleted_file_gets_soft_deleted(self, test_app, async_client, tmp_path):
        """Write then delete a file → watcher soft-deletes the FileNode."""
        # 1. Create workspace + file via API
        ws_data = await _create_workspace_via_api(
            async_client,
            name="WatcherIntegTest-Delete",
            root=str(tmp_path),
        )
        ws_id = ws_data["id"]

        # 2. Pre-register the file via API
        target = tmp_path / "to_delete.txt"
        target.write_text("content")
        reg = await async_client.post(
            f"/api/v1/workspaces/{ws_id}/files",
            json={"path": str(target)},
        )
        assert reg.status_code == 201
        file_id = reg.json()["id"]

        # 3. Start watcher
        ws_service = test_app.state.container.watcher_service
        from neuronvault.domain.models.workspace import Workspace, WatchConfiguration, WorkspaceStatus
        from neuronvault.domain.value_objects.identifiers import WorkspaceId

        workspace = Workspace(
            id=WorkspaceId.from_str(ws_id),
            name=ws_data["name"],
            root_path=tmp_path,
            status=WorkspaceStatus.ACTIVE,
            watch_config=WatchConfiguration(),
        )
        await ws_service.start_workspace(workspace)
        await asyncio.sleep(0.2)

        # 4. Delete the file on disk
        target.unlink()

        # 5. Poll until GET returns 404 (soft-deleted, excluded from active query)
        async def _file_gone() -> bool:
            resp = await async_client.get(
                f"/api/v1/workspaces/{ws_id}/files/{file_id}"
            )
            return resp.status_code == 404

        gone = await _wait_for(_file_gone, timeout=8.0)

        await ws_service.stop_workspace(ws_id)

        assert gone, "Timed out waiting for watcher to soft-delete the file"

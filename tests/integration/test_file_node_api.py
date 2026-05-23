"""
NeuronVault — FileNode API Integration Tests
=============================================
Full-stack integration tests: HTTP → use case → repository → SQLite.

Test strategy:
- Each test class sets up a workspace first (required FK constraint).
- Tests share a session-scoped DB but individual tests are independent
  (use unique paths to avoid collisions).
- Covers: registration, listing, get-by-id, error cases, event emission.
"""

from __future__ import annotations

import os
from pathlib import Path
import pytest
from httpx import AsyncClient


def _p(path: str) -> str:
    """Normalize a POSIX-style path for the current platform."""
    return str(Path(path))


# ── Helpers ────────────────────────────────────────────────────────────────────


async def _create_workspace(client: AsyncClient, name: str) -> dict:
    """Create a workspace and return its JSON body."""
    resp = await client.post(
        "/api/v1/workspaces",
        json={"name": name, "root_path": "/tmp/test_ws"},
    )
    assert resp.status_code == 201, resp.text
    return resp.json()


# ── Register FileNode ──────────────────────────────────────────────────────────


@pytest.mark.asyncio
class TestRegisterFileNode:
    async def test_register_returns_201(self, async_client: AsyncClient):
        ws = await _create_workspace(async_client, "FileTest-Register-201")
        ws_id = ws["id"]
        resp = await async_client.post(
            f"/api/v1/workspaces/{ws_id}/files",
            json={"path": "/tmp/test_ws/hello.py"},
        )
        assert resp.status_code == 201, resp.text

    async def test_register_response_shape(self, async_client: AsyncClient):
        ws = await _create_workspace(async_client, "FileTest-Register-Shape")
        ws_id = ws["id"]
        resp = await async_client.post(
            f"/api/v1/workspaces/{ws_id}/files",
            json={"path": "/tmp/test_ws/shape.py"},
        )
        data = resp.json()
        assert "id" in data
        assert data["workspace_id"] == ws_id
        assert data["path"] == _p("/tmp/test_ws/shape.py")
        assert data["name"] == "shape.py"
        assert data["extension"] == ".py"
        assert data["category"] == "code"
        assert data["is_directory"] is False
        assert data["is_indexed"] is False
        assert data["is_embedded"] is False
        assert data["tags"] == []
        assert "first_seen_at" in data

    async def test_register_directory(self, async_client: AsyncClient):
        ws = await _create_workspace(async_client, "FileTest-Register-Dir")
        ws_id = ws["id"]
        resp = await async_client.post(
            f"/api/v1/workspaces/{ws_id}/files",
            json={"path": "/tmp/test_ws/src", "is_directory": True},
        )
        assert resp.status_code == 201
        data = resp.json()
        assert data["is_directory"] is True
        assert data["category"] == "directory"

    async def test_register_duplicate_path_returns_409(self, async_client: AsyncClient):
        ws = await _create_workspace(async_client, "FileTest-Dup")
        ws_id = ws["id"]
        payload = {"path": "/tmp/test_ws/dup.py"}
        r1 = await async_client.post(f"/api/v1/workspaces/{ws_id}/files", json=payload)
        assert r1.status_code == 201
        r2 = await async_client.post(f"/api/v1/workspaces/{ws_id}/files", json=payload)
        assert r2.status_code == 409
        assert r2.json()["error"]["code"] == "CONFLICT"

    async def test_register_nonexistent_workspace_returns_404(self, async_client: AsyncClient):
        import uuid
        fake_ws_id = str(uuid.uuid4())
        resp = await async_client.post(
            f"/api/v1/workspaces/{fake_ws_id}/files",
            json={"path": "/tmp/x/y.py"},
        )
        assert resp.status_code == 404

    async def test_register_empty_path_returns_422(self, async_client: AsyncClient):
        ws = await _create_workspace(async_client, "FileTest-EmptyPath")
        ws_id = ws["id"]
        resp = await async_client.post(
            f"/api/v1/workspaces/{ws_id}/files",
            json={"path": ""},
        )
        assert resp.status_code == 422

    async def test_register_missing_path_returns_422(self, async_client: AsyncClient):
        ws = await _create_workspace(async_client, "FileTest-MissingPath")
        ws_id = ws["id"]
        resp = await async_client.post(
            f"/api/v1/workspaces/{ws_id}/files",
            json={"is_directory": False},
        )
        assert resp.status_code == 422


# ── Get single FileNode ────────────────────────────────────────────────────────


@pytest.mark.asyncio
class TestGetFileNode:
    async def test_get_existing_returns_200(self, async_client: AsyncClient):
        ws = await _create_workspace(async_client, "FileTest-Get-200")
        ws_id = ws["id"]
        post = await async_client.post(
            f"/api/v1/workspaces/{ws_id}/files",
            json={"path": "/tmp/test_ws/get_me.py"},
        )
        file_id = post.json()["id"]
        resp = await async_client.get(
            f"/api/v1/workspaces/{ws_id}/files/{file_id}"
        )
        assert resp.status_code == 200
        assert resp.json()["id"] == file_id

    async def test_get_nonexistent_returns_404(self, async_client: AsyncClient):
        import uuid
        ws = await _create_workspace(async_client, "FileTest-Get-404")
        ws_id = ws["id"]
        resp = await async_client.get(
            f"/api/v1/workspaces/{ws_id}/files/{uuid.uuid4()}"
        )
        assert resp.status_code == 404
        assert resp.json()["error"]["code"] == "NOT_FOUND"

    async def test_get_invalid_uuid_returns_404(self, async_client: AsyncClient):
        ws = await _create_workspace(async_client, "FileTest-Get-BadUUID")
        ws_id = ws["id"]
        resp = await async_client.get(
            f"/api/v1/workspaces/{ws_id}/files/not-a-uuid"
        )
        assert resp.status_code == 404


# ── List FileNodes ─────────────────────────────────────────────────────────────


@pytest.mark.asyncio
class TestListFileNodes:
    async def test_list_returns_200(self, async_client: AsyncClient):
        ws = await _create_workspace(async_client, "FileTest-List-200")
        resp = await async_client.get(f"/api/v1/workspaces/{ws['id']}/files")
        assert resp.status_code == 200

    async def test_list_response_shape(self, async_client: AsyncClient):
        ws = await _create_workspace(async_client, "FileTest-List-Shape")
        resp = await async_client.get(f"/api/v1/workspaces/{ws['id']}/files")
        data = resp.json()
        assert "items" in data
        assert "total" in data
        assert "limit" in data
        assert "offset" in data
        assert "has_more" in data

    async def test_list_includes_registered_file(self, async_client: AsyncClient):
        ws = await _create_workspace(async_client, "FileTest-List-Includes")
        ws_id = ws["id"]
        await async_client.post(
            f"/api/v1/workspaces/{ws_id}/files",
            json={"path": "/tmp/test_ws/included.py"},
        )
        resp = await async_client.get(f"/api/v1/workspaces/{ws_id}/files")
        data = resp.json()
        assert data["total"] >= 1
        paths = [item["path"] for item in data["items"]]
        assert _p("/tmp/test_ws/included.py") in paths

    async def test_list_pagination_limit(self, async_client: AsyncClient):
        ws = await _create_workspace(async_client, "FileTest-List-Page")
        ws_id = ws["id"]
        # Register 3 files
        for i in range(3):
            await async_client.post(
                f"/api/v1/workspaces/{ws_id}/files",
                json={"path": f"/tmp/test_ws/file_{i}.py"},
            )
        resp = await async_client.get(
            f"/api/v1/workspaces/{ws_id}/files?limit=2&offset=0"
        )
        data = resp.json()
        assert len(data["items"]) == 2
        assert data["limit"] == 2
        assert data["total"] == 3
        assert data["has_more"] is True

    async def test_list_nonexistent_workspace_returns_404(self, async_client: AsyncClient):
        import uuid
        resp = await async_client.get(
            f"/api/v1/workspaces/{uuid.uuid4()}/files"
        )
        assert resp.status_code == 404

    async def test_list_invalid_limit_returns_422(self, async_client: AsyncClient):
        ws = await _create_workspace(async_client, "FileTest-List-BadLimit")
        resp = await async_client.get(
            f"/api/v1/workspaces/{ws['id']}/files?limit=0"
        )
        assert resp.status_code == 422

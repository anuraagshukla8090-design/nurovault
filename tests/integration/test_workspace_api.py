"""
NeuronVault — Workspace API Integration Tests
===============================================
End-to-end tests against the real FastAPI app with an in-memory SQLite DB.
Tests the full stack: HTTP → router → use case → repository → DB → response.

Uses httpx AsyncClient (via ASGITransport) — no network, no live server.
"""

from __future__ import annotations

import pytest
import pytest_asyncio


pytestmark = pytest.mark.anyio


# ── Helpers ───────────────────────────────────────────────────────────────────


def _workspace_payload(
    name: str = "Test Workspace",
    root_path: str = "C:/Users/test/projects",
    description: str | None = "Integration test workspace",
) -> dict:
    return {"name": name, "root_path": root_path, "description": description}


# ── POST /api/v1/workspaces ───────────────────────────────────────────────────


class TestCreateWorkspace:
    async def test_create_returns_201(self, async_client):
        resp = await async_client.post(
            "/api/v1/workspaces",
            json=_workspace_payload(name="CreateTest201"),
        )
        assert resp.status_code == 201, resp.text

    async def test_create_response_shape(self, async_client):
        resp = await async_client.post(
            "/api/v1/workspaces",
            json=_workspace_payload(name="ShapeTest"),
        )
        assert resp.status_code == 201
        data = resp.json()

        # Required fields present
        assert "id" in data
        assert data["name"] == "ShapeTest"
        assert "root_path" in data
        assert data["status"] == "active"
        assert data["total_files"] == 0
        assert data["indexed_files"] == 0
        assert data["index_progress"] == 1.0  # no files → 100%
        assert "created_at" in data

    async def test_create_with_icon(self, async_client):
        payload = _workspace_payload(name="IconWorkspace")
        payload["icon"] = "🗂️"
        resp = await async_client.post("/api/v1/workspaces", json=payload)
        assert resp.status_code == 201
        assert resp.json()["icon"] == "🗂️"

    async def test_create_duplicate_name_returns_409(self, async_client):
        payload = _workspace_payload(name="DuplicateWorkspace")
        resp1 = await async_client.post("/api/v1/workspaces", json=payload)
        assert resp1.status_code == 201

        resp2 = await async_client.post("/api/v1/workspaces", json=payload)
        assert resp2.status_code == 409

        error = resp2.json()
        assert "error" in error
        assert error["error"]["code"] == "CONFLICT"

    async def test_create_missing_name_returns_422(self, async_client):
        resp = await async_client.post(
            "/api/v1/workspaces",
            json={"root_path": "/tmp/test"},  # name missing
        )
        assert resp.status_code == 422

    async def test_create_empty_name_returns_422(self, async_client):
        resp = await async_client.post(
            "/api/v1/workspaces",
            json={"name": "", "root_path": "/tmp/test"},
        )
        assert resp.status_code == 422

    async def test_create_missing_root_path_returns_422(self, async_client):
        resp = await async_client.post(
            "/api/v1/workspaces",
            json={"name": "NoPath"},
        )
        assert resp.status_code == 422

    async def test_correlation_id_in_response_header(self, async_client):
        resp = await async_client.post(
            "/api/v1/workspaces",
            json=_workspace_payload(name="CorrelationTest"),
        )
        assert "x-correlation-id" in resp.headers


# ── GET /api/v1/workspaces/{id} ───────────────────────────────────────────────


class TestGetWorkspace:
    async def test_get_existing_returns_200(self, async_client):
        # Create first
        create_resp = await async_client.post(
            "/api/v1/workspaces",
            json=_workspace_payload(name="GetSingleWorkspace"),
        )
        assert create_resp.status_code == 201
        workspace_id = create_resp.json()["id"]

        # Fetch by ID
        get_resp = await async_client.get(f"/api/v1/workspaces/{workspace_id}")
        assert get_resp.status_code == 200

        data = get_resp.json()
        assert data["id"] == workspace_id
        assert data["name"] == "GetSingleWorkspace"

    async def test_get_nonexistent_returns_404(self, async_client):
        import uuid
        fake_id = str(uuid.uuid4())
        resp = await async_client.get(f"/api/v1/workspaces/{fake_id}")
        assert resp.status_code == 404

        error = resp.json()
        assert error["error"]["code"] == "NOT_FOUND"

    async def test_get_invalid_uuid_returns_404(self, async_client):
        resp = await async_client.get("/api/v1/workspaces/not-a-real-uuid-at-all")
        assert resp.status_code == 404


# ── GET /api/v1/workspaces ────────────────────────────────────────────────────


class TestListWorkspaces:
    async def test_list_returns_200(self, async_client):
        resp = await async_client.get("/api/v1/workspaces")
        assert resp.status_code == 200

    async def test_list_response_shape(self, async_client):
        resp = await async_client.get("/api/v1/workspaces")
        data = resp.json()
        assert "items" in data
        assert "total" in data
        assert "limit" in data
        assert "offset" in data
        assert "has_more" in data

    async def test_list_includes_created_workspace(self, async_client):
        # Create a workspace with a unique name
        unique_name = "ListIncludeTest_" + __import__("uuid").uuid4().hex[:8]
        await async_client.post(
            "/api/v1/workspaces",
            json=_workspace_payload(name=unique_name),
        )

        # Use a large limit so the new workspace is always in the result,
        # regardless of how many workspaces other tests have created in the
        # shared test session.
        resp = await async_client.get("/api/v1/workspaces?limit=200&offset=0")
        assert resp.status_code == 200
        names = [ws["name"] for ws in resp.json()["items"]]
        assert unique_name in names


    async def test_list_pagination_limit(self, async_client):
        resp = await async_client.get("/api/v1/workspaces?limit=1&offset=0")
        assert resp.status_code == 200
        data = resp.json()
        assert len(data["items"]) <= 1
        assert data["limit"] == 1

    async def test_list_invalid_limit_returns_422(self, async_client):
        resp = await async_client.get("/api/v1/workspaces?limit=0")
        assert resp.status_code == 422

    async def test_list_has_more_flag(self, async_client):
        # Create 2 workspaces to ensure at least 2 exist
        for i in range(2):
            await async_client.post(
                "/api/v1/workspaces",
                json=_workspace_payload(name=f"HasMoreTest_{i}_{__import__('uuid').uuid4().hex[:6]}"),
            )

        # Fetch with limit=1
        resp = await async_client.get("/api/v1/workspaces?limit=1&offset=0")
        data = resp.json()
        if data["total"] > 1:
            assert data["has_more"] is True

        # Fetch all
        resp_all = await async_client.get(f"/api/v1/workspaces?limit=200&offset=0")
        data_all = resp_all.json()
        assert data_all["has_more"] is False


# ── System endpoints still work ───────────────────────────────────────────────


class TestSystemEndpointsStillWork:
    """Regression tests — adding the workspaces router must not break existing endpoints."""

    async def test_health(self, async_client):
        resp = await async_client.get("/api/v1/system/health")
        assert resp.status_code == 200
        assert resp.json()["status"] == "healthy"

    async def test_ready(self, async_client):
        resp = await async_client.get("/api/v1/system/ready")
        assert resp.status_code == 200
        assert resp.json()["checks"]["database"] == "ok"

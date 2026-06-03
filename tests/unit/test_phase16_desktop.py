"""
Unit tests — Settings + Onboarding APIs (Phase 16)
===================================================
Tests the new /settings and /onboarding REST endpoints using the existing
test client infrastructure.
"""

from __future__ import annotations

import pytest
from httpx import AsyncClient


# ── Settings API ──────────────────────────────────────────────────────────────


@pytest.mark.asyncio
async def test_get_settings(async_client: AsyncClient) -> None:
    """GET /api/v1/settings returns a valid settings snapshot."""
    resp = await async_client.get("/api/v1/settings")
    assert resp.status_code == 200
    data = resp.json()

    # Top-level structure
    assert "llm" in data
    assert "diagnostics" in data

    # LLM sub-fields
    llm = data["llm"]
    assert "provider" in llm
    assert "has_openai_key" in llm
    assert isinstance(llm["has_openai_key"], bool)

    # Diagnostics sub-fields
    diag = data["diagnostics"]
    assert "app_version" in diag
    assert "python_version" in diag


@pytest.mark.asyncio
async def test_patch_settings_provider(async_client: AsyncClient) -> None:
    """PATCH /api/v1/settings updates the LLM provider."""
    resp = await async_client.patch(
        "/api/v1/settings",
        json={"llm": {"provider": "none"}},
    )
    assert resp.status_code == 200
    data = resp.json()
    assert data["ok"] is True
    assert "llm.provider" in data["updated_fields"]
    assert data["settings"]["llm"]["provider"] == "none"


@pytest.mark.asyncio
async def test_patch_settings_invalid_provider(async_client: AsyncClient) -> None:
    """PATCH /api/v1/settings rejects unknown provider."""
    resp = await async_client.patch(
        "/api/v1/settings",
        json={"llm": {"provider": "invalid_provider_xyz"}},
    )
    assert resp.status_code == 422  # Pydantic validation error


@pytest.mark.asyncio
async def test_test_llm_none(async_client: AsyncClient) -> None:
    """POST /api/v1/settings/test-llm returns ok for 'none' provider."""
    resp = await async_client.post(
        "/api/v1/settings/test-llm",
        json={"provider": "none"},
    )
    assert resp.status_code == 200
    data = resp.json()
    assert data["ok"] is True
    assert data["provider"] == "none"
    assert data["latency_ms"] == 0.0


@pytest.mark.asyncio
async def test_test_llm_ollama_unreachable(async_client: AsyncClient) -> None:
    """POST /api/v1/settings/test-llm returns ok=False for unreachable Ollama."""
    resp = await async_client.post(
        "/api/v1/settings/test-llm",
        json={
            "provider": "ollama",
            "ollama_base_url": "http://127.0.0.1:1",  # Nothing listening here
        },
    )
    assert resp.status_code == 200
    data = resp.json()
    assert data["ok"] is False
    assert data["provider"] == "ollama"
    assert data["error"] is not None


# ── Onboarding API ────────────────────────────────────────────────────────────


@pytest.mark.asyncio
async def test_onboarding_status(async_client: AsyncClient) -> None:
    """GET /api/v1/onboarding/status returns current step."""
    resp = await async_client.get("/api/v1/onboarding/status")
    assert resp.status_code == 200
    data = resp.json()
    assert "completed" in data
    assert "current_step" in data
    assert isinstance(data["completed"], bool)
    assert 1 <= data["current_step"] <= 6


@pytest.mark.asyncio
async def test_onboarding_step_update(async_client: AsyncClient) -> None:
    """POST /api/v1/onboarding/step updates the current step."""
    resp = await async_client.post("/api/v1/onboarding/step", json={"step": 3})
    assert resp.status_code == 200
    data = resp.json()
    assert data["current_step"] == 3


@pytest.mark.asyncio
async def test_onboarding_step_invalid(async_client: AsyncClient) -> None:
    """POST /api/v1/onboarding/step rejects out-of-range step."""
    resp = await async_client.post("/api/v1/onboarding/step", json={"step": 99})
    assert resp.status_code == 422


@pytest.mark.asyncio
async def test_onboarding_complete_skip(async_client: AsyncClient) -> None:
    """POST /api/v1/onboarding/complete (skipped) marks onboarding done."""
    resp = await async_client.post(
        "/api/v1/onboarding/complete",
        json={"skipped": True},
    )
    assert resp.status_code == 200
    data = resp.json()
    assert data["ok"] is True
    assert data["redirect_to"] == "/"


@pytest.mark.asyncio
async def test_onboarding_reset(async_client: AsyncClient) -> None:
    """POST /api/v1/onboarding/reset resets completed flag."""
    # First complete it
    await async_client.post("/api/v1/onboarding/complete", json={"skipped": True})
    # Then reset
    resp = await async_client.post("/api/v1/onboarding/reset", json={})
    assert resp.status_code == 200
    data = resp.json()
    assert data["completed"] is False
    assert data["current_step"] == 1


@pytest.mark.asyncio
async def test_onboarding_demo_workspace(async_client: AsyncClient) -> None:
    """GET /api/v1/onboarding/demo-workspace returns a valid path."""
    resp = await async_client.get("/api/v1/onboarding/demo-workspace")
    assert resp.status_code == 200
    data = resp.json()
    assert "suggested_path" in data
    assert "exists" in data
    assert "display_name" in data
    assert len(data["suggested_path"]) > 0


# ── Enhanced health endpoint ──────────────────────────────────────────────────


@pytest.mark.asyncio
async def test_health_rich_diagnostics(async_client: AsyncClient) -> None:
    """GET /api/v1/system/health returns richer Phase 16 fields."""
    resp = await async_client.get("/api/v1/system/health")
    assert resp.status_code == 200
    data = resp.json()

    # Legacy fields still present
    assert "status" in data
    assert "version" in data
    assert "uptime_seconds" in data

    # New Phase 16 diagnostic fields
    assert "python_version" in data
    assert "db_status" in data
    assert "db_path" in data
    assert "watcher_active_workspaces" in data
    assert "scheduler_active_jobs" in data
    assert "llm_provider" in data

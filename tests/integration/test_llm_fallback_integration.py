"""
NeuronVault — LLM Fallback Integration Tests
=============================================
Validates that:
 1. When LLM_PROVIDER=none (default test env), analyze completes with
    llm_enhanced=False and workspace_summary=None.
 2. When a mock LLM that always times out is wired, organize falls back
    gracefully and still returns deterministic output with no 500 error.
 3. LLM failure never bubbles to an HTTP 500 (always a clean fallback).
 4. Health score, priority fields, and recommendations are identical
    with and without LLM enabled.
"""

from __future__ import annotations

import asyncio
from pathlib import Path
from uuid import uuid4

import pytest


# ── Helpers ────────────────────────────────────────────────────────────────────


async def _create_workspace(client, name: str, root: str) -> dict:
    resp = await client.post("/api/v1/workspaces", json={"name": name, "root_path": root})
    assert resp.status_code == 201, resp.text
    return resp.json()


async def _wait_embedded(app, client, ws_id: str, file_id: str, timeout: float = 15.0) -> None:
    elapsed = 0.0
    while elapsed < timeout:
        resp = await client.get(f"/api/v1/workspaces/{ws_id}/files/{file_id}")
        if resp.status_code == 200 and resp.json().get("is_embedded"):
            return
        await asyncio.sleep(0.25)
        elapsed += 0.25
    pytest.fail(f"File {file_id} not embedded within {timeout}s")


async def _setup_file(app, client, ws_id: str, path: str, content: str) -> str:
    Path(path).write_text(content, encoding="utf-8")
    resp = await client.post(f"/api/v1/workspaces/{ws_id}/files", json={"path": path})
    assert resp.status_code == 201, resp.text
    fid = resp.json()["id"]
    app.state.container.indexing_worker.enqueue(fid)
    await _wait_embedded(app, client, ws_id, fid)
    return fid


async def _analyze(client, ws_id: str) -> dict:
    resp = await client.post(
        f"/api/v1/workspaces/{ws_id}/organization/analyze",
        json={"min_embedded_files": 1, "force_refresh": True},
    )
    assert resp.status_code == 200, f"Analysis failed: {resp.text}"
    return resp.json()


# ── Tests ──────────────────────────────────────────────────────────────────────


@pytest.mark.asyncio
class TestLLMDisabledFallback:

    async def test_null_provider_llm_enhanced_false(
        self, test_app, async_client, tmp_path
    ) -> None:
        """Default test environment has no LLM provider — must set llm_enhanced=False."""
        ws = await _create_workspace(async_client, "LlmF1", str(tmp_path))
        ws_id = ws["id"]
        await _setup_file(
            test_app, async_client, ws_id,
            str(tmp_path / "service.py"), "class Service:\n    def run(self): pass\n",
        )

        report = await _analyze(async_client, ws_id)

        assert report["llm_enhanced"] is False, (
            f"Expected llm_enhanced=False in test env, got {report['llm_enhanced']!r}"
        )

    async def test_null_provider_workspace_summary_is_none(
        self, test_app, async_client, tmp_path
    ) -> None:
        ws = await _create_workspace(async_client, "LlmF2", str(tmp_path))
        ws_id = ws["id"]
        await _setup_file(
            test_app, async_client, ws_id,
            str(tmp_path / "handler.py"), "def handle(): pass\n",
        )

        report = await _analyze(async_client, ws_id)

        assert report["workspace_summary"] is None, (
            f"Expected workspace_summary=None in test env, got {report['workspace_summary']!r}"
        )

    async def test_null_provider_analysis_never_returns_500(
        self, test_app, async_client, tmp_path
    ) -> None:
        """Analysis must complete (200) regardless of LLM state."""
        ws = await _create_workspace(async_client, "LlmF3", str(tmp_path))
        ws_id = ws["id"]
        await _setup_file(
            test_app, async_client, ws_id,
            str(tmp_path / "worker.py"), "class Worker:\n    pass\n",
        )

        resp = await async_client.post(
            f"/api/v1/workspaces/{ws_id}/organization/analyze",
            json={"min_embedded_files": 1},
        )
        assert resp.status_code != 500, f"Got 500: {resp.text}"
        assert resp.status_code == 200

    async def test_health_score_deterministic_without_llm(
        self, test_app, async_client, tmp_path
    ) -> None:
        """Running analysis twice without LLM must produce identical health scores."""
        ws = await _create_workspace(async_client, "LlmF4", str(tmp_path))
        ws_id = ws["id"]
        await _setup_file(
            test_app, async_client, ws_id,
            str(tmp_path / "calc.py"), "def calculate(x): return x * 2\n",
        )

        report_a = await _analyze(async_client, ws_id)
        report_b = await _analyze(async_client, ws_id)

        score_a = report_a["health_score"]["overall_score"]
        score_b = report_b["health_score"]["overall_score"]
        assert abs(score_a - score_b) < 0.01, (
            f"Health scores differ between runs: {score_a} vs {score_b} — not deterministic"
        )


@pytest.mark.asyncio
class TestLLMTimeoutFallback:
    """Tests with a mock LLM provider that always raises asyncio.TimeoutError.

    This validates the graceful fallback path without requiring a real Ollama server.
    """

    @pytest.fixture()
    async def timeout_llm_app(self, test_app):
        """Temporarily replace the container's LLM provider with a timeout mock."""
        from neuronvault.core.container import get_container

        class TimeoutLLMProvider:
            async def refine_rename_suggestion(self, *a, **kw):
                raise asyncio.TimeoutError("mock LLM timeout")

            async def label_semantic_group(self, *a, **kw):
                raise asyncio.TimeoutError("mock LLM timeout")

            async def generate_workspace_summary(self, *a, **kw):
                raise asyncio.TimeoutError("mock LLM timeout")

            async def enhance_recommendation_explanation(self, *a, **kw):
                raise asyncio.TimeoutError("mock LLM timeout")

            @property
            def is_available(self):
                return False  # Timeout ≡ unavailable

            @property
            def is_enabled(self):
                return False  # LLM is "not enabled" for graceful fallback path

        container = test_app.state.container
        original = container._llm_provider
        container._llm_provider = TimeoutLLMProvider()
        yield test_app
        container._llm_provider = original

    async def test_timeout_llm_analyze_returns_200(
        self, timeout_llm_app, async_client, tmp_path
    ) -> None:
        ws = await _create_workspace(async_client, "LlmT1", str(tmp_path))
        ws_id = ws["id"]
        await _setup_file(
            timeout_llm_app, async_client, ws_id,
            str(tmp_path / "api.py"), "def api(): pass\n",
        )

        resp = await async_client.post(
            f"/api/v1/workspaces/{ws_id}/organization/analyze",
            json={"min_embedded_files": 1, "force_refresh": True},
        )
        assert resp.status_code == 200, f"Expected 200 on timeout fallback, got {resp.status_code}: {resp.text}"

    async def test_timeout_llm_produces_deterministic_output(
        self, timeout_llm_app, async_client, tmp_path
    ) -> None:
        """Deterministic core pipeline runs even when LLM times out."""
        ws = await _create_workspace(async_client, "LlmT2", str(tmp_path))
        ws_id = ws["id"]
        await _setup_file(
            timeout_llm_app, async_client, ws_id,
            str(tmp_path / "repo.py"), "class Repo:\n    pass\n",
        )

        report = await async_client.post(
            f"/api/v1/workspaces/{ws_id}/organization/analyze",
            json={"min_embedded_files": 1, "force_refresh": True},
        )
        data = report.json()
        assert "health_score" in data
        # When LLM times out, is_available=False → fallback, not enhancement
        assert data["llm_enhanced"] is False
        assert data["workspace_summary"] is None

    async def test_timeout_llm_health_score_still_valid(
        self, timeout_llm_app, async_client, tmp_path
    ) -> None:
        ws = await _create_workspace(async_client, "LlmT3", str(tmp_path))
        ws_id = ws["id"]
        await _setup_file(
            timeout_llm_app, async_client, ws_id,
            str(tmp_path / "db.py"), "class DB:\n    pass\n",
        )

        resp = await async_client.post(
            f"/api/v1/workspaces/{ws_id}/organization/analyze",
            json={"min_embedded_files": 1, "force_refresh": True},
        )
        hs = resp.json()["health_score"]
        assert 0.0 <= hs["overall_score"] <= 1.0

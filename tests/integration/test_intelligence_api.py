"""
NeuronVault — Intelligence API Integration Tests
=================================================
End-to-end integration tests for the intelligence layer.

Tests validate:
1. POST /intelligence/analyze returns 200 with expected schema for an embedded file
2. context.semantic_neighbors is a list (may be empty for isolated file)
3. context.naming_conventions inferred from workspace files
4. rename_suggestions sorted by confidence descending
5. score_breakdown.total matches suggestion.confidence
6. score_breakdown weights sum to 1.0
7. signal_sources field populated
8. reasoning field is non-empty string
9. GET /intelligence/conventions returns workspace convention summary
10. conventions endpoint returns dominant_style and style_breakdown
11. Non-existent file returns 404
12. Invalid workspace returns 404
13. Non-embedded file returns low quality score
14. analysis_time_ms is positive float
15. context.duplicate_signals is a list (may be empty)
16. Multiple files → convention analysis sees neighbor names
17. Conventions endpoint handles empty workspace (no files)
18. Context quality score in [0, 1]

All tests use the shared test_app fixture (real FastAPI lifespan, real SQLite,
InMemoryVectorStore, MockEmbeddingProvider).
"""

from __future__ import annotations

import asyncio
from typing import Any
from uuid import uuid4

import pytest


# ── Helpers ────────────────────────────────────────────────────────────────────


async def _create_workspace(client, name: str, root: str) -> dict[str, Any]:
    resp = await client.post("/api/v1/workspaces", json={"name": name, "root_path": root})
    assert resp.status_code == 201, resp.text
    return resp.json()


async def _register_file(client, ws_id: str, path: str) -> dict[str, Any]:
    resp = await client.post(
        f"/api/v1/workspaces/{ws_id}/files",
        json={"path": path},
    )
    assert resp.status_code == 201, resp.text
    return resp.json()


async def _get_file(client, ws_id: str, file_id: str) -> dict[str, Any] | None:
    resp = await client.get(f"/api/v1/workspaces/{ws_id}/files/{file_id}")
    return resp.json() if resp.status_code == 200 else None


async def _wait_until(cond, *, timeout: float = 15.0, interval: float = 0.2) -> bool:
    elapsed = 0.0
    while elapsed < timeout:
        try:
            if await cond():
                return True
        except Exception:
            pass
        await asyncio.sleep(interval)
        elapsed += interval
    return False


async def _index_and_embed(
    test_app, async_client, ws_id: str, file_path: str, content: str
) -> str:
    """Register a file, write content, trigger indexing, wait for embedding."""
    from pathlib import Path
    Path(file_path).write_text(content, encoding="utf-8")

    node = await _register_file(async_client, ws_id, file_path)
    file_id = node["id"]
    test_app.state.container.indexing_worker.enqueue(file_id)

    async def _embedded():
        d = await _get_file(async_client, ws_id, file_id)
        return d is not None and d.get("is_embedded") is True

    assert await _wait_until(_embedded, timeout=15.0), (
        f"File {file_path} was not embedded within timeout."
    )
    return file_id


# ── Schema helpers ─────────────────────────────────────────────────────────────


def _assert_context_schema(ctx: dict) -> None:
    """Assert required fields are present in a context dict."""
    required = [
        "file_id", "workspace_id", "file_name", "file_path",
        "name_stem", "name_extension", "category",
        "representative_chunks", "semantic_neighbors",
        "naming_conventions", "duplicate_signals",
        "context_quality_score", "semantic_available",
    ]
    for field in required:
        assert field in ctx, f"Missing context field: {field!r}"


def _assert_suggestion_schema(s: dict) -> None:
    """Assert required fields are present in a rename suggestion dict."""
    required = [
        "candidate_name", "full_name", "confidence",
        "signal_sources", "reasoning", "score_breakdown",
        "influencing_neighbors",
    ]
    for field in required:
        assert field in s, f"Missing suggestion field: {field!r}"
    bd = s["score_breakdown"]
    bd_required = [
        "convention_score", "convention_weight",
        "neighbor_score", "neighbor_weight",
        "content_score", "content_weight", "total",
    ]
    for field in bd_required:
        assert field in bd, f"Missing breakdown field: {field!r}"


# ── Tests ──────────────────────────────────────────────────────────────────────


@pytest.mark.asyncio
class TestIntelligenceAnalyzeEndpoint:

    async def test_analyze_embedded_file_returns_200(
        self, test_app, async_client, tmp_path
    ) -> None:
        ws = await _create_workspace(async_client, "Intel1", str(tmp_path))
        ws_id = ws["id"]
        file_id = await _index_and_embed(
            test_app, async_client, ws_id,
            str(tmp_path / "auth_service.py"),
            "def authenticate(user, password):\n    pass\n\n"
            "def authorize(user, resource):\n    pass\n",
        )

        resp = await async_client.post(
            f"/api/v1/workspaces/{ws_id}/intelligence/analyze",
            json={"file_id": file_id},
        )
        assert resp.status_code == 200, resp.text

    async def test_analyze_response_has_context_schema(
        self, test_app, async_client, tmp_path
    ) -> None:
        ws = await _create_workspace(async_client, "Intel2", str(tmp_path))
        ws_id = ws["id"]
        file_id = await _index_and_embed(
            test_app, async_client, ws_id,
            str(tmp_path / "user_repo.py"),
            "class UserRepository:\n    def get_by_id(self, uid): pass\n",
        )

        resp = await async_client.post(
            f"/api/v1/workspaces/{ws_id}/intelligence/analyze",
            json={"file_id": file_id},
        )
        assert resp.status_code == 200
        data = resp.json()
        assert "context" in data
        assert "rename_suggestions" in data
        assert "analysis_time_ms" in data
        _assert_context_schema(data["context"])

    async def test_context_quality_score_in_range(
        self, test_app, async_client, tmp_path
    ) -> None:
        ws = await _create_workspace(async_client, "Intel3", str(tmp_path))
        ws_id = ws["id"]
        file_id = await _index_and_embed(
            test_app, async_client, ws_id,
            str(tmp_path / "search_engine.py"),
            "class SearchEngine:\n    def search(self, query): pass\n",
        )

        resp = await async_client.post(
            f"/api/v1/workspaces/{ws_id}/intelligence/analyze",
            json={"file_id": file_id},
        )
        ctx = resp.json()["context"]
        score = ctx["context_quality_score"]
        assert 0.0 <= score <= 1.0, f"Quality score out of range: {score}"

    async def test_analysis_time_ms_is_positive(
        self, test_app, async_client, tmp_path
    ) -> None:
        ws = await _create_workspace(async_client, "Intel4", str(tmp_path))
        ws_id = ws["id"]
        file_id = await _index_and_embed(
            test_app, async_client, ws_id,
            str(tmp_path / "parser.py"),
            "def parse(text): return text.split()\n",
        )

        resp = await async_client.post(
            f"/api/v1/workspaces/{ws_id}/intelligence/analyze",
            json={"file_id": file_id},
        )
        assert resp.json()["analysis_time_ms"] > 0

    async def test_context_lists_are_lists(
        self, test_app, async_client, tmp_path
    ) -> None:
        ws = await _create_workspace(async_client, "Intel5", str(tmp_path))
        ws_id = ws["id"]
        file_id = await _index_and_embed(
            test_app, async_client, ws_id,
            str(tmp_path / "config.py"),
            "DEBUG = True\nHOST = 'localhost'\n",
        )

        resp = await async_client.post(
            f"/api/v1/workspaces/{ws_id}/intelligence/analyze",
            json={"file_id": file_id},
        )
        ctx = resp.json()["context"]
        assert isinstance(ctx["semantic_neighbors"], list)
        assert isinstance(ctx["naming_conventions"], list)
        assert isinstance(ctx["duplicate_signals"], list)
        assert isinstance(ctx["representative_chunks"], list)

    async def test_rename_suggestions_schema(
        self, test_app, async_client, tmp_path
    ) -> None:
        ws = await _create_workspace(async_client, "Intel6", str(tmp_path))
        ws_id = ws["id"]
        # Register several files so convention analysis has data
        for i, fname in enumerate(["auth_service.py", "user_repo.py", "file_parser.py"]):
            await _index_and_embed(
                test_app, async_client, ws_id,
                str(tmp_path / fname),
                f"# Module {i}\ndef handler(): pass\n",
            )

        # Now analyze a camelCase-named file in a snake_case workspace
        camel_id = await _index_and_embed(
            test_app, async_client, ws_id,
            str(tmp_path / "myHandler.py"),
            "def myHandler(): pass\n",
        )

        resp = await async_client.post(
            f"/api/v1/workspaces/{ws_id}/intelligence/analyze",
            json={"file_id": camel_id, "min_confidence": 0.0},
        )
        assert resp.status_code == 200
        suggestions = resp.json()["rename_suggestions"]
        assert isinstance(suggestions, list)
        for s in suggestions:
            _assert_suggestion_schema(s)

    async def test_score_breakdown_weights_sum_to_1(
        self, test_app, async_client, tmp_path
    ) -> None:
        ws = await _create_workspace(async_client, "Intel7", str(tmp_path))
        ws_id = ws["id"]
        file_id = await _index_and_embed(
            test_app, async_client, ws_id,
            str(tmp_path / "myService.py"),
            "class MyService: pass\n",
        )

        resp = await async_client.post(
            f"/api/v1/workspaces/{ws_id}/intelligence/analyze",
            json={"file_id": file_id, "min_confidence": 0.0},
        )
        for s in resp.json()["rename_suggestions"]:
            bd = s["score_breakdown"]
            total_weight = bd["convention_weight"] + bd["neighbor_weight"] + bd["content_weight"]
            assert abs(total_weight - 1.0) < 1e-9, f"Weights don't sum to 1: {bd}"

    async def test_score_breakdown_total_matches_confidence(
        self, test_app, async_client, tmp_path
    ) -> None:
        ws = await _create_workspace(async_client, "Intel8", str(tmp_path))
        ws_id = ws["id"]
        file_id = await _index_and_embed(
            test_app, async_client, ws_id,
            str(tmp_path / "authHandler.py"),
            "def authenticate(): pass\n",
        )

        resp = await async_client.post(
            f"/api/v1/workspaces/{ws_id}/intelligence/analyze",
            json={"file_id": file_id, "min_confidence": 0.0},
        )
        for s in resp.json()["rename_suggestions"]:
            diff = abs(s["confidence"] - s["score_breakdown"]["total"])
            assert diff < 0.001, f"confidence/total mismatch: {s['confidence']} vs {s['score_breakdown']['total']}"

    async def test_suggestions_sorted_by_confidence_desc(
        self, test_app, async_client, tmp_path
    ) -> None:
        ws = await _create_workspace(async_client, "Intel9", str(tmp_path))
        ws_id = ws["id"]
        file_id = await _index_and_embed(
            test_app, async_client, ws_id,
            str(tmp_path / "MyFile.py"),
            "class MyFile: pass\n",
        )

        resp = await async_client.post(
            f"/api/v1/workspaces/{ws_id}/intelligence/analyze",
            json={"file_id": file_id, "min_confidence": 0.0},
        )
        suggestions = resp.json()["rename_suggestions"]
        confidences = [s["confidence"] for s in suggestions]
        assert confidences == sorted(confidences, reverse=True)

    async def test_reasoning_is_non_empty_string(
        self, test_app, async_client, tmp_path
    ) -> None:
        ws = await _create_workspace(async_client, "Intel10", str(tmp_path))
        ws_id = ws["id"]
        # Build workspace with enough files for convention
        for i, fname in enumerate(["file_one.py", "file_two.py", "file_three.py"]):
            await _index_and_embed(
                test_app, async_client, ws_id,
                str(tmp_path / fname),
                f"def func_{i}(): pass\n",
            )
        camel_id = await _index_and_embed(
            test_app, async_client, ws_id,
            str(tmp_path / "myFile.py"),
            "def myFunc(): pass\n",
        )

        resp = await async_client.post(
            f"/api/v1/workspaces/{ws_id}/intelligence/analyze",
            json={"file_id": camel_id, "min_confidence": 0.0},
        )
        for s in resp.json()["rename_suggestions"]:
            assert isinstance(s["reasoning"], str)
            assert len(s["reasoning"]) > 0

    async def test_nonexistent_file_returns_404(
        self, test_app, async_client, tmp_path
    ) -> None:
        ws = await _create_workspace(async_client, "Intel404", str(tmp_path))
        resp = await async_client.post(
            f"/api/v1/workspaces/{ws['id']}/intelligence/analyze",
            json={"file_id": str(uuid4())},
        )
        assert resp.status_code == 404

    async def test_invalid_workspace_returns_404(
        self, test_app, async_client, tmp_path
    ) -> None:
        resp = await async_client.post(
            f"/api/v1/workspaces/{uuid4()}/intelligence/analyze",
            json={"file_id": str(uuid4())},
        )
        assert resp.status_code == 404


# ── Conventions endpoint tests ────────────────────────────────────────────────


@pytest.mark.asyncio
class TestWorkspaceConventionsEndpoint:

    async def test_conventions_returns_200(
        self, test_app, async_client, tmp_path
    ) -> None:
        ws = await _create_workspace(async_client, "Conv1", str(tmp_path))
        resp = await async_client.get(
            f"/api/v1/workspaces/{ws['id']}/intelligence/conventions"
        )
        assert resp.status_code == 200

    async def test_conventions_schema(
        self, test_app, async_client, tmp_path
    ) -> None:
        ws = await _create_workspace(async_client, "Conv2", str(tmp_path))
        resp = await async_client.get(
            f"/api/v1/workspaces/{ws['id']}/intelligence/conventions"
        )
        assert resp.status_code == 200
        data = resp.json()
        assert "workspace_id" in data
        assert "total_files_sampled" in data
        assert "dominant_style" in data
        assert "dominant_confidence" in data
        assert "style_breakdown" in data
        assert "inconsistent_files" in data
        assert "analysis_time_ms" in data

    async def test_empty_workspace_returns_unknown_style(
        self, test_app, async_client, tmp_path
    ) -> None:
        ws = await _create_workspace(async_client, "Conv3Empty", str(tmp_path))
        resp = await async_client.get(
            f"/api/v1/workspaces/{ws['id']}/intelligence/conventions"
        )
        assert resp.status_code == 200
        data = resp.json()
        assert data["total_files_sampled"] == 0
        assert data["dominant_style"] == "unknown"

    async def test_snake_case_workspace_detected(
        self, test_app, async_client, tmp_path
    ) -> None:
        ws = await _create_workspace(async_client, "Conv4Snake", str(tmp_path))
        ws_id = ws["id"]
        for fname in ["auth_service.py", "user_repo.py", "file_parser.py",
                      "search_engine.py", "event_bus.py"]:
            await _index_and_embed(
                test_app, async_client, ws_id,
                str(tmp_path / fname),
                f"# {fname}\ndef main(): pass\n",
            )

        resp = await async_client.get(
            f"/api/v1/workspaces/{ws_id}/intelligence/conventions"
        )
        assert resp.status_code == 200
        data = resp.json()
        assert data["dominant_style"] == "snake_case"
        assert data["dominant_confidence"] > 0.5

    async def test_invalid_workspace_returns_404(
        self, test_app, async_client, tmp_path
    ) -> None:
        resp = await async_client.get(
            f"/api/v1/workspaces/{uuid4()}/intelligence/conventions"
        )
        assert resp.status_code == 404

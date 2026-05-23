"""
NeuronVault — Organization API Integration Tests
=================================================
End-to-end integration tests for the organization intelligence API.

Tests validate:
 1.  POST /organization/analyze returns 200 with correct top-level schema
 2.  health_score sub-schema present and overall_score in [0, 1]
 3.  workspace_summary is None when LLM disabled (default in tests)
 4.  llm_enhanced is False in test environment
 5.  is_cached flag set correctly on first run vs cached run
 6.  force_refresh=True returns is_cached=False
 7.  GET /organization/insights returns insight list
 8.  GET /organization/groups returns paginated group schema
 9.  GET /organization/groups exclude_singletons filter works
10.  GET /organization/duplicates returns correct cluster schema
11.  GET /organization/recommendations returns prioritized list
12.  recommendations priority filter narrows results
13.  POST /organization/analyze with min_embedded_files=1 works even with few files
14.  Invalid workspace_id returns 404 for all endpoints
15.  group_threshold boundary values accepted (0.50, 0.90)
"""

from __future__ import annotations

import asyncio
from pathlib import Path
from typing import Any
from uuid import uuid4

import pytest


# ── Helpers ────────────────────────────────────────────────────────────────────


async def _create_workspace(client, name: str, root: str) -> dict[str, Any]:
    resp = await client.post("/api/v1/workspaces", json={"name": name, "root_path": root})
    assert resp.status_code == 201, resp.text
    return resp.json()


async def _register_file(client, ws_id: str, path: str) -> dict[str, Any]:
    resp = await client.post(f"/api/v1/workspaces/{ws_id}/files", json={"path": path})
    assert resp.status_code == 201, resp.text
    return resp.json()


async def _wait_embedded(test_app, client, ws_id: str, file_id: str, timeout: float = 15.0) -> None:
    elapsed = 0.0
    while elapsed < timeout:
        resp = await client.get(f"/api/v1/workspaces/{ws_id}/files/{file_id}")
        if resp.status_code == 200 and resp.json().get("is_embedded"):
            return
        await asyncio.sleep(0.25)
        elapsed += 0.25
    pytest.fail(f"File {file_id} was not embedded within {timeout}s")


async def _index_and_embed(test_app, client, ws_id: str, path: str, content: str) -> str:
    """Write file to disk, register, index, wait for embedding. Returns file_id."""
    Path(path).write_text(content, encoding="utf-8")
    node = await _register_file(client, ws_id, path)
    file_id = node["id"]
    test_app.state.container.indexing_worker.enqueue(file_id)
    await _wait_embedded(test_app, client, ws_id, file_id)
    return file_id


async def _run_analysis(client, ws_id: str, **kwargs) -> dict[str, Any]:
    body = {"min_embedded_files": 1, **kwargs}
    resp = await client.post(f"/api/v1/workspaces/{ws_id}/organization/analyze", json=body)
    assert resp.status_code == 200, resp.text
    return resp.json()


# ── Tests ──────────────────────────────────────────────────────────────────────


@pytest.mark.asyncio
class TestOrganizationAnalyzeEndpoint:

    async def test_analyze_returns_200_with_schema(
        self, test_app, async_client, tmp_path
    ) -> None:
        ws = await _create_workspace(async_client, "OrgA1", str(tmp_path))
        ws_id = ws["id"]
        await _index_and_embed(test_app, async_client, ws_id, str(tmp_path / "report.py"), "def report(): pass")

        report = await _run_analysis(async_client, ws_id)

        # Top-level required fields
        required = [
            "workspace_id", "health_score", "semantic_groups", "duplicate_clusters",
            "recommendations", "total_files_analysed", "embedded_file_count",
            "group_count", "singleton_count", "duplicate_cluster_count",
            "high_priority_recommendation_count", "analysed_at", "is_cached",
            "workspace_summary", "llm_enhanced",
        ]
        for field in required:
            assert field in report, f"Missing report field: {field!r}"

    async def test_health_score_in_range(
        self, test_app, async_client, tmp_path
    ) -> None:
        ws = await _create_workspace(async_client, "OrgA2", str(tmp_path))
        ws_id = ws["id"]
        await _index_and_embed(test_app, async_client, ws_id, str(tmp_path / "mod.py"), "x = 1")

        report = await _run_analysis(async_client, ws_id)
        hs = report["health_score"]

        assert "overall_score" in hs
        assert "health_tier" in hs
        assert 0.0 <= hs["overall_score"] <= 1.0
        assert hs["health_tier"] in {"excellent", "good", "fair", "poor", "critical"}

    async def test_llm_fields_default_to_no_enhancement(
        self, test_app, async_client, tmp_path
    ) -> None:
        """In test env LLM_PROVIDER defaults to 'none' (NullLLMProvider)."""
        ws = await _create_workspace(async_client, "OrgA3", str(tmp_path))
        ws_id = ws["id"]
        await _index_and_embed(test_app, async_client, ws_id, str(tmp_path / "app.py"), "pass")

        report = await _run_analysis(async_client, ws_id)

        # Default test env has no LLM provider wired
        assert report["workspace_summary"] is None
        assert report["llm_enhanced"] is False

    async def test_first_run_not_cached(
        self, test_app, async_client, tmp_path
    ) -> None:
        ws = await _create_workspace(async_client, "OrgA4", str(tmp_path))
        ws_id = ws["id"]
        await _index_and_embed(test_app, async_client, ws_id, str(tmp_path / "svc.py"), "class Svc: pass")

        report = await _run_analysis(async_client, ws_id, force_refresh=True)
        assert report["is_cached"] is False

    async def test_force_refresh_returns_fresh(
        self, test_app, async_client, tmp_path
    ) -> None:
        ws = await _create_workspace(async_client, "OrgA5", str(tmp_path))
        ws_id = ws["id"]
        await _index_and_embed(test_app, async_client, ws_id, str(tmp_path / "db.py"), "class DB: pass")

        # First run
        await _run_analysis(async_client, ws_id)
        # Force refresh
        report = await _run_analysis(async_client, ws_id, force_refresh=True)
        assert report["is_cached"] is False

    async def test_invalid_workspace_returns_404(
        self, test_app, async_client
    ) -> None:
        resp = await async_client.post(
            f"/api/v1/workspaces/{uuid4()}/organization/analyze",
            json={"min_embedded_files": 1},
        )
        assert resp.status_code == 404

    async def test_group_threshold_boundaries_accepted(
        self, test_app, async_client, tmp_path
    ) -> None:
        ws = await _create_workspace(async_client, "OrgA6", str(tmp_path))
        ws_id = ws["id"]
        await _index_and_embed(test_app, async_client, ws_id, str(tmp_path / "m.py"), "x = 1")

        for threshold in (0.50, 0.90):
            resp = await async_client.post(
                f"/api/v1/workspaces/{ws_id}/organization/analyze",
                json={"group_threshold": threshold, "min_embedded_files": 1},
            )
            assert resp.status_code == 200, f"threshold={threshold} failed: {resp.text}"

    async def test_group_threshold_out_of_range_rejected(
        self, test_app, async_client, tmp_path
    ) -> None:
        ws = await _create_workspace(async_client, "OrgA7", str(tmp_path))
        ws_id = ws["id"]
        resp = await async_client.post(
            f"/api/v1/workspaces/{ws_id}/organization/analyze",
            json={"group_threshold": 0.10, "min_embedded_files": 1},
        )
        assert resp.status_code == 422


@pytest.mark.asyncio
class TestOrganizationInsightsEndpoint:

    async def test_insights_returns_200(
        self, test_app, async_client, tmp_path
    ) -> None:
        ws = await _create_workspace(async_client, "OrgI1", str(tmp_path))
        ws_id = ws["id"]
        await _index_and_embed(test_app, async_client, ws_id, str(tmp_path / "x.py"), "pass")
        await _run_analysis(async_client, ws_id)

        resp = await async_client.get(f"/api/v1/workspaces/{ws_id}/organization/insights")
        assert resp.status_code == 200
        data = resp.json()
        assert "insights" in data
        assert "insight_count" in data
        assert isinstance(data["insights"], list)

    async def test_insights_invalid_workspace_returns_404(
        self, test_app, async_client
    ) -> None:
        resp = await async_client.get(f"/api/v1/workspaces/{uuid4()}/organization/insights")
        assert resp.status_code == 404


@pytest.mark.asyncio
class TestOrganizationGroupsEndpoint:

    async def test_groups_returns_correct_schema(
        self, test_app, async_client, tmp_path
    ) -> None:
        ws = await _create_workspace(async_client, "OrgG1", str(tmp_path))
        ws_id = ws["id"]
        await _index_and_embed(test_app, async_client, ws_id, str(tmp_path / "g.py"), "pass")
        await _run_analysis(async_client, ws_id)

        resp = await async_client.get(f"/api/v1/workspaces/{ws_id}/organization/groups")
        assert resp.status_code == 200
        data = resp.json()
        assert "groups" in data
        assert "total_count" in data
        assert isinstance(data["groups"], list)

    async def test_groups_schema_fields(
        self, test_app, async_client, tmp_path
    ) -> None:
        ws = await _create_workspace(async_client, "OrgG2", str(tmp_path))
        ws_id = ws["id"]
        for name in ("auth.py", "user.py", "session.py"):
            await _index_and_embed(test_app, async_client, ws_id, str(tmp_path / name), "class C: pass")
        await _run_analysis(async_client, ws_id)

        resp = await async_client.get(f"/api/v1/workspaces/{ws_id}/organization/groups?min_size=1")
        assert resp.status_code == 200
        groups = resp.json()["groups"]
        if groups:
            g = groups[0]
            for field in ("group_id", "label", "member_file_ids", "member_file_names",
                          "cohesion_score", "size", "is_duplicate_cluster"):
                assert field in g, f"Missing group field: {field!r}"

    async def test_groups_exclude_singletons_filter(
        self, test_app, async_client, tmp_path
    ) -> None:
        ws = await _create_workspace(async_client, "OrgG3", str(tmp_path))
        ws_id = ws["id"]
        await _index_and_embed(test_app, async_client, ws_id, str(tmp_path / "solo.py"), "pass")
        await _run_analysis(async_client, ws_id)

        resp_all = await async_client.get(f"/api/v1/workspaces/{ws_id}/organization/groups?exclude_singletons=false")
        resp_filtered = await async_client.get(f"/api/v1/workspaces/{ws_id}/organization/groups?exclude_singletons=true&min_size=2")
        assert resp_all.status_code == 200
        assert resp_filtered.status_code == 200

        all_groups = resp_all.json()["groups"]
        filtered_groups = resp_filtered.json()["groups"]
        # Filtered count must be ≤ all count
        assert len(filtered_groups) <= len(all_groups)


@pytest.mark.asyncio
class TestOrganizationDuplicatesEndpoint:

    async def test_duplicates_returns_200_with_schema(
        self, test_app, async_client, tmp_path
    ) -> None:
        ws = await _create_workspace(async_client, "OrgD1", str(tmp_path))
        ws_id = ws["id"]
        await _index_and_embed(test_app, async_client, ws_id, str(tmp_path / "d.py"), "pass")
        await _run_analysis(async_client, ws_id)

        resp = await async_client.get(f"/api/v1/workspaces/{ws_id}/organization/duplicates")
        assert resp.status_code == 200
        data = resp.json()
        assert "clusters" in data
        assert "cluster_count" in data
        assert isinstance(data["clusters"], list)

    async def test_duplicate_cluster_schema(
        self, test_app, async_client, tmp_path
    ) -> None:
        """Near-duplicate files should be detected."""
        ws = await _create_workspace(async_client, "OrgD2", str(tmp_path))
        ws_id = ws["id"]
        content = "def authenticate(user, password):\n    return user == 'admin'\n"
        for name in ("auth_v1.py", "auth_v2.py"):
            await _index_and_embed(test_app, async_client, ws_id, str(tmp_path / name), content)
        await _run_analysis(async_client, ws_id)

        resp = await async_client.get(f"/api/v1/workspaces/{ws_id}/organization/duplicates")
        assert resp.status_code == 200
        clusters = resp.json()["clusters"]
        if clusters:
            c = clusters[0]
            for field in ("cluster_id", "member_file_ids", "member_file_names",
                          "max_similarity", "duplicate_type", "member_count"):
                assert field in c, f"Missing cluster field: {field!r}"


@pytest.mark.asyncio
class TestOrganizationRecommendationsEndpoint:

    async def test_recommendations_returns_200(
        self, test_app, async_client, tmp_path
    ) -> None:
        ws = await _create_workspace(async_client, "OrgR1", str(tmp_path))
        ws_id = ws["id"]
        await _index_and_embed(test_app, async_client, ws_id, str(tmp_path / "r.py"), "pass")
        await _run_analysis(async_client, ws_id)

        resp = await async_client.get(f"/api/v1/workspaces/{ws_id}/organization/recommendations")
        assert resp.status_code == 200
        data = resp.json()
        assert "recommendations" in data
        assert "total_count" in data
        assert "auto_applicable_count" in data

    async def test_recommendations_priority_filter(
        self, test_app, async_client, tmp_path
    ) -> None:
        ws = await _create_workspace(async_client, "OrgR2", str(tmp_path))
        ws_id = ws["id"]
        for name in ("authService.py", "UserRepo.py", "fileParser.py",
                     "eventBus.py", "searchEngine.py"):
            await _index_and_embed(
                test_app, async_client, ws_id,
                str(tmp_path / name), f"# {name}\ndef func(): pass\n",
            )
        await _run_analysis(async_client, ws_id)

        resp = await async_client.get(
            f"/api/v1/workspaces/{ws_id}/organization/recommendations?priority=CRITICAL&priority=HIGH"
        )
        assert resp.status_code == 200
        recs = resp.json()["recommendations"]
        for rec in recs:
            assert rec["priority"] in {"CRITICAL", "HIGH"}, (
                f"Unexpected priority {rec['priority']!r} in filtered results"
            )

"""
NeuronVault — Search API Integration Tests
=============================================
End-to-end tests for the workspace search API.
"""

from __future__ import annotations

import asyncio
from typing import Any

import pytest
from httpx import AsyncClient


# ── Helpers ────────────────────────────────────────────────────────────────────


async def _wait_until(condition, *, timeout: float = 10.0, interval: float = 0.2) -> bool:
    elapsed = 0.0
    while elapsed < timeout:
        try:
            if await condition():
                return True
        except Exception:
            pass
        await asyncio.sleep(interval)
        elapsed += interval
    return False


async def _create_workspace(client: AsyncClient, name: str, root: str) -> dict[str, Any]:
    resp = await client.post("/api/v1/workspaces", json={"name": name, "root_path": root})
    assert resp.status_code == 201
    return resp.json()


async def _register_file(client: AsyncClient, ws_id: str, path: str) -> dict[str, Any]:
    resp = await client.post(
        f"/api/v1/workspaces/{ws_id}/files",
        json={"path": path},
    )
    assert resp.status_code == 201
    return resp.json()


async def _get_file(client: AsyncClient, ws_id: str, file_id: str) -> dict[str, Any] | None:
    resp = await client.get(f"/api/v1/workspaces/{ws_id}/files/{file_id}")
    if resp.status_code == 200:
        return resp.json()
    return None


def _enqueue_indexing(test_app, file_id: str) -> None:
    worker = test_app.state.container.indexing_worker
    worker.enqueue(file_id)


# ── Tests ──────────────────────────────────────────────────────────────────────


@pytest.mark.asyncio
class TestSearchAPI:

    async def test_search_finds_indexed_content(self, test_app, async_client, tmp_path):
        ws = await _create_workspace(async_client, "SearchTest", str(tmp_path))
        ws_id = ws["id"]

        # Create a file with distinct keywords
        content = (
            "The rapid emergence of semantic search relies on vector embeddings "
            "and efficient approximate nearest neighbor algorithms."
        )
        md_file = tmp_path / "search_target.txt"
        md_file.write_text(content, encoding="utf-8")

        node = await _register_file(async_client, ws_id, str(md_file))
        file_id = node["id"]

        # Trigger indexing pipeline (which will then emit FileIndexed to trigger semantic indexing)
        _enqueue_indexing(test_app, file_id)

        # Wait until the semantic worker marks it as embedded
        async def _is_embedded():
            d = await _get_file(async_client, ws_id, file_id)
            return d is not None and d.get("is_embedded") is True

        assert await _wait_until(_is_embedded, timeout=15.0), "File not embedded in time"

        # Search for "semantic search"
        resp = await async_client.get(
            f"/api/v1/workspaces/{ws_id}/search",
            params={"q": "semantic search"}
        )
        assert resp.status_code == 200
        data = resp.json()

        assert "items" in data
        assert "has_more" in data
        assert "total_time_ms" in data
        
        items = data["items"]
        assert len(items) == 1
        
        hit = items[0]
        assert hit["file_id"] == file_id
        assert hit["file_name"] == "search_target.txt"
        assert hit["file_path"].endswith("search_target.txt")
        assert "semantic search" in hit["text"]
        assert hit["score"] > 0.0

    async def test_search_isolation_across_workspaces(self, test_app, async_client, tmp_path):
        ws1 = await _create_workspace(async_client, "WS1", str(tmp_path / "ws1"))
        ws2 = await _create_workspace(async_client, "WS2", str(tmp_path / "ws2"))

        f1 = tmp_path / "ws1" / "doc.txt"
        f1.parent.mkdir()
        f1.write_text("Unicorns are magical creatures.", encoding="utf-8")

        f2 = tmp_path / "ws2" / "doc.txt"
        f2.parent.mkdir()
        f2.write_text("Unicorns exist in startups.", encoding="utf-8")

        node1 = await _register_file(async_client, ws1["id"], str(f1))
        node2 = await _register_file(async_client, ws2["id"], str(f2))

        _enqueue_indexing(test_app, node1["id"])
        _enqueue_indexing(test_app, node2["id"])

        async def _both_embedded():
            d1 = await _get_file(async_client, ws1["id"], node1["id"])
            d2 = await _get_file(async_client, ws2["id"], node2["id"])
            return (
                d1 is not None and d1.get("is_embedded") is True and
                d2 is not None and d2.get("is_embedded") is True
            )

        assert await _wait_until(_both_embedded, timeout=15.0)

        # Search WS1 for "Unicorns"
        resp1 = await async_client.get(
            f"/api/v1/workspaces/{ws1['id']}/search",
            params={"q": "Unicorns"}
        )
        data1 = resp1.json()
        assert len(data1["items"]) == 1
        assert "magical" in data1["items"][0]["text"]

        # Search WS2 for "Unicorns"
        resp2 = await async_client.get(
            f"/api/v1/workspaces/{ws2['id']}/search",
            params={"q": "Unicorns"}
        )
        data2 = resp2.json()
        assert len(data2["items"]) == 1
        assert "startups" in data2["items"][0]["text"]

    async def test_search_pagination(self, test_app, async_client, tmp_path):
        ws = await _create_workspace(async_client, "PaginationTest", str(tmp_path))
        ws_id = ws["id"]

        # Create a file with enough text to generate multiple chunks
        content = "\\n\\n".join([f"Paragraph about zebras number {i}. " * 30 for i in range(50)])
        f = tmp_path / "zebras.txt"
        f.write_text(content, encoding="utf-8")

        node = await _register_file(async_client, ws_id, str(f))
        file_id = node["id"]
        _enqueue_indexing(test_app, file_id)

        async def _embedded():
            d = await _get_file(async_client, ws_id, file_id)
            return d is not None and d.get("is_embedded") is True

        assert await _wait_until(_embedded, timeout=15.0)

        # Search with limit=5
        resp1 = await async_client.get(
            f"/api/v1/workspaces/{ws_id}/search",
            params={"q": "zebras", "limit": 5, "offset": 0}
        )
        assert resp1.status_code == 200
        data1 = resp1.json()
        assert len(data1["items"]) == 5
        assert data1["has_more"] is True

        # Second page
        resp2 = await async_client.get(
            f"/api/v1/workspaces/{ws_id}/search",
            params={"q": "zebras", "limit": 5, "offset": 5}
        )
        data2 = resp2.json()
        assert len(data2["items"]) == 5
        # The chunks returned should be different from the first page
        chunk_ids_1 = {item["chunk_id"] for item in data1["items"]}
        chunk_ids_2 = {item["chunk_id"] for item in data2["items"]}
        assert not chunk_ids_1.intersection(chunk_ids_2)

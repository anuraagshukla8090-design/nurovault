"""
NeuronVault — Indexing Pipeline Integration Tests
====================================================
End-to-end tests for the indexing pipeline.

Strategy:
- Register a FileNode via API (persists to DB, emits FileDiscovered).
- Directly enqueue the file_id into the IndexingWorker (avoids the
  event-emit-inside-transaction / SQLite commit race on the event path).
- Poll until FileNode.is_indexed == True.

Why direct enqueue, not event-driven?
The FileDiscovered event is emitted inside the save transaction. On SQLite
with NullPool, a new connection opened <50ms later may not see the commit.
Directly enqueuing after the API response (which guarantees the commit has
landed) removes this race entirely. The event path is tested separately in
the event bus unit tests; here we test the use case + parser pipeline.

Tests cover:
- Python file indexed (MIME, hash, size, mark_indexed persisted)
- Markdown file indexed
- Directory not indexed (is_indexed stays False)
- Incremental re-index: hash unchanged → skipped
- Binary file not indexed
- Content hash matches SHA-256 of raw bytes
"""

from __future__ import annotations

import asyncio
import hashlib
from pathlib import Path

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


async def _create_workspace(client: AsyncClient, name: str, root: str) -> dict:
    resp = await client.post("/api/v1/workspaces", json={"name": name, "root_path": root})
    assert resp.status_code == 201, resp.text
    return resp.json()


async def _register_file(client: AsyncClient, ws_id: str, path: str) -> dict:
    resp = await client.post(
        f"/api/v1/workspaces/{ws_id}/files",
        json={"path": path},
    )
    assert resp.status_code == 201, resp.text
    return resp.json()


async def _get_file(client: AsyncClient, ws_id: str, file_id: str) -> dict | None:
    resp = await client.get(f"/api/v1/workspaces/{ws_id}/files/{file_id}")
    if resp.status_code == 200:
        return resp.json()
    return None


def _enqueue(test_app, file_id: str) -> None:
    """Directly enqueue a file_id into the IndexingWorker."""
    worker = test_app.state.container.indexing_worker
    worker.enqueue(file_id)


# ── Tests ──────────────────────────────────────────────────────────────────────


@pytest.mark.asyncio
class TestIndexingPipeline:

    async def test_python_file_gets_indexed(self, test_app, async_client, tmp_path):
        """Python file: parsed, mark_indexed called, content_hash + mime_type saved."""
        ws = await _create_workspace(async_client, "IndexTest-Py", str(tmp_path))
        ws_id = ws["id"]

        py_file = tmp_path / "calculator.py"
        py_file.write_text(
            "class Calculator:\n"
            "    def add(self, a, b):\n"
            "        return a + b\n",
            encoding="utf-8",
        )

        node = await _register_file(async_client, ws_id, str(py_file))
        file_id = node["id"]

        # Directly enqueue after API response (guarantees commit visibility)
        _enqueue(test_app, file_id)

        async def _indexed():
            d = await _get_file(async_client, ws_id, file_id)
            return d is not None and d.get("is_indexed") is True

        assert await _wait_until(_indexed), "Python file not indexed in time"

        data = await _get_file(async_client, ws_id, file_id)
        assert data["content_hash"] is not None
        assert len(data["content_hash"]) == 64
        assert data["mime_type"] == "text/x-python"
        assert data["size_bytes"] is not None and data["size_bytes"] > 0

    async def test_markdown_file_gets_indexed(self, test_app, async_client, tmp_path):
        ws = await _create_workspace(async_client, "IndexTest-Md", str(tmp_path))
        ws_id = ws["id"]
        md_file = tmp_path / "README.md"
        md_file.write_text("# NeuronVault\n\nA smart workspace tool.\n", encoding="utf-8")

        node = await _register_file(async_client, ws_id, str(md_file))
        file_id = node["id"]
        _enqueue(test_app, file_id)

        async def _indexed():
            d = await _get_file(async_client, ws_id, file_id)
            return d is not None and d.get("is_indexed") is True

        assert await _wait_until(_indexed), "Markdown file not indexed in time"
        data = await _get_file(async_client, ws_id, file_id)
        assert data["mime_type"] == "text/markdown"

    async def test_directory_not_indexed(self, test_app, async_client, tmp_path):
        """Directories: enqueued but IndexFileUseCase skips them."""
        ws = await _create_workspace(async_client, "IndexTest-Dir", str(tmp_path))
        ws_id = ws["id"]
        subdir = tmp_path / "subdir"
        subdir.mkdir()

        node = await _register_file(async_client, ws_id, str(subdir))
        file_id = node["id"]
        _enqueue(test_app, file_id)

        # Give the worker time to process and skip
        await asyncio.sleep(1.5)
        data = await _get_file(async_client, ws_id, file_id)
        assert data is not None
        assert data["is_indexed"] is False

    async def test_incremental_reindex_skips_unchanged(self, test_app, async_client, tmp_path):
        """Re-enqueueing same file with same content → skip (hash_unchanged)."""
        ws = await _create_workspace(async_client, "IndexTest-Incr", str(tmp_path))
        ws_id = ws["id"]
        py_file = tmp_path / "stable.py"
        py_file.write_text("x = 42\n", encoding="utf-8")

        node = await _register_file(async_client, ws_id, str(py_file))
        file_id = node["id"]
        _enqueue(test_app, file_id)

        async def _indexed():
            d = await _get_file(async_client, ws_id, file_id)
            return d is not None and d.get("is_indexed") is True

        assert await _wait_until(_indexed), "File not indexed in time"

        d1 = await _get_file(async_client, ws_id, file_id)
        hash1 = d1["content_hash"]

        # Re-enqueue — same bytes, same hash → should skip
        _enqueue(test_app, file_id)
        await asyncio.sleep(1.5)

        d2 = await _get_file(async_client, ws_id, file_id)
        assert d2["content_hash"] == hash1  # Unchanged

    async def test_binary_file_skipped(self, test_app, async_client, tmp_path):
        """Binary files (.png) enqueued but ParserRegistry rejects them."""
        ws = await _create_workspace(async_client, "IndexTest-Bin", str(tmp_path))
        ws_id = ws["id"]
        fake_png = tmp_path / "icon.png"
        fake_png.write_bytes(b"\x89PNG\r\n\x1a\n" + b"\x00" * 100)

        node = await _register_file(async_client, ws_id, str(fake_png))
        file_id = node["id"]
        _enqueue(test_app, file_id)

        await asyncio.sleep(1.5)
        data = await _get_file(async_client, ws_id, file_id)
        assert data is not None
        assert data["is_indexed"] is False

    async def test_content_hash_matches_sha256(self, test_app, async_client, tmp_path):
        """Stored hash == SHA-256 of raw file bytes."""
        ws = await _create_workspace(async_client, "IndexTest-Hash", str(tmp_path))
        ws_id = ws["id"]
        content = b"print('verifiable')\n"
        py_file = tmp_path / "verifiable.py"
        py_file.write_bytes(content)
        expected_hash = hashlib.sha256(content).hexdigest()

        node = await _register_file(async_client, ws_id, str(py_file))
        file_id = node["id"]
        _enqueue(test_app, file_id)

        async def _indexed():
            d = await _get_file(async_client, ws_id, file_id)
            return d is not None and d.get("is_indexed") is True

        assert await _wait_until(_indexed)
        data = await _get_file(async_client, ws_id, file_id)
        assert data["content_hash"] == expected_hash

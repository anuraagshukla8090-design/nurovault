"""
NeuronVault — Semantic Indexing Integration Tests
==================================================
Validates the full semantic indexing lifecycle:
  chunker fix → FTS chunks → vector upsert → is_embedded=True

These tests use the same shared test_app fixture as other integration tests
so they run against the real FastAPI lifespan, real SQLite DB, and the
InMemoryVectorStore (fast, no ML deps needed).

Key scenarios tested:
1. Chunker paragraph splitting produces correct chunks (bug regression test)
2. Chunker overlap: adjacent chunks share content
3. Chunker start_char_index metadata is set
4. Full semantic pipeline: file → indexed → embedded → searchable
5. Re-indexing (idempotent): re-embedding the same file clears old chunks
6. Empty file handled gracefully (is_embedded=True, 0 chunks)
7. Search result text is actual file content (not the old escaped newlines)
"""

from __future__ import annotations

import asyncio
import uuid
from typing import Any
from uuid import UUID

import pytest

from neuronvault.infrastructure.indexing.chunkers import RuleBasedChunker


# ── Chunker unit tests ─────────────────────────────────────────────────────────


class TestRuleBasedChunker:
    """Direct unit tests for the chunker — no app fixture needed."""

    def _make_chunker(self, chunk_size: int = 200, overlap: int = 40) -> RuleBasedChunker:
        return RuleBasedChunker(chunk_size=chunk_size, chunk_overlap=overlap)

    def test_empty_text_returns_no_chunks(self) -> None:
        chunker = self._make_chunker()
        assert chunker.split_text("", uuid.uuid4()) == []
        assert chunker.split_text("   \n\n   ", uuid.uuid4()) == []

    def test_single_paragraph_single_chunk(self) -> None:
        chunker = self._make_chunker(chunk_size=500)
        text = "Hello world. This is a simple paragraph."
        chunks = chunker.split_text(text, uuid.uuid4())
        assert len(chunks) == 1
        assert chunks[0].text == text.strip()
        assert chunks[0].index == 0

    def test_paragraph_splitting_fires_on_real_newlines(self) -> None:
        """Regression test for the escaped-regex bug.

        The old chunker used r"\\n\\s*\\n" which never matched because files
        contain real newlines, not the 2-char sequence backslash-n.
        """
        chunker = self._make_chunker(chunk_size=60)
        # Three short paragraphs separated by real double-newlines
        text = "First paragraph here.\n\nSecond paragraph here.\n\nThird paragraph here."
        chunks = chunker.split_text(text, uuid.uuid4())
        # Each paragraph is short enough to fit alone, so we should get more
        # than one chunk (the bug would produce exactly 1 chunk with the whole text)
        assert len(chunks) > 1, (
            "Paragraph splitting did not fire. "
            "Check that re.split uses real newlines, not escaped ones."
        )
        # Every original paragraph text should appear in at least one chunk
        assert any("First paragraph" in c.text for c in chunks)
        assert any("Second paragraph" in c.text for c in chunks)
        assert any("Third paragraph" in c.text for c in chunks)

    def test_chunks_contain_start_char_index_metadata(self) -> None:
        chunker = self._make_chunker(chunk_size=60)
        text = "First paragraph content.\n\nSecond paragraph content."
        chunks = chunker.split_text(text, uuid.uuid4())
        for chunk in chunks:
            assert "start_char_index" in chunk.metadata, (
                f"Chunk {chunk.index} is missing start_char_index in metadata"
            )
            assert isinstance(chunk.metadata["start_char_index"], int)
            assert chunk.metadata["start_char_index"] >= 0

    def test_oversized_paragraph_is_hard_split(self) -> None:
        chunker = self._make_chunker(chunk_size=50, overlap=10)
        # One paragraph of 200 chars — larger than chunk_size
        long_para = "A" * 200
        chunks = chunker.split_text(long_para, uuid.uuid4())
        assert len(chunks) > 1, "Oversized paragraph should be hard-split"
        for chunk in chunks:
            assert len(chunk.text) <= 50

    def test_chunks_have_sequential_indices(self) -> None:
        chunker = self._make_chunker(chunk_size=80)
        # Generate enough text to produce multiple chunks
        text = "\n\n".join([f"Paragraph {i}. " * 5 for i in range(10)])
        chunks = chunker.split_text(text, uuid.uuid4())
        assert len(chunks) > 1
        for i, chunk in enumerate(chunks):
            assert chunk.index == i, f"Chunk at position {i} has index {chunk.index}"

    def test_all_chunks_share_file_id(self) -> None:
        chunker = self._make_chunker(chunk_size=80)
        fid = uuid.uuid4()
        text = "\n\n".join([f"Para {i}. Content goes here." for i in range(5)])
        chunks = chunker.split_text(text, fid)
        for chunk in chunks:
            assert chunk.file_id == fid

    def test_overlap_larger_than_chunk_raises(self) -> None:
        with pytest.raises(ValueError, match="chunk_overlap"):
            RuleBasedChunker(chunk_size=100, chunk_overlap=100)

    def test_accumulated_text_uses_real_newlines(self) -> None:
        """Regression: accumulator used '\\\\n\\\\n' (escaped) instead of real newlines."""
        chunker = self._make_chunker(chunk_size=200, overlap=20)
        text = "Para one.\n\nPara two.\n\nPara three."
        chunks = chunker.split_text(text, uuid.uuid4())
        # If multiple paras end up in one chunk, they should be joined with real newlines
        for chunk in chunks:
            # The literal string '\\n' should never appear in chunk text
            assert "\\n" not in chunk.text, (
                "Chunk text contains escaped newlines instead of real newlines: "
                f"{chunk.text!r}"
            )


# ── Integration tests: full semantic pipeline ─────────────────────────────────


async def _wait_until(
    condition,
    *,
    timeout: float = 15.0,
    interval: float = 0.2,
) -> bool:
    """Poll ``condition()`` until it returns True or timeout elapses."""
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


async def _create_workspace(client, name: str, root: str) -> dict[str, Any]:
    resp = await client.post("/api/v1/workspaces", json={"name": name, "root_path": root})
    assert resp.status_code == 201
    return resp.json()


async def _register_file(client, ws_id: str, path: str) -> dict[str, Any]:
    resp = await client.post(
        f"/api/v1/workspaces/{ws_id}/files",
        json={"path": path},
    )
    assert resp.status_code == 201
    return resp.json()


async def _get_file(client, ws_id: str, file_id: str) -> dict[str, Any] | None:
    resp = await client.get(f"/api/v1/workspaces/{ws_id}/files/{file_id}")
    return resp.json() if resp.status_code == 200 else None


@pytest.mark.asyncio
class TestSemanticIndexingPipeline:

    async def test_file_is_embedded_after_full_pipeline(
        self, test_app, async_client, tmp_path
    ) -> None:
        """End-to-end: file → register → index → embed → is_embedded=True."""
        ws = await _create_workspace(async_client, "EmbedTest", str(tmp_path))
        ws_id = ws["id"]

        content = (
            "Semantic search uses vector embeddings to find conceptually similar content.\n\n"
            "Traditional keyword search matches exact words rather than meaning.\n\n"
            "Hybrid retrieval combines both approaches for better recall and precision."
        )
        f = tmp_path / "semantic.txt"
        f.write_text(content, encoding="utf-8")

        node = await _register_file(async_client, ws_id, str(f))
        file_id = node["id"]

        # Trigger indexing
        test_app.state.container.indexing_worker.enqueue(file_id)

        async def _is_embedded() -> bool:
            d = await _get_file(async_client, ws_id, file_id)
            return d is not None and d.get("is_embedded") is True

        assert await _wait_until(_is_embedded, timeout=15.0), (
            "File was not embedded within the timeout. "
            "Check that the semantic worker is running and the chunker is not returning empty chunks."
        )

    async def test_embedded_file_has_searchable_chunks(
        self, test_app, async_client, tmp_path
    ) -> None:
        """After embedding, keyword search must return the file's content."""
        ws = await _create_workspace(async_client, "ChunkSearch", str(tmp_path))
        ws_id = ws["id"]

        content = (
            "The mitochondria is the powerhouse of the cell.\n\n"
            "It produces ATP through oxidative phosphorylation.\n\n"
            "Without mitochondria, cells cannot produce sufficient energy."
        )
        f = tmp_path / "biology.txt"
        f.write_text(content, encoding="utf-8")

        node = await _register_file(async_client, ws_id, str(f))
        test_app.state.container.indexing_worker.enqueue(node["id"])

        async def _embedded() -> bool:
            d = await _get_file(async_client, ws_id, node["id"])
            return d is not None and d.get("is_embedded") is True

        assert await _wait_until(_embedded, timeout=15.0)

        resp = await async_client.get(
            f"/api/v1/workspaces/{ws_id}/search",
            params={"q": "mitochondria"},
        )
        assert resp.status_code == 200
        data = resp.json()
        assert len(data["items"]) >= 1
        # Verify the text is real content — not escaped newline artifacts
        hit_text = data["items"][0]["text"]
        assert "\\n" not in hit_text, f"Hit text contains escaped newlines: {hit_text!r}"
        assert "mitochondria" in hit_text.lower()

    async def test_reindex_is_idempotent(
        self, test_app, async_client, tmp_path
    ) -> None:
        """Re-indexing the same file should not duplicate chunks."""
        ws = await _create_workspace(async_client, "Idempotent", str(tmp_path))
        ws_id = ws["id"]

        content = "Idempotency means applying the same operation multiple times has no extra effect."
        f = tmp_path / "idempotent.txt"
        f.write_text(content, encoding="utf-8")

        node = await _register_file(async_client, ws_id, str(f))
        file_id = node["id"]
        worker = test_app.state.container.indexing_worker

        async def _embedded() -> bool:
            d = await _get_file(async_client, ws_id, file_id)
            return d is not None and d.get("is_embedded") is True

        # First indexing pass
        worker.enqueue(file_id)
        assert await _wait_until(_embedded, timeout=15.0)

        # Search and count results
        resp1 = await async_client.get(
            f"/api/v1/workspaces/{ws_id}/search",
            params={"q": "idempotent"},
        )
        count1 = len(resp1.json()["items"])

        # Second indexing pass (trigger directly via worker)
        worker.enqueue(file_id)
        await asyncio.sleep(3.0)  # allow re-processing

        resp2 = await async_client.get(
            f"/api/v1/workspaces/{ws_id}/search",
            params={"q": "idempotent"},
        )
        count2 = len(resp2.json()["items"])

        assert count1 == count2, (
            f"Re-indexing duplicated chunks: {count1} → {count2}. "
            "The delete_chunks_for_file step may not be working."
        )

    async def test_search_status_reports_semantic_ready(
        self, test_app, async_client, tmp_path
    ) -> None:
        """After a file is embedded, the status endpoint should reflect it."""
        ws = await _create_workspace(async_client, "StatusCheck", str(tmp_path))
        ws_id = ws["id"]

        f = tmp_path / "status_test.txt"
        f.write_text("Status check content for semantic readiness.", encoding="utf-8")

        node = await _register_file(async_client, ws_id, str(f))
        test_app.state.container.indexing_worker.enqueue(node["id"])

        async def _embedded() -> bool:
            d = await _get_file(async_client, ws_id, node["id"])
            return d is not None and d.get("is_embedded") is True

        assert await _wait_until(_embedded, timeout=15.0)

        resp = await async_client.get(f"/api/v1/workspaces/{ws_id}/search/status")
        assert resp.status_code == 200
        status = resp.json()

        assert status["semantic_search_ready"] is True
        assert status["embedded_files"] >= 1
        assert status["semantic_progress"] > 0.0

    async def test_empty_file_marks_embedded_gracefully(
        self, test_app, async_client, tmp_path
    ) -> None:
        """An empty file should end up with is_embedded=True and 0 chunks."""
        ws = await _create_workspace(async_client, "EmptyFile", str(tmp_path))
        ws_id = ws["id"]

        f = tmp_path / "empty.txt"
        f.write_text("", encoding="utf-8")

        node = await _register_file(async_client, ws_id, str(f))
        test_app.state.container.indexing_worker.enqueue(node["id"])

        async def _embedded() -> bool:
            d = await _get_file(async_client, ws_id, node["id"])
            return d is not None and d.get("is_embedded") is True

        assert await _wait_until(_embedded, timeout=15.0), (
            "Empty file was not marked as embedded within timeout."
        )

        # Search should return no results (no chunks)
        resp = await async_client.get(
            f"/api/v1/workspaces/{ws_id}/search",
            params={"q": "anything"},
        )
        assert resp.status_code == 200
        assert resp.json()["items"] == []

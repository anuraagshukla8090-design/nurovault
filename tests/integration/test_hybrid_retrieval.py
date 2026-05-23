"""
NeuronVault — Hybrid Retrieval Integration Tests
==================================================
End-to-end integration tests for the hybrid retrieval pipeline.

Tests validate:
1. Keyword-only search (mode=keyword) returns results and correct diagnostics
2. AUTO mode on short query uses KEYWORD path
3. AUTO mode on a long/question query uses HYBRID path (when files are embedded)
4. Diagnostics schema fields are always present in the API response
5. Per-source score/rank fields are populated correctly per mode
6. Semantic fallback: SEMANTIC mode returns keyword results when not embedded
7. Retrieval result has correct retrieval_source per mode
8. Search with 'auto' mode using keyword: effective_mode=keyword in diagnostics
9. Pagination: offset and has_more work correctly
10. Empty query results: score fields are None/not-None appropriately

All tests use the shared test_app fixture (real FastAPI lifespan, real SQLite,
InMemoryVectorStore, MockEmbeddingProvider) set by conftest override_settings.
"""

from __future__ import annotations

import asyncio
from typing import Any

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

    assert await _wait_until(_embedded, timeout=15.0), \
        f"File {file_path} was not embedded within timeout."
    return file_id


# ── Tests ──────────────────────────────────────────────────────────────────────


@pytest.mark.asyncio
class TestKeywordRetrieval:

    async def test_keyword_mode_returns_results(
        self, test_app, async_client, tmp_path
    ) -> None:
        ws = await _create_workspace(async_client, "KwTest", str(tmp_path))
        ws_id = ws["id"]
        await _index_and_embed(
            test_app, async_client, ws_id,
            str(tmp_path / "doc.txt"),
            "The quick brown fox jumps over the lazy dog.\n\nFoxes are agile animals.",
        )

        resp = await async_client.get(
            f"/api/v1/workspaces/{ws_id}/search",
            params={"q": "fox", "mode": "keyword"},
        )
        assert resp.status_code == 200
        data = resp.json()
        assert len(data["items"]) >= 1
        assert data["retrieval_mode"] == "keyword"
        assert data["diagnostics"]["effective_mode"] == "keyword"

    async def test_keyword_items_have_fts_source(
        self, test_app, async_client, tmp_path
    ) -> None:
        ws = await _create_workspace(async_client, "FtsSource", str(tmp_path))
        ws_id = ws["id"]
        await _index_and_embed(
            test_app, async_client, ws_id,
            str(tmp_path / "kw.txt"),
            "Keyword search uses inverted index structures for fast lookup.",
        )

        resp = await async_client.get(
            f"/api/v1/workspaces/{ws_id}/search",
            params={"q": "inverted index", "mode": "keyword"},
        )
        assert resp.status_code == 200
        items = resp.json()["items"]
        assert len(items) >= 1
        for item in items:
            assert item["retrieval_source"] == "fts"
            assert item["keyword_score"] is not None
            assert item["semantic_score"] is None


@pytest.mark.asyncio
class TestDiagnosticsSchema:

    async def test_diagnostics_always_present(
        self, test_app, async_client, tmp_path
    ) -> None:
        """diagnostics field must be present even for keyword-only searches."""
        ws = await _create_workspace(async_client, "DiagTest", str(tmp_path))
        ws_id = ws["id"]
        await _index_and_embed(
            test_app, async_client, ws_id,
            str(tmp_path / "diag.txt"),
            "Diagnostics metadata should always be present in the response.",
        )

        resp = await async_client.get(
            f"/api/v1/workspaces/{ws_id}/search",
            params={"q": "diagnostics", "mode": "keyword"},
        )
        assert resp.status_code == 200
        data = resp.json()

        assert "diagnostics" in data
        d = data["diagnostics"]
        assert "effective_mode" in d
        assert "semantic_available" in d
        assert "keyword_hits_fetched" in d
        assert "semantic_hits_fetched" in d
        assert "unique_chunks_after_fusion" in d
        assert "query_token_count" in d
        assert "query_is_question" in d
        assert "query_suggested_mode" in d

    async def test_keyword_mode_diagnostics_are_correct(
        self, test_app, async_client, tmp_path
    ) -> None:
        ws = await _create_workspace(async_client, "KwDiag", str(tmp_path))
        ws_id = ws["id"]
        await _index_and_embed(
            test_app, async_client, ws_id,
            str(tmp_path / "kwd.txt"),
            "Full-text search is based on inverted index technology.",
        )

        resp = await async_client.get(
            f"/api/v1/workspaces/{ws_id}/search",
            params={"q": "inverted", "mode": "keyword"},
        )
        data = resp.json()
        d = data["diagnostics"]

        assert d["effective_mode"] == "keyword"
        assert d["rrf_k"] is None          # RRF not used in keyword-only
        assert d["semantic_hits_fetched"] == 0  # No semantic path used

    async def test_question_query_detected_correctly(
        self, test_app, async_client, tmp_path
    ) -> None:
        ws = await _create_workspace(async_client, "QuestionTest", str(tmp_path))
        ws_id = ws["id"]
        await _index_and_embed(
            test_app, async_client, ws_id,
            str(tmp_path / "q.txt"),
            "Semantic search uses vector embeddings to find similar content.",
        )

        resp = await async_client.get(
            f"/api/v1/workspaces/{ws_id}/search",
            params={"q": "how does semantic search work?"},
        )
        assert resp.status_code == 200
        d = resp.json()["diagnostics"]
        assert d["query_is_question"] is True
        assert d["query_suggested_mode"] == "hybrid"


@pytest.mark.asyncio
class TestAutoModeSelection:

    async def test_short_query_auto_uses_keyword(
        self, test_app, async_client, tmp_path
    ) -> None:
        ws = await _create_workspace(async_client, "AutoShort", str(tmp_path))
        ws_id = ws["id"]
        await _index_and_embed(
            test_app, async_client, ws_id,
            str(tmp_path / "short.txt"),
            "Python is a high-level programming language.",
        )

        resp = await async_client.get(
            f"/api/v1/workspaces/{ws_id}/search",
            params={"q": "python", "mode": "auto"},
        )
        assert resp.status_code == 200
        data = resp.json()
        # 1-token query → keyword suggested → effective=keyword
        assert data["diagnostics"]["effective_mode"] == "keyword"

    async def test_auto_mode_with_embedded_workspace_uses_hybrid(
        self, test_app, async_client, tmp_path
    ) -> None:
        """With embedded files, a long query in auto mode should use hybrid."""
        ws = await _create_workspace(async_client, "AutoHybrid", str(tmp_path))
        ws_id = ws["id"]
        await _index_and_embed(
            test_app, async_client, ws_id,
            str(tmp_path / "auto.txt"),
            (
                "Vector embeddings allow semantic similarity search beyond keywords.\n\n"
                "This enables finding conceptually related content even without exact matches."
            ),
        )

        resp = await async_client.get(
            f"/api/v1/workspaces/{ws_id}/search",
            params={"q": "how can I find similar content without exact words", "mode": "auto"},
        )
        assert resp.status_code == 200
        data = resp.json()
        # Embedded workspace + long question → hybrid expected
        assert data["diagnostics"]["effective_mode"] == "hybrid"
        assert data["diagnostics"]["semantic_available"] is True


@pytest.mark.asyncio
class TestSemanticFallback:

    async def test_semantic_mode_falls_back_to_keyword_when_not_embedded(
        self, test_app, async_client, tmp_path
    ) -> None:
        """Requesting semantic mode in a non-embedded workspace should fall back."""
        ws = await _create_workspace(async_client, "SemFallback", str(tmp_path))
        ws_id = ws["id"]
        # Index but NOT embed (register without triggering worker)
        f = tmp_path / "nonembed.txt"
        f.write_text("Content that is indexed but not yet embedded.", encoding="utf-8")
        await _register_file(async_client, ws_id, str(f))

        resp = await async_client.get(
            f"/api/v1/workspaces/{ws_id}/search",
            params={"q": "indexed content", "mode": "semantic"},
        )
        assert resp.status_code == 200
        data = resp.json()
        # Falls back because semantic is not available
        assert data["diagnostics"]["effective_mode"] == "keyword"
        assert data["diagnostics"]["semantic_available"] is False


@pytest.mark.asyncio
class TestHybridRetrievalMode:

    async def test_hybrid_mode_uses_both_sources(
        self, test_app, async_client, tmp_path
    ) -> None:
        ws = await _create_workspace(async_client, "HybridSrc", str(tmp_path))
        ws_id = ws["id"]
        await _index_and_embed(
            test_app, async_client, ws_id,
            str(tmp_path / "hybrid.txt"),
            (
                "Machine learning models learn patterns from training data.\n\n"
                "Deep neural networks can process unstructured data like text and images.\n\n"
                "Transfer learning enables reusing pretrained models for new tasks."
            ),
        )

        resp = await async_client.get(
            f"/api/v1/workspaces/{ws_id}/search",
            params={"q": "how do neural networks learn from data", "mode": "hybrid"},
        )
        assert resp.status_code == 200
        data = resp.json()

        assert data["retrieval_mode"] == "hybrid"
        d = data["diagnostics"]
        assert d["effective_mode"] == "hybrid"
        assert d["rrf_k"] is not None
        assert d["rrf_k"] == 60
        assert d["semantic_available"] is True

        # In hybrid mode, results should have retrieval_source = "hybrid"
        items = data["items"]
        if items:
            # At least some should be from hybrid path
            sources = {item["retrieval_source"] for item in items}
            assert "hybrid" in sources

    async def test_hybrid_results_sorted_by_score_descending(
        self, test_app, async_client, tmp_path
    ) -> None:
        ws = await _create_workspace(async_client, "HybridSort", str(tmp_path))
        ws_id = ws["id"]
        await _index_and_embed(
            test_app, async_client, ws_id,
            str(tmp_path / "sort.txt"),
            (
                "Sorting algorithms order elements in a specific sequence.\n\n"
                "QuickSort has average O(n log n) time complexity.\n\n"
                "MergeSort guarantees O(n log n) in all cases."
            ),
        )

        resp = await async_client.get(
            f"/api/v1/workspaces/{ws_id}/search",
            params={"q": "sort algorithm time complexity", "mode": "hybrid"},
        )
        assert resp.status_code == 200
        items = resp.json()["items"]
        if len(items) > 1:
            scores = [item["score"] for item in items]
            assert scores == sorted(scores, reverse=True), \
                "Results should be sorted by score descending"


@pytest.mark.asyncio
class TestPagination:

    async def test_offset_and_has_more(
        self, test_app, async_client, tmp_path
    ) -> None:
        ws = await _create_workspace(async_client, "PaginTest", str(tmp_path))
        ws_id = ws["id"]
        # Create a file with enough distinct paragraphs to generate multiple chunks
        paragraphs = "\n\n".join([
            f"Paragraph {i}: This is some content about topic number {i}."
            for i in range(1, 15)
        ])
        await _index_and_embed(
            test_app, async_client, ws_id,
            str(tmp_path / "paginate.txt"),
            paragraphs,
        )

        # First page
        resp1 = await async_client.get(
            f"/api/v1/workspaces/{ws_id}/search",
            params={"q": "paragraph topic", "mode": "keyword", "limit": 3, "offset": 0},
        )
        assert resp1.status_code == 200
        data1 = resp1.json()
        assert len(data1["items"]) <= 3

        if data1["has_more"]:
            # Second page
            resp2 = await async_client.get(
                f"/api/v1/workspaces/{ws_id}/search",
                params={"q": "paragraph topic", "mode": "keyword", "limit": 3, "offset": 3},
            )
            assert resp2.status_code == 200
            data2 = resp2.json()
            # Ranks on page 2 should start at 4+
            if data2["items"]:
                assert data2["items"][0]["rank"] >= 4

    async def test_rank_is_one_based_and_sequential(
        self, test_app, async_client, tmp_path
    ) -> None:
        ws = await _create_workspace(async_client, "RankTest", str(tmp_path))
        ws_id = ws["id"]
        await _index_and_embed(
            test_app, async_client, ws_id,
            str(tmp_path / "rank.txt"),
            "\n\n".join([f"Section {i}: content about {i}" for i in range(1, 8)]),
        )

        resp = await async_client.get(
            f"/api/v1/workspaces/{ws_id}/search",
            params={"q": "section content", "mode": "keyword"},
        )
        assert resp.status_code == 200
        items = resp.json()["items"]
        if len(items) >= 2:
            for i, item in enumerate(items, start=1):
                assert item["rank"] == i


@pytest.mark.asyncio
class TestSearchAPIContract:

    async def test_empty_search_returns_200_not_404(
        self, test_app, async_client, tmp_path
    ) -> None:
        """Searching an empty workspace returns 200 with empty items list."""
        ws = await _create_workspace(async_client, "Empty", str(tmp_path))
        ws_id = ws["id"]

        resp = await async_client.get(
            f"/api/v1/workspaces/{ws_id}/search",
            params={"q": "anything"},
        )
        assert resp.status_code == 200
        data = resp.json()
        assert data["items"] == []
        assert data["has_more"] is False
        assert "diagnostics" in data

    async def test_invalid_workspace_id_returns_error(
        self, test_app, async_client, tmp_path
    ) -> None:
        """A non-UUID workspace_id should not crash the server."""
        resp = await async_client.get(
            "/api/v1/workspaces/not-a-valid-uuid/search",
            params={"q": "test"},
        )
        # Should return 4xx — either 400 or 404, not 500
        assert resp.status_code in {400, 404, 422}

    async def test_mode_auto_is_accepted(
        self, test_app, async_client, tmp_path
    ) -> None:
        ws = await _create_workspace(async_client, "AutoAccept", str(tmp_path))
        resp = await async_client.get(
            f"/api/v1/workspaces/{ws['id']}/search",
            params={"q": "test", "mode": "auto"},
        )
        assert resp.status_code == 200

    async def test_result_text_has_no_escaped_newlines(
        self, test_app, async_client, tmp_path
    ) -> None:
        """Regression: chunker bug produced chunks with literal \\n in text."""
        ws = await _create_workspace(async_client, "NoEscape", str(tmp_path))
        ws_id = ws["id"]
        await _index_and_embed(
            test_app, async_client, ws_id,
            str(tmp_path / "escape.txt"),
            "First paragraph content.\n\nSecond paragraph content.\n\nThird paragraph.",
        )

        resp = await async_client.get(
            f"/api/v1/workspaces/{ws_id}/search",
            params={"q": "paragraph", "mode": "keyword"},
        )
        assert resp.status_code == 200
        for item in resp.json()["items"]:
            assert "\\n" not in item["text"], \
                f"Chunk text contains escaped newlines: {item['text']!r}"

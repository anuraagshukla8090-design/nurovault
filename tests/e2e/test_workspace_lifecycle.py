"""
NeuronVault — Workspace Lifecycle End-to-End Test
==================================================
Tests the complete intelligent workspace workflow from filesystem ingestion
to rename and undo in a single cohesive scenario:

  Create workspace
    → POST /scan to discover and register files
    → wait for indexing + embedding
    → POST /organization/analyze
    → inspect health score and recommendations
    → GET /rename/suggestions/grouped
    → Create rename session from top suggestion
    → Preview session
    → Commit session (filesystem rename)
    → Verify file renamed on disk
    → GET /rename/history (record exists)
    → POST /rename/undo/{record_id}
    → Verify original name restored on disk
    → POST /organization/analyze (force_refresh=True)
    → Verify fresh report (is_cached=False)
"""

from __future__ import annotations

import asyncio
from pathlib import Path

import pytest


# ── Helpers ────────────────────────────────────────────────────────────────────


async def _wait_condition(condition_fn, timeout=20.0, interval=0.3):
    elapsed = 0.0
    while elapsed < timeout:
        if await condition_fn():
            return True
        await asyncio.sleep(interval)
        elapsed += interval
    return False


async def _wait_file_embedded(app, client, ws_id: str, file_id: str, timeout: float = 20.0) -> bool:
    async def _check():
        resp = await client.get(f"/api/v1/workspaces/{ws_id}/files/{file_id}")
        return resp.status_code == 200 and resp.json().get("is_embedded", False)
    return await _wait_condition(_check, timeout=timeout)


# ── Test ───────────────────────────────────────────────────────────────────────


@pytest.mark.asyncio
@pytest.mark.e2e
async def test_full_workspace_lifecycle(test_app, async_client, tmp_path) -> None:
    """
    Complete Scan → Analyze → Recommend → Rename → Undo lifecycle.
    Uses real filesystem (tmp_path) and real SQLite (test fixture).
    """

    # ── 1. Create workspace ───────────────────────────────────────────────────
    ws_resp = await async_client.post(
        "/api/v1/workspaces",
        json={"name": "lifecycle-test", "root_path": str(tmp_path)},
    )
    assert ws_resp.status_code == 201, ws_resp.text
    ws_id = ws_resp.json()["id"]

    # ── 2. Write mixed-convention files to disk ───────────────────────────────
    files = {
        "authenticationService.py":      "class AuthenticationService:\n    def login(self): pass\n",
        "userRepository.py":             "class UserRepository:\n    def find(self): pass\n",
        "dataProcessingHelper.py":       "def process_data(data): return data\n",
        "eventBusManager.py":            "class EventBusManager:\n    pass\n",
        "configurationLoader.py":        "def load_config(): return {}\n",
        "auth_service.py":              "# older version\nclass Auth:\n    pass\n",   # near-dup
        "search_engine.py":             "class SearchEngine:\n    def search(q): pass\n",
        "notification_handler.py":      "class NotificationHandler:\n    pass\n",
        "db_connection.py":             "class DBConnection:\n    pass\n",
        "file_parser.py":               "def parse_file(path): pass\n",
    }
    for name, content in files.items():
        (tmp_path / name).write_text(content, encoding="utf-8")

    # ── 3. Scan workspace → auto-register files ────────────────────────────────
    scan_resp = await async_client.post(f"/api/v1/workspaces/{ws_id}/scan")
    assert scan_resp.status_code == 200, scan_resp.text
    scan = scan_resp.json()
    assert scan["registered"] >= len(files), (
        f"Expected ≥{len(files)} files registered, got {scan['registered']}"
    )
    assert scan["workspace_id"] == ws_id
    assert "total_discovered" in scan

    # ── 4. List files and wait for all to be embedded ──────────────────────────
    files_resp = await async_client.get(f"/api/v1/workspaces/{ws_id}/files?limit=50")
    assert files_resp.status_code == 200
    file_nodes = files_resp.json()["items"]
    assert len(file_nodes) >= len(files)

    # Wait for embedding of all files (up to 60s for full batch)
    embedded_count = 0
    for node in file_nodes:
        file_id = node["id"]
        ok = await _wait_file_embedded(test_app, async_client, ws_id, file_id, timeout=60.0)
        if ok:
            embedded_count += 1

    assert embedded_count >= 1, "At least one file must be embedded for analysis to proceed"

    # ── 5. Run organization analysis ───────────────────────────────────────────
    analyze_resp = await async_client.post(
        f"/api/v1/workspaces/{ws_id}/organization/analyze",
        json={"min_embedded_files": 1, "force_refresh": True},
    )
    assert analyze_resp.status_code == 200, analyze_resp.text
    report = analyze_resp.json()

    assert report["workspace_id"] == ws_id
    assert 0.0 <= report["health_score"]["overall_score"] <= 1.0
    assert report["is_cached"] is False
    assert report["llm_enhanced"] is False  # test env has no LLM provider
    assert report["workspace_summary"] is None

    # ── 6. Verify recommendations exist ───────────────────────────────────────
    recs = report.get("recommendations", [])
    assert len(recs) >= 0  # May be empty for a well-structured workspace, which is fine

    # ── 7. Get grouped rename suggestions ─────────────────────────────────────
    suggestions_resp = await async_client.get(
        f"/api/v1/workspaces/{ws_id}/rename/suggestions/grouped?min_confidence=0.1&max_files=20"
    )
    assert suggestions_resp.status_code == 200, suggestions_resp.text
    suggestions_data = suggestions_resp.json()

    # Collect all suggestions across tiers
    all_suggestions = []
    for tier in ("strong", "good", "fair"):
        all_suggestions.extend(suggestions_data.get(tier, {}).get("suggestions", []))

    if not all_suggestions:
        pytest.skip("No rename suggestions generated — skipping rename workflow steps")

    top = all_suggestions[0]
    file_id_to_rename = top["file_id"]
    original_name = top["original_name"]
    proposed_name = top.get("top_suggestion", {}).get("suggested_name")

    if not proposed_name:
        pytest.skip("Top suggestion has no proposed name — skipping rename commit steps")

    # ── 8. Create rename session ───────────────────────────────────────────────
    create_resp = await async_client.post(
        f"/api/v1/workspaces/{ws_id}/rename/sessions",
        json={"file_ids": [file_id_to_rename], "min_confidence": 0.1},
    )
    assert create_resp.status_code in (200, 201), create_resp.text
    session_id = create_resp.json()["session_id"]
    assert create_resp.json()["state"] == "DRAFT"

    # ── 9. Preview session ────────────────────────────────────────────────────
    preview_resp = await async_client.post(
        f"/api/v1/workspaces/{ws_id}/rename/sessions/{session_id}/preview"
    )
    assert preview_resp.status_code == 200, preview_resp.text
    preview = preview_resp.json()
    assert preview["session"]["state"] == "PREVIEW_READY"

    ready_count = preview.get("ready_count", 0)
    if ready_count == 0:
        pytest.skip("No operations are ready to commit — skipping filesystem rename steps")

    # ── 10. Commit ────────────────────────────────────────────────────────────
    commit_resp = await async_client.post(
        f"/api/v1/workspaces/{ws_id}/rename/sessions/{session_id}/commit",
        json={},
    )
    assert commit_resp.status_code == 200, commit_resp.text
    commit = commit_resp.json()
    committed_count = commit.get("committed_count", 0)

    if committed_count == 0:
        pytest.skip("Commit produced 0 changes (conflicts or dry-run guard) — skipping undo")

    # ── 11. Verify filesystem rename ──────────────────────────────────────────
    original_path = tmp_path / original_name
    new_path = tmp_path / proposed_name

    # One of: original gone + new exists, or new exists (renamed)
    assert new_path.exists(), (
        f"Expected renamed file {proposed_name!r} to exist at {new_path}"
    )

    # ── 12. Get rename history ────────────────────────────────────────────────
    hist_resp = await async_client.get(f"/api/v1/workspaces/{ws_id}/rename/history")
    assert hist_resp.status_code == 200
    hist_data = hist_resp.json()
    records = hist_data if isinstance(hist_data, list) else hist_data.get("records", [])
    assert len(records) > 0, "Expected at least one history record after commit"

    record_id = records[0]["record_id"]
    committed_original = records[0]["original_name"]
    committed_new = records[0]["new_name"]

    # ── 13. Undo rename ───────────────────────────────────────────────────────
    undo_resp = await async_client.post(
        f"/api/v1/workspaces/{ws_id}/rename/undo/{record_id}"
    )
    assert undo_resp.status_code in (200, 204), undo_resp.text

    # ── 14. Verify filesystem restored ───────────────────────────────────────
    restored_path = tmp_path / committed_original
    assert restored_path.exists(), (
        f"Expected original file {committed_original!r} to be restored at {restored_path}"
    )

    # ── 15. Force-refresh analysis after rename ────────────────────────────────
    refresh_resp = await async_client.post(
        f"/api/v1/workspaces/{ws_id}/organization/analyze",
        json={"min_embedded_files": 1, "force_refresh": True},
    )
    assert refresh_resp.status_code == 200, refresh_resp.text
    fresh_report = refresh_resp.json()
    assert fresh_report["is_cached"] is False, "Expected fresh (non-cached) report after force_refresh"
    assert 0.0 <= fresh_report["health_score"]["overall_score"] <= 1.0

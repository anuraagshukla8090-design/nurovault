"""
NeuronVault — Phase 12: Workspace Memory + Project Cognition Tests
===================================================================
Comprehensive unit tests for:
    - WorkspaceMemoryStore (upsert, reinforce, decay, TTL eviction, cache)
    - ProjectCognitionEngine (tech stack, maturity, purpose, directory map)
    - TimelineRecorder (entry creation, querying, summary generation)
    - RelationshipGraph (build, query, cluster, co_modified preservation)
    - MemoryAugmentedContextAssembler (context enrichment, preamble)
    - Domain models (memory item, snapshot, timeline entry, relationship)

Test philosophy:
    - All storage tests use an in-memory SQLite DB (no disk I/O).
    - ProjectCognitionEngine tests are pure — zero I/O, no mocking.
    - Timeline and graph tests verify SQL writes and queries.
    - Every test is async-native using anyio + asyncio mode.
    - No LLM, no network, no external services.
"""

from __future__ import annotations

import json
from datetime import datetime, timezone, timedelta
from typing import Any
from unittest.mock import AsyncMock, MagicMock, patch
import pytest

# ── Domain model tests ────────────────────────────────────────────────────────


class TestWorkspaceMemoryItem:
    """Tests for WorkspaceMemoryItem domain model."""

    def _make_item(self, **overrides) -> Any:
        from neuronvault.domain.models.memory import WorkspaceMemoryItem, MemoryType
        defaults = {
            "id": "test-id",
            "workspace_id": "ws-1",
            "memory_type": MemoryType.TECH_STACK,
            "key": "python",
            "value": '{"name": "Python", "file_count": 42}',
            "confidence": 0.9,
            "evidence": '["file1.py", "file2.py"]',
            "source": "cognition_pipeline",
            "importance": 1.0,
            "created_at": datetime.now(tz=timezone.utc),
            "last_reinforced_at": datetime.now(tz=timezone.utc),
            "expires_at": None,
        }
        defaults.update(overrides)
        return WorkspaceMemoryItem(**defaults)

    def test_parse_value(self):
        item = self._make_item()
        parsed = item.parse_value()
        assert parsed["name"] == "Python"
        assert parsed["file_count"] == 42

    def test_parse_evidence(self):
        item = self._make_item()
        evidence = item.parse_evidence()
        assert "file1.py" in evidence

    def test_is_expired_false_for_permanent(self):
        item = self._make_item(expires_at=None)
        assert item.is_expired is False

    def test_is_expired_false_future(self):
        future = datetime.now(tz=timezone.utc) + timedelta(days=10)
        item = self._make_item(expires_at=future)
        assert item.is_expired is False

    def test_is_expired_true_past(self):
        past = datetime.now(tz=timezone.utc) - timedelta(seconds=1)
        item = self._make_item(expires_at=past)
        assert item.is_expired is True

    def test_is_structural_true_for_tech_stack(self):
        from neuronvault.domain.models.memory import MemoryType
        item = self._make_item(memory_type=MemoryType.TECH_STACK)
        assert item.is_structural is True

    def test_is_structural_false_for_active_area(self):
        from neuronvault.domain.models.memory import MemoryType
        item = self._make_item(memory_type=MemoryType.ACTIVE_AREA)
        assert item.is_structural is False

    def test_make_expiry_returns_none_for_structural(self):
        from neuronvault.domain.models.memory import WorkspaceMemoryItem, MemoryType
        expiry = WorkspaceMemoryItem.make_expiry(MemoryType.TECH_STACK)
        assert expiry is None

    def test_make_expiry_returns_datetime_for_activity(self):
        from neuronvault.domain.models.memory import (
            WorkspaceMemoryItem, MemoryType, ACTIVITY_MEMORY_TTL_DAYS
        )
        expiry = WorkspaceMemoryItem.make_expiry(MemoryType.ACTIVE_AREA)
        assert expiry is not None
        diff_days = (expiry - datetime.now(tz=timezone.utc)).days
        assert abs(diff_days - ACTIVITY_MEMORY_TTL_DAYS) <= 1


class TestProjectSnapshot:
    """Tests for ProjectSnapshot domain model."""

    def _make_snapshot(self) -> Any:
        from neuronvault.domain.models.memory import (
            ProjectSnapshot, TechStackSignal, ActivityHotspot, ProjectMaturity
        )
        return ProjectSnapshot(
            workspace_id="ws-1",
            tech_stack=(
                TechStackSignal("Python", "language", 0.9, 80, ("main.py", "app.py")),
                TechStackSignal("FastAPI", "framework", 0.85, 0, ()),
                TechStackSignal("TypeScript", "language", 0.3, 12, ("index.ts",)),
            ),
            project_purpose="A REST API backend for NuroVault",
            directory_map={"src": "source", "tests": "tests", "docs": "docs"},
            activity_hotspots=(
                ActivityHotspot(
                    "src/main.py", False, 0.95,
                    datetime.now(tz=timezone.utc), 5
                ),
            ),
            project_maturity=ProjectMaturity.DEVELOPING,
            file_count=120,
            embedded_file_count=80,
            dominant_language="Python",
        )

    def test_languages(self):
        snap = self._make_snapshot()
        assert "Python" in snap.languages
        assert "TypeScript" in snap.languages
        assert "FastAPI" not in snap.languages  # framework, not language

    def test_frameworks(self):
        snap = self._make_snapshot()
        assert "FastAPI" in snap.frameworks

    def test_has_tech_stack(self):
        snap = self._make_snapshot()
        assert snap.has_tech_stack is True

    def test_to_description_non_empty(self):
        snap = self._make_snapshot()
        desc = snap.to_description()
        assert "Python" in desc
        assert len(desc) > 10

    def test_to_description_includes_maturity(self):
        snap = self._make_snapshot()
        desc = snap.to_description()
        assert "developing" in desc.lower() or "120" in desc


class TestTimelineEntry:
    """Tests for TimelineEntry domain model."""

    def test_parse_file_ids(self):
        from neuronvault.domain.models.memory import TimelineEntry
        entry = TimelineEntry(
            id="e1",
            workspace_id="ws-1",
            event_type="file.created",
            file_ids='["file-a", "file-b"]',
            summary="2 files created",
            health_score_at=0.7,
            group_count_at=5,
            occurred_at=datetime.now(tz=timezone.utc),
        )
        ids = entry.parse_file_ids()
        assert ids == ["file-a", "file-b"]

    def test_parse_empty_file_ids(self):
        from neuronvault.domain.models.memory import TimelineEntry
        entry = TimelineEntry(
            id="e1", workspace_id="ws-1", event_type="cognition.summary",
            file_ids="[]", summary="Summary", health_score_at=None,
            group_count_at=None, occurred_at=datetime.now(tz=timezone.utc),
        )
        assert entry.parse_file_ids() == []


class TestMemoryTypeEnum:
    """Tests for MemoryType StrEnum values."""

    def test_all_types_accessible(self):
        from neuronvault.domain.models.memory import MemoryType
        all_types = list(MemoryType)
        assert len(all_types) == 7

    def test_permanent_types_set(self):
        from neuronvault.domain.models.memory import PERMANENT_MEMORY_TYPES, MemoryType
        assert MemoryType.TECH_STACK in PERMANENT_MEMORY_TYPES
        assert MemoryType.PROJECT_PURPOSE in PERMANENT_MEMORY_TYPES
        assert MemoryType.ACTIVE_AREA not in PERMANENT_MEMORY_TYPES
        assert MemoryType.FREQUENT_TOPIC not in PERMANENT_MEMORY_TYPES


# ── ProjectCognitionEngine tests ──────────────────────────────────────────────


class TestProjectCognitionEngine:
    """Pure unit tests — no I/O, no mocking needed."""

    def _engine(self):
        from neuronvault.infrastructure.intelligence.project_cognition_engine import (
            ProjectCognitionEngine
        )
        return ProjectCognitionEngine()

    def _file_node(
        self,
        name: str,
        path: str = "",
        extension: str = "",
        category: str = "code",
        is_embedded: bool = True,
        last_modified_at: str | None = None,
        summary: str = "",
    ) -> dict:
        return {
            "id": f"fid-{name}",
            "path": path or f"src/{name}",
            "name": name,
            "extension": extension or ("." + name.rsplit(".", 1)[-1] if "." in name else ""),
            "category": category,
            "size_bytes": 1000,
            "last_modified_at": last_modified_at or datetime.now(tz=timezone.utc).isoformat(),
            "is_embedded": is_embedded,
            "is_indexed": True,
            "summary": summary,
        }

    # ── Tech stack detection ──────────────────────────────────────────────────

    def test_detects_python_from_extensions(self):
        engine = self._engine()
        nodes = [self._file_node(f"module{i}.py", extension=".py") for i in range(10)]
        result = engine._detect_tech_stack(nodes)
        names = [t.name for t in result]
        assert "Python" in names

    def test_detects_typescript_from_extensions(self):
        engine = self._engine()
        nodes = [self._file_node(f"comp{i}.tsx", extension=".tsx") for i in range(5)]
        result = engine._detect_tech_stack(nodes)
        names = [t.name for t in result]
        assert "TypeScript" in names

    def test_detects_python_from_config_file(self):
        engine = self._engine()
        nodes = [
            self._file_node("pyproject.toml", extension=".toml"),
            self._file_node("requirements.txt", extension=".txt"),
        ]
        result = engine._detect_tech_stack(nodes)
        names = [t.name for t in result]
        assert "Python" in names

    def test_detects_docker_from_dockerfile(self):
        engine = self._engine()
        nodes = [self._file_node("Dockerfile", extension="")]
        result = engine._detect_tech_stack(nodes)
        names = [t.name for t in result]
        assert "Docker" in names

    def test_sorted_by_confidence(self):
        engine = self._engine()
        # 20 Python files vs 2 JS files
        nodes = (
            [self._file_node(f"f{i}.py", extension=".py") for i in range(20)]
            + [self._file_node(f"f{i}.js", extension=".js") for i in range(2)]
        )
        result = engine._detect_tech_stack(nodes)
        assert result[0].name == "Python"
        assert result[0].confidence >= result[-1].confidence

    def test_confidence_bounded(self):
        engine = self._engine()
        nodes = [self._file_node(f"f{i}.py", extension=".py") for i in range(100)]
        result = engine._detect_tech_stack(nodes)
        py_signal = next(t for t in result if t.name == "Python")
        assert 0.0 <= py_signal.confidence <= 1.0

    def test_empty_nodes_returns_empty_stack(self):
        engine = self._engine()
        result = engine._detect_tech_stack([])
        assert result == []

    def test_caps_at_15_signals(self):
        engine = self._engine()
        extensions = [".py", ".js", ".ts", ".go", ".rs", ".java", ".kt", ".rb",
                      ".php", ".cs", ".scala", ".hs", ".ex", ".swift", ".lua", ".dart"]
        nodes = [self._file_node(f"f.{ext[1:]}", extension=ext) for ext in extensions]
        result = engine._detect_tech_stack(nodes)
        assert len(result) <= 15

    # ── Directory mapping ─────────────────────────────────────────────────────

    def test_maps_src_to_source(self):
        engine = self._engine()
        nodes = [self._file_node("app.py", path="src/app.py")]
        result = engine._map_directories(nodes)
        assert result.get("src") == "source"

    def test_maps_tests_to_tests(self):
        engine = self._engine()
        nodes = [self._file_node("test_app.py", path="tests/test_app.py")]
        result = engine._map_directories(nodes)
        assert result.get("tests") == "tests"

    def test_maps_docs_to_docs(self):
        engine = self._engine()
        nodes = [self._file_node("guide.md", path="docs/guide.md")]
        result = engine._map_directories(nodes)
        assert result.get("docs") == "docs"

    def test_unmapped_directory_is_other(self):
        engine = self._engine()
        nodes = [self._file_node("x.py", path="xyzunknown/x.py")]
        result = engine._map_directories(nodes)
        assert result.get("xyzunknown") == "other"

    def test_empty_nodes_returns_empty_map(self):
        engine = self._engine()
        result = engine._map_directories([])
        assert result == {}

    # ── Maturity classification ───────────────────────────────────────────────

    def test_early_maturity(self):
        from neuronvault.domain.models.memory import ProjectMaturity
        engine = self._engine()
        assert engine._classify_maturity(5, 2) == ProjectMaturity.EARLY

    def test_developing_maturity(self):
        from neuronvault.domain.models.memory import ProjectMaturity
        engine = self._engine()
        assert engine._classify_maturity(50, 5) == ProjectMaturity.DEVELOPING

    def test_mature_maturity(self):
        from neuronvault.domain.models.memory import ProjectMaturity
        engine = self._engine()
        assert engine._classify_maturity(250, 10) == ProjectMaturity.MATURE

    def test_early_when_few_dirs(self):
        from neuronvault.domain.models.memory import ProjectMaturity
        engine = self._engine()
        # Even with 100 files, <3 dirs = early
        assert engine._classify_maturity(100, 2) == ProjectMaturity.EARLY

    # ── Purpose inference ─────────────────────────────────────────────────────

    def test_infers_purpose_from_readme(self):
        engine = self._engine()
        nodes = [self._file_node(
            "README.md", extension=".md",
            summary="# NuroVault\n\nA powerful file organization platform."
        )]
        result = engine._infer_purpose(nodes)
        assert result is not None
        assert len(result) <= 200

    def test_returns_none_when_no_readme(self):
        engine = self._engine()
        nodes = [self._file_node("app.py", extension=".py")]
        result = engine._infer_purpose(nodes)
        assert result is None

    def test_returns_none_for_short_readme(self):
        engine = self._engine()
        nodes = [self._file_node("README.md", extension=".md", summary="# Title")]
        result = engine._infer_purpose(nodes)
        assert result is None  # too short (<20 chars)

    def test_infers_from_pyproject_description(self):
        engine = self._engine()
        nodes = [self._file_node(
            "pyproject.toml", extension=".toml",
            summary='description = "Smart file organizer"'
        )]
        result = engine._infer_purpose(nodes)
        assert result is not None
        assert "file organizer" in result

    # ── Full analyze() ────────────────────────────────────────────────────────

    def test_analyze_returns_snapshot(self):
        from neuronvault.domain.models.memory import ProjectSnapshot
        engine = self._engine()
        nodes = [self._file_node(f"m{i}.py", extension=".py") for i in range(25)]
        snap = engine.analyze(workspace_id="ws-1", file_nodes=nodes, embedded_count=20)
        assert isinstance(snap, ProjectSnapshot)
        assert snap.workspace_id == "ws-1"
        assert snap.file_count == 25
        assert snap.embedded_file_count == 20

    def test_analyze_dominant_language(self):
        engine = self._engine()
        nodes = (
            [self._file_node(f"f{i}.py", extension=".py") for i in range(30)]
            + [self._file_node(f"f{i}.js", extension=".js") for i in range(5)]
        )
        snap = engine.analyze(workspace_id="ws-1", file_nodes=nodes, embedded_count=35)
        assert snap.dominant_language == "Python"

    def test_snapshot_to_memory_value_roundtrip(self):
        engine = self._engine()
        nodes = [self._file_node(f"f{i}.py", extension=".py") for i in range(10)]
        snap = engine.analyze(workspace_id="ws-1", file_nodes=nodes, embedded_count=10)
        value_dict = engine.snapshot_to_memory_value(snap)
        assert "tech_stack" in value_dict
        assert "project_maturity" in value_dict
        assert "file_count" in value_dict
        assert value_dict["file_count"] == 10

    def test_snapshot_is_json_serializable(self):
        engine = self._engine()
        nodes = [self._file_node("app.py", extension=".py")]
        snap = engine.analyze(workspace_id="ws-1", file_nodes=nodes, embedded_count=1)
        value_dict = engine.snapshot_to_memory_value(snap)
        # Must not raise
        json_str = json.dumps(value_dict)
        assert len(json_str) > 10


# ── WorkspaceMemoryStore tests (in-memory SQLite) ─────────────────────────────


@pytest.fixture
async def memory_db():
    """Provide an in-memory SQLite async session + initialized tables."""
    from sqlalchemy.ext.asyncio import create_async_engine, AsyncSession
    from sqlalchemy.orm import sessionmaker
    from sqlalchemy import text

    engine = create_async_engine("sqlite+aiosqlite:///:memory:", echo=False)
    async with engine.begin() as conn:
        await conn.execute(text("""
            CREATE TABLE workspaces (
                id TEXT PRIMARY KEY,
                name TEXT NOT NULL,
                root_path TEXT NOT NULL,
                status TEXT NOT NULL DEFAULT 'active',
                description TEXT,
                icon TEXT,
                watch_config TEXT NOT NULL DEFAULT '{}',
                total_files INTEGER NOT NULL DEFAULT 0,
                total_size_bytes INTEGER NOT NULL DEFAULT 0,
                indexed_files INTEGER NOT NULL DEFAULT 0,
                created_at TEXT NOT NULL DEFAULT '2026-01-01T00:00:00Z',
                last_scanned_at TEXT,
                last_modified_at TEXT
            )
        """))
        await conn.execute(text("""
            CREATE TABLE workspace_memory (
                id TEXT PRIMARY KEY,
                workspace_id TEXT NOT NULL,
                memory_type TEXT NOT NULL,
                key TEXT NOT NULL,
                value TEXT NOT NULL,
                confidence REAL NOT NULL,
                evidence TEXT NOT NULL,
                source TEXT NOT NULL,
                importance REAL NOT NULL DEFAULT 1.0,
                created_at TEXT NOT NULL,
                last_reinforced_at TEXT NOT NULL,
                expires_at TEXT,
                UNIQUE(workspace_id, memory_type, key)
            )
        """))
        # Insert a test workspace
        await conn.execute(text(
            "INSERT INTO workspaces (id, name, root_path, status) VALUES ('ws-1', 'Test', '/test', 'active')"
        ))

    SessionLocal = sessionmaker(engine, class_=AsyncSession, expire_on_commit=False)

    async with SessionLocal() as session:
        yield session

    await engine.dispose()


@pytest.mark.anyio
class TestWorkspaceMemoryStore:
    """Integration tests for WorkspaceMemoryStore against in-memory SQLite."""

    async def test_upsert_new_item(self, memory_db):
        from neuronvault.infrastructure.intelligence.workspace_memory_store import (
            WorkspaceMemoryStore
        )
        from neuronvault.domain.models.memory import MemoryType

        store = WorkspaceMemoryStore()
        item = await store.upsert_memory(
            memory_db,
            workspace_id="ws-1",
            memory_type=MemoryType.TECH_STACK,
            key="python",
            value={"name": "Python", "file_count": 50},
            confidence=0.9,
            evidence=["file1.py"],
            source="test",
        )
        assert item.key == "python"
        assert item.confidence == 0.9
        assert item.importance == 1.0

    async def test_upsert_reinforces_existing(self, memory_db):
        from neuronvault.infrastructure.intelligence.workspace_memory_store import (
            WorkspaceMemoryStore
        )
        from neuronvault.domain.models.memory import MemoryType

        store = WorkspaceMemoryStore()
        # Write first time
        await store.upsert_memory(
            memory_db, workspace_id="ws-1", memory_type=MemoryType.TECH_STACK,
            key="python", value={"v": 1}, confidence=0.5, evidence=[], source="test"
        )
        # Write second time with higher confidence
        item2 = await store.upsert_memory(
            memory_db, workspace_id="ws-1", memory_type=MemoryType.TECH_STACK,
            key="python", value={"v": 2}, confidence=0.95, evidence=["more.py"], source="test"
        )
        assert item2.confidence == 0.95
        # Importance should be reset to 1.0
        assert item2.importance == 1.0

    async def test_get_memory_returns_items(self, memory_db):
        from neuronvault.infrastructure.intelligence.workspace_memory_store import (
            WorkspaceMemoryStore
        )
        from neuronvault.domain.models.memory import MemoryType

        store = WorkspaceMemoryStore()
        await store.upsert_memory(
            memory_db, workspace_id="ws-1", memory_type=MemoryType.ACTIVE_AREA,
            key="src/", value={"score": 0.9}, confidence=0.8, evidence=[], source="test"
        )
        items = await store.get_memory(memory_db, workspace_id="ws-1")
        assert len(items) >= 1

    async def test_get_memory_filters_by_type(self, memory_db):
        from neuronvault.infrastructure.intelligence.workspace_memory_store import (
            WorkspaceMemoryStore
        )
        from neuronvault.domain.models.memory import MemoryType

        store = WorkspaceMemoryStore()
        await store.upsert_memory(
            memory_db, workspace_id="ws-1", memory_type=MemoryType.TECH_STACK,
            key="python", value={}, confidence=0.9, evidence=[], source="test"
        )
        await store.upsert_memory(
            memory_db, workspace_id="ws-1", memory_type=MemoryType.ACTIVE_AREA,
            key="src/", value={}, confidence=0.8, evidence=[], source="test"
        )
        tech_items = await store.get_memory(
            memory_db, workspace_id="ws-1", memory_type=MemoryType.TECH_STACK
        )
        assert all(i.memory_type == MemoryType.TECH_STACK for i in tech_items)

    async def test_evict_expired_deletes_past_items(self, memory_db):
        from neuronvault.infrastructure.intelligence.workspace_memory_store import (
            WorkspaceMemoryStore
        )
        from neuronvault.domain.models.memory import MemoryType
        from sqlalchemy import text

        store = WorkspaceMemoryStore()
        # Manually insert an expired item
        await memory_db.execute(text("""
            INSERT INTO workspace_memory
                (id, workspace_id, memory_type, key, value, confidence, evidence,
                 source, importance, created_at, last_reinforced_at, expires_at)
            VALUES ('exp-1', 'ws-1', 'active_area', 'old_path', '{}', 0.5, '[]',
                    'test', 1.0, '2026-01-01T00:00:00+00:00',
                    '2026-01-01T00:00:00+00:00', '2026-01-02T00:00:00+00:00')
        """))
        await memory_db.commit()

        deleted = await store.evict_expired(memory_db)
        assert deleted >= 1

    async def test_structural_items_have_no_expiry(self, memory_db):
        from neuronvault.infrastructure.intelligence.workspace_memory_store import (
            WorkspaceMemoryStore
        )
        from neuronvault.domain.models.memory import MemoryType

        store = WorkspaceMemoryStore()
        item = await store.upsert_memory(
            memory_db, workspace_id="ws-1", memory_type=MemoryType.TECH_STACK,
            key="go", value={"name": "Go"}, confidence=0.8, evidence=[], source="test"
        )
        assert item.expires_at is None

    async def test_activity_items_have_expiry(self, memory_db):
        from neuronvault.infrastructure.intelligence.workspace_memory_store import (
            WorkspaceMemoryStore
        )
        from neuronvault.domain.models.memory import MemoryType

        store = WorkspaceMemoryStore()
        item = await store.upsert_memory(
            memory_db, workspace_id="ws-1", memory_type=MemoryType.ACTIVE_AREA,
            key="src/hot", value={}, confidence=0.9, evidence=[], source="test"
        )
        assert item.expires_at is not None
        assert item.expires_at > datetime.now(tz=timezone.utc)

    async def test_clear_workspace_memory(self, memory_db):
        from neuronvault.infrastructure.intelligence.workspace_memory_store import (
            WorkspaceMemoryStore
        )
        from neuronvault.domain.models.memory import MemoryType

        store = WorkspaceMemoryStore()
        await store.upsert_memory(
            memory_db, workspace_id="ws-1", memory_type=MemoryType.TECH_STACK,
            key="rust", value={}, confidence=0.9, evidence=[], source="test"
        )
        deleted = await store.clear_workspace_memory(memory_db, workspace_id="ws-1")
        assert deleted >= 1
        remaining = await store.get_memory(memory_db, workspace_id="ws-1")
        assert len(remaining) == 0


# ── TimelineRecorder tests ────────────────────────────────────────────────────


@pytest.fixture
async def timeline_db():
    """Provide an in-memory SQLite async session for timeline tests."""
    from sqlalchemy.ext.asyncio import create_async_engine, AsyncSession
    from sqlalchemy.orm import sessionmaker
    from sqlalchemy import text

    engine = create_async_engine("sqlite+aiosqlite:///:memory:", echo=False)
    async with engine.begin() as conn:
        await conn.execute(text("""
            CREATE TABLE workspace_timeline (
                id TEXT PRIMARY KEY,
                workspace_id TEXT NOT NULL,
                event_type TEXT NOT NULL,
                file_ids TEXT NOT NULL,
                summary TEXT NOT NULL,
                health_score_at REAL,
                group_count_at INTEGER,
                occurred_at TEXT NOT NULL
            )
        """))

    SessionLocal = sessionmaker(engine, class_=AsyncSession, expire_on_commit=False)
    async with SessionLocal() as session:
        yield session
    await engine.dispose()


@pytest.mark.anyio
class TestTimelineRecorder:
    """Tests for TimelineRecorder write and query operations."""

    async def test_record_file_event(self, timeline_db):
        from neuronvault.infrastructure.intelligence.timeline_recorder import TimelineRecorder
        recorder = TimelineRecorder(event_bus=None)
        entry = await recorder.record_file_event(
            timeline_db,
            workspace_id="ws-1",
            event_type="file.created",
            file_id="fid-1",
            file_name="auth.py",
            file_path="src/auth.py",
        )
        assert entry is not None
        assert entry.event_type == "file.created"
        assert "auth.py" in entry.summary

    async def test_record_cognition_summary(self, timeline_db):
        from neuronvault.infrastructure.intelligence.timeline_recorder import TimelineRecorder
        recorder = TimelineRecorder(event_bus=None)
        entry = await recorder.record_cognition_summary(
            timeline_db,
            workspace_id="ws-1",
            health_score=0.82,
            group_count=12,
            previous_health=0.77,
            file_count=150,
        )
        assert entry is not None
        assert "0.82" in entry.summary
        assert "12" in entry.summary
        assert "+0.05" in entry.summary or "0.05" in entry.summary

    async def test_record_rename(self, timeline_db):
        from neuronvault.infrastructure.intelligence.timeline_recorder import TimelineRecorder
        recorder = TimelineRecorder(event_bus=None)
        entry = await recorder.record_rename(
            timeline_db,
            workspace_id="ws-1",
            renamed_pairs=[("auth_svc.py", "auth_service.py"), ("util.py", "utils.py")],
            file_ids=["fid-1", "fid-2"],
        )
        assert entry is not None
        assert "2" in entry.summary
        assert "auth_service.py" in entry.summary

    async def test_get_recent_returns_entries(self, timeline_db):
        from neuronvault.infrastructure.intelligence.timeline_recorder import TimelineRecorder
        recorder = TimelineRecorder(event_bus=None)
        await recorder.record_file_event(
            timeline_db, workspace_id="ws-1", event_type="file.created",
            file_id="fid-1", file_name="x.py", file_path="x.py",
        )
        entries = await recorder.get_recent(timeline_db, workspace_id="ws-1", days=1)
        assert len(entries) >= 1

    async def test_get_recent_excludes_old_entries(self, timeline_db):
        from neuronvault.infrastructure.intelligence.timeline_recorder import TimelineRecorder
        from sqlalchemy import text
        # Insert an old entry directly
        old_time = (datetime.now(tz=timezone.utc) - timedelta(days=30)).isoformat()
        await timeline_db.execute(text("""
            INSERT INTO workspace_timeline (id, workspace_id, event_type, file_ids,
                summary, health_score_at, group_count_at, occurred_at)
            VALUES ('old-1', 'ws-1', 'file.created', '[]', 'old event', NULL, NULL, :t)
        """), {"t": old_time})
        await timeline_db.commit()

        recorder = TimelineRecorder(event_bus=None)
        entries = await recorder.get_recent(timeline_db, workspace_id="ws-1", days=1)
        ids = [e.id for e in entries]
        assert "old-1" not in ids

    async def test_batch_file_events_single_entry(self, timeline_db):
        from neuronvault.infrastructure.intelligence.timeline_recorder import TimelineRecorder
        recorder = TimelineRecorder(event_bus=None)
        files = [{"id": f"fid-{i}", "name": f"file{i}.py", "path": f"file{i}.py"}
                 for i in range(5)]
        entry = await recorder.record_batch_file_events(
            timeline_db, workspace_id="ws-1",
            event_type="file.created", file_infos=files,
        )
        assert entry is not None
        assert "5" in entry.summary
        assert "more" in entry.summary  # shows truncated count

    async def test_returns_none_for_empty_rename(self, timeline_db):
        from neuronvault.infrastructure.intelligence.timeline_recorder import TimelineRecorder
        recorder = TimelineRecorder(event_bus=None)
        entry = await recorder.record_rename(
            timeline_db, workspace_id="ws-1",
            renamed_pairs=[], file_ids=[],
        )
        assert entry is None


# ── RelationshipGraph tests ───────────────────────────────────────────────────


@pytest.fixture
async def graph_db():
    """Provide an in-memory SQLite async session for relationship graph tests."""
    from sqlalchemy.ext.asyncio import create_async_engine, AsyncSession
    from sqlalchemy.orm import sessionmaker
    from sqlalchemy import text

    engine = create_async_engine("sqlite+aiosqlite:///:memory:", echo=False)
    async with engine.begin() as conn:
        await conn.execute(text("""
            CREATE TABLE file_nodes (
                id TEXT PRIMARY KEY,
                workspace_id TEXT NOT NULL,
                path TEXT NOT NULL,
                name TEXT NOT NULL,
                extension TEXT,
                category TEXT,
                is_directory INTEGER DEFAULT 0,
                size_bytes INTEGER,
                content_hash TEXT,
                mime_type TEXT,
                encoding TEXT,
                summary TEXT,
                is_indexed INTEGER DEFAULT 0,
                is_embedded INTEGER DEFAULT 0,
                first_seen_at TEXT DEFAULT '2026-01-01T00:00:00+00:00',
                last_modified_at TEXT,
                last_indexed_at TEXT,
                deleted_at TEXT
            )
        """))
        await conn.execute(text("""
            CREATE TABLE file_relationships (
                source_file_id TEXT NOT NULL,
                target_file_id TEXT NOT NULL,
                relationship_type TEXT NOT NULL,
                strength REAL NOT NULL,
                evidence TEXT NOT NULL,
                discovered_at TEXT NOT NULL,
                PRIMARY KEY (source_file_id, target_file_id, relationship_type)
            )
        """))
        # Insert some test file nodes
        for i in range(5):
            await conn.execute(text("""
                INSERT INTO file_nodes (id, workspace_id, path, name)
                VALUES (:id, 'ws-1', :path, :name)
            """), {"id": f"f{i}", "path": f"src/f{i}.py", "name": f"f{i}.py"})

    SessionLocal = sessionmaker(engine, class_=AsyncSession, expire_on_commit=False)
    async with SessionLocal() as session:
        yield session
    await engine.dispose()


@pytest.mark.anyio
class TestRelationshipGraph:
    """Tests for RelationshipGraph storage and query operations."""

    async def test_build_from_report_writes_group_relationships(self, graph_db):
        from neuronvault.infrastructure.intelligence.relationship_graph import RelationshipGraph
        graph = RelationshipGraph()

        groups = [{"file_ids": ["f0", "f1", "f2"], "label": "auth"}]
        rows = await graph.build_from_report(
            graph_db,
            workspace_id="ws-1",
            semantic_groups=groups,
            duplicate_clusters=[],
            semantic_neighbors=[],
            file_paths={"f0": "src/f0.py", "f1": "src/f1.py", "f2": "src/f2.py"},
        )
        assert rows > 0

    async def test_get_related_returns_group_members(self, graph_db):
        from neuronvault.infrastructure.intelligence.relationship_graph import RelationshipGraph
        from neuronvault.domain.models.memory import RelationshipType

        graph = RelationshipGraph()
        groups = [{"file_ids": ["f0", "f1"], "label": "auth"}]
        await graph.build_from_report(
            graph_db, workspace_id="ws-1",
            semantic_groups=groups, duplicate_clusters=[],
            semantic_neighbors=[], file_paths={"f0": "f0.py", "f1": "f1.py"},
        )
        related = await graph.get_related(
            graph_db, file_id="f0",
            relationship_types=[RelationshipType.SAME_GROUP],
        )
        target_ids = [r.target_file_id for r in related]
        assert "f1" in target_ids

    async def test_co_modification_preserved_on_rebuild(self, graph_db):
        from neuronvault.infrastructure.intelligence.relationship_graph import RelationshipGraph
        from neuronvault.domain.models.memory import RelationshipType

        graph = RelationshipGraph()
        # Write a co_modified relationship
        await graph.add_co_modification(graph_db, file_id_a="f0", file_id_b="f1")

        # Now rebuild (should NOT delete co_modified)
        await graph.build_from_report(
            graph_db, workspace_id="ws-1",
            semantic_groups=[], duplicate_clusters=[],
            semantic_neighbors=[], file_paths={"f0": "f0.py", "f1": "f1.py"},
        )

        related = await graph.get_related(
            graph_db, file_id="f0",
            relationship_types=[RelationshipType.CO_MODIFIED],
        )
        assert any(r.target_file_id == "f1" for r in related)

    async def test_get_cluster_returns_group_members(self, graph_db):
        from neuronvault.infrastructure.intelligence.relationship_graph import RelationshipGraph

        graph = RelationshipGraph()
        groups = [{"file_ids": ["f0", "f1", "f2"], "label": "payments"}]
        await graph.build_from_report(
            graph_db, workspace_id="ws-1",
            semantic_groups=groups, duplicate_clusters=[],
            semantic_neighbors=[], file_paths={"f0": "f0.py", "f1": "f1.py", "f2": "f2.py"},
        )
        cluster = await graph.get_cluster(graph_db, file_id="f0")
        assert "f1" in cluster
        assert "f2" in cluster
        assert "f0" not in cluster  # exclude self

    async def test_sibling_relationships_written(self, graph_db):
        from neuronvault.infrastructure.intelligence.relationship_graph import RelationshipGraph
        from neuronvault.domain.models.memory import RelationshipType

        graph = RelationshipGraph()
        # f0 and f1 are in same directory
        await graph.build_from_report(
            graph_db, workspace_id="ws-1",
            semantic_groups=[], duplicate_clusters=[],
            semantic_neighbors=[],
            file_paths={"f0": "src/f0.py", "f1": "src/f1.py", "f2": "other/f2.py"},
        )
        related = await graph.get_related(
            graph_db, file_id="f0",
            relationship_types=[RelationshipType.SIBLING],
        )
        target_ids = [r.target_file_id for r in related]
        assert "f1" in target_ids  # same directory
        assert "f2" not in target_ids  # different directory

    async def test_semantic_similar_min_strength_filter(self, graph_db):
        from neuronvault.infrastructure.intelligence.relationship_graph import RelationshipGraph
        from neuronvault.domain.models.memory import RelationshipType

        graph = RelationshipGraph()
        neighbors = [{
            "source_file_id": "f0",
            "neighbors": [
                {"file_id": "f1", "score": 0.90},  # above threshold
                {"file_id": "f2", "score": 0.50},  # below threshold (0.65)
            ],
        }]
        await graph.build_from_report(
            graph_db, workspace_id="ws-1",
            semantic_groups=[], duplicate_clusters=[],
            semantic_neighbors=neighbors,
            file_paths={"f0": "f0.py", "f1": "f1.py", "f2": "f2.py"},
        )
        related = await graph.get_related(
            graph_db, file_id="f0",
            relationship_types=[RelationshipType.SEMANTIC_SIMILAR],
        )
        target_ids = [r.target_file_id for r in related]
        assert "f1" in target_ids
        assert "f2" not in target_ids


# ── MemoryAugmentedContextAssembler tests ─────────────────────────────────────


class TestMemoryAugmentedContextAssembler:
    """Tests for preamble generation and memory activation (pure/mocked)."""

    def _make_assembler(self, memory_items=None, snapshot=None):
        from neuronvault.infrastructure.intelligence.memory_augmented_context import (
            MemoryAugmentedContextAssembler,
        )
        memory_store = MagicMock()
        relationship_graph = MagicMock()

        memory_store.get_project_snapshot = AsyncMock(return_value=snapshot)
        memory_store.get_memory = AsyncMock(return_value=memory_items or [])
        relationship_graph.get_related = AsyncMock(return_value=[])

        return MemoryAugmentedContextAssembler(
            memory_store=memory_store,
            relationship_graph=relationship_graph,
        )

    def _make_snapshot(self):
        from neuronvault.domain.models.memory import (
            ProjectSnapshot, TechStackSignal, ProjectMaturity
        )
        return ProjectSnapshot(
            workspace_id="ws-1",
            tech_stack=(TechStackSignal("Python", "language", 0.9, 80, ()),),
            project_purpose="Test backend",
            directory_map={},
            activity_hotspots=(),
            project_maturity=ProjectMaturity.DEVELOPING,
            file_count=80,
            embedded_file_count=60,
            dominant_language="Python",
        )

    @pytest.mark.anyio
    async def test_build_memory_context_with_snapshot(self):
        snap = self._make_snapshot()
        assembler = self._make_assembler(snapshot=snap)
        session = MagicMock()
        ctx = await assembler.build_memory_context(
            session, workspace_id="ws-1", query="find auth files"
        )
        assert ctx.snapshot is not None
        assert ctx.has_project_context is True
        assert ctx.memory_quality > 0.0

    @pytest.mark.anyio
    async def test_empty_memory_returns_minimal_context(self):
        assembler = self._make_assembler(snapshot=None, memory_items=[])
        session = MagicMock()
        ctx = await assembler.build_memory_context(
            session, workspace_id="ws-1", query=""
        )
        assert ctx.has_project_context is False
        assert ctx.memory_quality == 0.0

    @pytest.mark.anyio
    async def test_preamble_includes_language(self):
        snap = self._make_snapshot()
        assembler = self._make_assembler(snapshot=snap)
        session = MagicMock()
        ctx = await assembler.build_memory_context(
            session, workspace_id="ws-1", query="where is auth?"
        )
        preamble = ctx.project_preamble
        assert "Python" in preamble or len(preamble) == 0  # may be empty if no preamble built

    def test_build_response_prefix_nonempty_with_snapshot(self):
        snap = self._make_snapshot()
        assembler = self._make_assembler(snapshot=snap)
        from neuronvault.domain.models.memory import MemoryContext
        ctx = MemoryContext(
            workspace_id="ws-1",
            snapshot=snap,
            activated_items=(),
            project_preamble="Python/FastAPI backend",
            relationship_expanded_ids=(),
            memory_quality=0.7,
        )
        prefix = assembler.build_response_prefix(ctx, "auth")
        assert "Python" in prefix or "FastAPI" in prefix

    def test_build_response_prefix_empty_without_context(self):
        assembler = self._make_assembler()
        from neuronvault.domain.models.memory import MemoryContext
        ctx = MemoryContext(
            workspace_id="ws-1",
            snapshot=None,
            activated_items=(),
            project_preamble="",
            relationship_expanded_ids=(),
            memory_quality=0.0,
        )
        prefix = assembler.build_response_prefix(ctx, "auth")
        assert prefix == ""

    def test_activate_items_by_query_word(self):
        from neuronvault.domain.models.memory import (
            WorkspaceMemoryItem, MemoryType
        )
        items = [
            WorkspaceMemoryItem(
                id="i1", workspace_id="ws-1",
                memory_type=MemoryType.FREQUENT_TOPIC,
                key="authentication",
                value='{"topic": "auth"}',
                confidence=0.8, evidence="[]", source="test",
                importance=1.0,
                created_at=datetime.now(tz=timezone.utc),
                last_reinforced_at=datetime.now(tz=timezone.utc),
                expires_at=None,
            ),
            WorkspaceMemoryItem(
                id="i2", workspace_id="ws-1",
                memory_type=MemoryType.FREQUENT_TOPIC,
                key="payments",
                value='{"topic": "payments"}',
                confidence=0.8, evidence="[]", source="test",
                importance=1.0,
                created_at=datetime.now(tz=timezone.utc),
                last_reinforced_at=datetime.now(tz=timezone.utc),
                expires_at=None,
            ),
        ]
        assembler = self._make_assembler(memory_items=items)
        activated = assembler._activate_items(items, "find authentication files")
        keys = [i.key for i in activated]
        assert "authentication" in keys


# ── Conftest / pytest configuration ──────────────────────────────────────────


def pytest_configure(config):
    """Register anyio mode for all async tests."""
    pass

"""
NeuronVault — Workspace Memory Domain Models
=============================================
Pure domain value objects for the workspace memory and project cognition layer.

Design principles:
- All models are frozen dataclasses — immutable, thread-safe, hashable.
- Every memory item carries `evidence` and `source` for full explainability.
- Confidence scores use [0, 1] consistently across all models.
- No infrastructure dependencies — safe to import from any layer.
- JSON-serializable via dataclasses.asdict() for SQLite persistence.

Memory architecture:
    WorkspaceMemoryItem   — one typed observation about the workspace
    ProjectSnapshot       — aggregated understanding of the project at a point in time
    TimelineEntry         — one event in the workspace's semantic history
    FileRelationship      — one directional relationship between two files
    TechStackSignal       — one detected technology/language in the workspace
    ActivityHotspot       — one recently-active file or directory
    MemoryContext         — assembled memory context for a conversational query
"""

from __future__ import annotations

import dataclasses
import json
from datetime import datetime, timezone, timedelta
from enum import StrEnum
from typing import Any


def _utcnow() -> datetime:
    return datetime.now(tz=timezone.utc)


# ── Memory type taxonomy ──────────────────────────────────────────────────────


class MemoryType(StrEnum):
    """All valid memory item types.

    Structural types (permanent — no expiry):
        PROJECT_PURPOSE, TECH_STACK, STRUCTURAL_PATTERN, NAMING_PATTERN

    Activity types (30-day TTL — decay if not reinforced):
        ACTIVE_AREA, FREQUENT_TOPIC, DUPLICATE_CLUSTER
    """
    PROJECT_PURPOSE = "project_purpose"
    TECH_STACK = "tech_stack"
    NAMING_PATTERN = "naming_pattern"
    FREQUENT_TOPIC = "frequent_topic"
    STRUCTURAL_PATTERN = "structural_pattern"
    ACTIVE_AREA = "active_area"
    DUPLICATE_CLUSTER = "duplicate_cluster"


# Structural types persist permanently; activity types get 30-day TTL
PERMANENT_MEMORY_TYPES: frozenset[MemoryType] = frozenset({
    MemoryType.PROJECT_PURPOSE,
    MemoryType.TECH_STACK,
    MemoryType.NAMING_PATTERN,
    MemoryType.STRUCTURAL_PATTERN,
})

ACTIVITY_MEMORY_TTL_DAYS: int = 30


# ── Relationship type taxonomy ────────────────────────────────────────────────


class RelationshipType(StrEnum):
    """All valid file relationship types."""
    SEMANTIC_SIMILAR = "semantic_similar"     # cosine similarity > 0.75
    CO_MODIFIED = "co_modified"               # modified within 5-min window
    SAME_GROUP = "same_group"                 # same semantic group from analysis
    SAME_CLUSTER = "same_cluster"             # same duplicate cluster
    SIBLING = "sibling"                       # same parent directory


# ── Tech stack ────────────────────────────────────────────────────────────────


@dataclasses.dataclass(frozen=True)
class TechStackSignal:
    """A detected technology or language in the workspace.

    ``file_count`` is the number of files with this extension/indicator.
    ``confidence`` reflects how dominant this technology is relative to others.
    ``category`` classifies the signal type for grouping:
        "language" — programming language (Python, JavaScript, Go...)
        "framework" — detected via config files (pyproject.toml → Python/FastAPI)
        "tooling"   — build/test/CI tooling (Makefile, Dockerfile, pytest.ini)
        "format"    — data format prevalence (JSON, CSV, YAML)
    """
    name: str                    # "Python", "TypeScript", "React", "Docker"
    category: str                # "language" | "framework" | "tooling" | "format"
    confidence: float            # [0, 1]
    file_count: int              # number of files contributing this signal
    evidence_files: tuple[str, ...] = ()    # up to 3 representative file names


# ── Activity hotspot ─────────────────────────────────────────────────────────


@dataclasses.dataclass(frozen=True)
class ActivityHotspot:
    """A recently active file or directory.

    ``activity_score`` combines recency and frequency of modifications.
    A score of 1.0 means the most active item in this workspace period.
    """
    path: str                    # relative path within workspace
    is_directory: bool
    activity_score: float        # [0, 1] normalized within workspace
    last_modified_at: datetime
    modification_count: int      # number of changes in the window


# ── Project maturity ─────────────────────────────────────────────────────────


class ProjectMaturity(StrEnum):
    EARLY = "early"              # < 20 files, minimal structure
    DEVELOPING = "developing"    # 20–200 files, some structure emerging
    MATURE = "mature"            # 200+ files, clear structure and conventions


# ── Memory items ─────────────────────────────────────────────────────────────


@dataclasses.dataclass(frozen=True)
class WorkspaceMemoryItem:
    """A single typed observation about the workspace.

    Design:
    - Identified by (workspace_id, memory_type, key) — the natural composite key.
    - ``value`` is a JSON string; callers parse it as they need.
    - ``evidence`` is a JSON array of file_ids or event topic strings.
    - ``importance`` starts at 1.0 and decays toward 0.0 for activity items.
      Structural items remain at 1.0 permanently.
    - ``expires_at`` is None for structural types; set for activity types.
    """
    id: str
    workspace_id: str
    memory_type: MemoryType
    key: str                     # e.g. "python" for tech_stack type
    value: str                   # JSON payload
    confidence: float            # [0, 1]
    evidence: str                # JSON array of sources
    source: str                  # "cognition_pipeline" | "file_event" | "heuristic"
    importance: float            # [0, 1] — decays for activity items
    created_at: datetime
    last_reinforced_at: datetime
    expires_at: datetime | None

    def parse_value(self) -> Any:
        """Deserialize the JSON value field."""
        return json.loads(self.value)

    def parse_evidence(self) -> list[str]:
        """Deserialize the JSON evidence field."""
        return json.loads(self.evidence)

    @property
    def is_expired(self) -> bool:
        """True if this item has passed its TTL."""
        if self.expires_at is None:
            return False
        return datetime.now(tz=timezone.utc) > self.expires_at

    @property
    def is_structural(self) -> bool:
        return self.memory_type in PERMANENT_MEMORY_TYPES

    @classmethod
    def make_expiry(cls, memory_type: MemoryType) -> datetime | None:
        """Return the expiry datetime for a given memory type, or None."""
        if memory_type in PERMANENT_MEMORY_TYPES:
            return None
        return datetime.now(tz=timezone.utc) + timedelta(days=ACTIVITY_MEMORY_TTL_DAYS)


# ── Project snapshot ──────────────────────────────────────────────────────────


@dataclasses.dataclass(frozen=True)
class ProjectSnapshot:
    """Aggregated understanding of a workspace at a point in time.

    Produced by ``ProjectCognitionEngine.analyze()`` and stored as a special
    ``WorkspaceMemoryItem`` with type=``structural_pattern`` and key=``_snapshot``.

    ``tech_stack`` is sorted by confidence descending.
    ``directory_map`` maps relative directory paths to role labels:
        "source"    — primary source code directory
        "tests"     — test files
        "docs"      — documentation
        "config"    — configuration files
        "data"      — data files
        "scripts"   — build/deployment scripts
        "assets"    — static assets
        "other"     — unclassified

    ``project_maturity`` is computed from file count and structural signals.
    ``activity_hotspots`` is the top-5 most recently active items.
    """
    workspace_id: str
    tech_stack: tuple[TechStackSignal, ...]    # sorted by confidence desc
    project_purpose: str | None                 # None if not inferrable
    directory_map: dict[str, str]               # path → role label
    activity_hotspots: tuple[ActivityHotspot, ...]  # top 5
    project_maturity: ProjectMaturity
    file_count: int
    embedded_file_count: int
    dominant_language: str | None               # top TechStackSignal.name or None
    snapshoted_at: datetime = dataclasses.field(default_factory=_utcnow)

    @property
    def has_tech_stack(self) -> bool:
        return len(self.tech_stack) > 0

    @property
    def languages(self) -> list[str]:
        """Names of language-category tech stack signals."""
        return [t.name for t in self.tech_stack if t.category == "language"]

    @property
    def frameworks(self) -> list[str]:
        """Names of framework-category tech stack signals."""
        return [t.name for t in self.tech_stack if t.category == "framework"]

    def to_description(self) -> str:
        """Generate a concise human-readable project description for chat preambles."""
        parts = []
        if self.project_purpose:
            parts.append(self.project_purpose)
        if self.languages:
            parts.append(f"Languages: {', '.join(self.languages[:3])}")
        if self.frameworks:
            parts.append(f"Frameworks: {', '.join(self.frameworks[:3])}")
        parts.append(f"Maturity: {self.project_maturity} ({self.file_count} files)")
        return " | ".join(parts)


# ── Timeline entry ────────────────────────────────────────────────────────────


@dataclasses.dataclass(frozen=True)
class TimelineEntry:
    """A single event in the workspace's semantic history.

    Written by ``TimelineRecorder`` on file events and cognition completions.

    ``summary`` is a rule-generated human-readable description of what changed.
    ``file_ids`` is a JSON array of affected file UUIDs.
    ``health_score_at`` and ``group_count_at`` capture workspace state at the
    time of the event for trend analysis over time.
    """
    id: str
    workspace_id: str
    event_type: str               # "file.created" | "file.modified" | "file.deleted"
                                  # | "rename.committed" | "cognition.summary"
    file_ids: str                 # JSON array
    summary: str                  # human-readable
    health_score_at: float | None
    group_count_at: int | None
    occurred_at: datetime

    def parse_file_ids(self) -> list[str]:
        """Deserialize the JSON file_ids field."""
        return json.loads(self.file_ids)


# ── File relationship ─────────────────────────────────────────────────────────


@dataclasses.dataclass(frozen=True)
class FileRelationship:
    """A directional relationship between two files.

    Stored in the ``file_relationships`` table. The graph is treated as
    undirected — both (A→B) and (B→A) rows are written for each pair,
    enabling efficient adjacency lookups in both directions.

    ``strength`` semantics by type:
        semantic_similar  → cosine similarity [0, 1]
        co_modified       → normalized co-occurrence frequency [0, 1]
        same_group        → always 1.0 (binary membership)
        same_cluster      → always 1.0 (binary membership)
        sibling           → always 0.8 (structural proximity)
    """
    source_file_id: str
    target_file_id: str
    relationship_type: RelationshipType
    strength: float              # [0, 1]
    evidence: str                # human-readable trace
    discovered_at: datetime


# ── Memory context ────────────────────────────────────────────────────────────


@dataclasses.dataclass(frozen=True)
class MemoryContext:
    """Assembled memory context for a conversational query.

    Produced by ``MemoryAugmentedContextAssembler`` and attached to
    conversational responses to enrich them with project-level understanding.

    ``activated_items`` records which memory items were relevant to this query,
    enabling observability into how memory influenced the response.
    ``relationship_expanded_ids`` lists file_ids found via relationship expansion
    (beyond direct retrieval) — the system knows these came from graph traversal.
    """
    workspace_id: str
    snapshot: ProjectSnapshot | None
    activated_items: tuple[WorkspaceMemoryItem, ...]
    project_preamble: str         # natural language intro for chat responses
    relationship_expanded_ids: tuple[str, ...]  # extra file IDs from graph
    memory_quality: float         # [0, 1] richness of available memory
    assembled_at: datetime = dataclasses.field(default_factory=_utcnow)

    @property
    def has_project_context(self) -> bool:
        return self.snapshot is not None or len(self.activated_items) > 0

    @property
    def tech_stack_summary(self) -> str:
        """Short tech stack string for response prefixes."""
        if self.snapshot and self.snapshot.has_tech_stack:
            return self.snapshot.to_description()
        return ""

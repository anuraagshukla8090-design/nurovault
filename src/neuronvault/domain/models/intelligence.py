"""
NeuronVault — Intelligence Domain Models
==========================================
Pure domain value objects for the contextual file intelligence layer.

These models represent the *output* of the intelligence pipeline — the
structured understanding of a file's meaning and position within its
workspace.  They have zero infrastructure dependencies and are fully
serialisable via dataclasses.

Design principles:
- All are frozen dataclasses — immutable, safe to pass across async
  boundaries, hashable, and trivially serialisable.
- Confidence scores use a consistent [0, 1] scale across all signals.
- Every structured output carries ``reasoning`` or ``signal_sources``
  fields so future UI layers can explain *why* a suggestion was made.
- Models are LLM-ready: Phase 4b can inject LLM-augmented reasoning
  strings into ``RenameSuggestion.reasoning`` without changing the schema.

Score calibration guide (for RenameSuggestion.confidence):
    0.85 – 1.00  Strong: convention + neighbor + content all aligned
    0.65 – 0.85  Good: convention + neighbor aligned; content uncertain
    0.50 – 0.65  Fair: convention only, or single weak signal
    0.00 – 0.50  Speculative: logged but not shown by default
"""

from __future__ import annotations

import dataclasses
from datetime import datetime, timezone
from enum import StrEnum
from uuid import UUID


def _utcnow() -> datetime:
    return datetime.now(tz=timezone.utc)


# ── Naming convention ────────────────────────────────────────────────────────


class NamingStyle(StrEnum):
    """Canonical naming style identifiers."""

    SNAKE_CASE = "snake_case"          # my_file_name
    CAMEL_CASE = "camelCase"           # myFileName
    PASCAL_CASE = "PascalCase"         # MyFileName
    KEBAB_CASE = "kebab-case"          # my-file-name
    SCREAMING_SNAKE = "SCREAMING_SNAKE"  # MY_FILE_NAME
    DOT_NOTATION = "dot.notation"      # my.file.name
    MIXED = "mixed"                    # inconsistent
    UNKNOWN = "unknown"                # insufficient data


@dataclasses.dataclass(frozen=True)
class NamingConvention:
    """An inferred naming pattern from a set of workspace files.

    ``confidence`` reflects how dominant this pattern is among the sample.
    A confidence of 0.85 means 85% of sampled files use this pattern.

    ``category_scope`` describes what population the convention was derived from:
    - "workspace"         — all non-deleted files in the workspace
    - "category_group"    — files of the same FileCategory as the target
    - "directory"         — files in the same directory (Phase 4b)
    """

    style: NamingStyle
    confidence: float               # [0, 1]
    examples: list[str]             # up to 5 example file names
    sample_size: int                # how many files were analysed
    category_scope: str             # "workspace" | "category_group"


# ── Semantic neighborhood ─────────────────────────────────────────────────────


@dataclasses.dataclass(frozen=True)
class SemanticNeighbor:
    """A file found to be semantically related via vector ANN search.

    ``similarity_score`` is cosine similarity in [0, 1] from the vector
    store.  Higher = more semantically similar.

    ``retrieval_source`` indicates which path found this neighbor:
    - "vector"   — found via ANN search on file-name embedding
    - "fts"      — found via FTS5 keyword search on file-name stem
    - "hybrid"   — found via both paths (highest confidence relationship)
    """

    file_id: UUID
    file_name: str
    file_path: str
    similarity_score: float         # [0, 1]
    retrieval_source: str           # "vector" | "fts" | "hybrid"
    neighbor_rank: int              # 1-based rank in the result set


# ── Duplicate / conflict signals ─────────────────────────────────────────────


class DuplicateSignalType(StrEnum):
    SEMANTIC_DUPLICATE = "semantic_duplicate"    # very high cosine similarity (>0.95)
    NEAR_DUPLICATE = "near_duplicate"            # high similarity (0.85–0.95)
    NAME_COLLISION = "name_collision"            # different path, very similar name
    CONTENT_OVERLAP = "content_overlap"          # significant shared chunk text


@dataclasses.dataclass(frozen=True)
class DuplicateSignal:
    """A potential duplicate or conflict detected for the target file.

    These are informational — the intelligence layer does not take action.
    Future UI can surface these as warnings during rename/move operations.
    """

    file_id: UUID
    file_name: str
    file_path: str
    similarity_score: float
    signal_type: DuplicateSignalType


# ── Intelligence context ─────────────────────────────────────────────────────


@dataclasses.dataclass(frozen=True)
class FileIntelligenceContext:
    """The assembled workspace-aware context for a single file.

    This is the primary output of ContextAssembler.  It encodes:
    1. The file's own representative content (top chunks by index)
    2. Its semantic neighborhood in the workspace vector space
    3. The dominant naming conventions among its neighbors
    4. Any potential duplicate / conflict signals

    ``context_quality_score`` summarises how rich the context is:
    - 1.0: embedded file with many strong semantic neighbors
    - 0.5: indexed (FTS only) with lexical neighbors
    - 0.2: newly registered, no indexing yet
    Used by the rename engine to weight suggestion confidence.

    ``name_stem`` is the file name without extension — what would be renamed.
    ``name_extension`` is the extension — preserved verbatim in suggestions.
    """

    file_id: UUID
    workspace_id: UUID
    file_name: str
    file_path: str
    name_stem: str                      # name without extension
    name_extension: str                 # extension (e.g. ".py")
    category: str                       # FileCategory value
    # Content
    representative_chunks: list[str]    # up to 3 chunks, ordered by index
    # Neighborhood
    semantic_neighbors: list[SemanticNeighbor]
    naming_conventions: list[NamingConvention]
    duplicate_signals: list[DuplicateSignal]
    # Quality
    context_quality_score: float        # [0, 1]
    semantic_available: bool
    assembled_at: datetime = dataclasses.field(default_factory=_utcnow)

    @property
    def has_neighbors(self) -> bool:
        return len(self.semantic_neighbors) > 0

    @property
    def dominant_convention(self) -> NamingConvention | None:
        """Return the highest-confidence naming convention, or None."""
        if not self.naming_conventions:
            return None
        return max(self.naming_conventions, key=lambda c: c.confidence)

    @property
    def neighbor_names(self) -> list[str]:
        """Ordered list of neighbor file names (stems only, no extension)."""
        return [
            n.file_name.rsplit(".", 1)[0] if "." in n.file_name else n.file_name
            for n in self.semantic_neighbors
        ]


# ── Rename suggestion ────────────────────────────────────────────────────────


@dataclasses.dataclass(frozen=True)
class RenameSignalSource(StrEnum):
    """Identifies which sub-system contributed to a rename suggestion."""

    NAMING_CONVENTION = "naming_convention"     # dominant pattern in workspace
    SEMANTIC_NEIGHBOR = "semantic_neighbor"     # neighbor name patterns
    CONTENT_NOUN = "content_noun"              # noun-phrase extracted from chunks
    NAME_NORMALIZATION = "name_normalization"   # clean up spacing/casing issues


@dataclasses.dataclass(frozen=True)
class RenameScoreBreakdown:
    """Explainable decomposition of a RenameSuggestion's confidence score.

    Weights (must sum to 1.0):
        convention_weight  = 0.30
        neighbor_weight    = 0.40
        content_weight     = 0.30

    Each sub-score is in [0, 1].
    Final confidence = Σ(weight_i × score_i).

    This breakdown is the core explainability primitive.  Future UI can
    render a "why this rename" panel directly from this object.
    """

    convention_score: float     # does candidate match dominant convention?
    convention_weight: float    # always 0.30
    neighbor_score: float       # fraction of neighbors using this pattern
    neighbor_weight: float      # always 0.40
    content_score: float        # noun-phrase match strength
    content_weight: float       # always 0.30

    @property
    def total(self) -> float:
        return (
            self.convention_score * self.convention_weight
            + self.neighbor_score * self.neighbor_weight
            + self.content_score * self.content_weight
        )


@dataclasses.dataclass(frozen=True)
class RenameSuggestion:
    """A single candidate rename for a file.

    Design guarantees:
    - ``candidate_name`` is always a clean file name stem (no extension,
      no path components).  The caller appends the original extension.
    - ``confidence`` equals ``score_breakdown.total`` — always computable.
    - ``reasoning`` is human-readable.  Phase 4c LLM integration will
      replace this with a generated sentence without changing the schema.
    - ``signal_sources`` lists which sub-systems contributed — enables
      filtering by source in the UI (e.g. "show only convention-based").
    - ``confidence_tier`` groups suggestions for batch UI presentation
      without any logic in the routes or DTOs.
    """

    candidate_name: str             # stem only (no extension)
    full_name: str                  # stem + original extension
    confidence: float               # [0, 1] — equals score_breakdown.total
    signal_sources: list[str]       # RenameSignalSource values
    reasoning: str                  # human-readable explanation
    score_breakdown: RenameScoreBreakdown
    convention_matched: str | None  # NamingStyle value if convention contributed
    influencing_neighbors: list[str]  # file names of neighbors that influenced this

    @property
    def confidence_tier(self) -> str:
        """Classify confidence into a human-readable tier for grouped UIs.

        Tiers:
            strong      ≥ 0.85  Convention + neighbor + content all aligned
            good        ≥ 0.65  Convention + neighbor aligned; content uncertain
            fair        ≥ 0.50  Convention only, or single weak signal
            speculative < 0.50  Logged but not shown by default
        """
        if self.confidence >= 0.85:
            return "strong"
        if self.confidence >= 0.65:
            return "good"
        if self.confidence >= 0.50:
            return "fair"
        return "speculative"


# ── Intelligence result ─────────────────────────────────────────────────────


@dataclasses.dataclass(frozen=True)
class FileIntelligenceResult:
    """Complete intelligence analysis for a single file.

    This is the top-level output returned by IntelligenceOrchestrator
    and mapped to a DTO by the use case layer.
    """

    context: FileIntelligenceContext
    rename_suggestions: list[RenameSuggestion]  # sorted by confidence desc
    analysis_time_ms: float

    @property
    def best_suggestion(self) -> RenameSuggestion | None:
        """The highest-confidence rename suggestion, or None."""
        return self.rename_suggestions[0] if self.rename_suggestions else None


@dataclasses.dataclass(frozen=True)
class WorkspaceConventionSummary:
    """Workspace-level naming convention analysis (not file-specific).

    Used by ``GetWorkspaceConventionsUseCase`` to give developers a
    global view of naming health before deep-diving into individual files.
    """

    workspace_id: UUID
    total_files_sampled: int
    dominant_style: NamingStyle
    dominant_confidence: float
    style_breakdown: dict[str, float]   # {style_name: fraction}
    inconsistent_files: list[str]       # file names that don't match dominant style
    analysis_time_ms: float

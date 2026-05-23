"""
NeuronVault — Organization Intelligence Domain Models
======================================================
Pure domain value objects for workspace-level organization intelligence.

These models represent the system's understanding of a workspace as a whole —
how its files relate to each other semantically, how well-organized it is, and
what concrete actions would improve its organization.

Design principles (same as all NeuronVault domain models):
- All are frozen dataclasses — immutable, async-safe, trivially serialisable.
- Confidence/score values use a consistent [0, 1] scale.
- Every output carries reasoning text for full UI explainability.
- No infrastructure dependencies — zero imports from infrastructure layer.
- LLM-ready: reasoning strings can be replaced by LLM output without schema changes.

Phase 4c scope:
    Workspace-level semantic grouping, health scoring, and recommendation
    generation. Cleanup workflow integration uses the existing RenameSession
    system (Phase 4b) — no new filesystem mutation models are added here.
"""

from __future__ import annotations

import dataclasses
from datetime import datetime, timezone
from enum import StrEnum
from uuid import UUID, uuid4


def _utcnow() -> datetime:
    return datetime.now(tz=timezone.utc)


# ── Enumerations ──────────────────────────────────────────────────────────────


class RecommendationPriority(StrEnum):
    """Priority levels for organization recommendations.

    CRITICAL → immediate action warranted (e.g. semantic duplicate files)
    HIGH     → strong organizational problem (e.g. consistent naming failure)
    MEDIUM   → moderate benefit (e.g. logical grouping opportunity)
    LOW      → cosmetic / future consideration
    """
    CRITICAL = "critical"
    HIGH     = "high"
    MEDIUM   = "medium"
    LOW      = "low"


class RecommendationType(StrEnum):
    """The kind of organization action being recommended.

    Determines which workflow is launched when the user acts on a recommendation.
    RENAME_FOR_CONSISTENCY is the only type that triggers a RenameSession.
    All others are informational or suggest manual review.
    """
    RENAME_FOR_CONSISTENCY       = "rename_for_consistency"
    REVIEW_DUPLICATE             = "review_duplicate"
    GROUP_INTO_DIRECTORY         = "group_into_directory"
    SPLIT_INCOHERENT_DIRECTORY   = "split_incoherent_directory"
    REVIEW_ISOLATED_FILE         = "review_isolated_file"
    CLEANUP_NAMING_INCONSISTENCY = "cleanup_naming_inconsistency"


class OrganizationSignalSource(StrEnum):
    """Which analysis sub-system produced an organization signal."""
    SEMANTIC_GROUPER       = "semantic_grouper"
    NAMING_ANALYZER        = "naming_analyzer"
    DIRECTORY_COHERENCE    = "directory_coherence"
    DUPLICATE_DETECTOR     = "duplicate_detector"
    ISOLATION_DETECTOR     = "isolation_detector"


# ── Lightweight workspace file record ─────────────────────────────────────────


@dataclasses.dataclass(frozen=True)
class WorkspaceFileInfo:
    """Minimal file record for workspace-scope analysis.

    Loaded once per workspace analysis — far lighter than a full FileNode.
    ``dir_path`` is the parent directory path string (for directory coherence).
    ``name_stem`` is the file name without extension (for naming analysis).
    """
    file_id: UUID
    file_path: str
    file_name: str
    name_stem: str
    name_extension: str
    category: str
    dir_path: str           # parent directory path (str for hashability)
    is_embedded: bool       # True if this file has a vector embedding
    is_indexed: bool        # True if FTS5 indexed


# ── Semantic group ────────────────────────────────────────────────────────────


@dataclasses.dataclass(frozen=True)
class SemanticGroup:
    """A cluster of semantically related files discovered via ANN graph.

    Groups are built by union-find over the ANN proximity graph — two files
    are in the same group if their cosine similarity exceeds ``group_threshold``.

    ``cohesion_score``: mean pairwise cosine similarity of all members.
        1.0 = all files are near-identical
        0.7 = tightly related (typical "same topic" cluster)
        0.5 = loosely related (broad category)

    ``semantic_label``: derived from shared token n-grams across member name stems.
        e.g. ["auth_service.py", "auth_middleware.py"] → label "auth"
        Empty string if no common tokens found.

    ``semantic_anchor``: the file_id of the member with the highest mean
        similarity to all other members — the "most representative" file.

    ``is_duplicate_cluster``: True when all member similarities ≥ 0.85.
        Duplicate clusters are surfaced separately in the report.
    """
    group_id: UUID
    label: str              # derived from shared name tokens
    semantic_anchor: UUID   # most representative member
    member_file_ids: list[UUID]
    member_file_names: list[str]
    cohesion_score: float   # [0, 1] mean pairwise similarity
    size: int               # len(member_file_ids)
    group_threshold: float  # effective threshold used for this group
    is_duplicate_cluster: bool
    signal_sources: list[str]   # OrganizationSignalSource values

    @property
    def is_singleton(self) -> bool:
        """True for isolated files (size == 1) — potential clutter signals."""
        return self.size == 1

    @classmethod
    def create_singleton(cls, file_id: UUID, file_name: str, threshold: float) -> "SemanticGroup":
        """Build a singleton group for a file with no close neighbors."""
        return cls(
            group_id=uuid4(),
            label="",
            semantic_anchor=file_id,
            member_file_ids=[file_id],
            member_file_names=[file_name],
            cohesion_score=1.0,
            size=1,
            group_threshold=threshold,
            is_duplicate_cluster=False,
            signal_sources=[OrganizationSignalSource.ISOLATION_DETECTOR],
        )


# ── Duplicate cluster ─────────────────────────────────────────────────────────


@dataclasses.dataclass(frozen=True)
class DuplicateCluster:
    """A group of near/exact duplicate files.

    Extracted from SemanticGroups where is_duplicate_cluster=True.
    Provides additional context for UI duplicate-review workflows.

    ``max_similarity``: highest pairwise similarity within the cluster.
    ``duplicate_type``:
        "semantic_duplicate"  → max_similarity ≥ 0.95
        "near_duplicate"      → max_similarity ∈ [0.85, 0.95)
    """
    cluster_id: UUID
    member_file_ids: list[UUID]
    member_file_names: list[str]
    member_file_paths: list[str]
    max_similarity: float
    duplicate_type: str     # "semantic_duplicate" | "near_duplicate"
    recommended_action: str # "review_and_delete" | "review_and_merge"


# ── Directory coherence ───────────────────────────────────────────────────────


@dataclasses.dataclass(frozen=True)
class DirectoryCoherence:
    """Coherence analysis for a single workspace directory.

    ``coherence_score``:
        1.0  = all files are semantically tightly related
        0.55 = coherent (threshold for "good" directory)
        0.40 = incoherent threshold (files don't belong together)
        0.0  = completely random collection

    ``dominant_group_id``: UUID of the SemanticGroup that contains the most
        files from this directory. None if directory has no group affiliation.

    ``isolated_file_ids``: files in this directory not belonging to any group.
    """
    dir_path: str
    file_count: int
    coherence_score: float          # [0, 1]
    is_coherent: bool               # coherence_score ≥ 0.55
    is_incoherent: bool             # coherence_score < 0.40 AND file_count ≥ 5
    dominant_group_id: UUID | None
    isolated_file_ids: list[UUID]
    naming_style_count: int         # number of distinct naming styles in this dir
    reasoning: str                  # human-readable explanation


# ── Workspace health score ─────────────────────────────────────────────────────


@dataclasses.dataclass(frozen=True)
class WorkspaceHealthScore:
    """Deterministic organization health score for a workspace.

    Formula:
        overall = 0.30 × naming_consistency
                + 0.25 × directory_coherence
                + 0.25 × (1 − duplicate_density)
                + 0.20 × semantic_coverage

    Each sub-score is in [0, 1].  Higher = better organized.

    ``health_tier``:
        excellent  ≥ 0.85
        good       ≥ 0.70
        fair       ≥ 0.55
        poor       < 0.55
    """
    workspace_id: UUID

    # Sub-scores
    naming_consistency_score: float     # fraction matching dominant style
    directory_coherence_score: float    # mean per-directory coherence
    duplicate_density_score: float      # near-dupe count / total files (lower=better)
    semantic_coverage_score: float      # fraction of files in a group (not isolated)

    # Weights (documented for auditability)
    naming_weight: float = 0.30
    directory_weight: float = 0.25
    duplicate_weight: float = 0.25
    coverage_weight: float = 0.20

    # Overall
    overall_score: float = dataclasses.field(init=False, default=0.0)

    # Explainability — which files most impacted each score
    naming_offenders: list[str] = dataclasses.field(default_factory=list)       # file names
    incoherent_directories: list[str] = dataclasses.field(default_factory=list) # dir paths
    duplicate_file_names: list[str] = dataclasses.field(default_factory=list)   # file names
    isolated_file_names: list[str] = dataclasses.field(default_factory=list)    # file names

    # Diagnostics
    total_files_analysed: int = 0
    embedded_files: int = 0
    group_count: int = 0
    duplicate_cluster_count: int = 0

    def __post_init__(self) -> None:
        # Compute overall_score from sub-scores
        # (frozen dataclass: must use object.__setattr__)
        score = (
            self.naming_consistency_score * self.naming_weight
            + self.directory_coherence_score * self.directory_weight
            + (1.0 - self.duplicate_density_score) * self.duplicate_weight
            + self.semantic_coverage_score * self.coverage_weight
        )
        object.__setattr__(self, "overall_score", round(min(score, 1.0), 4))

    @property
    def health_tier(self) -> str:
        """Human-readable health classification."""
        if self.overall_score >= 0.85:
            return "excellent"
        if self.overall_score >= 0.70:
            return "good"
        if self.overall_score >= 0.55:
            return "fair"
        return "poor"


# ── Organization recommendation ───────────────────────────────────────────────


@dataclasses.dataclass(frozen=True)
class OrganizationRecommendation:
    """A single prioritized, explainable organization action recommendation.

    ``estimated_impact``: how much applying this recommendation would improve
        the overall health score. Computed as the delta to the relevant sub-score
        weighted by its coefficient.

    ``action_type``: which workflow to launch if the user accepts this.
        RENAME_FOR_CONSISTENCY → launch CreateRenameSessionUseCase
        REVIEW_DUPLICATE       → surface in duplicate-review UI
        Others                 → informational / manual

    ``can_auto_apply``: True if this recommendation can be handed to
        CreateRenameSessionUseCase without additional user input. False for
        move/delete operations which require explicit confirmation per item.
    """
    recommendation_id: UUID
    recommendation_type: str           # RecommendationType value
    priority: str                      # RecommendationPriority value
    title: str                         # short human-readable title (≤60 chars)
    reasoning: str                     # full explainability text
    affected_file_ids: list[UUID]
    affected_file_names: list[str]     # parallel to affected_file_ids
    estimated_impact: float            # [0, 1] delta to overall health score
    action_type: str                   # which workflow to use
    can_auto_apply: bool               # whether CreateRenameSession can handle this
    signal_sources: list[str]          # OrganizationSignalSource values
    group_id: UUID | None              # SemanticGroup this rec derives from, if any
    created_at: datetime = dataclasses.field(default_factory=_utcnow)

    @classmethod
    def create(
        cls,
        *,
        recommendation_type: str,
        priority: str,
        title: str,
        reasoning: str,
        affected_file_ids: list[UUID],
        affected_file_names: list[str],
        estimated_impact: float,
        action_type: str,
        can_auto_apply: bool,
        signal_sources: list[str],
        group_id: UUID | None = None,
    ) -> "OrganizationRecommendation":
        return cls(
            recommendation_id=uuid4(),
            recommendation_type=recommendation_type,
            priority=priority,
            title=title,
            reasoning=reasoning,
            affected_file_ids=affected_file_ids,
            affected_file_names=affected_file_names,
            estimated_impact=round(estimated_impact, 4),
            action_type=action_type,
            can_auto_apply=can_auto_apply,
            signal_sources=signal_sources,
            group_id=group_id,
        )


# ── Organization insight ──────────────────────────────────────────────────────


@dataclasses.dataclass(frozen=True)
class OrganizationInsight:
    """A single salient observation about workspace organization.

    Insights are lightweight summaries surfaced in the 'insights' endpoint
    without requiring a full report. They are extracted from
    WorkspaceOrganizationReport during the use case layer.

    Examples:
    - "87% of files use snake_case naming convention."
    - "14 files form a tight 'auth' semantic cluster."
    - "3 potential duplicate file pairs detected."
    - "The 'utils' directory has 4 different naming styles."
    """
    insight_id: UUID
    category: str           # "naming" | "grouping" | "duplicates" | "clutter"
    headline: str           # one-line summary (≤80 chars)
    detail: str             # extended explanation (1-3 sentences)
    severity: str           # "info" | "warning" | "critical"
    affected_count: int     # how many files/dirs this applies to
    signal_source: str      # OrganizationSignalSource value

    @classmethod
    def create(
        cls,
        *,
        category: str,
        headline: str,
        detail: str,
        severity: str,
        affected_count: int,
        signal_source: str,
    ) -> "OrganizationInsight":
        return cls(
            insight_id=uuid4(),
            category=category,
            headline=headline,
            detail=detail,
            severity=severity,
            affected_count=affected_count,
            signal_source=signal_source,
        )


# ── Cleanup action link ────────────────────────────────────────────────────────


@dataclasses.dataclass(frozen=True)
class CleanupAction:
    """Links an OrganizationRecommendation to a launched workflow session.

    Created when the user acts on a recommendation. For RENAME_FOR_CONSISTENCY
    recommendations, this stores the rename session_id so the user can track
    it through the existing preview/commit/undo lifecycle.

    For informational recommendations (REVIEW_DUPLICATE, etc.), workflow_id
    is None and the user handles the action manually.
    """
    action_id: UUID
    recommendation_id: UUID
    workflow_type: str          # "rename_session" | "manual_review" | "none"
    workflow_id: UUID | None    # RenameSession.session_id or None
    workspace_id: UUID
    triggered_at: datetime = dataclasses.field(default_factory=_utcnow)

    @classmethod
    def create_rename(
        cls,
        *,
        recommendation_id: UUID,
        workspace_id: UUID,
        session_id: UUID,
    ) -> "CleanupAction":
        return cls(
            action_id=uuid4(),
            recommendation_id=recommendation_id,
            workflow_type="rename_session",
            workflow_id=session_id,
            workspace_id=workspace_id,
        )


# ── Workspace organization report ──────────────────────────────────────────────


@dataclasses.dataclass(frozen=True)
class WorkspaceOrganizationReport:
    """Top-level output of WorkspaceAnalysisPipeline.analyze().

    Contains the full semantic understanding of a workspace:
    - How files cluster semantically (semantic_groups)
    - Which files are near-duplicates (duplicate_clusters)
    - How well-organized each directory is (directory_coherences)
    - A deterministic health score (health_score)
    - Prioritized, explainable action recommendations (recommendations)

    ``group_threshold``: the effective similarity threshold used for grouping.
    ``analysis_time_ms``: total wall time for the analysis pipeline.
    ``is_cached``: True when this report was served from the cache table.
    ``analysed_at``: UTC timestamp of when analysis ran.
    """
    report_id: UUID
    workspace_id: UUID
    group_threshold: float
    semantic_groups: list[SemanticGroup]
    duplicate_clusters: list[DuplicateCluster]
    directory_coherences: list[DirectoryCoherence]
    health_score: WorkspaceHealthScore
    recommendations: list[OrganizationRecommendation]
    total_files_analysed: int
    embedded_file_count: int
    analysis_time_ms: float
    is_cached: bool
    workspace_summary: str | None = None  # LLM-generated summary (Phase 6)
    analysed_at: datetime = dataclasses.field(default_factory=_utcnow)

    @property
    def non_singleton_groups(self) -> list[SemanticGroup]:
        """Groups with ≥ 2 members — actual clusters, not isolated files."""
        return [g for g in self.semantic_groups if not g.is_singleton]

    @property
    def singleton_count(self) -> int:
        """Number of isolated files (in no group)."""
        return sum(1 for g in self.semantic_groups if g.is_singleton)

    @property
    def high_priority_recommendations(self) -> list[OrganizationRecommendation]:
        """CRITICAL + HIGH priority recommendations."""
        high = {RecommendationPriority.CRITICAL, RecommendationPriority.HIGH}
        return [r for r in self.recommendations if r.priority in high]

    @classmethod
    def create(
        cls,
        *,
        workspace_id: UUID,
        group_threshold: float,
        semantic_groups: list[SemanticGroup],
        duplicate_clusters: list[DuplicateCluster],
        directory_coherences: list[DirectoryCoherence],
        health_score: WorkspaceHealthScore,
        recommendations: list[OrganizationRecommendation],
        total_files_analysed: int,
        embedded_file_count: int,
        analysis_time_ms: float,
        is_cached: bool = False,
        workspace_summary: str | None = None,
    ) -> "WorkspaceOrganizationReport":
        return cls(
            report_id=uuid4(),
            workspace_id=workspace_id,
            group_threshold=group_threshold,
            semantic_groups=semantic_groups,
            duplicate_clusters=duplicate_clusters,
            directory_coherences=directory_coherences,
            health_score=health_score,
            recommendations=recommendations,
            total_files_analysed=total_files_analysed,
            embedded_file_count=embedded_file_count,
            analysis_time_ms=analysis_time_ms,
            is_cached=is_cached,
            workspace_summary=workspace_summary,
        )

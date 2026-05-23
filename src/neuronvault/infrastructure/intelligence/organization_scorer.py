"""
NeuronVault — Workspace Organization Scorer
============================================
Deterministic computation of workspace organization health scores.

Pure function semantics — zero I/O. All inputs are passed explicitly.
Same inputs always produce the same output. Fully unit-testable with
synthetic data — no database, filesystem, or network calls.

Score formula:
    overall = 0.30 × naming_consistency
            + 0.25 × directory_coherence
            + 0.25 × (1 − duplicate_density)
            + 0.20 × semantic_coverage

Sub-score definitions:

    naming_consistency  = files_matching_dominant_style / total_files
        - Uses the dominant NamingConvention from NamingConventionAnalyzer
        - If no dominant convention (workspace too mixed), score = 0.0
        - Files with UNKNOWN style are counted as non-conforming

    directory_coherence = mean(per_directory_coherence_score)
        - Per-directory score = mean pairwise cosine similarity of members
        - Directories with < 2 files: score = 1.0 (single-file dirs are coherent)
        - Weighted by file count so larger directories matter more

    duplicate_density   = near_duplicate_count / total_files  (capped at 1.0)
        - near_duplicate_count = sum(cluster.size - 1 for dup clusters)
        - Represents "excess" files that duplicate existing content
        - Score is inverted in overall formula: (1 − duplicate_density)

    semantic_coverage   = files_in_non_singleton_group / total_files
        - Measures how well the workspace forms coherent topic clusters
        - 1.0 = all files belong to meaningful groups
        - 0.0 = all files are isolated (no semantic relationships)
"""

from __future__ import annotations

from pathlib import Path
from uuid import UUID

from neuronvault.core.logging import get_logger
from neuronvault.domain.models.intelligence import NamingConvention, NamingStyle
from neuronvault.domain.models.organization import (
    DirectoryCoherence,
    OrganizationSignalSource,
    SemanticGroup,
    WorkspaceFileInfo,
    WorkspaceHealthScore,
)
from neuronvault.infrastructure.intelligence.naming_analyzer import (
    NamingConventionAnalyzer,
    _detect_style,
)

logger = get_logger(__name__)

# Coherence thresholds (documented for auditability)
_COHERENT_THRESHOLD: float = 0.55
_INCOHERENT_THRESHOLD: float = 0.40
_MIN_INCOHERENT_DIR_SIZE: int = 5


class WorkspaceOrganizationScorer:
    """Computes a deterministic WorkspaceHealthScore from analysis outputs.

    Implements IOrganizationScorer (structural Protocol — no import needed).

    Stateless. One instance can be shared across concurrent requests.
    """

    def __init__(self, naming_analyzer: NamingConventionAnalyzer) -> None:
        self._analyzer = naming_analyzer

    def score(
        self,
        *,
        workspace_id: UUID,
        files: list[WorkspaceFileInfo],
        semantic_groups: list[SemanticGroup],
        directory_coherences: list[DirectoryCoherence],
        naming_conventions: list[NamingConvention],
    ) -> WorkspaceHealthScore:
        """Compute the workspace organization health score.

        Returns WorkspaceHealthScore with 4 sub-scores, overall score,
        and per-sub-score offender lists for explainability.
        """
        total = len(files)
        embedded = sum(1 for f in files if f.is_embedded)

        if total == 0:
            return self._empty_score(workspace_id)

        # ── Sub-score 1: Naming consistency ───────────────────────────────
        naming_score, naming_offenders = self._naming_consistency(
            files, naming_conventions
        )

        # ── Sub-score 2: Directory coherence ─────────────────────────────
        dir_score, incoherent_dirs = self._directory_coherence(
            directory_coherences, files
        )

        # ── Sub-score 3: Duplicate density ────────────────────────────────
        dup_score, dup_names = self._duplicate_density(semantic_groups, files, total)

        # ── Sub-score 4: Semantic coverage ────────────────────────────────
        cov_score, isolated_names = self._semantic_coverage(semantic_groups, files, total)

        # ── Aggregate ─────────────────────────────────────────────────────
        group_count = sum(1 for g in semantic_groups if not g.is_singleton)
        dup_cluster_count = sum(1 for g in semantic_groups if g.is_duplicate_cluster)

        health = WorkspaceHealthScore(
            workspace_id=workspace_id,
            naming_consistency_score=round(naming_score, 4),
            directory_coherence_score=round(dir_score, 4),
            duplicate_density_score=round(dup_score, 4),
            semantic_coverage_score=round(cov_score, 4),
            naming_offenders=naming_offenders[:20],
            incoherent_directories=incoherent_dirs[:10],
            duplicate_file_names=dup_names[:20],
            isolated_file_names=isolated_names[:20],
            total_files_analysed=total,
            embedded_files=embedded,
            group_count=group_count,
            duplicate_cluster_count=dup_cluster_count,
        )

        logger.info(
            "organization_scorer.complete",
            workspace_id=str(workspace_id),
            overall=health.overall_score,
            tier=health.health_tier,
            naming=naming_score,
            directory=dir_score,
            duplicate=dup_score,
            coverage=cov_score,
        )

        return health

    def analyze_directory_coherences(
        self,
        files: list[WorkspaceFileInfo],
        semantic_groups: list[SemanticGroup],
    ) -> list[DirectoryCoherence]:
        """Analyse per-directory coherence from semantic group membership.

        Called by WorkspaceAnalysisPipeline before score() — produces the
        DirectoryCoherence objects that score() consumes.

        Coherence score per directory:
            = (files_in_dominant_group / total_in_dir) × dominant_group_cohesion
            + small bonus for naming consistency within the directory

        This is a proxy for mean pairwise similarity without requiring O(n²)
        vector comparisons. It uses the already-computed group assignments.
        """
        # Build file_id → group lookup
        file_to_group: dict[UUID, SemanticGroup] = {}
        for group in semantic_groups:
            for fid in group.member_file_ids:
                file_to_group[fid] = group

        # Group files by directory
        dirs: dict[str, list[WorkspaceFileInfo]] = {}
        for f in files:
            dirs.setdefault(f.dir_path, []).append(f)

        coherences: list[DirectoryCoherence] = []
        for dir_path, dir_files in dirs.items():
            coherences.append(
                self._analyze_one_directory(dir_path, dir_files, file_to_group)
            )

        return coherences

    # ── Private helpers ───────────────────────────────────────────────────────

    def _naming_consistency(
        self,
        files: list[WorkspaceFileInfo],
        conventions: list[NamingConvention],
    ) -> tuple[float, list[str]]:
        """Compute naming consistency score and list of offender file names."""
        if not conventions:
            return 0.5, []  # No data → neutral score

        dominant = max(conventions, key=lambda c: c.confidence)
        if dominant.style in {NamingStyle.UNKNOWN, NamingStyle.MIXED}:
            return 0.5, []

        offenders: list[str] = []
        matches = 0
        for f in files:
            detected = _detect_style(f.name_stem)
            if detected == dominant.style:
                matches += 1
            else:
                offenders.append(f.file_name)

        score = matches / len(files) if files else 0.0
        return score, offenders

    def _directory_coherence(
        self,
        coherences: list[DirectoryCoherence],
        files: list[WorkspaceFileInfo],
    ) -> tuple[float, list[str]]:
        """Weighted mean directory coherence score.

        Weight = number of files in the directory.
        Returns (score, list_of_incoherent_dir_paths).
        """
        if not coherences:
            return 1.0, []

        total_files = sum(c.file_count for c in coherences)
        if total_files == 0:
            return 1.0, []

        weighted_sum = sum(c.coherence_score * c.file_count for c in coherences)
        score = weighted_sum / total_files

        incoherent = [
            c.dir_path for c in coherences if c.is_incoherent
        ]
        return score, incoherent

    @staticmethod
    def _duplicate_density(
        groups: list[SemanticGroup],
        files: list[WorkspaceFileInfo],
        total: int,
    ) -> tuple[float, list[str]]:
        """Compute duplicate density: excess duplicate files / total files."""
        if total == 0:
            return 0.0, []

        fid_to_name = {f.file_id: f.file_name for f in files}
        dup_names: list[str] = []
        excess_count = 0

        for group in groups:
            if not group.is_duplicate_cluster:
                continue
            # "Excess" = all members except the anchor (which is kept)
            excess = [fid for fid in group.member_file_ids
                      if fid != group.semantic_anchor]
            excess_count += len(excess)
            for fid in excess:
                if fid in fid_to_name:
                    dup_names.append(fid_to_name[fid])

        density = min(excess_count / total, 1.0)
        return density, dup_names

    @staticmethod
    def _semantic_coverage(
        groups: list[SemanticGroup],
        files: list[WorkspaceFileInfo],
        total: int,
    ) -> tuple[float, list[str]]:
        """Compute fraction of files in non-singleton groups."""
        if total == 0:
            return 1.0, []

        fid_to_name = {f.file_id: f.file_name for f in files}
        isolated_names: list[str] = []
        grouped_count = 0

        for group in groups:
            if group.is_singleton:
                fid = group.member_file_ids[0]
                isolated_names.append(fid_to_name.get(fid, "unknown"))
            else:
                grouped_count += group.size

        coverage = grouped_count / total
        return coverage, isolated_names

    def _analyze_one_directory(
        self,
        dir_path: str,
        dir_files: list[WorkspaceFileInfo],
        file_to_group: dict[UUID, "SemanticGroup"],
    ) -> DirectoryCoherence:
        """Analyse coherence for a single directory."""
        file_count = len(dir_files)

        if file_count <= 1:
            return DirectoryCoherence(
                dir_path=dir_path,
                file_count=file_count,
                coherence_score=1.0,
                is_coherent=True,
                is_incoherent=False,
                dominant_group_id=None,
                isolated_file_ids=[],
                naming_style_count=1,
                reasoning=f"Single-file directory — no coherence analysis needed.",
            )

        # Find dominant group (group with most members in this directory)
        group_counts: dict[UUID, int] = {}
        isolated_ids: list[UUID] = []

        for f in dir_files:
            group = file_to_group.get(f.file_id)
            if group is None or group.is_singleton:
                isolated_ids.append(f.file_id)
            else:
                group_counts[group.group_id] = group_counts.get(group.group_id, 0) + 1

        dominant_group_id: UUID | None = None
        dominant_group: SemanticGroup | None = None
        if group_counts:
            dom_gid = max(group_counts, key=lambda gid: group_counts[gid])
            dominant_group_id = dom_gid
            # Find the group object
            for f in dir_files:
                g = file_to_group.get(f.file_id)
                if g and g.group_id == dom_gid:
                    dominant_group = g
                    break

        # Coherence proxy: fraction in dominant group × group cohesion
        if dominant_group is not None:
            in_dominant = group_counts.get(dominant_group.group_id, 0)
            fraction_in_dominant = in_dominant / file_count
            coherence_score = fraction_in_dominant * dominant_group.cohesion_score
            # Partial credit for other grouped files
            other_grouped = sum(
                v for gid, v in group_counts.items()
                if gid != dominant_group.group_id
            )
            coherence_score += (other_grouped / file_count) * 0.5
        else:
            coherence_score = max(0.0, 0.3 - (len(isolated_ids) / file_count) * 0.3)

        coherence_score = min(1.0, max(0.0, coherence_score))

        # Naming style diversity
        stems = [f.name_stem for f in dir_files]
        styles = {_detect_style(s) for s in stems
                  if _detect_style(s) not in {NamingStyle.UNKNOWN}}
        naming_style_count = max(1, len(styles))

        is_coherent = coherence_score >= _COHERENT_THRESHOLD
        is_incoherent = (
            coherence_score < _INCOHERENT_THRESHOLD
            and file_count >= _MIN_INCOHERENT_DIR_SIZE
        )

        if is_incoherent:
            reason = (
                f"Directory '{Path(dir_path).name}' has {file_count} files with "
                f"low semantic coherence ({coherence_score:.2f}). Files may belong "
                f"to {len(group_counts) + (1 if isolated_ids else 0)} distinct topic groups."
            )
        elif not is_coherent and naming_style_count > 1:
            reason = (
                f"Directory '{Path(dir_path).name}' mixes {naming_style_count} naming "
                f"styles. Consider standardizing to one convention."
            )
        else:
            reason = (
                f"Directory '{Path(dir_path).name}' is semantically coherent "
                f"(score: {coherence_score:.2f})."
            )

        return DirectoryCoherence(
            dir_path=dir_path,
            file_count=file_count,
            coherence_score=round(coherence_score, 4),
            is_coherent=is_coherent,
            is_incoherent=is_incoherent,
            dominant_group_id=dominant_group_id,
            isolated_file_ids=isolated_ids,
            naming_style_count=naming_style_count,
            reasoning=reason,
        )

    @staticmethod
    def _empty_score(workspace_id: UUID) -> WorkspaceHealthScore:
        return WorkspaceHealthScore(
            workspace_id=workspace_id,
            naming_consistency_score=0.0,
            directory_coherence_score=0.0,
            duplicate_density_score=0.0,
            semantic_coverage_score=0.0,
        )

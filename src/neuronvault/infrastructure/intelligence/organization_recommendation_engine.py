"""
NeuronVault — Organization Recommendation Engine
==================================================
Pure deterministic generation of workspace organization recommendations.

Zero I/O — all inputs are passed explicitly. Same inputs → same recommendations.
The engine translates scorer output into typed, prioritized, explainable
OrganizationRecommendation objects.

Recommendation generation rules (in priority order):

1. REVIEW_DUPLICATE (CRITICAL/HIGH):
   - Trigger: duplicate cluster detected
   - Priority: CRITICAL if max_similarity ≥ 0.95, HIGH otherwise
   - Impact: (cluster.size - 1) / total_files × 0.25 (duplicate weight)
   - can_auto_apply: False (manual review required)

2. RENAME_FOR_CONSISTENCY (HIGH/MEDIUM):
   - Trigger: file style ≠ dominant style AND dominant confidence ≥ 0.65
   - Priority: HIGH if dominant confidence ≥ 0.85, MEDIUM otherwise
   - Impact: (offender_count / total_files) × 0.30 (naming weight)
   - can_auto_apply: True (connects to existing CreateRenameSessionUseCase)
   - Batched: generates ONE recommendation per directory, not per file,
     to avoid recommendation spam

3. CLEANUP_NAMING_INCONSISTENCY (MEDIUM):
   - Trigger: directory has ≥ 2 naming styles AND ≥ 4 files
   - Priority: MEDIUM
   - can_auto_apply: True

4. GROUP_INTO_DIRECTORY (MEDIUM):
   - Trigger: non-singleton group with ≥ 5 members has no common parent dir
   - Priority: MEDIUM
   - can_auto_apply: False (directory creation requires explicit user intent)

5. SPLIT_INCOHERENT_DIRECTORY (LOW):
   - Trigger: is_incoherent=True in DirectoryCoherence
   - Priority: LOW
   - can_auto_apply: False

6. REVIEW_ISOLATED_FILE (LOW):
   - Trigger: singleton group (file has no semantic neighbors)
   - Priority: LOW (only generated if isolated_count ≥ 3 — batched)
   - can_auto_apply: False

Output is sorted by estimated_impact desc, then by priority (CRITICAL first).
"""

from __future__ import annotations

from collections import Counter, defaultdict
from pathlib import Path
from uuid import UUID

from neuronvault.core.logging import get_logger
from neuronvault.domain.models.intelligence import NamingConvention, NamingStyle
from neuronvault.domain.models.organization import (
    DirectoryCoherence,
    DuplicateCluster,
    OrganizationRecommendation,
    OrganizationSignalSource,
    RecommendationPriority,
    RecommendationType,
    SemanticGroup,
    WorkspaceFileInfo,
    WorkspaceHealthScore,
)
from neuronvault.infrastructure.intelligence.naming_analyzer import _detect_style

logger = get_logger(__name__)

# Minimum files in a group to generate a GROUP_INTO_DIRECTORY recommendation
_MIN_GROUP_SIZE_FOR_FOLDER_REC: int = 5

# Minimum isolated files before generating a REVIEW_ISOLATED_FILE rec
_MIN_ISOLATED_FOR_REC: int = 3

# Priority ordering for sort key
_PRIORITY_ORDER = {
    RecommendationPriority.CRITICAL: 0,
    RecommendationPriority.HIGH: 1,
    RecommendationPriority.MEDIUM: 2,
    RecommendationPriority.LOW: 3,
}


class OrganizationRecommendationEngine:
    """Generates prioritized organization recommendations.

    Implements IOrganizationRecommendationEngine (structural Protocol).

    Stateless. One instance can be shared across concurrent requests.

    Args:
        llm: Optional LLM refinement provider. When provided and enabled,
             CRITICAL and HIGH priority recommendations receive enriched
             reasoning text. Priority, impact, and all structural fields
             are never modified by LLM.
    """

    def __init__(self, llm=None) -> None:  # ILLMRefinementProvider | None
        self._llm = llm

    async def generate(
        self,
        *,
        workspace_id: UUID,
        files: list[WorkspaceFileInfo],
        semantic_groups: list[SemanticGroup],
        duplicate_clusters: list[DuplicateCluster],
        directory_coherences: list[DirectoryCoherence],
        health_score: WorkspaceHealthScore,
        naming_conventions: list[NamingConvention],
    ) -> list[OrganizationRecommendation]:
        """Generate all applicable recommendations.

        Returns list sorted by estimated_impact desc, then priority asc.
        """
        total = len(files)
        if total == 0:
            return []

        recs: list[OrganizationRecommendation] = []

        # 1. Duplicate review recommendations (highest priority)
        recs.extend(self._duplicate_recs(duplicate_clusters, total))

        # 2. Naming consistency recommendations (per directory, batched)
        recs.extend(self._naming_consistency_recs(
            files, naming_conventions, health_score, total
        ))

        # 3. Directory naming inconsistency recommendations
        recs.extend(self._directory_naming_recs(
            files, directory_coherences, naming_conventions, total
        ))

        # 4. Group-into-directory recommendations
        recs.extend(self._group_into_dir_recs(semantic_groups, files, total))

        # 5. Incoherent directory split recommendations
        recs.extend(self._incoherent_dir_recs(directory_coherences, files, total))

        # 6. Isolated file recommendations (batched)
        recs.extend(self._isolated_file_recs(semantic_groups, files, total))

        # Sort: highest impact first, then by priority
        recs.sort(
            key=lambda r: (
                -r.estimated_impact,
                _PRIORITY_ORDER.get(r.priority, 99),
            )
        )

        # ── Optional LLM: enrich CRITICAL + HIGH reasoning only ────────────
        if self._llm is not None and self._llm.is_enabled:
            recs = await self._refine_high_priority_recs(recs)

        logger.info(
            "recommendation_engine.complete",
            total_recs=len(recs),
            critical=sum(1 for r in recs if r.priority == RecommendationPriority.CRITICAL),
            high=sum(1 for r in recs if r.priority == RecommendationPriority.HIGH),
            medium=sum(1 for r in recs if r.priority == RecommendationPriority.MEDIUM),
            low=sum(1 for r in recs if r.priority == RecommendationPriority.LOW),
            llm_refined=bool(self._llm and self._llm.is_enabled),
        )

        return recs

    async def _refine_high_priority_recs(
        self,
        recs: list[OrganizationRecommendation],
    ) -> list[OrganizationRecommendation]:
        """Enrich reasoning text for CRITICAL and HIGH priority recommendations.

        Capped at 5 LLM calls regardless of total rec count, to keep the
        LLM overhead proportionate per analysis. Priority, impact, IDs,
        signal sources: never modified.
        """
        import dataclasses

        high_priority = {
            RecommendationPriority.CRITICAL,
            RecommendationPriority.HIGH,
        }
        refined: list[OrganizationRecommendation] = []
        llm_calls = 0

        for rec in recs:
            if rec.priority in high_priority and llm_calls < 5:
                new_reasoning = await self._llm.refine_recommendation_reasoning(
                    original_reasoning=rec.reasoning,
                    recommendation_type=rec.recommendation_type,
                    priority=rec.priority,
                    affected_file_names=list(rec.affected_file_names),
                )
                llm_calls += 1
                if new_reasoning:
                    refined.append(dataclasses.replace(rec, reasoning=new_reasoning))
                    continue
            refined.append(rec)

        return refined

    # ── Recommendation generators ─────────────────────────────────────────────

    def _duplicate_recs(
        self,
        clusters: list[DuplicateCluster],
        total: int,
    ) -> list[OrganizationRecommendation]:
        recs = []
        for cluster in clusters:
            is_semantic = cluster.duplicate_type == "semantic_duplicate"
            priority = (
                RecommendationPriority.CRITICAL if is_semantic
                else RecommendationPriority.HIGH
            )
            member_count = len(cluster.member_file_ids)
            excess = member_count - 1
            impact = (excess / total) * 0.25  # duplicate sub-score weight

            names_preview = ", ".join(cluster.member_file_names[:3])
            if len(cluster.member_file_names) > 3:
                names_preview += f" (+{len(cluster.member_file_names) - 3} more)"

            recs.append(OrganizationRecommendation.create(
                recommendation_type=RecommendationType.REVIEW_DUPLICATE,
                priority=priority,
                title=f"Review {member_count} potential duplicate files",
                reasoning=(
                    f"Found {member_count} files with "
                    f"{'very high' if is_semantic else 'high'} semantic similarity "
                    f"(max: {cluster.max_similarity:.2%}): {names_preview}. "
                    f"These files may contain duplicate or redundant content. "
                    f"Review and consider consolidating or removing extras."
                ),
                affected_file_ids=list(cluster.member_file_ids),
                affected_file_names=list(cluster.member_file_names),
                estimated_impact=round(impact, 4),
                action_type="manual_review",
                can_auto_apply=False,
                signal_sources=[OrganizationSignalSource.DUPLICATE_DETECTOR],
                group_id=cluster.cluster_id,
            ))
        return recs

    def _naming_consistency_recs(
        self,
        files: list[WorkspaceFileInfo],
        conventions: list[NamingConvention],
        health_score: WorkspaceHealthScore,
        total: int,
    ) -> list[OrganizationRecommendation]:
        """Generate one RENAME_FOR_CONSISTENCY recommendation per directory
        that has naming offenders. Batches files per directory to avoid spam.
        """
        if not conventions:
            return []
        dominant = max(conventions, key=lambda c: c.confidence)
        if dominant.style in {NamingStyle.UNKNOWN, NamingStyle.MIXED}:
            return []
        if dominant.confidence < 0.65:
            return []  # Not confident enough to recommend

        priority = (
            RecommendationPriority.HIGH if dominant.confidence >= 0.85
            else RecommendationPriority.MEDIUM
        )

        # Group offenders by directory
        offenders_by_dir: dict[str, list[WorkspaceFileInfo]] = defaultdict(list)
        for f in files:
            if _detect_style(f.name_stem) != dominant.style:
                offenders_by_dir[f.dir_path].append(f)

        if not offenders_by_dir:
            return []

        recs = []
        total_offenders = sum(len(v) for v in offenders_by_dir.values())
        impact_per_rec = (total_offenders / total) * 0.30 / max(len(offenders_by_dir), 1)

        for dir_path, offender_files in offenders_by_dir.items():
            dir_name = Path(dir_path).name or dir_path
            names = [f.file_name for f in offender_files]
            names_preview = ", ".join(names[:3])
            if len(names) > 3:
                names_preview += f" (+{len(names) - 3} more)"

            recs.append(OrganizationRecommendation.create(
                recommendation_type=RecommendationType.RENAME_FOR_CONSISTENCY,
                priority=priority,
                title=(
                    f"Rename {len(offender_files)} file(s) in '{dir_name}' "
                    f"to match {dominant.style}"
                ),
                reasoning=(
                    f"Workspace dominant naming convention is {dominant.style!r} "
                    f"({dominant.confidence:.0%} of {dominant.sample_size} files). "
                    f"{len(offender_files)} file(s) in '{dir_name}' use a different "
                    f"style: {names_preview}. Renaming them would improve naming "
                    f"consistency from {health_score.naming_consistency_score:.0%} "
                    f"toward the workspace standard."
                ),
                affected_file_ids=[f.file_id for f in offender_files],
                affected_file_names=names,
                estimated_impact=round(impact_per_rec, 4),
                action_type="rename_session",
                can_auto_apply=True,
                signal_sources=[OrganizationSignalSource.NAMING_ANALYZER],
            ))
        return recs

    def _directory_naming_recs(
        self,
        files: list[WorkspaceFileInfo],
        coherences: list[DirectoryCoherence],
        conventions: list[NamingConvention],
        total: int,
    ) -> list[OrganizationRecommendation]:
        """Recommend fixing directories with ≥ 2 naming styles."""
        recs = []
        fid_to_file = {f.file_id: f for f in files}
        dir_to_files: dict[str, list[WorkspaceFileInfo]] = defaultdict(list)
        for f in files:
            dir_to_files[f.dir_path].append(f)

        for coh in coherences:
            if coh.naming_style_count < 2 or coh.file_count < 4:
                continue
            dir_files = dir_to_files.get(coh.dir_path, [])
            dir_name = Path(coh.dir_path).name or coh.dir_path

            # Compute style breakdown for this directory
            style_ctr: Counter = Counter()
            for f in dir_files:
                style = _detect_style(f.name_stem)
                if style not in {NamingStyle.UNKNOWN}:
                    style_ctr[style] += 1

            style_breakdown = ", ".join(
                f"{s!r}: {n}" for s, n in style_ctr.most_common(3)
            )
            impact = (coh.file_count / total) * 0.30 * 0.5  # partial impact

            recs.append(OrganizationRecommendation.create(
                recommendation_type=RecommendationType.CLEANUP_NAMING_INCONSISTENCY,
                priority=RecommendationPriority.MEDIUM,
                title=f"Standardize naming in '{dir_name}' ({coh.naming_style_count} styles)",
                reasoning=(
                    f"Directory '{dir_name}' has {coh.file_count} files with "
                    f"{coh.naming_style_count} different naming styles: {style_breakdown}. "
                    f"Consider standardizing to one convention for better readability."
                ),
                affected_file_ids=[f.file_id for f in dir_files],
                affected_file_names=[f.file_name for f in dir_files],
                estimated_impact=round(impact, 4),
                action_type="rename_session",
                can_auto_apply=True,
                signal_sources=[
                    OrganizationSignalSource.NAMING_ANALYZER,
                    OrganizationSignalSource.DIRECTORY_COHERENCE,
                ],
            ))
        return recs

    @staticmethod
    def _group_into_dir_recs(
        groups: list[SemanticGroup],
        files: list[WorkspaceFileInfo],
        total: int,
    ) -> list[OrganizationRecommendation]:
        """Recommend creating a directory for large groups with no common parent."""
        fid_to_file = {f.file_id: f for f in files}
        recs = []

        for group in groups:
            if group.is_singleton or group.size < _MIN_GROUP_SIZE_FOR_FOLDER_REC:
                continue
            if group.is_duplicate_cluster:
                continue  # handled by duplicate rec

            # Check if members already share a common parent directory
            dirs = set()
            for fid in group.member_file_ids:
                f = fid_to_file.get(fid)
                if f:
                    dirs.add(f.dir_path)

            if len(dirs) <= 1:
                continue  # already grouped in one directory

            label = group.label or "related"
            impact = (group.size / total) * 0.20 * 0.5  # coverage weight × fraction

            recs.append(OrganizationRecommendation.create(
                recommendation_type=RecommendationType.GROUP_INTO_DIRECTORY,
                priority=RecommendationPriority.MEDIUM,
                title=(
                    f"Group {group.size} '{label}' files into a shared directory"
                ),
                reasoning=(
                    f"{group.size} semantically related files (cohesion: "
                    f"{group.cohesion_score:.2%}, label: '{label}') are spread "
                    f"across {len(dirs)} directories. Grouping them into a shared "
                    f"folder would improve workspace navigability and coherence."
                ),
                affected_file_ids=list(group.member_file_ids),
                affected_file_names=list(group.member_file_names),
                estimated_impact=round(impact, 4),
                action_type="manual_review",
                can_auto_apply=False,
                signal_sources=[OrganizationSignalSource.SEMANTIC_GROUPER],
                group_id=group.group_id,
            ))
        return recs

    @staticmethod
    def _incoherent_dir_recs(
        coherences: list[DirectoryCoherence],
        files: list[WorkspaceFileInfo],
        total: int,
    ) -> list[OrganizationRecommendation]:
        """Recommend splitting incoherent directories."""
        recs = []
        fid_to_file = {f.file_id: f for f in files}
        dir_to_files: dict[str, list[WorkspaceFileInfo]] = defaultdict(list)
        for f in files:
            dir_to_files[f.dir_path].append(f)

        for coh in coherences:
            if not coh.is_incoherent:
                continue
            dir_files = dir_to_files.get(coh.dir_path, [])
            dir_name = Path(coh.dir_path).name or coh.dir_path
            impact = (coh.file_count / total) * 0.25 * 0.4  # directory weight × fraction

            recs.append(OrganizationRecommendation.create(
                recommendation_type=RecommendationType.SPLIT_INCOHERENT_DIRECTORY,
                priority=RecommendationPriority.LOW,
                title=f"Review '{dir_name}' — may contain unrelated files",
                reasoning=coh.reasoning,
                affected_file_ids=[f.file_id for f in dir_files],
                affected_file_names=[f.file_name for f in dir_files],
                estimated_impact=round(impact, 4),
                action_type="manual_review",
                can_auto_apply=False,
                signal_sources=[OrganizationSignalSource.DIRECTORY_COHERENCE],
            ))
        return recs

    @staticmethod
    def _isolated_file_recs(
        groups: list[SemanticGroup],
        files: list[WorkspaceFileInfo],
        total: int,
    ) -> list[OrganizationRecommendation]:
        """Generate a single batched recommendation for isolated files."""
        singletons = [g for g in groups if g.is_singleton]
        if len(singletons) < _MIN_ISOLATED_FOR_REC:
            return []

        fid_to_file = {f.file_id: f for f in files}
        isolated_files: list[WorkspaceFileInfo] = []
        for group in singletons:
            fid = group.member_file_ids[0]
            f = fid_to_file.get(fid)
            if f:
                isolated_files.append(f)

        count = len(isolated_files)
        impact = (count / total) * 0.20 * 0.3  # coverage weight × fraction

        names_preview = ", ".join(f.file_name for f in isolated_files[:5])
        if count > 5:
            names_preview += f" (+{count - 5} more)"

        return [OrganizationRecommendation.create(
            recommendation_type=RecommendationType.REVIEW_ISOLATED_FILE,
            priority=RecommendationPriority.LOW,
            title=f"Review {count} isolated files with no semantic neighbors",
            reasoning=(
                f"{count} files have no semantic neighbors in the workspace "
                f"(no other files were found with >{_MIN_GROUP_SIZE_FOR_FOLDER_REC - 3:.0%} similarity). "
                f"These may be stale, misplaced, or yet-to-be-categorized: {names_preview}."
            ),
            affected_file_ids=[f.file_id for f in isolated_files],
            affected_file_names=[f.file_name for f in isolated_files],
            estimated_impact=round(impact, 4),
            action_type="manual_review",
            can_auto_apply=False,
            signal_sources=[OrganizationSignalSource.ISOLATION_DETECTOR],
        )]

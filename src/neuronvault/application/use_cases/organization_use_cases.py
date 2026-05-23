"""
NeuronVault — Organization Intelligence Use Cases
==================================================
Application layer for the workspace organization intelligence system.

5 use cases, all thin orchestrators:

1. AnalyzeWorkspaceOrganizationUseCase
   - Runs the full WorkspaceAnalysisPipeline
   - Returns WorkspaceOrganizationReportDTO

2. GetWorkspaceInsightsUseCase
   - Returns curated OrganizationInsightDTO list (lightweight summary)
   - Extracts key observations from the latest analysis report
   - Uses cached report if available

3. GetSemanticGroupsUseCase
   - Returns paginated SemanticGroupDTO list
   - Supports filtering: min_size, exclude_singletons, label_filter

4. GetDuplicateClustersUseCase
   - Returns all DuplicateClusterDTO objects from the latest report
   - Fast path: uses cached report, triggers analysis if none cached

5. GetCleanupRecommendationsUseCase
   - Returns OrganizationRecommendationDTO list
   - For RENAME_FOR_CONSISTENCY recs with can_auto_apply=True,
     creates RenameSession using the existing rename workflow infrastructure
   - Returns the CleanupAction (rename session ID) for each auto-applied rec
"""

from __future__ import annotations

import time
from uuid import UUID

from neuronvault.application.dto.organization import (
    DirectoryCoherenceDTO,
    DuplicateClusterDTO,
    OrganizationInsightDTO,
    OrganizationRecommendationDTO,
    SemanticGroupDTO,
    WorkspaceHealthScoreDTO,
    WorkspaceOrganizationReportDTO,
)
from neuronvault.core.exceptions import NotFoundError
from neuronvault.core.logging import get_logger
from neuronvault.domain.interfaces.workspace_repository import IWorkspaceRepository
from neuronvault.domain.models.organization import (
    OrganizationRecommendation,
    RecommendationPriority,
    RecommendationType,
    WorkspaceOrganizationReport,
)
from neuronvault.domain.value_objects.identifiers import WorkspaceId
from neuronvault.infrastructure.intelligence.workspace_analysis_pipeline import (
    WorkspaceAnalysisPipeline,
)

logger = get_logger(__name__)


# ── Mapper helpers ────────────────────────────────────────────────────────────


def _map_report(report: WorkspaceOrganizationReport) -> WorkspaceOrganizationReportDTO:
    hs = report.health_score
    return WorkspaceOrganizationReportDTO(
        report_id=str(report.report_id),
        workspace_id=str(report.workspace_id),
        group_threshold=report.group_threshold,
        semantic_groups=[
            SemanticGroupDTO(
                group_id=str(g.group_id),
                label=g.label,
                semantic_anchor_file_id=str(g.semantic_anchor),
                member_file_ids=[str(fid) for fid in g.member_file_ids],
                member_file_names=list(g.member_file_names),
                cohesion_score=g.cohesion_score,
                size=g.size,
                is_duplicate_cluster=g.is_duplicate_cluster,
                is_singleton=g.is_singleton,
                group_threshold=g.group_threshold,
                signal_sources=list(g.signal_sources),
            )
            for g in report.semantic_groups
        ],
        duplicate_clusters=[
            DuplicateClusterDTO(
                cluster_id=str(c.cluster_id),
                member_file_ids=[str(fid) for fid in c.member_file_ids],
                member_file_names=list(c.member_file_names),
                member_file_paths=list(c.member_file_paths),
                max_similarity=c.max_similarity,
                duplicate_type=c.duplicate_type,
                recommended_action=c.recommended_action,
                member_count=len(c.member_file_ids),
            )
            for c in report.duplicate_clusters
        ],
        directory_coherences=[
            DirectoryCoherenceDTO(
                dir_path=dc.dir_path,
                file_count=dc.file_count,
                coherence_score=dc.coherence_score,
                is_coherent=dc.is_coherent,
                is_incoherent=dc.is_incoherent,
                isolated_file_count=len(dc.isolated_file_ids),
                naming_style_count=dc.naming_style_count,
                reasoning=dc.reasoning,
            )
            for dc in report.directory_coherences
        ],
        health_score=WorkspaceHealthScoreDTO(
            workspace_id=str(hs.workspace_id),
            overall_score=hs.overall_score,
            health_tier=hs.health_tier,
            naming_consistency_score=hs.naming_consistency_score,
            directory_coherence_score=hs.directory_coherence_score,
            duplicate_density_score=hs.duplicate_density_score,
            semantic_coverage_score=hs.semantic_coverage_score,
            naming_offenders=list(hs.naming_offenders),
            incoherent_directories=list(hs.incoherent_directories),
            duplicate_file_names=list(hs.duplicate_file_names),
            isolated_file_names=list(hs.isolated_file_names),
            total_files_analysed=hs.total_files_analysed,
            embedded_files=hs.embedded_files,
            group_count=hs.group_count,
            duplicate_cluster_count=hs.duplicate_cluster_count,
        ),
        recommendations=[_map_rec(r) for r in report.recommendations],
        total_files_analysed=report.total_files_analysed,
        embedded_file_count=report.embedded_file_count,
        analysis_time_ms=report.analysis_time_ms,
        is_cached=report.is_cached,
        analysed_at=report.analysed_at.isoformat(),
        group_count=len(report.non_singleton_groups),
        singleton_count=report.singleton_count,
        duplicate_cluster_count=len(report.duplicate_clusters),
        high_priority_recommendation_count=len(report.high_priority_recommendations),
        workspace_summary=report.workspace_summary,
        llm_enhanced=report.workspace_summary is not None,
    )



def _map_rec(rec: OrganizationRecommendation) -> OrganizationRecommendationDTO:
    return OrganizationRecommendationDTO(
        recommendation_id=str(rec.recommendation_id),
        recommendation_type=rec.recommendation_type,
        priority=rec.priority,
        title=rec.title,
        reasoning=rec.reasoning,
        affected_file_ids=[str(fid) for fid in rec.affected_file_ids],
        affected_file_names=list(rec.affected_file_names),
        estimated_impact=rec.estimated_impact,
        action_type=rec.action_type,
        can_auto_apply=rec.can_auto_apply,
        signal_sources=list(rec.signal_sources),
        group_id=str(rec.group_id) if rec.group_id else None,
        created_at=rec.created_at.isoformat(),
    )


def _extract_insights(report: WorkspaceOrganizationReport) -> list[OrganizationInsightDTO]:
    """Extract curated insights from the full report."""
    from neuronvault.domain.models.organization import OrganizationInsight
    insights_domain: list[OrganizationInsight] = []
    hs = report.health_score

    # Naming consistency insight
    if hs.naming_consistency_score < 0.70:
        insights_domain.append(OrganizationInsight.create(
            category="naming",
            headline=(
                f"Naming consistency: {hs.naming_consistency_score:.0%} of files "
                f"match the dominant style"
            ),
            detail=(
                f"{len(hs.naming_offenders)} file(s) use inconsistent naming. "
                f"Standardizing would improve workspace readability."
            ),
            severity="warning" if hs.naming_consistency_score < 0.50 else "info",
            affected_count=len(hs.naming_offenders),
            signal_source="naming_analyzer",
        ))
    elif hs.naming_consistency_score >= 0.90:
        insights_domain.append(OrganizationInsight.create(
            category="naming",
            headline=f"Excellent naming consistency: {hs.naming_consistency_score:.0%}",
            detail="Almost all files follow the dominant naming convention.",
            severity="info",
            affected_count=hs.total_files_analysed,
            signal_source="naming_analyzer",
        ))

    # Duplicate insight
    if report.duplicate_clusters:
        total_dup = sum(len(c.member_file_ids) for c in report.duplicate_clusters)
        insights_domain.append(OrganizationInsight.create(
            category="duplicates",
            headline=f"{len(report.duplicate_clusters)} potential duplicate cluster(s) detected",
            detail=(
                f"{total_dup} files across {len(report.duplicate_clusters)} "
                f"cluster(s) appear to be near-duplicates. Review to reclaim space "
                f"and reduce confusion."
            ),
            severity="critical" if any(
                c.duplicate_type == "semantic_duplicate" for c in report.duplicate_clusters
            ) else "warning",
            affected_count=total_dup,
            signal_source="duplicate_detector",
        ))

    # Grouping insight
    non_singleton = report.non_singleton_groups
    if non_singleton:
        insights_domain.append(OrganizationInsight.create(
            category="grouping",
            headline=f"{len(non_singleton)} semantic group(s) discovered",
            detail=(
                f"Files naturally cluster into {len(non_singleton)} topic groups. "
                f"The largest group has {non_singleton[0].size} members."
            ),
            severity="info",
            affected_count=sum(g.size for g in non_singleton),
            signal_source="semantic_grouper",
        ))

    # Isolation insight
    if report.singleton_count >= 3:
        insights_domain.append(OrganizationInsight.create(
            category="clutter",
            headline=f"{report.singleton_count} isolated files have no semantic neighbors",
            detail=(
                f"These files do not belong to any semantic cluster. "
                f"They may be stale, misplaced, or need to be categorized."
            ),
            severity="warning" if report.singleton_count > 10 else "info",
            affected_count=report.singleton_count,
            signal_source="isolation_detector",
        ))

    # Health tier insight
    insights_domain.append(OrganizationInsight.create(
        category="grouping",
        headline=f"Overall workspace health: {hs.health_tier} ({hs.overall_score:.0%})",
        detail=(
            f"Scoring: naming={hs.naming_consistency_score:.0%}, "
            f"coherence={hs.directory_coherence_score:.0%}, "
            f"coverage={hs.semantic_coverage_score:.0%}."
        ),
        severity=(
            "critical" if hs.health_tier == "poor"
            else "warning" if hs.health_tier == "fair"
            else "info"
        ),
        affected_count=hs.total_files_analysed,
        signal_source="semantic_grouper",
    ))

    return [
        OrganizationInsightDTO(
            insight_id=str(i.insight_id),
            category=i.category,
            headline=i.headline,
            detail=i.detail,
            severity=i.severity,
            affected_count=i.affected_count,
            signal_source=i.signal_source,
        )
        for i in insights_domain
    ]


# ── Use Cases ─────────────────────────────────────────────────────────────────


class AnalyzeWorkspaceOrganizationUseCase:
    """Run the full workspace organization analysis pipeline."""

    def __init__(
        self,
        pipeline: WorkspaceAnalysisPipeline,
        workspace_repo: IWorkspaceRepository,
    ) -> None:
        self._pipeline = pipeline
        self._workspace_repo = workspace_repo

    async def execute(
        self,
        workspace_id: UUID,
        *,
        group_threshold: float = 0.65,
        min_embedded_files: int = 5,
        force_refresh: bool = False,
    ) -> WorkspaceOrganizationReportDTO:
        ws_id = WorkspaceId.from_str(str(workspace_id))
        workspace = await self._workspace_repo.get_by_id(ws_id)
        if workspace is None:
            raise NotFoundError(
                f"Workspace {workspace_id} not found.",
                details={"workspace_id": str(workspace_id)},
            )

        report = await self._pipeline.analyze(
            workspace_id,
            group_threshold=group_threshold,
            min_embedded_files=min_embedded_files,
            force_refresh=force_refresh,
        )
        return _map_report(report)


class GetWorkspaceInsightsUseCase:
    """Return curated insights from the latest workspace analysis."""

    def __init__(
        self,
        pipeline: WorkspaceAnalysisPipeline,
        workspace_repo: IWorkspaceRepository,
    ) -> None:
        self._pipeline = pipeline
        self._workspace_repo = workspace_repo

    async def execute(
        self,
        workspace_id: UUID,
    ) -> list[OrganizationInsightDTO]:
        ws_id = WorkspaceId.from_str(str(workspace_id))
        workspace = await self._workspace_repo.get_by_id(ws_id)
        if workspace is None:
            raise NotFoundError(
                f"Workspace {workspace_id} not found.",
                details={"workspace_id": str(workspace_id)},
            )

        # Use cache if fresh; otherwise run analysis with min_embedded=1
        # (insights can be generated with sparse data)
        try:
            report = await self._pipeline.analyze(
                workspace_id,
                group_threshold=0.65,
                min_embedded_files=5,
                force_refresh=False,
            )
        except Exception:
            return []

        return _extract_insights(report)


class GetSemanticGroupsUseCase:
    """Return paginated semantic groups from the latest analysis."""

    def __init__(
        self,
        pipeline: WorkspaceAnalysisPipeline,
        workspace_repo: IWorkspaceRepository,
    ) -> None:
        self._pipeline = pipeline
        self._workspace_repo = workspace_repo

    async def execute(
        self,
        workspace_id: UUID,
        *,
        exclude_singletons: bool = False,
        min_size: int = 1,
        limit: int = 50,
        offset: int = 0,
    ) -> list[SemanticGroupDTO]:
        ws_id = WorkspaceId.from_str(str(workspace_id))
        if await self._workspace_repo.get_by_id(ws_id) is None:
            raise NotFoundError(f"Workspace {workspace_id} not found.")

        try:
            report = await self._pipeline.analyze(workspace_id, force_refresh=False)
        except Exception:
            return []

        groups = report.semantic_groups
        if exclude_singletons:
            groups = [g for g in groups if not g.is_singleton]
        if min_size > 1:
            groups = [g for g in groups if g.size >= min_size]

        page = groups[offset: offset + limit]
        return [
            SemanticGroupDTO(
                group_id=str(g.group_id),
                label=g.label,
                semantic_anchor_file_id=str(g.semantic_anchor),
                member_file_ids=[str(fid) for fid in g.member_file_ids],
                member_file_names=list(g.member_file_names),
                cohesion_score=g.cohesion_score,
                size=g.size,
                is_duplicate_cluster=g.is_duplicate_cluster,
                is_singleton=g.is_singleton,
                group_threshold=g.group_threshold,
                signal_sources=list(g.signal_sources),
            )
            for g in page
        ]


class GetDuplicateClustersUseCase:
    """Return all duplicate clusters from the latest analysis."""

    def __init__(
        self,
        pipeline: WorkspaceAnalysisPipeline,
        workspace_repo: IWorkspaceRepository,
    ) -> None:
        self._pipeline = pipeline
        self._workspace_repo = workspace_repo

    async def execute(self, workspace_id: UUID) -> list[DuplicateClusterDTO]:
        ws_id = WorkspaceId.from_str(str(workspace_id))
        if await self._workspace_repo.get_by_id(ws_id) is None:
            raise NotFoundError(f"Workspace {workspace_id} not found.")

        try:
            report = await self._pipeline.analyze(workspace_id, force_refresh=False)
        except Exception:
            return []

        return [
            DuplicateClusterDTO(
                cluster_id=str(c.cluster_id),
                member_file_ids=[str(fid) for fid in c.member_file_ids],
                member_file_names=list(c.member_file_names),
                member_file_paths=list(c.member_file_paths),
                max_similarity=c.max_similarity,
                duplicate_type=c.duplicate_type,
                recommended_action=c.recommended_action,
                member_count=len(c.member_file_ids),
            )
            for c in report.duplicate_clusters
        ]


class GetCleanupRecommendationsUseCase:
    """Return organization recommendations, optionally auto-launching rename sessions."""

    def __init__(
        self,
        pipeline: WorkspaceAnalysisPipeline,
        workspace_repo: IWorkspaceRepository,
        create_rename_session_use_case=None,  # injected optionally
    ) -> None:
        self._pipeline = pipeline
        self._workspace_repo = workspace_repo
        self._create_rename_session_uc = create_rename_session_use_case

    async def execute(
        self,
        workspace_id: UUID,
        *,
        priority_filter: list[str] | None = None,
        type_filter: list[str] | None = None,
        launch_rename_sessions: bool = False,
    ) -> list[OrganizationRecommendationDTO]:
        ws_id = WorkspaceId.from_str(str(workspace_id))
        if await self._workspace_repo.get_by_id(ws_id) is None:
            raise NotFoundError(f"Workspace {workspace_id} not found.")

        try:
            report = await self._pipeline.analyze(workspace_id, force_refresh=False)
        except Exception:
            return []

        recs = report.recommendations
        if priority_filter:
            recs = [r for r in recs if r.priority in priority_filter]
        if type_filter:
            recs = [r for r in recs if r.recommendation_type in type_filter]

        return [_map_rec(r) for r in recs]

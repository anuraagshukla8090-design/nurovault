"""
NeuronVault — Organization Intelligence API Router
===================================================
5 REST endpoints for workspace organization intelligence:

    POST /workspaces/{workspace_id}/organization/analyze
         Runs full analysis pipeline. Returns WorkspaceOrganizationReport.
         Supports group_threshold (0.50–0.90), min_embedded_files, force_refresh.

    GET  /workspaces/{workspace_id}/organization/insights
         Returns curated insights (lightweight summary). Uses cache.

    GET  /workspaces/{workspace_id}/organization/groups
         Returns paginated semantic groups. Supports filtering.

    GET  /workspaces/{workspace_id}/organization/duplicates
         Returns all duplicate clusters.

    GET  /workspaces/{workspace_id}/organization/recommendations
         Returns prioritized recommendations with filtering support.
"""

from __future__ import annotations

from uuid import UUID

from fastapi import APIRouter, Depends, Query, Request
from sqlalchemy.ext.asyncio import AsyncSession

from neuronvault.api.dependencies import get_session_dep
from neuronvault.application.use_cases.organization_use_cases import (
    AnalyzeWorkspaceOrganizationUseCase,
    GetCleanupRecommendationsUseCase,
    GetDuplicateClustersUseCase,
    GetSemanticGroupsUseCase,
    GetWorkspaceInsightsUseCase,
)
from neuronvault.core.exceptions import InsufficientEmbeddingsError, NotFoundError
from neuronvault.schemas.api.organization import (
    AnalyzeWorkspaceRequest,
    CleanupRecommendationsResponse,
    DuplicateClustersResponse,
    SemanticGroupsResponse,
    WorkspaceInsightsResponse,
    WorkspaceOrganizationReportResponse,
)

router = APIRouter(
    prefix="/workspaces/{workspace_id}/organization",
    tags=["organization"],
)


# ── Use case factories (session-scoped) ───────────────────────────────────────


def _get_analyze_uc(
    request: Request,
    session: AsyncSession = Depends(get_session_dep),
) -> AnalyzeWorkspaceOrganizationUseCase:
    return request.app.state.container.analyze_workspace_organization_use_case(session)


def _get_insights_uc(
    request: Request,
    session: AsyncSession = Depends(get_session_dep),
) -> GetWorkspaceInsightsUseCase:
    return request.app.state.container.get_workspace_insights_use_case(session)


def _get_groups_uc(
    request: Request,
    session: AsyncSession = Depends(get_session_dep),
) -> GetSemanticGroupsUseCase:
    return request.app.state.container.get_semantic_groups_use_case(session)


def _get_duplicates_uc(
    request: Request,
    session: AsyncSession = Depends(get_session_dep),
) -> GetDuplicateClustersUseCase:
    return request.app.state.container.get_duplicate_clusters_use_case(session)


def _get_recommendations_uc(
    request: Request,
    session: AsyncSession = Depends(get_session_dep),
) -> GetCleanupRecommendationsUseCase:
    return request.app.state.container.get_cleanup_recommendations_use_case(session)


# ── Endpoints ─────────────────────────────────────────────────────────────────


@router.post(
    "/analyze",
    response_model=WorkspaceOrganizationReportResponse,
    summary="Run workspace organization analysis",
    description=(
        "Runs the full workspace organization analysis pipeline. "
        "Returns semantic groups, duplicate clusters, directory coherence, "
        "health score, and prioritized recommendations. "
        "Results are cached for 30 minutes. Use force_refresh=true to bypass cache."
    ),
    status_code=200,
)
async def analyze_workspace_organization(
    workspace_id: UUID,
    body: AnalyzeWorkspaceRequest,
    uc: AnalyzeWorkspaceOrganizationUseCase = Depends(_get_analyze_uc),
) -> WorkspaceOrganizationReportResponse:
    dto = await uc.execute(
        workspace_id,
        group_threshold=body.group_threshold,
        min_embedded_files=body.min_embedded_files,
        force_refresh=body.force_refresh,
    )
    # Build the response: validate from the DTO directly (from_attributes=True).
    # Override health_score to inject the score_formula documentation field.
    resp = WorkspaceOrganizationReportResponse.model_validate(dto, from_attributes=True)
    resp.health_score.score_formula = (
        "overall = 0.30×naming + 0.25×directory "
        "+ 0.25×(1−duplicates) + 0.20×coverage"
    )
    return resp


@router.get(
    "/insights",
    response_model=WorkspaceInsightsResponse,
    summary="Get workspace organization insights",
    description=(
        "Returns curated, human-readable insights about workspace organization. "
        "Uses cached analysis if available. Lightweight — suitable for dashboard display."
    ),
)
async def get_workspace_insights(
    workspace_id: UUID,
    uc: GetWorkspaceInsightsUseCase = Depends(_get_insights_uc),
) -> WorkspaceInsightsResponse:
    insights = await uc.execute(workspace_id)
    return WorkspaceInsightsResponse(
        workspace_id=str(workspace_id),
        insights=insights,
        insight_count=len(insights),
    )


@router.get(
    "/groups",
    response_model=SemanticGroupsResponse,
    summary="Get semantic file groups",
    description=(
        "Returns files grouped by semantic similarity. "
        "Groups are sorted by size (largest first). "
        "Use exclude_singletons=true to hide isolated files."
    ),
)
async def get_semantic_groups(
    workspace_id: UUID,
    uc: GetSemanticGroupsUseCase = Depends(_get_groups_uc),
    exclude_singletons: bool = Query(default=False),
    min_size: int = Query(default=1, ge=1),
    limit: int = Query(default=50, ge=1, le=200),
    offset: int = Query(default=0, ge=0),
) -> SemanticGroupsResponse:
    groups = await uc.execute(
        workspace_id,
        exclude_singletons=exclude_singletons,
        min_size=min_size,
        limit=limit,
        offset=offset,
    )
    return SemanticGroupsResponse(
        workspace_id=str(workspace_id),
        groups=groups,
        total_count=len(groups),
        offset=offset,
        limit=limit,
    )


@router.get(
    "/duplicates",
    response_model=DuplicateClustersResponse,
    summary="Get duplicate file clusters",
    description=(
        "Returns all detected duplicate and near-duplicate file clusters. "
        "Clusters are derived from the latest workspace analysis. "
        "Run /analyze first to ensure fresh results."
    ),
)
async def get_duplicate_clusters(
    workspace_id: UUID,
    uc: GetDuplicateClustersUseCase = Depends(_get_duplicates_uc),
) -> DuplicateClustersResponse:
    clusters = await uc.execute(workspace_id)
    return DuplicateClustersResponse(
        workspace_id=str(workspace_id),
        clusters=clusters,
        cluster_count=len(clusters),
    )


@router.get(
    "/recommendations",
    response_model=CleanupRecommendationsResponse,
    summary="Get organization recommendations",
    description=(
        "Returns prioritized organization recommendations. "
        "Filter by priority (critical/high/medium/low) or type. "
        "RENAME_FOR_CONSISTENCY recommendations with can_auto_apply=true "
        "can be launched as rename sessions."
    ),
)
async def get_cleanup_recommendations(
    workspace_id: UUID,
    uc: GetCleanupRecommendationsUseCase = Depends(_get_recommendations_uc),
    priority: list[str] | None = Query(default=None),
    rec_type: list[str] | None = Query(default=None, alias="type"),
) -> CleanupRecommendationsResponse:
    recs = await uc.execute(
        workspace_id,
        priority_filter=priority,
        type_filter=rec_type,
    )
    return CleanupRecommendationsResponse(
        workspace_id=str(workspace_id),
        recommendations=recs,
        total_count=len(recs),
        auto_applicable_count=sum(1 for r in recs if r.can_auto_apply),
    )

"""
NeuronVault — Intelligence API Routes
========================================
REST endpoints for the contextual file intelligence layer.

Endpoints:
    POST /api/v1/workspaces/{workspace_id}/intelligence/analyze
        → Assemble context + generate rename suggestions for a file.

    GET  /api/v1/workspaces/{workspace_id}/intelligence/conventions
        → Analyse naming conventions across the full workspace.

Design rules (same as all NeuronVault routes):
    - Zero intelligence logic — all delegated to use cases.
    - No direct infrastructure imports.
    - Use cases are injected via FastAPI Depends.
    - All responses validated by Pydantic schemas.
"""

from __future__ import annotations

from fastapi import APIRouter, Depends, Request
from sqlalchemy.ext.asyncio import AsyncSession

from neuronvault.infrastructure.database.engine import get_db_session
from neuronvault.application.use_cases.intelligence_use_cases import (
    AnalyzeFileIntelligenceUseCase,
    GetWorkspaceConventionsUseCase,
)
from neuronvault.schemas.api.intelligence import (
    AnalyzeFileRequestSchema,
    FileIntelligenceResponseSchema,
    WorkspaceConventionsResponseSchema,
)

router = APIRouter(tags=["intelligence"])


# ── Depends factories ─────────────────────────────────────────────────────────


def _get_analyze_use_case(
    request: Request,
    session: AsyncSession = Depends(get_db_session),
) -> AnalyzeFileIntelligenceUseCase:
    container = request.app.state.container
    return container.analyze_file_intelligence_use_case(session)


def _get_conventions_use_case(
    request: Request,
    session: AsyncSession = Depends(get_db_session),
) -> GetWorkspaceConventionsUseCase:
    container = request.app.state.container
    return container.get_workspace_conventions_use_case(session)


# ── Routes ────────────────────────────────────────────────────────────────────


@router.post(
    "/workspaces/{workspace_id}/intelligence/analyze",
    response_model=FileIntelligenceResponseSchema,
    summary="Analyze file intelligence",
    description=(
        "Assemble semantic context and generate rename suggestions for a single file. "
        "Uses dual retrieval (vector ANN + FTS5) to build a workspace-aware "
        "understanding of the file's position in the knowledge graph."
    ),
)
async def analyze_file_intelligence(
    workspace_id: str,
    body: AnalyzeFileRequestSchema,
    use_case: AnalyzeFileIntelligenceUseCase = Depends(_get_analyze_use_case),
) -> FileIntelligenceResponseSchema:
    result_dto = await use_case.execute(
        workspace_id=workspace_id,
        file_id=body.file_id,
        neighbor_limit=body.neighbor_limit,
        max_suggestions=body.max_suggestions,
        min_confidence=body.min_confidence,
    )

    return FileIntelligenceResponseSchema(
        context=_map_context(result_dto.context),
        rename_suggestions=[_map_suggestion(s) for s in result_dto.rename_suggestions],
        analysis_time_ms=result_dto.analysis_time_ms,
    )


@router.get(
    "/workspaces/{workspace_id}/intelligence/conventions",
    response_model=WorkspaceConventionsResponseSchema,
    summary="Get workspace naming conventions",
    description=(
        "Analyse naming conventions across all files in the workspace. "
        "Returns dominant style, confidence, style breakdown, and a list "
        "of files that don't conform to the dominant convention."
    ),
)
async def get_workspace_conventions(
    workspace_id: str,
    use_case: GetWorkspaceConventionsUseCase = Depends(_get_conventions_use_case),
) -> WorkspaceConventionsResponseSchema:
    result_dto = await use_case.execute(workspace_id)

    return WorkspaceConventionsResponseSchema(
        workspace_id=result_dto.workspace_id,
        total_files_sampled=result_dto.total_files_sampled,
        dominant_style=result_dto.dominant_style,
        dominant_confidence=result_dto.dominant_confidence,
        style_breakdown=result_dto.style_breakdown,
        inconsistent_files=result_dto.inconsistent_files,
        analysis_time_ms=result_dto.analysis_time_ms,
    )


# ── DTO → Schema mapping helpers ──────────────────────────────────────────────


def _map_context(dto) -> dict:
    from neuronvault.schemas.api.intelligence import (
        DuplicateSignalSchema,
        FileIntelligenceContextSchema,
        NamingConventionSchema,
        SemanticNeighborSchema,
    )
    return FileIntelligenceContextSchema(
        file_id=dto.file_id,
        workspace_id=dto.workspace_id,
        file_name=dto.file_name,
        file_path=dto.file_path,
        name_stem=dto.name_stem,
        name_extension=dto.name_extension,
        category=dto.category,
        representative_chunks=dto.representative_chunks,
        semantic_neighbors=[
            SemanticNeighborSchema(**vars(n)) for n in dto.semantic_neighbors
        ],
        naming_conventions=[
            NamingConventionSchema(**vars(c)) for c in dto.naming_conventions
        ],
        duplicate_signals=[
            DuplicateSignalSchema(**vars(s)) for s in dto.duplicate_signals
        ],
        context_quality_score=dto.context_quality_score,
        semantic_available=dto.semantic_available,
    )


def _map_suggestion(dto) -> dict:
    from neuronvault.schemas.api.intelligence import (
        RenameScoreBreakdownSchema,
        RenameSuggestionSchema,
    )
    bd = dto.score_breakdown
    return RenameSuggestionSchema(
        candidate_name=dto.candidate_name,
        full_name=dto.full_name,
        confidence=dto.confidence,
        signal_sources=dto.signal_sources,
        reasoning=dto.reasoning,
        score_breakdown=RenameScoreBreakdownSchema(
            convention_score=bd.convention_score,
            convention_weight=bd.convention_weight,
            neighbor_score=bd.neighbor_score,
            neighbor_weight=bd.neighbor_weight,
            content_score=bd.content_score,
            content_weight=bd.content_weight,
            total=bd.total,
        ),
        convention_matched=dto.convention_matched,
        influencing_neighbors=dto.influencing_neighbors,
    )

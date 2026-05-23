"""
NeuronVault — Rename Workflow API Routes
==========================================
REST endpoints for the interactive rename workflow.

Endpoints:
    POST   /workspaces/{id}/rename/sessions              — create session
    GET    /workspaces/{id}/rename/sessions/{session_id} — get session state
    POST   /workspaces/{id}/rename/sessions/{session_id}/preview  — run preview
    POST   /workspaces/{id}/rename/sessions/{session_id}/commit   — commit renames
    DELETE /workspaces/{id}/rename/sessions/{session_id}          — abandon session
    POST   /workspaces/{id}/rename/undo/{record_id}               — undo a rename
    GET    /workspaces/{id}/rename/suggestions/grouped            — batch grouped
    GET    /workspaces/{id}/rename/history                        — history records

Design rules (same as all NeuronVault routes):
    - Zero workflow logic — all delegated to use cases.
    - No direct infrastructure imports.
    - Use cases injected via FastAPI Depends.
    - All responses validated by Pydantic schemas.
"""

from __future__ import annotations

from fastapi import APIRouter, Depends, Query, Request
from sqlalchemy.ext.asyncio import AsyncSession

from neuronvault.infrastructure.database.engine import get_db_session
from neuronvault.application.use_cases.rename_workflow_use_cases import (
    AbandonRenameSessionUseCase,
    CommitRenameSessionUseCase,
    CreateRenameSessionUseCase,
    GetRenameHistoryUseCase,
    GetRenameSessionUseCase,
    GetRenameSuggestionsGroupedUseCase,
    PreviewRenameSessionUseCase,
    UndoRenameOperationUseCase,
)
from neuronvault.schemas.api.rename_workflow import (
    CommitRenameSessionRequestSchema,
    CreateRenameSessionRequestSchema,
    GroupedRecommendationsResponseSchema,
    RenameCommitResponseSchema,
    RenameHistoryRecordSchema,
    RenamePreviewResponseSchema,
    RenameSessionResponseSchema,
    UndoResponseSchema,
)

router = APIRouter(tags=["rename-workflow"])


# ── Depends factories ─────────────────────────────────────────────────────────


def _get_create_session_uc(
    request: Request,
    session: AsyncSession = Depends(get_db_session),
) -> CreateRenameSessionUseCase:
    return request.app.state.container.create_rename_session_use_case(session)


def _get_preview_session_uc(
    request: Request,
    session: AsyncSession = Depends(get_db_session),
) -> PreviewRenameSessionUseCase:
    return request.app.state.container.preview_rename_session_use_case(session)


def _get_commit_session_uc(
    request: Request,
    session: AsyncSession = Depends(get_db_session),
) -> CommitRenameSessionUseCase:
    return request.app.state.container.commit_rename_session_use_case(session)


def _get_undo_uc(
    request: Request,
    session: AsyncSession = Depends(get_db_session),
) -> UndoRenameOperationUseCase:
    return request.app.state.container.undo_rename_operation_use_case(session)


def _get_session_uc(request: Request) -> GetRenameSessionUseCase:
    return request.app.state.container.get_rename_session_use_case()


def _get_abandon_uc(request: Request) -> AbandonRenameSessionUseCase:
    return request.app.state.container.abandon_rename_session_use_case()


def _get_grouped_uc(
    request: Request,
    session: AsyncSession = Depends(get_db_session),
) -> GetRenameSuggestionsGroupedUseCase:
    return request.app.state.container.get_grouped_suggestions_use_case(session)


def _get_history_uc(
    request: Request,
    session: AsyncSession = Depends(get_db_session),
) -> GetRenameHistoryUseCase:
    return request.app.state.container.get_rename_history_use_case(session)


# ── Routes ────────────────────────────────────────────────────────────────────


@router.post(
    "/workspaces/{workspace_id}/rename/sessions",
    response_model=RenameSessionResponseSchema,
    summary="Create rename session",
    description=(
        "Analyse a list of files and create an interactive rename session. "
        "Each file is run through the intelligence pipeline and the best "
        "suggestion above min_confidence is added as a pending operation."
    ),
)
async def create_rename_session(
    workspace_id: str,
    body: CreateRenameSessionRequestSchema,
    use_case: CreateRenameSessionUseCase = Depends(_get_create_session_uc),
) -> RenameSessionResponseSchema:
    dto = await use_case.execute(
        workspace_id,
        body.file_ids,
        min_confidence=body.min_confidence,
    )
    return _session_dto_to_schema(dto)


@router.get(
    "/workspaces/{workspace_id}/rename/sessions/{session_id}",
    response_model=RenameSessionResponseSchema,
    summary="Get rename session",
)
async def get_rename_session(
    workspace_id: str,
    session_id: str,
    use_case: GetRenameSessionUseCase = Depends(_get_session_uc),
) -> RenameSessionResponseSchema:
    dto = await use_case.execute(session_id)
    return _session_dto_to_schema(dto)


@router.post(
    "/workspaces/{workspace_id}/rename/sessions/{session_id}/preview",
    response_model=RenamePreviewResponseSchema,
    summary="Preview rename session",
    description=(
        "Run conflict simulation for all pending operations. "
        "Detects path collisions, disk conflicts, intra-batch duplicates, "
        "and workspace registry conflicts without touching the filesystem. "
        "Session must be in DRAFT state."
    ),
)
async def preview_rename_session(
    workspace_id: str,
    session_id: str,
    use_case: PreviewRenameSessionUseCase = Depends(_get_preview_session_uc),
) -> RenamePreviewResponseSchema:
    dto = await use_case.execute(workspace_id, session_id)
    return RenamePreviewResponseSchema(**vars(dto))


@router.post(
    "/workspaces/{workspace_id}/rename/sessions/{session_id}/commit",
    response_model=RenameCommitResponseSchema,
    summary="Commit rename session",
    description=(
        "Apply all PREVIEW_PASSED operations to the filesystem. "
        "Each rename is atomic (os.rename), updates the FileNode DB record, "
        "and triggers re-indexing. Session must be in PREVIEW_READY state. "
        "Optionally pass operation_ids to commit only a subset."
    ),
)
async def commit_rename_session(
    workspace_id: str,
    session_id: str,
    body: CommitRenameSessionRequestSchema | None = None,
    use_case: CommitRenameSessionUseCase = Depends(_get_commit_session_uc),
) -> RenameCommitResponseSchema:
    op_ids = body.operation_ids if body else None
    dto = await use_case.execute(workspace_id, session_id, operation_ids=op_ids)
    return RenameCommitResponseSchema(**vars(dto))


@router.delete(
    "/workspaces/{workspace_id}/rename/sessions/{session_id}",
    summary="Abandon rename session",
    description="Cancel an active rename session. No filesystem changes are made.",
)
async def abandon_rename_session(
    workspace_id: str,
    session_id: str,
    use_case: AbandonRenameSessionUseCase = Depends(_get_abandon_uc),
) -> dict:
    return await use_case.execute(workspace_id, session_id)


@router.post(
    "/workspaces/{workspace_id}/rename/undo/{record_id}",
    response_model=UndoResponseSchema,
    summary="Undo a committed rename",
    description=(
        "Revert a committed rename using its history record. "
        "Atomically renames new_path → original_path, updates the DB, "
        "and triggers re-indexing of the original path."
    ),
)
async def undo_rename_operation(
    workspace_id: str,
    record_id: str,
    use_case: UndoRenameOperationUseCase = Depends(_get_undo_uc),
) -> UndoResponseSchema:
    dto = await use_case.execute(workspace_id, record_id)
    return UndoResponseSchema(**vars(dto))


@router.get(
    "/workspaces/{workspace_id}/rename/suggestions/grouped",
    response_model=GroupedRecommendationsResponseSchema,
    summary="Get grouped rename suggestions",
    description=(
        "Scan workspace files and return rename suggestions grouped by "
        "confidence tier (strong/good/fair). Useful for batch workspace cleanup "
        "workflows. Does not create a session — use create session to act on results."
    ),
)
async def get_grouped_suggestions(
    workspace_id: str,
    min_confidence: float = Query(default=0.50, ge=0.0, le=1.0),
    max_files: int = Query(default=50, ge=1, le=200),
    use_case: GetRenameSuggestionsGroupedUseCase = Depends(_get_grouped_uc),
) -> GroupedRecommendationsResponseSchema:
    dto = await use_case.execute(
        workspace_id,
        min_confidence=min_confidence,
        max_files=max_files,
    )
    return GroupedRecommendationsResponseSchema.model_validate(dto, from_attributes=True)


@router.get(
    "/workspaces/{workspace_id}/rename/history",
    response_model=list[RenameHistoryRecordSchema],
    summary="Get rename history",
    description="Return rename history records filtered by session or file.",
)
async def get_rename_history(
    workspace_id: str,
    session_id: str | None = Query(default=None),
    file_id: str | None = Query(default=None),
    limit: int = Query(default=20, ge=1, le=100),
    use_case: GetRenameHistoryUseCase = Depends(_get_history_uc),
) -> list[RenameHistoryRecordSchema]:
    dtos = await use_case.execute(
        workspace_id,
        session_id=session_id,
        file_id=file_id,
        limit=limit,
    )
    return [RenameHistoryRecordSchema(**vars(dto)) for dto in dtos]


# ── DTO → Schema helpers ──────────────────────────────────────────────────────


def _session_dto_to_schema(dto) -> RenameSessionResponseSchema:
    from neuronvault.schemas.api.rename_workflow import (
        ConflictInfoSchema,
        RenameOperationSchema,
        SuggestionSummarySchema,
    )

    def _op(op_dto):
        return RenameOperationSchema(
            operation_id=op_dto.operation_id,
            session_id=op_dto.session_id,
            file_id=op_dto.file_id,
            file_path=op_dto.file_path,
            original_name=op_dto.original_name,
            proposed_name=op_dto.proposed_name,
            proposed_path=op_dto.proposed_path,
            status=op_dto.status,
            confidence=op_dto.confidence,
            confidence_tier=op_dto.confidence_tier,
            reasoning=op_dto.reasoning,
            conflict_infos=[
                ConflictInfoSchema(**vars(c)) for c in op_dto.conflict_infos
            ],
            has_blocking_conflict=op_dto.has_blocking_conflict,
            source_suggestion=SuggestionSummarySchema(**vars(op_dto.source_suggestion)),
        )

    return RenameSessionResponseSchema(
        session_id=dto.session_id,
        workspace_id=dto.workspace_id,
        state=dto.state,
        operation_count=dto.operation_count,
        ready_count=dto.ready_count,
        conflict_count=dto.conflict_count,
        operations=[_op(op) for op in dto.operations],
        created_at=dto.created_at,
        preview_at=dto.preview_at,
        committed_at=dto.committed_at,
        abandoned_at=dto.abandoned_at,
    )

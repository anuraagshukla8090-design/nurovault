"""
NeuronVault — Search API Endpoints
====================================
Exposes workspace-scoped retrieval capabilities over HTTP.

The routes here are intentionally thin:
- Build use case via DI container
- Delegate entirely to WorkspaceSearchUseCase
- Map DTO → Pydantic response schema
- No retrieval logic here
"""

from __future__ import annotations

from fastapi import APIRouter, Depends
from sqlalchemy.ext.asyncio import AsyncSession

from neuronvault.application.use_cases.search_use_cases import (
    GetWorkspaceSearchStatusUseCase,
    WorkspaceSearchUseCase,
)
from neuronvault.core.container import Container, get_container
from neuronvault.infrastructure.database.engine import get_db_session
from neuronvault.infrastructure.database.repositories.file_node import FileNodeRepository
from neuronvault.infrastructure.database.repositories.workspace import WorkspaceRepository
from neuronvault.schemas.api.search import (
    RetrievalDiagnosticsSchema,
    SearchRequestQuery,
    SearchResponseSchema,
    SearchResultItemSchema,
    SearchStatusResponseSchema,
    WorkerStatusSchema,
)

router = APIRouter(prefix="/workspaces/{workspace_id}/search", tags=["Search"])


def get_search_use_case(
    session: AsyncSession = Depends(get_db_session),
    container: Container = Depends(get_container),
) -> WorkspaceSearchUseCase:
    """Dependency provider for WorkspaceSearchUseCase."""
    return container.workspace_search_use_case(session)


@router.get(
    "",
    response_model=SearchResponseSchema,
    summary="Search workspace",
    description=(
        "Perform retrieval across all indexed documents within the workspace. "
        "Supports keyword (FTS5), semantic (vector ANN), hybrid (RRF fusion), "
        "and auto (system selects best mode) retrieval modes."
    ),
)
async def search_workspace(
    workspace_id: str,
    query_params: SearchRequestQuery = Depends(),
    use_case: WorkspaceSearchUseCase = Depends(get_search_use_case),
) -> SearchResponseSchema:
    result_dto = await use_case.execute(
        workspace_id=workspace_id,
        query=query_params.q,
        limit=query_params.limit,
        offset=query_params.offset,
        retrieval_mode=query_params.mode,
    )

    d = result_dto.diagnostics
    return SearchResponseSchema(
        query=result_dto.query,
        workspace_id=result_dto.workspace_id,
        retrieval_mode=result_dto.retrieval_mode,
        semantic_ready=result_dto.semantic_ready,
        items=[
            SearchResultItemSchema(
                chunk_id=item.chunk_id,
                file_id=item.file_id,
                file_name=item.file_name,
                file_path=item.file_path,
                text=item.text,
                score=item.score,
                rank=item.rank,
                retrieval_source=item.retrieval_source,
                keyword_score=item.keyword_score,
                semantic_score=item.semantic_score,
                keyword_rank=item.keyword_rank,
                semantic_rank=item.semantic_rank,
            )
            for item in result_dto.items
        ],
        has_more=result_dto.has_more,
        total_time_ms=result_dto.total_time_ms,
        diagnostics=RetrievalDiagnosticsSchema(
            effective_mode=d.effective_mode,
            semantic_available=d.semantic_available,
            keyword_hits_fetched=d.keyword_hits_fetched,
            semantic_hits_fetched=d.semantic_hits_fetched,
            unique_chunks_after_fusion=d.unique_chunks_after_fusion,
            rrf_k=d.rrf_k,
            rrf_keyword_weight=d.rrf_keyword_weight,
            rrf_semantic_weight=d.rrf_semantic_weight,
            embedding_model=d.embedding_model,
            query_token_count=d.query_token_count,
            query_is_question=d.query_is_question,
            query_suggested_mode=d.query_suggested_mode,
        ),
    )


@router.get(
    "/status",
    response_model=SearchStatusResponseSchema,
    summary="Search and indexing status",
    description="Return workspace-scoped search readiness and background worker status.",
)
async def search_status(
    workspace_id: str,
    session: AsyncSession = Depends(get_db_session),
    container: Container = Depends(get_container),
) -> SearchStatusResponseSchema:
    use_case = GetWorkspaceSearchStatusUseCase(
        workspace_repo=WorkspaceRepository(session),
        file_repo=FileNodeRepository(session),
        embedding_model=container.embedding_model_name,
    )
    dto = await use_case.execute(workspace_id)
    return SearchStatusResponseSchema(
        workspace_id=dto.workspace_id,
        total_files=dto.total_files,
        indexed_files=dto.indexed_files,
        embedded_files=dto.embedded_files,
        index_progress=dto.index_progress,
        semantic_progress=dto.semantic_progress,
        keyword_search_ready=dto.keyword_search_ready,
        semantic_search_ready=dto.semantic_search_ready,
        indexing_worker=WorkerStatusSchema(**container.indexing_worker.snapshot()),
        semantic_worker=WorkerStatusSchema(**container.semantic_worker.snapshot()),
        embedding_model=dto.embedding_model,
    )

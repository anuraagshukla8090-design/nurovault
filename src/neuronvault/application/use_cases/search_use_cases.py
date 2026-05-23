"""
NeuronVault — Search Use Cases
=================================
Application logic for workspace retrieval.

Phase 2 — Hybrid Retrieval Architecture:
    WorkspaceSearchUseCase now delegates entirely to RetrievalOrchestrator.
    It no longer touches ISearchRepository or IVectorStore directly.
    All retrieval mode selection, provider dispatch, ranking, and diagnostics
    are handled by the orchestrator layer.

    The use case is now a thin coordinator responsible for:
    1. Input validation and coercion
    2. Building a RetrievalQuery domain object
    3. Delegating to RetrievalOrchestrator
    4. Mapping RetrievalResult → SearchResultDTO (for the API layer)
    5. Structured logging

    This separation ensures retrieval logic is reusable outside HTTP
    (CLI, scheduled jobs, test harnesses) by constructing a RetrievalQuery
    and calling orchestrator.retrieve() directly.
"""

from __future__ import annotations

from uuid import UUID

from neuronvault.application.dto.search import (
    RetrievalDiagnosticsDTO,
    SearchResultDTO,
    SearchResultItemDTO,
    WorkspaceSearchStatusDTO,
)
from neuronvault.core.exceptions import NotFoundError
from neuronvault.core.logging import get_logger
from neuronvault.domain.interfaces.file_node_repository import IFileNodeRepository
from neuronvault.domain.interfaces.workspace_repository import IWorkspaceRepository
from neuronvault.domain.models.retrieval import RetrievalMode, RetrievalQuery
from neuronvault.domain.value_objects.identifiers import WorkspaceId
from neuronvault.infrastructure.retrieval.orchestrator import RetrievalOrchestrator

logger = get_logger(__name__)


class WorkspaceSearchUseCase:
    """Orchestrates search queries within a workspace.

    Accepts a ``RetrievalOrchestrator`` at construction and delegates all
    retrieval logic to it.  The use case handles only input/output mapping
    and application-level error handling.
    """

    def __init__(self, orchestrator: RetrievalOrchestrator) -> None:
        self._orchestrator = orchestrator

    async def execute(
        self,
        workspace_id: str,
        query: str,
        limit: int = 20,
        offset: int = 0,
        retrieval_mode: str = "keyword",
    ) -> SearchResultDTO:
        # ── Validate and coerce inputs ────────────────────────────────────────
        query = query.strip()
        limit = max(1, min(limit, 100))
        offset = max(0, offset)
        mode = RetrievalMode.from_api(retrieval_mode)

        try:
            workspace_uuid = UUID(workspace_id)
        except ValueError as exc:
            raise NotFoundError(
                f"Workspace {workspace_id!r} not found.",
                details={"workspace_id": workspace_id},
            ) from exc

        # ── Build domain query ────────────────────────────────────────────────
        retrieval_query = RetrievalQuery(
            text=query,
            workspace_id=workspace_uuid,
            mode=mode,
            limit=limit,
            offset=offset,
        )

        # ── Delegate to orchestrator ──────────────────────────────────────────
        result = await self._orchestrator.retrieve(retrieval_query)

        # ── Map to DTO ────────────────────────────────────────────────────────
        d = result.diagnostics
        diagnostics_dto = RetrievalDiagnosticsDTO(
            effective_mode=d.effective_mode.value,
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
            query_suggested_mode=d.query_suggested_mode.value,
        )

        items = [
            SearchResultItemDTO(
                chunk_id=hit.chunk.id,
                file_id=hit.chunk.file_id,
                file_name=hit.file_name,
                file_path=hit.file_path,
                text=hit.chunk.text,
                score=hit.score,
                rank=hit.rank,
                retrieval_source=hit.retrieval_source,
                keyword_score=hit.keyword_score,
                semantic_score=hit.semantic_score,
                keyword_rank=hit.keyword_rank,
                semantic_rank=hit.semantic_rank,
            )
            for hit in result.hits
        ]

        return SearchResultDTO(
            items=items,
            has_more=result.has_more,
            total_time_ms=result.total_time_ms,
            query=query,
            workspace_id=workspace_id,
            retrieval_mode=result.effective_mode.value,
            semantic_ready=d.semantic_available,
            diagnostics=diagnostics_dto,
        )


class GetWorkspaceSearchStatusUseCase:
    """Report workspace indexing/search readiness for dashboards and clients."""

    def __init__(
        self,
        workspace_repo: IWorkspaceRepository,
        file_repo: IFileNodeRepository,
        embedding_model: str | None = None,
    ) -> None:
        self._workspace_repo = workspace_repo
        self._file_repo = file_repo
        self._embedding_model = embedding_model

    async def execute(self, workspace_id: str) -> WorkspaceSearchStatusDTO:
        try:
            ws_id = WorkspaceId.from_str(workspace_id)
        except (ValueError, AttributeError) as exc:
            raise NotFoundError(
                f"Workspace {workspace_id!r} not found.",
                details={"workspace_id": workspace_id},
            ) from exc

        workspace = await self._workspace_repo.get_by_id(ws_id)
        if workspace is None:
            raise NotFoundError(
                f"Workspace {workspace_id!r} not found.",
                details={"workspace_id": workspace_id},
            )

        total_files = await self._file_repo.count_by_workspace(ws_id)
        indexed_files = await self._file_repo.count_indexed_by_workspace(ws_id)
        embedded_files = await self._file_repo.count_embedded_by_workspace(ws_id)

        index_progress = indexed_files / total_files if total_files else 1.0
        semantic_progress = embedded_files / total_files if total_files else 1.0

        return WorkspaceSearchStatusDTO(
            workspace_id=workspace_id,
            total_files=total_files,
            indexed_files=indexed_files,
            embedded_files=embedded_files,
            index_progress=round(index_progress, 4),
            semantic_progress=round(semantic_progress, 4),
            keyword_search_ready=indexed_files > 0,
            semantic_search_ready=embedded_files > 0,
            embedding_model=self._embedding_model,
        )

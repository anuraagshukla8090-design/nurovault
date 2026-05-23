"""
NeuronVault — Intelligence Use Cases
======================================
Application-layer orchestrators for the contextual intelligence pipeline.

Use cases:
- Depend on IntelligenceOrchestrator (via constructor injection).
- Accept/return DTOs only — never raw domain objects or ORM models.
- Perform input validation and ID parsing.
- Are the only application layer code that knows about intelligence DTOs.
"""

from __future__ import annotations

from uuid import UUID

from neuronvault.application.dto.intelligence import (
    FileIntelligenceDTO,
    WorkspaceConventionsDTO,
)
from neuronvault.core.exceptions import NotFoundError
from neuronvault.core.logging import get_logger
from neuronvault.domain.interfaces.workspace_repository import IWorkspaceRepository
from neuronvault.domain.value_objects.identifiers import WorkspaceId
from neuronvault.infrastructure.intelligence.orchestrator import IntelligenceOrchestrator

logger = get_logger(__name__)


class AnalyzeFileIntelligenceUseCase:
    """Run the full intelligence pipeline for a single file.

    Validates:
    1. workspace_id is a valid UUID and the workspace exists.
    2. file_id is a valid UUID (existence validated by assembler).

    Returns FileIntelligenceDTO ready for the API response schema.
    """

    def __init__(
        self,
        orchestrator: IntelligenceOrchestrator,
        workspace_repo: IWorkspaceRepository,
    ) -> None:
        self._orchestrator = orchestrator
        self._workspace_repo = workspace_repo

    async def execute(
        self,
        workspace_id: str,
        file_id: str,
        *,
        neighbor_limit: int = 10,
        max_suggestions: int = 5,
        min_confidence: float = 0.30,
    ) -> FileIntelligenceDTO:
        # Validate workspace
        try:
            ws_id = WorkspaceId.from_str(workspace_id)
        except (ValueError, AttributeError):
            raise NotFoundError(
                f"Workspace {workspace_id!r} not found.",
                details={"workspace_id": workspace_id},
            )

        workspace = await self._workspace_repo.get_by_id(ws_id)
        if workspace is None:
            raise NotFoundError(
                f"Workspace {workspace_id!r} not found.",
                details={"workspace_id": workspace_id},
            )

        # Validate file_id
        try:
            fid = UUID(file_id)
        except ValueError:
            raise NotFoundError(
                f"File {file_id!r} not found.",
                details={"file_id": file_id},
            )

        logger.info(
            "intelligence.use_case.analyze",
            workspace_id=workspace_id,
            file_id=file_id,
        )

        result = await self._orchestrator.analyze(
            fid,
            UUID(str(ws_id)),
            neighbor_limit=neighbor_limit,
            max_suggestions=max_suggestions,
            min_confidence=min_confidence,
        )

        return FileIntelligenceDTO.from_domain(result)


class GetWorkspaceConventionsUseCase:
    """Analyse naming conventions across the full workspace.

    Validates workspace exists then delegates to IntelligenceOrchestrator.
    Returns WorkspaceConventionsDTO.
    """

    def __init__(
        self,
        orchestrator: IntelligenceOrchestrator,
        workspace_repo: IWorkspaceRepository,
    ) -> None:
        self._orchestrator = orchestrator
        self._workspace_repo = workspace_repo

    async def execute(self, workspace_id: str) -> WorkspaceConventionsDTO:
        try:
            ws_id = WorkspaceId.from_str(workspace_id)
        except (ValueError, AttributeError):
            raise NotFoundError(
                f"Workspace {workspace_id!r} not found.",
                details={"workspace_id": workspace_id},
            )

        workspace = await self._workspace_repo.get_by_id(ws_id)
        if workspace is None:
            raise NotFoundError(
                f"Workspace {workspace_id!r} not found.",
                details={"workspace_id": workspace_id},
            )

        summary = await self._orchestrator.get_workspace_conventions(
            UUID(str(ws_id))
        )

        return WorkspaceConventionsDTO.from_domain(summary)

"""
NeuronVault — Workspace Use Cases
===================================
Application-layer orchestration for workspace operations.

Use cases:
- Depend on IWorkspaceRepository (domain interface), not on SQLAlchemy.
- Depend on EventBus (emitting domain events after mutations).
- Accept input DTOs and return output DTOs — never raw domain objects
  at the API boundary, never ORM models.
- Are async-first: all I/O is awaited.

Each use case is a small, focused class:
- Single public method (execute / __call__)
- Constructor injection of dependencies
- No global state
"""

from __future__ import annotations

from neuronvault.application.dto.workspace import (
    CreateWorkspaceInput,
    WorkspaceListOutput,
    WorkspaceOutput,
)
from neuronvault.core.exceptions import (
    ConflictError,
    NotFoundError,
)
from neuronvault.core.logging import get_logger
from neuronvault.domain.interfaces.workspace_repository import IWorkspaceRepository
from neuronvault.domain.models.workspace import Workspace
from neuronvault.domain.value_objects.identifiers import WorkspaceId
from neuronvault.events.bus import EventBus

logger = get_logger(__name__)


# ── Create ────────────────────────────────────────────────────────────────────


class CreateWorkspaceUseCase:
    """Register a new workspace and begin monitoring its root path.

    Guards:
    1. Name must be unique across all workspaces.
    2. root_path is stored as-is (resolved by the input DTO).

    On success:
    - Persists the workspace to the database.
    - Emits WorkspaceCreated domain event (non-blocking fire-and-forget).
    """

    def __init__(
        self,
        repository: IWorkspaceRepository,
        event_bus: EventBus,
    ) -> None:
        self._repo = repository
        self._bus = event_bus

    async def execute(self, input_dto: CreateWorkspaceInput) -> WorkspaceOutput:
        # Guard: duplicate name
        existing = await self._repo.get_by_name(input_dto.name)
        if existing is not None:
            raise ConflictError(
                f"A workspace named {input_dto.name!r} already exists.",
                details={"name": input_dto.name},
            )

        workspace = Workspace.create(
            workspace_id=WorkspaceId.generate(),
            name=input_dto.name,
            root_path=input_dto.root_path,
            description=input_dto.description,
        )
        if input_dto.icon:
            workspace.icon = input_dto.icon

        saved = await self._repo.save(workspace)
        logger.info(
            "workspace.created",
            workspace_id=str(saved.id),
            name=saved.name,
            root_path=str(saved.root_path),
        )

        # Emit domain event — fire-and-forget, don't block the response
        from neuronvault.domain.events.system_events import WorkspaceCreated
        await self._bus.emit(
            WorkspaceCreated(
                workspace_id=str(saved.id),
                name=saved.name,
                root_path=str(saved.root_path),
            )
        )

        return WorkspaceOutput.from_domain(saved)


# ── Get single ────────────────────────────────────────────────────────────────


class GetWorkspaceUseCase:
    """Fetch a single workspace by its ID.

    Raises NotFoundError (→ HTTP 404) if the workspace doesn't exist.
    """

    def __init__(self, repository: IWorkspaceRepository) -> None:
        self._repo = repository

    async def execute(self, workspace_id: str) -> WorkspaceOutput:
        try:
            ws_id = WorkspaceId.from_str(workspace_id)
        except (ValueError, AttributeError):
            raise NotFoundError(
                f"Workspace {workspace_id!r} not found.",
                details={"workspace_id": workspace_id},
            )

        workspace = await self._repo.get_by_id(ws_id)
        if workspace is None:
            raise NotFoundError(
                f"Workspace {workspace_id!r} not found.",
                details={"workspace_id": workspace_id},
            )

        return WorkspaceOutput.from_domain(workspace)


# ── List ──────────────────────────────────────────────────────────────────────


class ListWorkspacesUseCase:
    """Return a paginated list of all workspaces."""

    def __init__(self, repository: IWorkspaceRepository) -> None:
        self._repo = repository

    async def execute(self, *, limit: int = 50, offset: int = 0) -> WorkspaceListOutput:
        # Clamp pagination to safe bounds
        limit = max(1, min(limit, 200))
        offset = max(0, offset)

        workspaces, total = await _fetch_list_and_count(self._repo, limit=limit, offset=offset)

        return WorkspaceListOutput(
            items=[WorkspaceOutput.from_domain(ws) for ws in workspaces],
            total=total,
            limit=limit,
            offset=offset,
        )


# ── Internal helpers ─────────────────────────────────────────────────────────


async def _fetch_list_and_count(
    repo: IWorkspaceRepository,
    *,
    limit: int,
    offset: int,
) -> tuple[list[Workspace], int]:
    """Fetch list and count sequentially.

    NOTE: asyncio.gather would be faster with independent connections, but
    repository instances share a single SQLAlchemy AsyncSession (per request).
    A session is NOT reentrant — concurrent awaits on the same session cause
    IllegalStateChangeError.  Sequential execution is correct and safe.
    """
    workspaces = await repo.list_all(limit=limit, offset=offset)
    total = await repo.count()
    return workspaces, total

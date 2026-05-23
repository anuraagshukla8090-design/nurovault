"""
NeuronVault — Workspaces API Router (v1)
=========================================
REST endpoints for workspace management.

Design decisions:
- Thin router: no business logic here. Every endpoint:
  1. Parses and validates the HTTP request (Pydantic schema)
  2. Converts to an input DTO
  3. Instantiates the use case with injected dependencies
  4. Calls the use case
  5. Converts the output DTO to a response schema
  6. Returns the HTTP response

- Dependencies are injected via FastAPI Depends:
  - session: per-request AsyncSession from the connection pool
  - event_bus: app-scoped singleton from the DI container

- Exception handling is global (middleware.py) — no try/except here.
  NeuronVaultError subclasses are caught and converted to structured JSON.
"""

from __future__ import annotations

from fastapi import APIRouter, Depends, Query, Request, status
from sqlalchemy.ext.asyncio import AsyncSession

from neuronvault.api.dependencies import get_event_bus, get_session_dep
from neuronvault.application.dto.workspace import CreateWorkspaceInput
from neuronvault.application.use_cases.workspace_use_cases import (
    CreateWorkspaceUseCase,
    GetWorkspaceUseCase,
    ListWorkspacesUseCase,
)
from neuronvault.events.bus import EventBus
from neuronvault.infrastructure.database.repositories.workspace import WorkspaceRepository
from neuronvault.schemas.api.workspace import (
    WorkspaceCreateRequest,
    WorkspaceListResponse,
    WorkspaceResponse,
)

router = APIRouter(prefix="/workspaces", tags=["workspaces"])


# ── Dependency factories ───────────────────────────────────────────────────────


def _get_repo(session: AsyncSession = Depends(get_session_dep)) -> WorkspaceRepository:
    """Create a per-request WorkspaceRepository bound to the current session."""
    return WorkspaceRepository(session)


# ── Endpoints ─────────────────────────────────────────────────────────────────


@router.post(
    "",
    response_model=WorkspaceResponse,
    status_code=status.HTTP_201_CREATED,
    summary="Create workspace",
    description=(
        "Register a new workspace. The root_path must be a valid filesystem path. "
        "The name must be unique across all workspaces."
    ),
)
async def create_workspace(
    body: WorkspaceCreateRequest,
    repo: WorkspaceRepository = Depends(_get_repo),
    event_bus: EventBus = Depends(get_event_bus),
) -> WorkspaceResponse:
    """POST /api/v1/workspaces — create a new workspace."""
    input_dto = CreateWorkspaceInput(
        name=body.name,
        root_path=body.root_path,
        description=body.description,
        icon=body.icon,
    )
    use_case = CreateWorkspaceUseCase(repository=repo, event_bus=event_bus)
    output = await use_case.execute(input_dto)
    return WorkspaceResponse.from_output(output)


@router.get(
    "",
    response_model=WorkspaceListResponse,
    status_code=status.HTTP_200_OK,
    summary="List workspaces",
    description="Return a paginated list of all registered workspaces.",
)
async def list_workspaces(
    limit: int = Query(default=50, ge=1, le=200, description="Maximum items to return"),
    offset: int = Query(default=0, ge=0, description="Number of items to skip"),
    repo: WorkspaceRepository = Depends(_get_repo),
) -> WorkspaceListResponse:
    """GET /api/v1/workspaces — list with pagination."""
    use_case = ListWorkspacesUseCase(repository=repo)
    output = await use_case.execute(limit=limit, offset=offset)
    return WorkspaceListResponse.from_output(output)


@router.get(
    "/{workspace_id}",
    response_model=WorkspaceResponse,
    status_code=status.HTTP_200_OK,
    summary="Get workspace",
    description="Fetch a single workspace by its UUID.",
)
async def get_workspace(
    workspace_id: str,
    repo: WorkspaceRepository = Depends(_get_repo),
) -> WorkspaceResponse:
    """GET /api/v1/workspaces/{workspace_id} — fetch by ID."""
    use_case = GetWorkspaceUseCase(repository=repo)
    output = await use_case.execute(workspace_id)
    return WorkspaceResponse.from_output(output)

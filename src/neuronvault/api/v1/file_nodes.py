"""
NeuronVault — File Nodes API Router
=====================================
REST endpoints for FileNode management.

Routes nested under workspaces:
  POST   /api/v1/workspaces/{workspace_id}/files        → register a file
  GET    /api/v1/workspaces/{workspace_id}/files         → list files
  GET    /api/v1/workspaces/{workspace_id}/files/{id}   → get single file
  POST   /api/v1/workspaces/{workspace_id}/scan         → scan root dir, auto-register files

Design:
- Router is thin: validate schema → build DTO → call use case → build response.
- All heavy logic lives in use cases.
- Repository and event bus are injected via FastAPI Depends.
"""

from __future__ import annotations

from fastapi import APIRouter, Depends, Query, Request, status
from sqlalchemy.ext.asyncio import AsyncSession

from neuronvault.api.dependencies import get_event_bus, get_session_dep
from neuronvault.application.dto.file_node import RegisterFileNodeInput
from neuronvault.application.use_cases.file_node_use_cases import (
    GetFileNodeUseCase,
    ListFileNodesUseCase,
    RegisterFileNodeUseCase,
    ScanWorkspaceUseCase,
)
from neuronvault.events.bus import EventBus
from neuronvault.infrastructure.database.repositories.file_node import FileNodeRepository
from neuronvault.infrastructure.database.repositories.workspace import WorkspaceRepository
from neuronvault.schemas.api.file_node import (
    FileNodeListResponse,
    FileNodeRegisterRequest,
    FileNodeResponse,
    WorkspaceScanResponse,
)

router = APIRouter(
    prefix="/workspaces/{workspace_id}/files",
    tags=["files"],
)

# Scan is workspace-level — different prefix but same tag grouping
scan_router = APIRouter(
    prefix="/workspaces/{workspace_id}",
    tags=["files"],
)


# ── Dependency factories ───────────────────────────────────────────────────────


def _file_repo(session: AsyncSession = Depends(get_session_dep)) -> FileNodeRepository:
    return FileNodeRepository(session)


def _workspace_repo(
    session: AsyncSession = Depends(get_session_dep),
) -> WorkspaceRepository:
    return WorkspaceRepository(session)


# ── File node endpoints ────────────────────────────────────────────────────────


@router.post(
    "",
    status_code=status.HTTP_201_CREATED,
    response_model=FileNodeResponse,
    summary="Register a file or directory",
    description=(
        "Register a newly discovered file or directory in a workspace. "
        "This creates an initial FileNode record. "
        "Content metadata (hash, size, mime) is populated later by the indexer."
    ),
)
async def register_file_node(
    workspace_id: str,
    body: FileNodeRegisterRequest,
    file_repo: FileNodeRepository = Depends(_file_repo),
    workspace_repo: WorkspaceRepository = Depends(_workspace_repo),
    event_bus: EventBus = Depends(get_event_bus),
) -> FileNodeResponse:
    use_case = RegisterFileNodeUseCase(
        file_repo=file_repo,
        workspace_repo=workspace_repo,
        event_bus=event_bus,
    )
    dto = await use_case.execute(
        RegisterFileNodeInput(
            workspace_id=workspace_id,
            path=body.path,
            is_directory=body.is_directory,
        )
    )
    return FileNodeResponse.from_dto(dto)


@router.get(
    "",
    response_model=FileNodeListResponse,
    summary="List files in a workspace",
    description="Return a paginated list of registered files and directories for a workspace.",
)
async def list_file_nodes(
    workspace_id: str,
    limit: int = Query(default=50, ge=1, le=200, description="Max items to return"),
    offset: int = Query(default=0, ge=0, description="Number of items to skip"),
    file_repo: FileNodeRepository = Depends(_file_repo),
    workspace_repo: WorkspaceRepository = Depends(_workspace_repo),
) -> FileNodeListResponse:
    use_case = ListFileNodesUseCase(
        file_repo=file_repo,
        workspace_repo=workspace_repo,
    )
    dto = await use_case.execute(workspace_id, limit=limit, offset=offset)
    return FileNodeListResponse.from_dto(dto)


@router.get(
    "/{file_id}",
    response_model=FileNodeResponse,
    summary="Get a single file node",
    description="Fetch a single FileNode by its UUID. Returns 404 if not found or soft-deleted.",
)
async def get_file_node(
    workspace_id: str,  # kept in path for REST consistency; validated implicitly
    file_id: str,
    file_repo: FileNodeRepository = Depends(_file_repo),
) -> FileNodeResponse:
    use_case = GetFileNodeUseCase(file_repo=file_repo)
    dto = await use_case.execute(file_id)
    return FileNodeResponse.from_dto(dto)


# ── Scan endpoint ──────────────────────────────────────────────────────────────


@scan_router.post(
    "/scan",
    response_model=WorkspaceScanResponse,
    summary="Scan workspace directory and auto-register files",
    description=(
        "Recursively scans the workspace root directory and registers all discoverable files. "
        "Skips ignored directories (node_modules, .git, __pycache__, etc.) and binary/media "
        "file types. Already-registered files are counted but not re-registered (idempotent). "
        "Each newly registered file is automatically enqueued for background indexing. "
        "Emits file.registered WebSocket events for each discovered file, visible in LiveEventFeed."
    ),
    status_code=status.HTTP_200_OK,
)
async def scan_workspace(
    workspace_id: str,
    request: Request,
    file_repo: FileNodeRepository = Depends(_file_repo),
    workspace_repo: WorkspaceRepository = Depends(_workspace_repo),
    event_bus: EventBus = Depends(get_event_bus),
) -> WorkspaceScanResponse:
    indexing_worker = request.app.state.container.indexing_worker

    use_case = ScanWorkspaceUseCase(
        file_repo=file_repo,
        workspace_repo=workspace_repo,
        event_bus=event_bus,
        indexing_worker=indexing_worker,
    )
    result = await use_case.execute(workspace_id)

    return WorkspaceScanResponse(
        workspace_id=workspace_id,
        registered=result["registered"],
        already_indexed=result["already_indexed"],
        skipped=result["skipped"],
        total_discovered=result["registered"] + result["already_indexed"] + result["skipped"],
    )

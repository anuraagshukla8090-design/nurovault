"""
NeuronVault — FastAPI Dependency Providers
===========================================
Bridges the application container (app-scoped) with FastAPI's Depends
(request-scoped) injection system.

All dependencies here are thin adapters — they pull from the container
and hand the value to endpoint functions without any logic.
"""

from __future__ import annotations

from collections.abc import AsyncGenerator

from fastapi import Request
from sqlalchemy.ext.asyncio import AsyncSession

from neuronvault.core.container import Container, get_container
from neuronvault.events.bus import EventBus
from neuronvault.infrastructure.database.engine import get_db_session
from neuronvault.infrastructure.observability.metrics import MetricsRegistry
from neuronvault.infrastructure.observability.tracing import TracingManager


def get_app_container(request: Request) -> Container:
    """Retrieve the container stored on the FastAPI app state."""
    return request.app.state.container  # type: ignore[no-any-return]


def get_event_bus(request: Request) -> EventBus:
    """Depends provider for the application-scoped event bus."""
    return get_app_container(request).event_bus


def get_metrics(request: Request) -> MetricsRegistry:
    """Depends provider for the application-scoped metrics registry."""
    return get_app_container(request).metrics


def get_tracing(request: Request) -> TracingManager:
    """Depends provider for the application-scoped tracing manager."""
    return get_app_container(request).tracing


async def get_session_dep() -> AsyncGenerator[AsyncSession, None]:
    """Depends provider for a per-request database session.

    get_db_session is an async generator (decorated with @asynccontextmanager
    on get_session, then called inside get_db_session which also yields).
    We iterate it with async for to correctly receive the yielded session.
    """
    async for session in get_db_session():
        yield session


def get_watcher_service(request: Request):  # type: ignore[return]
    """Depends provider for the application-scoped WatcherService."""
    from neuronvault.infrastructure.filesystem.watcher import WatcherService
    return get_app_container(request).watcher_service


async def get_workspace_or_404(
    workspace_id: str,
    request: Request,
) -> "Any":
    """FastAPI Depends provider: load a workspace by ID or raise HTTP 404.

    Used by memory.py and other workspace-scoped endpoints to validate
    that the workspace_id route parameter refers to an existing workspace.
    Returns the workspace domain model (or ORM row).
    """
    from uuid import UUID
    from typing import Any
    from fastapi import HTTPException
    from neuronvault.infrastructure.database.repositories.workspace import WorkspaceRepository
    from neuronvault.infrastructure.database.engine import get_db_session

    try:
        ws_id = UUID(workspace_id)
    except (ValueError, AttributeError):
        raise HTTPException(status_code=422, detail=f"Invalid workspace_id: {workspace_id!r}")

    async for db_session in get_db_session():
        repo = WorkspaceRepository(db_session)
        workspace = await repo.get_by_id(ws_id)
        if workspace is None:
            raise HTTPException(status_code=404, detail=f"Workspace {workspace_id!r} not found.")
        return workspace


def get_workspace_id(workspace_id: str) -> str:
    """FastAPI Depends provider: extract workspace_id from route parameter.

    Used by all workspace-scoped routers (agent, chat, memory, scheduler).
    Returns the raw string — routers validate existence separately if needed.
    """
    return workspace_id


def get_container(request: Request) -> Container:
    """FastAPI Depends provider: retrieve the app-scoped DI container.

    Thin bridge between app.state.container (set during lifespan startup)
    and FastAPI's Depends injection system.
    """
    return request.app.state.container  # type: ignore[no-any-return]

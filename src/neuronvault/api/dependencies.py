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

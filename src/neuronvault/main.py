"""
NeuronVault — FastAPI Application Factory
==========================================
The single entry point for creating and configuring the FastAPI application.

Design decisions:
- App factory pattern (create_app()) rather than a module-level app instance:
  allows test code to create isolated instances with different settings.
- lifespan context manager: replaces deprecated @app.on_event() handlers.
  Startup and shutdown are a single coherent block, not scattered decorators.
- Middleware registration order matters: CorrelationID → AccessLog → CORS
  (outer middleware runs first on the way in, last on the way out).
- Exception handlers registered globally — no try/except in endpoint code.
- WebSocket routes registered separately from REST routes.
"""

from __future__ import annotations

import os
from contextlib import asynccontextmanager
from typing import AsyncGenerator

from fastapi import FastAPI, WebSocket
from fastapi.middleware.cors import CORSMiddleware
from fastapi.middleware.gzip import GZipMiddleware

from neuronvault.api.middleware import (
    AccessLogMiddleware,
    CorrelationIDMiddleware,
    neuronvault_exception_handler,
    unhandled_exception_handler,
)
from neuronvault.api.v1.system import router as system_router
from neuronvault.api.v1.workspaces import router as workspaces_router
from neuronvault.api.v1.file_nodes import router as file_nodes_router, scan_router as file_scan_router
from neuronvault.api.v1.search import router as search_router
from neuronvault.api.v1.intelligence import router as intelligence_router
from neuronvault.api.v1.rename_workflows import router as rename_workflows_router
from neuronvault.api.v1.organization import router as organization_router
from neuronvault.api.v1.chat import router as chat_router
from neuronvault.api.v1.memory import router as memory_router
from neuronvault.api.v1.agent import router as agent_router
from neuronvault.api.v1.scheduler import router as scheduler_router
from neuronvault.api.v1.settings import router as settings_router
from neuronvault.api.v1.onboarding import router as onboarding_router
from neuronvault.api.websocket.events_ws import events_websocket
from neuronvault.api.websocket.manager import WebSocketConnectionManager
from neuronvault.core.config import get_settings
from neuronvault.core.constants import (
    API_V1_PREFIX,
    APP_NAME,
    APP_VERSION,
    WEBSOCKET_EVENTS_PATH,
)
from neuronvault.core.container import Container, get_container
from neuronvault.core.exceptions import NeuronVaultError
from neuronvault.core.logging import get_logger

logger = get_logger(__name__)


# ── Lifespan ──────────────────────────────────────────────────────────────────


@asynccontextmanager
async def lifespan(app: FastAPI) -> AsyncGenerator[None, None]:
    """FastAPI lifespan — manages startup and shutdown.

    Startup:
      1. Initialise the DI container (config → logging → DB → event bus → observability)
      2. Attach services to app.state for Depends access
      3. Create WebSocket manager
      4. Emit SystemStarted event

    Shutdown:
      1. Emit shutdown event
      2. Gracefully close all services
    """
    settings = get_settings()

    # ── Startup ───────────────────────────────────────────────────────────────
    container: Container = get_container()
    await container.init()

    # Attach to app.state so Depends adapters can access without globals
    app.state.container = container
    app.state.settings = settings

    # Create WebSocket manager and wire to event bus
    ws_manager = WebSocketConnectionManager()
    app.state.ws_manager = ws_manager

    # Wire event bus → WebSocket broadcast
    async def _broadcast_to_ws(event):  # type: ignore[no-untyped-def]
        await ws_manager.broadcast_event(event)

    container.event_bus.subscribe("file.*", _broadcast_to_ws)
    container.event_bus.subscribe("task.state_changed", _broadcast_to_ws)
    container.event_bus.subscribe("workspace.*", _broadcast_to_ws)
    container.event_bus.subscribe("rename.*", _broadcast_to_ws)
    container.event_bus.subscribe("workspace.organization.*", _broadcast_to_ws)
    container.event_bus.subscribe("workspace.cognition.*", _broadcast_to_ws)
    container.event_bus.subscribe("workspace.scheduler.*", _broadcast_to_ws)

    # Emit system started event
    from neuronvault.domain.events.system_events import SystemStarted
    await container.event_bus.emit(
        SystemStarted(
            version=settings.app_version,
            environment=settings.app_env.value,
            pid=os.getpid(),
        )
    )

    # Auto-register all active workspaces with the watcher service.
    # Uses a short-lived session — independent of request sessions.
    try:
        from neuronvault.infrastructure.database.engine import get_session
        from neuronvault.infrastructure.database.repositories.workspace import (
            WorkspaceRepository,
        )
        async with get_session() as session:
            repo = WorkspaceRepository(session)
            active_workspaces = await repo.list_all(limit=1000)

        registered = 0
        for workspace in active_workspaces:
            if workspace.is_active:
                await container.watcher_service.start_workspace(workspace)
                registered += 1

        logger.info(
            "watcher.auto_registered",
            total=len(active_workspaces),
            watching=registered,
        )
    except Exception as exc:
        # Watcher registration failure must not block startup
        logger.error(
            "watcher.auto_register_failed",
            error=str(exc),
            exc_info=True,
        )

    logger.info(
        "app.started",
        name=settings.app_name,
        version=settings.app_version,
        host=settings.app_host,
        port=settings.app_port,
        docs=f"http://{settings.app_host}:{settings.app_port}/docs",
    )

    # ── Sidecar mode: echo PORT to stdout so Tauri knows where to connect ────
    # desktop_server.py also does this, but doing it again here ensures the
    # port is correct even if uvicorn rebinds to a different port.
    import os as _os
    if _os.environ.get("NEURONVAULT_DESKTOP") == "1":
        _port = settings.app_port
        import sys as _sys
        _sys.stdout.write(f"PORT={_port}\n")
        _sys.stdout.flush()

    # ── Hand control to FastAPI ───────────────────────────────────────────────
    yield

    # ── Shutdown ──────────────────────────────────────────────────────────────
    logger.info("app.shutting_down")
    await container.shutdown()
    logger.info("app.stopped")


# ── App factory ───────────────────────────────────────────────────────────────


def create_app() -> FastAPI:
    """Create and configure the FastAPI application.

    Call once at module level for Uvicorn, or in tests to create isolated
    instances.
    """
    settings = get_settings()

    app = FastAPI(
        title=APP_NAME,
        version=APP_VERSION,
        description=(
            "AI-powered File Organization & Workspace Intelligence Platform. "
            "Local-first, semantic, agent-ready."
        ),
        docs_url="/docs" if settings.is_development else None,
        redoc_url="/redoc" if settings.is_development else None,
        openapi_url="/openapi.json" if settings.is_development else None,
        lifespan=lifespan,
    )

    # ── Middleware (order: outermost first) ───────────────────────────────────
    app.add_middleware(GZipMiddleware, minimum_size=1000)
    app.add_middleware(AccessLogMiddleware)
    app.add_middleware(CorrelationIDMiddleware)
    app.add_middleware(
        CORSMiddleware,
        allow_origins=settings.api.cors_origins,
        allow_credentials=settings.api.cors_allow_credentials,
        allow_methods=["*"],
        allow_headers=["*"],
        expose_headers=["X-Correlation-ID"],
    )

    # ── Exception handlers ────────────────────────────────────────────────────
    app.add_exception_handler(NeuronVaultError, neuronvault_exception_handler)  # type: ignore[arg-type]
    app.add_exception_handler(Exception, unhandled_exception_handler)

    # ── REST routers ──────────────────────────────────────────────────────────
    app.include_router(system_router, prefix=API_V1_PREFIX)
    app.include_router(workspaces_router, prefix=API_V1_PREFIX)
    app.include_router(file_nodes_router, prefix=API_V1_PREFIX)
    app.include_router(file_scan_router, prefix=API_V1_PREFIX)
    app.include_router(search_router, prefix=API_V1_PREFIX)
    app.include_router(intelligence_router, prefix=API_V1_PREFIX)
    app.include_router(rename_workflows_router, prefix=API_V1_PREFIX)
    app.include_router(organization_router, prefix=API_V1_PREFIX)
    app.include_router(chat_router, prefix=API_V1_PREFIX)
    app.include_router(memory_router, prefix=API_V1_PREFIX)
    app.include_router(agent_router, prefix=API_V1_PREFIX)
    app.include_router(scheduler_router, prefix=API_V1_PREFIX)
    app.include_router(settings_router, prefix=API_V1_PREFIX)
    app.include_router(onboarding_router, prefix=API_V1_PREFIX)


    # ── WebSocket routes ──────────────────────────────────────────────────────
    @app.websocket(WEBSOCKET_EVENTS_PATH)
    async def ws_events(websocket: WebSocket) -> None:
        manager: WebSocketConnectionManager = app.state.ws_manager
        await events_websocket(websocket, manager)

    # ── Static frontend (production only) ─────────────────────────────────────
    # In development, Vite dev server on :5173 serves the UI.
    # In production (after `npm run build`), FastAPI serves ui/dist/.
    try:
        from fastapi.staticfiles import StaticFiles as _StaticFiles
        from pathlib import Path as _Path
        _ui_dist = _Path(__file__).parents[3] / "ui" / "dist"
        if _ui_dist.exists():
            app.mount("/", _StaticFiles(directory=str(_ui_dist), html=True), name="ui")
    except Exception:
        pass  # Never block startup over missing frontend build

    return app


# ── Module-level app instance (for Uvicorn) ───────────────────────────────────
app = create_app()

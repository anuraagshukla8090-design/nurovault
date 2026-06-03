"""
NeuronVault — System API Router (v1)
=======================================
Health, readiness, metrics, and system information endpoints.

All endpoints are read-only and diagnostic — no mutations allowed here.
"""

from __future__ import annotations

import os
import platform
import time
from typing import Any

from fastapi import APIRouter, Depends, Request

from neuronvault.api.dependencies import get_metrics
from neuronvault.core.config import get_settings
from neuronvault.infrastructure.observability.metrics import MetricsRegistry

router = APIRouter(prefix="/system", tags=["system"])

# Track startup time for uptime calculation
_START_TIME = time.time()


@router.get("/health", summary="Health check + diagnostics")
async def health_check(request: Request) -> dict[str, Any]:
    """Liveness + diagnostic probe.

    Returns 200 if the server is running.
    Also includes rich diagnostic fields for the Settings > Diagnostics tab.
    """
    import sys
    settings = get_settings()
    uptime = round(time.time() - _START_TIME, 2)

    # Database connectivity check
    db_status = "ok"
    try:
        from neuronvault.infrastructure.database.engine import get_engine
        engine = get_engine()
        async with engine.connect() as conn:
            await conn.execute(__import__("sqlalchemy").text("SELECT 1"))
    except Exception as exc:
        db_status = f"error: {str(exc)[:80]}"

    # Watcher active workspace count (non-fatal)
    watcher_count = 0
    try:
        container = request.app.state.container
        if hasattr(container, "watcher_service"):
            watcher_count = len(getattr(container.watcher_service, "_watches", {}))
    except Exception:
        pass

    # Scheduler active job count (non-fatal)
    scheduler_jobs = 0
    try:
        container = request.app.state.container
        if hasattr(container, "agent_scheduler"):
            scheduler_jobs = len(getattr(container.agent_scheduler, "_jobs", {}))
    except Exception:
        pass

    # Desktop/sidecar mode
    is_desktop = os.environ.get("NEURONVAULT_DESKTOP") == "1"
    data_dir = os.environ.get("NEURONVAULT_DATA_DIR", "")

    # DB path display
    db_url = settings.database.url
    db_path_display = db_url.split("///", 1)[-1] if ":///" in db_url else db_url

    overall = "healthy" if db_status == "ok" else "degraded"

    return {
        "status": overall,
        "app": settings.app_name,
        "version": settings.app_version,
        "environment": settings.app_env.value,
        "uptime_seconds": uptime,
        "python_version": sys.version.split()[0],
        "platform": platform.system(),
        "db_status": db_status,
        "db_path": db_path_display,
        "watcher_active_workspaces": watcher_count,
        "scheduler_active_jobs": scheduler_jobs,
        "desktop_mode": is_desktop,
        "data_dir": data_dir,
        "llm_provider": settings.llm.provider.value,
        "embedding_provider": settings.embedding.provider.value,
    }


@router.get("/ready", summary="Readiness probe")
async def readiness_check(request: Request) -> dict[str, Any]:
    """Readiness probe — checks that critical services are initialised."""
    from neuronvault.infrastructure.database.engine import get_engine
    checks: dict[str, str] = {}

    # Database connectivity
    try:
        engine = get_engine()
        async with engine.connect() as conn:
            await conn.execute(__import__("sqlalchemy").text("SELECT 1"))
        checks["database"] = "ok"
    except Exception as exc:
        checks["database"] = f"error: {exc}"

    all_ok = all(v == "ok" for v in checks.values())
    status_code = 200 if all_ok else 503

    return {
        "status": "ready" if all_ok else "not_ready",
        "checks": checks,
    }


@router.get("/info", summary="System information")
async def system_info() -> dict[str, Any]:
    """Runtime system information."""
    settings = get_settings()
    return {
        "app": settings.app_name,
        "version": settings.app_version,
        "environment": settings.app_env.value,
        "python_version": platform.python_version(),
        "platform": platform.system(),
        "pid": os.getpid(),
        "database_backend": "sqlite" if settings.database.is_sqlite else "postgresql",
        "vector_store_backend": settings.vector_store.backend.value,
        "queue_backend": settings.queue.backend.value,
    }


@router.get("/metrics", summary="Application metrics")
async def get_metrics_snapshot(
    metrics: MetricsRegistry = Depends(get_metrics),
) -> dict[str, Any]:
    """Snapshot of all registered application metrics."""
    return metrics.snapshot()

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


@router.get("/health", summary="Health check")
async def health_check(request: Request) -> dict[str, Any]:
    """Basic liveness probe — returns 200 if the server is running."""
    settings = get_settings()
    return {
        "status": "healthy",
        "app": settings.app_name,
        "version": settings.app_version,
        "environment": settings.app_env.value,
        "uptime_seconds": round(time.time() - _START_TIME, 2),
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

"""
NeuronVault — API Middleware
==============================
Request lifecycle middleware:
1. Correlation ID injection — every request gets a traceable ID.
2. Structured access logging — request/response logged as structured events.
3. Exception handler — NeuronVaultError → consistent JSON response.
"""

from __future__ import annotations

import time
import uuid
from typing import Any

from fastapi import Request, Response
from fastapi.responses import JSONResponse
from starlette.middleware.base import BaseHTTPMiddleware

from neuronvault.core.constants import TRACE_HEADER_NAME
from neuronvault.core.exceptions import NeuronVaultError
from neuronvault.core.logging import bind_correlation_id, get_logger

logger = get_logger(__name__)


class CorrelationIDMiddleware(BaseHTTPMiddleware):
    """Inject a correlation ID into every request.

    Reads X-Correlation-ID from the request header if provided by the client
    (e.g. a frontend SDK), otherwise generates a new UUIDv4.
    Propagates the ID in the response header.
    """

    async def dispatch(self, request: Request, call_next: Any) -> Response:
        incoming_cid = request.headers.get(TRACE_HEADER_NAME)
        cid = bind_correlation_id(incoming_cid)
        response: Response = await call_next(request)
        response.headers[TRACE_HEADER_NAME] = cid
        return response


class AccessLogMiddleware(BaseHTTPMiddleware):
    """Structured HTTP access logging."""

    async def dispatch(self, request: Request, call_next: Any) -> Response:
        start = time.monotonic()
        response: Response = await call_next(request)
        duration_ms = (time.monotonic() - start) * 1000

        # Skip logging for health/metrics probes to reduce noise
        if request.url.path not in {"/api/v1/system/health", "/api/v1/system/ready"}:
            logger.info(
                "http.request",
                method=request.method,
                path=request.url.path,
                status_code=response.status_code,
                duration_ms=round(duration_ms, 2),
                client=request.client.host if request.client else "unknown",
            )
        return response


async def neuronvault_exception_handler(
    request: Request, exc: NeuronVaultError
) -> JSONResponse:
    """Convert all NeuronVaultError subclasses to structured JSON responses."""
    logger.warning(
        "http.domain_exception",
        code=exc.code,
        message=exc.message,
        path=request.url.path,
        method=request.method,
    )
    return JSONResponse(
        status_code=exc.http_status,
        content=exc.to_dict(),
    )


async def unhandled_exception_handler(
    request: Request, exc: Exception
) -> JSONResponse:
    """Catch-all for unexpected exceptions — never expose stack traces."""
    logger.error(
        "http.unhandled_exception",
        path=request.url.path,
        method=request.method,
        error=str(exc),
        exc_info=True,
    )
    return JSONResponse(
        status_code=500,
        content={
            "error": {
                "code": "INTERNAL_ERROR",
                "message": "An unexpected error occurred.",
                "details": {},
            }
        },
    )

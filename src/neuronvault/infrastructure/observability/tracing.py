"""
NeuronVault — Distributed Tracing / Correlation Manager
=========================================================
Provides span tracking and correlation ID management for request tracing.

Designed to be OpenTelemetry-compatible in shape — spans can be forwarded
to an OTEL collector when needed without restructuring calling code.
"""

from __future__ import annotations

import time
import uuid
from contextlib import asynccontextmanager
from dataclasses import dataclass, field
from typing import Any

from neuronvault.core.logging import bind_correlation_id, get_correlation_id, get_logger

logger = get_logger(__name__)


@dataclass
class Span:
    """A single unit of traced work."""
    name: str
    trace_id: str
    span_id: str = field(default_factory=lambda: str(uuid.uuid4())[:8])
    parent_span_id: str | None = None
    start_time: float = field(default_factory=time.monotonic)
    end_time: float | None = None
    attributes: dict[str, Any] = field(default_factory=dict)
    status: str = "ok"    # "ok" | "error"
    error: str | None = None

    @property
    def duration_ms(self) -> float | None:
        if self.end_time is None:
            return None
        return (self.end_time - self.start_time) * 1000

    def set_attribute(self, key: str, value: Any) -> None:
        self.attributes[key] = value

    def set_error(self, error: str) -> None:
        self.status = "error"
        self.error = error
        self.end_time = time.monotonic()

    def finish(self) -> None:
        self.end_time = time.monotonic()

    def to_dict(self) -> dict[str, Any]:
        return {
            "name": self.name,
            "trace_id": self.trace_id,
            "span_id": self.span_id,
            "parent_span_id": self.parent_span_id,
            "duration_ms": round(self.duration_ms or 0, 2),
            "status": self.status,
            "attributes": self.attributes,
            "error": self.error,
        }


class TracingManager:
    """Manages trace/span lifecycle.

    In development: logs spans to structured logger.
    Future: forward spans to OpenTelemetry collector.
    """

    def __init__(self, *, enabled: bool = True) -> None:
        self._enabled = enabled

    def start_span(
        self,
        name: str,
        *,
        parent_span_id: str | None = None,
        attributes: dict[str, Any] | None = None,
    ) -> Span:
        """Create and return a new span."""
        trace_id = get_correlation_id() or str(uuid.uuid4())
        span = Span(
            name=name,
            trace_id=trace_id,
            parent_span_id=parent_span_id,
            attributes=attributes or {},
        )
        return span

    def finish_span(self, span: Span) -> None:
        """Finish a span and emit it to the configured backend."""
        span.finish()
        if self._enabled:
            logger.debug(
                "trace.span",
                **span.to_dict(),
            )

    @asynccontextmanager
    async def trace(
        self,
        name: str,
        *,
        attributes: dict[str, Any] | None = None,
    ):
        """Async context manager for automatic span lifecycle.

        Usage:
            async with tracing.trace("db.query", attributes={"table": "files"}):
                result = await session.execute(...)
        """
        span = self.start_span(name, attributes=attributes)
        try:
            yield span
            self.finish_span(span)
        except Exception as exc:
            span.set_error(str(exc))
            if self._enabled:
                logger.debug("trace.span", **span.to_dict())
            raise

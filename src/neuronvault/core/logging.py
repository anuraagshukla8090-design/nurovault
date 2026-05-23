"""
NeuronVault — Structured Logging
==================================
Production-grade async-compatible structured logging via structlog.

Design decisions:
- structlog over stdlib logging: returns structured dicts (JSON in prod,
  pretty-printed in dev) without manual formatting.
- Correlation ID propagation: every log entry can carry a correlation ID
  bound at request/event dispatch time, enabling full trace reconstruction
  from logs alone.
- Context vars: async-safe context propagation via contextvars — no thread-
  locals, no global state, no async leakage.
- Two output modes:
    • console (development): coloured, human-readable, timestamp + level
    • json (production/staging): one JSON object per line, machine-parseable

Usage:
    from neuronvault.core.logging import get_logger, bind_correlation_id
    logger = get_logger(__name__)
    logger.info("file.indexed", file_id=str(file_id), duration_ms=42)
"""

from __future__ import annotations

import logging
import sys
import uuid
from contextvars import ContextVar
from typing import Any

import structlog
from structlog.types import EventDict, WrappedLogger

from neuronvault.core.config import LogFormat, get_settings

# ── Correlation ID context var ────────────────────────────────────────────────
# Async-safe: each coroutine carries its own contextvar copy.
_correlation_id_var: ContextVar[str] = ContextVar(
    "correlation_id", default=""
)


def get_correlation_id() -> str:
    """Return the current correlation ID, or empty string if unset."""
    return _correlation_id_var.get()


def bind_correlation_id(correlation_id: str | None = None) -> str:
    """Bind a correlation ID to the current async context.

    Generates a new UUIDv4 if none is provided.  Returns the ID that was set
    so callers can propagate it to downstream requests.
    """
    cid = correlation_id or str(uuid.uuid4())
    _correlation_id_var.set(cid)
    return cid


def reset_correlation_id() -> None:
    """Clear the correlation ID (useful in tests)."""
    _correlation_id_var.set("")


# ── Structlog processors ──────────────────────────────────────────────────────


def _add_correlation_id(
    _logger: WrappedLogger, _method: str, event_dict: EventDict
) -> EventDict:
    """Inject the current async-context correlation ID into every log entry."""
    cid = get_correlation_id()
    if cid:
        event_dict["correlation_id"] = cid
    return event_dict


def _add_app_context(
    _logger: WrappedLogger, _method: str, event_dict: EventDict
) -> EventDict:
    """Inject static app-level context into every log entry."""
    settings = get_settings()
    event_dict.setdefault("app", settings.app_name)
    event_dict.setdefault("env", settings.app_env.value)
    return event_dict


# ── Initialisation ────────────────────────────────────────────────────────────


def _build_shared_processors() -> list[Any]:
    """Processors applied regardless of output format."""
    return [
        structlog.contextvars.merge_contextvars,
        _add_correlation_id,
        _add_app_context,
        structlog.stdlib.add_log_level,
        structlog.stdlib.add_logger_name,
        structlog.processors.TimeStamper(fmt="iso", utc=True),
        structlog.processors.StackInfoRenderer(),
        structlog.processors.format_exc_info,
    ]


def configure_logging() -> None:
    """Bootstrap the global logging configuration.

    Must be called once at application startup (inside ``lifespan``), before
    any module imports a logger.

    - In development: rich coloured console output.
    - In production: JSON lines for log aggregators (Loki, CloudWatch, etc.).
    """
    settings = get_settings()
    log_level_name = settings.app_log_level.value
    log_level = getattr(logging, log_level_name, logging.INFO)
    fmt = settings.effective_log_format

    shared_processors = _build_shared_processors()

    if fmt == LogFormat.JSON:
        # One JSON object per line — machine-parseable.
        renderer: Any = structlog.processors.JSONRenderer()
    else:
        # Human-readable coloured output.
        renderer = structlog.dev.ConsoleRenderer(colors=True)

    structlog.configure(
        processors=[
            *shared_processors,
            structlog.stdlib.ProcessorFormatter.wrap_for_formatter,
        ],
        logger_factory=structlog.stdlib.LoggerFactory(),
        wrapper_class=structlog.stdlib.BoundLogger,
        cache_logger_on_first_use=True,
    )

    formatter = structlog.stdlib.ProcessorFormatter(
        foreign_pre_chain=shared_processors,
        processors=[
            structlog.stdlib.ProcessorFormatter.remove_processors_meta,
            renderer,
        ],
    )

    handler = logging.StreamHandler(sys.stdout)
    handler.setFormatter(formatter)

    root_logger = logging.getLogger()
    root_logger.handlers.clear()
    root_logger.addHandler(handler)
    root_logger.setLevel(log_level)

    # Silence noisy third-party loggers in production.
    if not settings.is_development:
        for noisy in ("uvicorn.access", "sqlalchemy.engine", "watchfiles"):
            logging.getLogger(noisy).setLevel(logging.WARNING)

    get_logger(__name__).info(
        "logging.configured",
        level=log_level_name,
        format=fmt.value,
        env=settings.app_env.value,
    )


def get_logger(name: str) -> structlog.stdlib.BoundLogger:
    """Return a structlog bound logger for the given module name.

    Usage:
        logger = get_logger(__name__)
        logger.info("event.name", key="value")
    """
    return structlog.get_logger(name)  # type: ignore[return-value]

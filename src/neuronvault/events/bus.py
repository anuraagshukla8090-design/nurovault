"""
NeuronVault — Async Event Bus
================================
In-process, asyncio-native pub/sub event bus.

Design decisions:
- Topic-based routing: subscribers register for exact topic strings or
  wildcard prefixes ("file.*" catches all file events).
- Fire-and-forget dispatch: emit() schedules handlers as asyncio Tasks,
  so the publisher never blocks waiting for handlers.
- Isolation: a handler exception never affects other handlers or the publisher.
- Correlation ID propagation: the current context var is copied into each
  handler's task so log entries remain correlated.
- Middleware: pluggable chain for logging, retry, metrics, tracing.
- Backpressure: optional max-pending counter with configurable overflow policy.

Future evolution:
  Swap the in-memory dict for a Redis pub/sub adapter behind the same
  IEventBus interface without changing any event publisher or subscriber.
"""

from __future__ import annotations

import asyncio
from collections import defaultdict
from collections.abc import Awaitable, Callable
from typing import Any

from neuronvault.core.constants import EVENT_BUS_HANDLER_TIMEOUT, EVENT_BUS_MAX_PENDING
from neuronvault.core.logging import get_correlation_id, get_logger
from neuronvault.domain.events.base import DomainEvent

logger = get_logger(__name__)

# Handler type: receives a DomainEvent, returns None (optionally awaitable)
EventHandler = Callable[[DomainEvent], Awaitable[None] | None]

# Middleware type: wraps a handler invocation
EventMiddleware = Callable[[DomainEvent, EventHandler], Awaitable[None]]


# ── Middleware implementations ─────────────────────────────────────────────────


async def _logging_middleware(event: DomainEvent, handler: EventHandler) -> None:
    """Log every handler invocation with timing."""
    import time
    start = time.monotonic()
    handler_name = getattr(handler, "__name__", repr(handler))
    try:
        result = handler(event)
        if asyncio.iscoroutine(result):
            await result
        elapsed_ms = (time.monotonic() - start) * 1000
        logger.debug(
            "event_bus.handler.completed",
            topic=event.event_topic,
            handler=handler_name,
            event_id=event.event_id,
            elapsed_ms=round(elapsed_ms, 2),
        )
    except Exception as exc:
        elapsed_ms = (time.monotonic() - start) * 1000
        logger.error(
            "event_bus.handler.failed",
            topic=event.event_topic,
            handler=handler_name,
            event_id=event.event_id,
            elapsed_ms=round(elapsed_ms, 2),
            error=str(exc),
            exc_info=True,
        )
        raise


# ── Event Bus ─────────────────────────────────────────────────────────────────


class EventBus:
    """Async in-process event bus with topic-based routing.

    Lifecycle: instantiated by the DI container at startup; closed at shutdown.

    Usage:
        bus = EventBus()
        bus.subscribe("file.created", my_async_handler)
        await bus.emit(FileCreated(file_id=..., ...))
    """

    def __init__(
        self,
        *,
        max_pending: int = EVENT_BUS_MAX_PENDING,
        handler_timeout: float = EVENT_BUS_HANDLER_TIMEOUT,
        middleware: list[EventMiddleware] | None = None,
    ) -> None:
        # topic → list of handlers
        self._handlers: dict[str, list[EventHandler]] = defaultdict(list)
        # Wildcard prefix subscriptions (e.g. "file.*")
        self._wildcard_handlers: dict[str, list[EventHandler]] = defaultdict(list)
        self._max_pending = max_pending
        self._handler_timeout = handler_timeout
        self._pending: int = 0
        self._middleware: list[EventMiddleware] = middleware or [_logging_middleware]
        self._closed = False

    def subscribe(self, topic: str, handler: EventHandler) -> None:
        """Register a handler for a topic (exact or wildcard prefix).

        Wildcard topics end with ".*", e.g. "file.*" matches all file events.
        """
        if topic.endswith(".*"):
            prefix = topic[:-2]
            self._wildcard_handlers[prefix].append(handler)
            logger.debug("event_bus.subscribed_wildcard", prefix=prefix, handler=repr(handler))
        else:
            self._handlers[topic].append(handler)
            logger.debug("event_bus.subscribed", topic=topic, handler=repr(handler))

    def unsubscribe(self, topic: str, handler: EventHandler) -> None:
        """Remove a specific handler from a topic."""
        if topic.endswith(".*"):
            prefix = topic[:-2]
            self._wildcard_handlers[prefix].remove(handler)
        else:
            if handler in self._handlers[topic]:
                self._handlers[topic].remove(handler)

    async def emit(self, event: DomainEvent) -> None:
        """Emit an event to all registered handlers.

        Handlers run as independent asyncio Tasks — the caller returns
        immediately without waiting.  Each handler is isolated: a failure
        in one never blocks another.
        """
        if self._closed:
            logger.warning("event_bus.emit_after_close", topic=event.event_topic)
            return

        if self._pending >= self._max_pending:
            logger.error(
                "event_bus.backpressure",
                pending=self._pending,
                max=self._max_pending,
                topic=event.event_topic,
            )
            return

        handlers = self._resolve_handlers(event.event_topic)
        if not handlers:
            logger.debug("event_bus.no_handlers", topic=event.event_topic)
            return

        logger.debug(
            "event_bus.emitting",
            topic=event.event_topic,
            event_id=event.event_id,
            handler_count=len(handlers),
        )

        # Capture correlation ID at emit time for propagation into tasks
        cid = get_correlation_id()

        for handler in handlers:
            self._pending += 1
            asyncio.create_task(
                self._dispatch_with_timeout(event, handler, cid),
                name=f"event-{event.event_topic}-{event.event_id[:8]}",
            )

    async def emit_and_wait(self, event: DomainEvent) -> None:
        """Emit and await all handlers sequentially.

        Use only for critical events where you must know all handlers have
        completed before continuing (e.g. shutdown).
        """
        handlers = self._resolve_handlers(event.event_topic)
        cid = get_correlation_id()
        for handler in handlers:
            await self._run_through_middleware(event, handler)

    async def _dispatch_with_timeout(
        self, event: DomainEvent, handler: EventHandler, cid: str
    ) -> None:
        """Wrap a single handler dispatch with timeout and pending tracking."""
        from neuronvault.core.logging import _correlation_id_var
        # Propagate correlation ID into this task's context
        token = _correlation_id_var.set(cid)
        try:
            async with asyncio.timeout(self._handler_timeout):
                await self._run_through_middleware(event, handler)
        except TimeoutError:
            logger.error(
                "event_bus.handler.timeout",
                topic=event.event_topic,
                handler=repr(handler),
                timeout=self._handler_timeout,
            )
        except Exception:
            # Already logged by middleware; prevent task exception propagation
            pass
        finally:
            self._pending -= 1
            _correlation_id_var.reset(token)

    async def _run_through_middleware(
        self, event: DomainEvent, handler: EventHandler
    ) -> None:
        """Pass the handler through the middleware chain."""
        if not self._middleware:
            result = handler(event)
            if asyncio.iscoroutine(result):
                await result
            return

        # Build a composed chain
        async def composed(evt: DomainEvent, h: EventHandler) -> None:
            result = h(evt)
            if asyncio.iscoroutine(result):
                await result

        chain = composed
        for mw in reversed(self._middleware):
            _mw = mw
            _inner = chain

            async def next_chain(evt: DomainEvent, h: EventHandler, mw=_mw, inner=_inner) -> None:
                await mw(evt, lambda e: inner(e, h))

            chain = next_chain

        await chain(event, handler)

    def _resolve_handlers(self, topic: str) -> list[EventHandler]:
        """Collect all handlers matching the topic (exact + wildcard)."""
        exact = list(self._handlers.get(topic, []))
        wildcards: list[EventHandler] = []
        for prefix, handlers in self._wildcard_handlers.items():
            if topic.startswith(prefix):
                wildcards.extend(handlers)
        return exact + wildcards

    async def close(self) -> None:
        """Mark bus as closed; log pending count."""
        self._closed = True
        if self._pending > 0:
            logger.warning("event_bus.closing_with_pending", pending=self._pending)
        logger.info("event_bus.closed")

    @property
    def pending_count(self) -> int:
        return self._pending

    def handler_count(self, topic: str) -> int:
        return len(self._handlers.get(topic, []))

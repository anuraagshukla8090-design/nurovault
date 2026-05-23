"""
NeuronVault — Indexing Background Worker
==========================================
Application-scoped background task that drains an asyncio.Queue of
file_ids and processes each through IndexFileUseCase.

Architecture:
- ``IndexingWorker`` is a singleton managed by the Container.
- It subscribes to ``file.discovered`` and ``file.modified`` on the EventBus.
- Each event handler enqueues the file_id (fire-and-forget, non-blocking).
- A single long-running asyncio.Task drains the queue with configurable
  concurrency (default: 4 parallel index operations).
- Duplicate file_ids within the queue are deduplicated by the
  ``IndexFileUseCase`` hash-check (idempotent by design).

Concurrency model:
- A ``asyncio.Semaphore(max_concurrent)`` limits parallel DB + disk I/O.
- Each queued item spawns a task bounded by the semaphore.
- This avoids thundering-herd when a large directory is discovered at once.

Graceful shutdown:
- ``stop()`` signals the drain loop to finish the current batch then exit.
- ``await worker.join()`` waits for the queue to drain before returning.
"""

from __future__ import annotations

import asyncio
from contextlib import suppress
from typing import TYPE_CHECKING

from neuronvault.core.logging import get_logger
from neuronvault.infrastructure.database.engine import get_session
from neuronvault.infrastructure.database.repositories.file_node import (
    FileNodeRepository,
)
from neuronvault.infrastructure.parsers.registry import ParserRegistry

if TYPE_CHECKING:
    from neuronvault.domain.events.base import DomainEvent
    from neuronvault.events.bus import EventBus

logger = get_logger(__name__)

# Default queue and concurrency limits
_DEFAULT_QUEUE_SIZE: int = 10_000
_DEFAULT_MAX_CONCURRENT: int = 4


class IndexingWorker:
    """Background worker that indexes files queued by filesystem events.

    Lifecycle (managed by Container):
        worker = IndexingWorker(event_bus, parser_registry)
        worker.start()          # starts drain loop + subscribes to events
        # ... application runs ...
        await worker.stop()     # signals stop, drains remaining queue
    """

    def __init__(
        self,
        event_bus: EventBus,
        parser_registry: ParserRegistry,
        *,
        max_queue_size: int = _DEFAULT_QUEUE_SIZE,
        max_concurrent: int = _DEFAULT_MAX_CONCURRENT,
    ) -> None:
        self._bus = event_bus
        self._parsers = parser_registry
        self._queue: asyncio.Queue[str] = asyncio.Queue(maxsize=max_queue_size)
        self._semaphore = asyncio.Semaphore(max_concurrent)
        self._stop_event = asyncio.Event()
        self._idle_event = asyncio.Event()
        self._idle_event.set()
        self._task: asyncio.Task[None] | None = None
        self._active_tasks: set[asyncio.Task[None]] = set()
        self._queued_file_ids: set[str] = set()
        self._active_file_ids: set[str] = set()
        self._rerun_file_ids: set[str] = set()
        self._processed_count = 0
        self._failed_count = 0

    # ── Public interface ──────────────────────────────────────────────────────

    def start(self) -> None:
        """Start the drain loop and subscribe to file events."""
        self._task = asyncio.create_task(
            self._drain_loop(), name="indexing-worker"
        )
        self._subscribe_to_events()
        logger.info("indexing_worker.started")

    async def stop(self) -> None:
        """Signal the worker to stop and wait for the queue to drain."""
        logger.info(
            "indexing_worker.stopping",
            queued=self._queue.qsize(),
            active=len(self._active_tasks),
        )
        self._stop_event.set()

        if self._task is not None:
            try:
                await asyncio.wait_for(self._task, timeout=30.0)
            except (TimeoutError, asyncio.CancelledError):
                self._task.cancel()
                logger.warning("indexing_worker.drain_timeout")

        # Cancel any remaining active index tasks
        if self._active_tasks:
            for t in list(self._active_tasks):
                t.cancel()

        logger.info("indexing_worker.stopped")

    def enqueue(self, file_id: str) -> bool:
        """Enqueue a file_id for indexing.

        Returns True if enqueued, False if queue is full.
        Non-blocking — safe to call from event handlers.
        """
        if file_id in self._queued_file_ids:
            return True

        if file_id in self._active_file_ids:
            self._rerun_file_ids.add(file_id)
            self._idle_event.clear()
            return True

        try:
            self._queue.put_nowait(file_id)
            self._queued_file_ids.add(file_id)
            self._idle_event.clear()
            return True
        except asyncio.QueueFull:
            logger.warning(
                "indexing_worker.queue_full",
                file_id=file_id,
                queue_size=self._queue.qsize(),
            )
            return False

    @property
    def queue_size(self) -> int:
        return self._queue.qsize()

    @property
    def active_count(self) -> int:
        return len(self._active_file_ids)

    @property
    def processed_count(self) -> int:
        return self._processed_count

    @property
    def failed_count(self) -> int:
        return self._failed_count

    @property
    def is_running(self) -> bool:
        return self._task is not None and not self._task.done()

    def snapshot(self) -> dict[str, int | bool]:
        """Return worker status for diagnostics and UI polling."""
        return {
            "running": self.is_running,
            "queued": self.queue_size,
            "active": self.active_count,
            "processed": self._processed_count,
            "failed": self._failed_count,
        }

    async def wait_until_idle(self, timeout: float = 30.0) -> bool:
        """Wait until the queue is empty and no indexing tasks are active."""
        loop = asyncio.get_running_loop()
        deadline = loop.time() + timeout
        while not self._is_idle:
            if loop.time() >= deadline:
                return False
            await asyncio.sleep(0.05)
        return True

    # ── Event subscription ────────────────────────────────────────────────────

    def _subscribe_to_events(self) -> None:
        """Wire event bus → enqueue for file.discovered and file.modified."""
        self._bus.subscribe("file.discovered", self._on_file_event)
        self._bus.subscribe("file.modified", self._on_file_event)
        logger.debug("indexing_worker.subscribed_to_events")

    async def _on_file_event(self, event: DomainEvent) -> None:
        """Event handler — extract file_id and enqueue."""
        file_id = getattr(event, "file_id", None)
        if file_id is None:
            return
        # Skip directories — IndexFileUseCase will short-circuit anyway,
        # but this saves a round-trip through the queue.
        is_directory = getattr(event, "is_directory", False)
        if is_directory:
            return
        self.enqueue(file_id)
        logger.debug(
            "indexing_worker.enqueued",
            file_id=file_id,
            topic=event.event_topic,
        )

    # ── Drain loop ────────────────────────────────────────────────────────────

    async def _drain_loop(self) -> None:
        """Main background loop — drain the queue until stopped."""
        while not self._stop_event.is_set():
            try:
                # Wait for an item with a timeout so we check stop_event
                file_id = await asyncio.wait_for(
                    self._queue.get(), timeout=1.0
                )
            except TimeoutError:
                continue
            except asyncio.CancelledError:
                break

            self._queued_file_ids.discard(file_id)
            self._spawn_index_task(file_id, name=f"index-{file_id[:8]}")

        # Drain remaining items after stop signal
        remaining = []
        while not self._queue.empty():
            try:
                remaining.append(self._queue.get_nowait())
            except asyncio.QueueEmpty:
                break

        if remaining:
            logger.info(
                "indexing_worker.draining_remaining",
                count=len(remaining),
            )
            for fid in remaining:
                self._queued_file_ids.discard(fid)
            tasks = [
                self._spawn_index_task(fid, name=f"index-drain-{fid[:8]}")
                for fid in remaining
            ]
            if tasks:
                await asyncio.gather(*tasks, return_exceptions=True)

        # Wait for all active tasks to complete
        if self._active_tasks:
            await asyncio.gather(*list(self._active_tasks), return_exceptions=True)

        self._update_idle_state()

    def _spawn_index_task(self, file_id: str, *, name: str) -> asyncio.Task[None]:
        """Create and track one bounded indexing task."""
        self._active_file_ids.add(file_id)
        self._idle_event.clear()
        task = asyncio.create_task(self._index_one(file_id), name=name)
        self._active_tasks.add(task)

        def _done(done_task: asyncio.Task[None]) -> None:
            self._on_index_task_done(file_id, done_task)

        task.add_done_callback(_done)
        return task

    def _on_index_task_done(self, file_id: str, task: asyncio.Task[None]) -> None:
        self._active_tasks.discard(task)
        self._active_file_ids.discard(file_id)

        if task.cancelled():
            logger.debug("indexing_worker.task_cancelled", file_id=file_id)
        elif task.exception() is not None:
            self._failed_count += 1
        else:
            self._processed_count += 1

        if file_id in self._rerun_file_ids and not self._stop_event.is_set():
            self._rerun_file_ids.discard(file_id)
            self.enqueue(file_id)

        self._update_idle_state()

    @property
    def _is_idle(self) -> bool:
        return (
            self._queue.empty()
            and not self._queued_file_ids
            and not self._active_file_ids
            and not self._rerun_file_ids
        )

    def _update_idle_state(self) -> None:
        if self._is_idle:
            self._idle_event.set()
        else:
            self._idle_event.clear()

    async def _index_one(self, file_id: str) -> None:
        """Index a single file — bounded by semaphore for concurrency control.

        Small initial sleep: gives the API session time to commit the FileNode
        before we open a separate indexing session to read it.
        SQLite with NullPool does not share connections, so a new connection
        opened immediately after emit may not see the newly committed row.
        """
        # Brief yield to allow the emitting session to commit
        await asyncio.sleep(0.05)

        async with self._semaphore:
            try:
                await self._run_index_use_case(file_id)
            except Exception as exc:
                logger.error(
                    "indexing_worker.task_failed",
                    file_id=file_id,
                    error=str(exc),
                    exc_info=True,
                )
                raise
            finally:
                with suppress(ValueError):
                    self._queue.task_done()

    async def _run_index_use_case(self, file_id: str) -> None:
        """Open a DB session and run IndexFileUseCase."""
        from neuronvault.application.use_cases.indexing_use_cases import IndexFileUseCase

        async with get_session() as session:
            repo = FileNodeRepository(session)
            use_case = IndexFileUseCase(
                file_repo=repo,
                parser_registry=self._parsers,
                event_bus=self._bus,
            )
            result = await use_case.execute(file_id)

        if result.skipped:
            logger.debug(
                "indexing_worker.skipped",
                file_id=file_id,
                reason=result.skip_reason,
            )
        else:
            from neuronvault.domain.events.file_events import FileIndexed
            await self._bus.emit(
                FileIndexed(
                    file_id=result.file_id,
                    workspace_id=result.workspace_id or "",
                    path=result.path or "",
                    size_bytes=result.size_bytes or 0,
                    content_hash=result.content_hash or "",
                )
            )
            logger.info(
                "indexing_worker.completed",
                file_id=file_id,
                size_bytes=result.size_bytes,
                mime_type=result.mime_type,
            )

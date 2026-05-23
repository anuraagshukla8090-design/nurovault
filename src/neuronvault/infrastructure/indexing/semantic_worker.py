"""
NeuronVault — Semantic Worker
================================
Listens for FileIndexed events and orchestrates semantic chunking and embedding.
"""

from __future__ import annotations

import asyncio
from contextlib import suppress
from typing import TYPE_CHECKING

from neuronvault.application.use_cases.semantic_indexing_use_cases import IndexChunksUseCase
from neuronvault.core.logging import get_logger
from neuronvault.domain.events.file_events import FileIndexed

if TYPE_CHECKING:
    from neuronvault.core.container import Container

logger = get_logger(__name__)


class SemanticWorker:
    """Background worker for semantic indexing (chunking + embedding)."""

    def __init__(self, container: Container, max_concurrency: int = 4) -> None:
        self._container = container
        self._bus = container.event_bus
        self._semaphore = asyncio.Semaphore(max_concurrency)
        self._queue: asyncio.Queue[FileIndexed] = asyncio.Queue()
        self._task: asyncio.Task[None] | None = None
        self._active_tasks: set[asyncio.Task[None]] = set()
        self._queued_file_ids: set[str] = set()
        self._active_file_ids: set[str] = set()
        self._rerun_events: dict[str, FileIndexed] = {}
        self._idle_event = asyncio.Event()
        self._idle_event.set()
        self._processed_count = 0
        self._failed_count = 0
        self._is_running = False

    def start(self) -> None:
        """Start the worker loop."""
        if self._is_running:
            return
        self._is_running = True
        
        # Subscribe to FileIndexed events
        self._bus.subscribe("file.indexed", self._on_file_indexed)  # type: ignore[arg-type]
        
        self._task = asyncio.create_task(self._process_queue())
        logger.info("semantic_worker.started", max_concurrency=self._semaphore._value)

    async def stop(self) -> None:
        """Gracefully stop the worker loop."""
        if not self._is_running:
            return

        # Unsubscribe
        self._bus.unsubscribe("file.indexed", self._on_file_indexed)  # type: ignore[arg-type]

        await self.wait_until_idle(timeout=30.0)
        self._is_running = False

        if self._task:
            self._task.cancel()
            with suppress(asyncio.CancelledError):
                await self._task
        for task in list(self._active_tasks):
            if not task.done():
                task.cancel()
        logger.info("semantic_worker.stopped")

    @property
    def queue_size(self) -> int:
        return self._queue.qsize()

    @property
    def active_count(self) -> int:
        return len(self._active_file_ids)

    def snapshot(self) -> dict[str, int | bool]:
        """Return semantic worker status for diagnostics and UI polling."""
        return {
            "running": self._is_running,
            "queued": self.queue_size,
            "active": self.active_count,
            "processed": self._processed_count,
            "failed": self._failed_count,
        }

    async def wait_until_idle(self, timeout: float = 30.0) -> bool:
        """Wait until queued and active semantic work has completed."""
        loop = asyncio.get_running_loop()
        deadline = loop.time() + timeout
        while not self._is_idle:
            if loop.time() >= deadline:
                return False
            await asyncio.sleep(0.05)
        return True

    async def _on_file_indexed(self, event: FileIndexed) -> None:
        """Callback when a file is successfully parsed and indexed."""
        if event.file_id in self._queued_file_ids:
            return
        if event.file_id in self._active_file_ids:
            self._rerun_events[event.file_id] = event
            self._idle_event.clear()
            return
        try:
            self._queue.put_nowait(event)
            self._queued_file_ids.add(event.file_id)
            self._idle_event.clear()
        except asyncio.QueueFull:
            logger.error("semantic_worker.queue_full", file_id=event.file_id)

    async def _process_queue(self) -> None:
        """Drain the queue continuously."""
        while self._is_running:
            try:
                event = await self._queue.get()
                self._queued_file_ids.discard(event.file_id)
                self._spawn_task(event)
            except asyncio.CancelledError:
                break
            except Exception as exc:
                logger.error("semantic_worker.queue_error", error=str(exc))

    def _spawn_task(self, event: FileIndexed) -> asyncio.Task[None]:
        self._active_file_ids.add(event.file_id)
        self._idle_event.clear()
        task = asyncio.create_task(self._process_one(event))
        self._active_tasks.add(task)

        def _done(done_task: asyncio.Task[None]) -> None:
            self._on_task_done(event, done_task)

        task.add_done_callback(_done)
        return task

    def _on_task_done(self, event: FileIndexed, task: asyncio.Task[None]) -> None:
        self._active_tasks.discard(task)
        self._active_file_ids.discard(event.file_id)

        if task.cancelled():
            logger.debug("semantic_worker.task_cancelled", file_id=event.file_id)
        elif task.exception() is not None:
            self._failed_count += 1
        else:
            self._processed_count += 1

        rerun = self._rerun_events.pop(event.file_id, None)
        if (
            rerun is not None
            and self._is_running
            and rerun.file_id not in self._queued_file_ids
        ):
            self._queue.put_nowait(rerun)
            self._queued_file_ids.add(rerun.file_id)

        self._update_idle_state()

    @property
    def _is_idle(self) -> bool:
        return (
            self._queue.empty()
            and not self._queued_file_ids
            and not self._active_file_ids
            and not self._rerun_events
        )

    def _update_idle_state(self) -> None:
        if self._is_idle:
            self._idle_event.set()
        else:
            self._idle_event.clear()

    async def _process_one(self, event: FileIndexed) -> None:
        """Process a single event with concurrency limits."""
        async with self._semaphore:
            logger.debug("semantic_worker.processing", file_id=event.file_id)
            try:
                from neuronvault.infrastructure.database.engine import get_session
                from neuronvault.infrastructure.database.repositories.file_node import (
                    FileNodeRepository,
                )
                
                # Resolve dependencies per request (using a new DB session)
                async with get_session() as session:
                    file_repo = FileNodeRepository(session)
                    search_repo = self._container.search_repository(session)
                    
                    use_case = IndexChunksUseCase(
                        file_repo=file_repo,
                        search_repo=search_repo,
                        vector_store=self._container.vector_store,
                        chunker=self._container.chunker,
                        embedding_provider=self._container.embedding_provider,
                    )
                    await use_case.execute(event.file_id)
                    from neuronvault.domain.events.file_events import FileEmbedded
                    await self._bus.emit(
                        FileEmbedded(
                            file_id=event.file_id,
                            workspace_id=event.workspace_id,
                            embedding_dimensions=self._container.embedding_provider.dimensions,
                        )
                    )
            except Exception as exc:
                logger.error(
                    "semantic_worker.task_failed",
                    file_id=event.file_id,
                    error=str(exc),
                    exc_info=True,
                )
                raise
            finally:
                self._queue.task_done()

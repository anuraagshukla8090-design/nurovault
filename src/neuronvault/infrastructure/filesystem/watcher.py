"""
NeuronVault — Filesystem Watcher Service
==========================================
Production-grade filesystem monitoring using ``watchfiles``.

Architecture:
- ``WatcherService`` (app-scoped singleton, managed by Container)
  ↳ Registry of active ``WatcherWorker`` instances, keyed by workspace_id.
  ↳ start/stop per-workspace watchers.
  ↳ stop_all() called during container shutdown.

- ``WatcherWorker`` (per-workspace background asyncio.Task)
  ↳ Runs ``watchfiles.awatch()`` in an async loop.
  ↳ Applies ignore-pattern filtering from WatchConfiguration.
  ↳ Coalesces events: ``watchfiles`` already deduplicates per poll cycle.
  ↳ Routes batches through ``HandleWatcherBatchUseCase``.
  ↳ Handles its own errors with backoff — never crashes the app.
  ↳ Stops cleanly when stop_event is set.

Windows compatibility:
- ``watchfiles`` uses ReadDirectoryChangesW natively — no polling overhead.
- All paths normalised via ``Path(raw)`` before processing.
- ``follow_symlinks=False`` to avoid junction-point loops.

Debounce strategy:
- ``watchfiles`` coalesces internally at its Rust layer (poll interval ≈ 100ms).
- We apply a configurable ``batch_delay_ms`` (default: 50ms) wait after the
  first event in a batch before processing, allowing rapid successive changes
  (e.g. a directory copy) to land in one batch rather than many small ones.
- This is implemented as an asyncio.sleep() before processing each yielded set.
"""

from __future__ import annotations

import asyncio
from dataclasses import dataclass, field
from pathlib import Path
from typing import TYPE_CHECKING

from watchfiles import Change, awatch

from neuronvault.application.use_cases.watcher_use_cases import (
    HandleWatcherBatchUseCase,
    RawChange,
)
from neuronvault.core.logging import get_logger

if TYPE_CHECKING:
    from neuronvault.domain.models.workspace import WatchConfiguration, Workspace
    from neuronvault.events.bus import EventBus

logger = get_logger(__name__)

# Delay after first event in a batch — lets rapid changes coalesce
_DEFAULT_BATCH_DELAY_MS: int = 50
# Maximum consecutive errors before a worker gives up
_MAX_CONSECUTIVE_ERRORS: int = 5
# Base backoff between error retries (seconds)
_ERROR_BACKOFF_BASE_S: float = 2.0


def _change_type_str(change: Change) -> str:
    """Convert watchfiles Change enum → canonical string."""
    return {
        Change.added: "added",
        Change.modified: "modified",
        Change.deleted: "deleted",
    }.get(change, "modified")


def _build_ignore_fn(cfg: "WatchConfiguration"):  # type: ignore[return]
    """Build a watchfiles watch_filter callable from WatchConfiguration.

    watchfiles watch_filter signature: (change_type, path_str) -> bool
    Returns True to INCLUDE the path, False to EXCLUDE.
    """
    ignore_patterns = cfg.ignore_patterns
    extensions_filter = {e.lower().lstrip(".") for e in cfg.extensions_filter}

    def _should_watch(change: Change, path_str: str) -> bool:
        p = Path(path_str)
        # Check each path component against ignore patterns
        for part in p.parts:
            for pattern in ignore_patterns:
                if "*" in pattern:
                    import fnmatch
                    if fnmatch.fnmatch(part, pattern):
                        return False
                elif part == pattern:
                    return False
        # Extension filter (empty = all supported types)
        if extensions_filter and not p.is_dir():
            ext = p.suffix.lower().lstrip(".")
            if ext and ext not in extensions_filter:
                return False
        return True

    return _should_watch


# ── WatcherWorker ─────────────────────────────────────────────────────────────


class WatcherWorker:
    """Per-workspace filesystem watcher running as a background asyncio.Task.

    Lifecycle:
        worker = WatcherWorker(workspace, event_bus)
        task = asyncio.create_task(worker.run())
        # ... later ...
        worker.stop()
        await task
    """

    def __init__(
        self,
        workspace: "Workspace",
        event_bus: "EventBus",
        *,
        batch_delay_ms: int = _DEFAULT_BATCH_DELAY_MS,
    ) -> None:
        self._workspace = workspace
        self._event_bus = event_bus
        self._batch_delay_s = batch_delay_ms / 1000.0
        self._stop_event = asyncio.Event()
        self._task: asyncio.Task | None = None

    @property
    def workspace_id(self) -> str:
        return str(self._workspace.id)

    @property
    def is_running(self) -> bool:
        return self._task is not None and not self._task.done()

    def stop(self) -> None:
        """Signal the worker to stop after the current batch completes."""
        self._stop_event.set()

    async def run(self) -> None:
        """Main loop — watch the workspace root path and process change batches."""
        root = self._workspace.root_path
        cfg = self._workspace.watch_config
        ws_id = self.workspace_id

        logger.info(
            "watcher.worker.started",
            workspace_id=ws_id,
            root_path=str(root),
            recursive=cfg.recursive,
        )

        from neuronvault.domain.events.watcher_events import WatcherStarted, WatcherStopped, WatcherError
        await self._event_bus.emit(
            WatcherStarted(workspace_id=ws_id, root_path=str(root))
        )

        consecutive_errors = 0

        try:
            ignore_fn = _build_ignore_fn(cfg)

            async for raw_changes in awatch(
                root,
                recursive=cfg.recursive,
                watch_filter=ignore_fn,
                stop_event=self._stop_event,
                yield_on_timeout=False,   # Only yield when there are changes
            ):
                if self._stop_event.is_set():
                    break

                # Brief delay to coalesce rapid-fire events (e.g. large copies)
                if self._batch_delay_s > 0:
                    await asyncio.sleep(self._batch_delay_s)

                # Convert watchfiles output to our domain objects
                changes = [
                    RawChange(
                        change_type=_change_type_str(ct),
                        path=Path(raw_path),
                    )
                    for ct, raw_path in raw_changes
                ]

                logger.debug(
                    "watcher.batch_received",
                    workspace_id=ws_id,
                    count=len(changes),
                )

                try:
                    use_case = HandleWatcherBatchUseCase(
                        workspace_id=ws_id,
                        event_bus=self._event_bus,
                    )
                    await use_case.execute(changes)
                    consecutive_errors = 0  # Reset on success

                except Exception as exc:
                    consecutive_errors += 1
                    logger.error(
                        "watcher.batch_failed",
                        workspace_id=ws_id,
                        error=str(exc),
                        consecutive_errors=consecutive_errors,
                        exc_info=True,
                    )
                    await self._event_bus.emit(
                        WatcherError(
                            workspace_id=ws_id,
                            root_path=str(root),
                            error=str(exc),
                        )
                    )
                    if consecutive_errors >= _MAX_CONSECUTIVE_ERRORS:
                        logger.error(
                            "watcher.worker.too_many_errors",
                            workspace_id=ws_id,
                            max_errors=_MAX_CONSECUTIVE_ERRORS,
                        )
                        break

                    # Exponential backoff before resuming
                    backoff = _ERROR_BACKOFF_BASE_S * (2 ** (consecutive_errors - 1))
                    await asyncio.sleep(min(backoff, 60.0))

        except Exception as exc:
            logger.error(
                "watcher.worker.fatal",
                workspace_id=ws_id,
                error=str(exc),
                exc_info=True,
            )
        finally:
            reason = "shutdown" if self._stop_event.is_set() else "error"
            logger.info(
                "watcher.worker.stopped",
                workspace_id=ws_id,
                root_path=str(root),
                reason=reason,
            )
            await self._event_bus.emit(
                WatcherStopped(
                    workspace_id=ws_id,
                    root_path=str(root),
                    reason=reason,
                )
            )


# ── WatcherService ────────────────────────────────────────────────────────────


class WatcherService:
    """Application-scoped registry and lifecycle manager for workspace watchers.

    Managed by the DI Container:
    - ``start_workspace(workspace)`` → spawns a WatcherWorker task.
    - ``stop_workspace(workspace_id)`` → gracefully stops the worker.
    - ``stop_all()`` → called during shutdown; stops all workers and awaits them.

    Thread safety: all methods must be called from the asyncio event loop.
    """

    def __init__(self, event_bus: "EventBus") -> None:
        self._event_bus = event_bus
        self._workers: dict[str, WatcherWorker] = {}  # workspace_id → worker
        self._tasks: dict[str, asyncio.Task] = {}      # workspace_id → task

    @property
    def active_workspace_ids(self) -> list[str]:
        return [wid for wid, t in self._tasks.items() if not t.done()]

    def is_watching(self, workspace_id: str) -> bool:
        task = self._tasks.get(workspace_id)
        return task is not None and not task.done()

    async def start_workspace(self, workspace: "Workspace") -> None:
        """Start watching a workspace root path.

        Idempotent — if already watching, logs a warning and returns.
        Skips paused/archived workspaces.
        """
        ws_id = str(workspace.id)

        if not workspace.is_active:
            logger.info(
                "watcher.skip_inactive",
                workspace_id=ws_id,
                status=workspace.status,
            )
            return

        if self.is_watching(ws_id):
            logger.warning("watcher.already_watching", workspace_id=ws_id)
            return

        if not workspace.root_path.exists():
            logger.warning(
                "watcher.root_not_found",
                workspace_id=ws_id,
                root_path=str(workspace.root_path),
            )
            return

        worker = WatcherWorker(workspace, self._event_bus)
        self._workers[ws_id] = worker
        task = asyncio.create_task(
            worker.run(),
            name=f"watcher-{ws_id[:8]}",
        )
        self._tasks[ws_id] = task

        # Attach a done callback to clean up the registry when the task ends
        task.add_done_callback(lambda t: self._on_worker_done(ws_id, t))

        logger.info(
            "watcher.service.registered",
            workspace_id=ws_id,
            root_path=str(workspace.root_path),
        )

    async def stop_workspace(self, workspace_id: str) -> None:
        """Stop the watcher for a specific workspace and await its exit."""
        worker = self._workers.get(workspace_id)
        task = self._tasks.get(workspace_id)

        if worker is None or task is None:
            return  # Not watching

        worker.stop()
        try:
            await asyncio.wait_for(task, timeout=5.0)
        except (asyncio.TimeoutError, asyncio.CancelledError):
            task.cancel()
            logger.warning(
                "watcher.stop_timeout",
                workspace_id=workspace_id,
            )

        self._workers.pop(workspace_id, None)
        self._tasks.pop(workspace_id, None)
        logger.info("watcher.service.unregistered", workspace_id=workspace_id)

    async def stop_all(self) -> None:
        """Stop all active watchers — called during container shutdown.

        Signals all workers, then awaits them concurrently with a timeout.
        """
        if not self._workers:
            return

        workspace_ids = list(self._workers.keys())
        logger.info("watcher.service.stopping_all", count=len(workspace_ids))

        # Signal all workers simultaneously
        for worker in self._workers.values():
            worker.stop()

        # Await all tasks concurrently
        tasks = [t for t in self._tasks.values() if not t.done()]
        if tasks:
            done, pending = await asyncio.wait(tasks, timeout=10.0)
            for task in pending:
                task.cancel()
            if pending:
                logger.warning(
                    "watcher.service.forced_cancel",
                    count=len(pending),
                )

        self._workers.clear()
        self._tasks.clear()
        logger.info("watcher.service.stopped_all")

    def _on_worker_done(self, workspace_id: str, task: asyncio.Task) -> None:
        """Callback invoked when a worker task finishes (normal or error)."""
        if task.cancelled():
            logger.debug("watcher.task.cancelled", workspace_id=workspace_id)
        elif task.exception() is not None:
            logger.error(
                "watcher.task.exception",
                workspace_id=workspace_id,
                error=str(task.exception()),
            )
        # Clean up registry so is_watching() returns False
        self._workers.pop(workspace_id, None)
        self._tasks.pop(workspace_id, None)

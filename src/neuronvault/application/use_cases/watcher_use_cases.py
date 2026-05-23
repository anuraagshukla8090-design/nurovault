"""
NeuronVault — Watcher Event Use Cases
=======================================
Application-layer handlers for filesystem watcher events.

These use cases bridge raw watchfiles Change objects into domain operations.
They route changes through existing use cases where possible, and call
repositories directly only for mutations that don't warrant a full use case
(e.g., marking a file deleted).

Design:
- Each handler receives a list of (ChangeType, Path) tuples — a coalesced
  batch from a single watcher poll cycle.
- A fresh DB session is created per batch (short-lived transactions).
- Events are emitted after persistence succeeds — no orphan events.
- All path comparisons use str(Path(raw)) for Windows normalisation.
"""

from __future__ import annotations

import asyncio
from dataclasses import dataclass
from pathlib import Path

from neuronvault.application.dto.file_node import RegisterFileNodeInput
from neuronvault.application.use_cases.file_node_use_cases import (
    RegisterFileNodeUseCase,
)
from neuronvault.core.exceptions import ConflictError, NotFoundError
from neuronvault.core.logging import get_logger
from neuronvault.domain.value_objects.identifiers import WorkspaceId
from neuronvault.events.bus import EventBus
from neuronvault.infrastructure.database.engine import get_session
from neuronvault.infrastructure.database.repositories.file_node import (
    FileNodeRepository,
)
from neuronvault.infrastructure.database.repositories.workspace import (
    WorkspaceRepository,
)

logger = get_logger(__name__)


@dataclass(frozen=True)
class RawChange:
    """A single filesystem change from watchfiles."""

    change_type: str   # "added" | "modified" | "deleted"
    path: Path         # Absolute, platform-normalised


class HandleWatcherBatchUseCase:
    """Process a coalesced batch of filesystem changes for a workspace.

    Called by WatcherWorker after debounce; receives a list of RawChange
    objects already deduplicated by the worker.

    Routing rules:
    - ``added``    → RegisterFileNodeUseCase (idempotent via ConflictError guard)
    - ``deleted``  → soft-delete via FileNodeRepository
    - ``modified`` → emit FileModified event; metadata refresh is out-of-scope
                     for this slice (deferred to indexer)
    """

    def __init__(
        self,
        workspace_id: str,
        event_bus: EventBus,
    ) -> None:
        self._workspace_id = workspace_id
        self._bus = event_bus

    async def execute(self, changes: list[RawChange]) -> None:
        if not changes:
            return

        async with get_session() as session:
            file_repo = FileNodeRepository(session)
            workspace_repo = WorkspaceRepository(session)

            for change in changes:
                try:
                    await self._handle_one(
                        change=change,
                        file_repo=file_repo,
                        workspace_repo=workspace_repo,
                    )
                except Exception as exc:
                    # Log and continue — one bad path should never stop the batch
                    logger.warning(
                        "watcher.change_handler_failed",
                        workspace_id=self._workspace_id,
                        path=str(change.path),
                        change_type=change.change_type,
                        error=str(exc),
                    )

    async def _handle_one(
        self,
        *,
        change: RawChange,
        file_repo: FileNodeRepository,
        workspace_repo: WorkspaceRepository,
    ) -> None:
        path = change.path
        is_directory = path.is_dir()

        if change.change_type == "added":
            await self._handle_added(
                path=path,
                is_directory=is_directory,
                file_repo=file_repo,
                workspace_repo=workspace_repo,
            )

        elif change.change_type == "deleted":
            await self._handle_deleted(path=path, file_repo=file_repo)

        elif change.change_type == "modified":
            await self._handle_modified(path=path, file_repo=file_repo)

    async def _handle_added(
        self,
        *,
        path: Path,
        is_directory: bool,
        file_repo: FileNodeRepository,
        workspace_repo: WorkspaceRepository,
    ) -> None:
        """Register a new file/dir via the existing RegisterFileNodeUseCase."""
        use_case = RegisterFileNodeUseCase(
            file_repo=file_repo,
            workspace_repo=workspace_repo,
            event_bus=self._bus,
        )
        try:
            await use_case.execute(
                RegisterFileNodeInput(
                    workspace_id=self._workspace_id,
                    path=str(path),
                    is_directory=is_directory,
                )
            )
            logger.debug(
                "watcher.file_registered",
                workspace_id=self._workspace_id,
                path=str(path),
                is_directory=is_directory,
            )
        except ConflictError:
            # Already registered — watcher saw a modify as an add, or
            # a previously soft-deleted file re-appeared.  Re-activate it.
            await self._reactivate_if_deleted(
                path=path, file_repo=file_repo
            )
        except NotFoundError:
            # Workspace disappeared between watcher start and this event
            logger.warning(
                "watcher.workspace_not_found",
                workspace_id=self._workspace_id,
            )

    async def _handle_deleted(
        self, *, path: Path, file_repo: FileNodeRepository
    ) -> None:
        """Soft-delete the FileNode for this path."""
        try:
            ws_id = WorkspaceId.from_str(self._workspace_id)
        except (ValueError, AttributeError):
            return

        node = await file_repo.get_by_path(ws_id, path)
        if node is None or node.is_deleted:
            return  # Already gone or unknown

        deleted = await file_repo.delete(node.id)
        if deleted:
            from neuronvault.domain.events.file_events import FileDeleted
            await self._bus.emit(
                FileDeleted(
                    file_id=str(node.id),
                    workspace_id=self._workspace_id,
                    path=str(path),
                )
            )
            logger.debug(
                "watcher.file_deleted",
                workspace_id=self._workspace_id,
                path=str(path),
            )

    async def _handle_modified(
        self, *, path: Path, file_repo: FileNodeRepository
    ) -> None:
        """Emit FileModified event — metadata refresh is handled by the indexer."""
        try:
            ws_id = WorkspaceId.from_str(self._workspace_id)
        except (ValueError, AttributeError):
            return

        node = await file_repo.get_by_path(ws_id, path)
        if node is None or node.is_deleted:
            # File not in index yet — treat as added
            await self._handle_added(
                path=path,
                is_directory=path.is_dir(),
                file_repo=file_repo,
                workspace_repo=WorkspaceRepository(file_repo._session),
            )
            return

        from neuronvault.domain.events.file_events import FileModified
        await self._bus.emit(
            FileModified(
                file_id=str(node.id),
                workspace_id=self._workspace_id,
                path=str(path),
            )
        )
        logger.debug(
            "watcher.file_modified",
            workspace_id=self._workspace_id,
            path=str(path),
        )

    async def _reactivate_if_deleted(
        self, *, path: Path, file_repo: FileNodeRepository
    ) -> None:
        """If the conflict is a previously soft-deleted node, clear deleted_at."""
        try:
            ws_id = WorkspaceId.from_str(self._workspace_id)
        except (ValueError, AttributeError):
            return

        node = await file_repo.get_by_path(ws_id, path)
        if node is None:
            return
        if not node.is_deleted:
            return  # Genuine duplicate — ignore

        # Re-activate by clearing soft-delete
        node.deleted_at = None
        await file_repo.save(node)
        logger.debug(
            "watcher.file_reactivated",
            workspace_id=self._workspace_id,
            path=str(path),
        )
        from neuronvault.domain.events.file_events import FileCreated
        await self._bus.emit(
            FileCreated(
                file_id=str(node.id),
                workspace_id=self._workspace_id,
                path=str(path),
                is_directory=node.is_directory,
            )
        )

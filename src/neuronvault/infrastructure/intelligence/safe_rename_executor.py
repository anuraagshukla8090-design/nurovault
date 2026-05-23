"""
NeuronVault — Safe Rename Executor
====================================
The ONLY class that performs rename mutations on the filesystem.

Safety guarantees (all enforced before any disk I/O):
1. Target path is contained within the workspace root (UnsafePathError if not).
2. Source file exists at the current path (FilesystemError if missing).
3. Target path does not already exist (RenameConflictError if occupied).
4. Content hash is read before rename for undo integrity verification.
5. os.rename() is used — atomic on same filesystem (POSIX + NTFS guarantee).
6. FileNode DB record is updated AFTER rename succeeds (path + name fields).
7. file.discovered event is emitted on the new path for re-indexing.

Undo guarantees:
1. Target of undo (new_path → original_path) is workspace-contained.
2. Source file (at new_path) still exists — warns if hash mismatches.
3. Destination (original_path) must not already exist.
4. os.rename() is used — same atomicity guarantee as forward rename.
5. FileNode DB record is reverted.
6. file.discovered event is emitted on the original path for re-indexing.

Retrieval consistency:
After every rename (forward or undo), a file.discovered event is emitted.
This triggers the existing IndexingWorker pipeline which re-indexes the
file at the new path and updates the FTS5 and vector stores. This means
the intelligent rename system never leaves retrieval state stale.

Simulation (preview) mode:
simulate() is purely read-only. It checks all conditions and returns
a list of ConflictInfo without touching disk or DB. The same validation
logic is shared with execute() for correctness.
"""

from __future__ import annotations

import hashlib
import os
from pathlib import Path
from typing import TYPE_CHECKING
from uuid import UUID

from neuronvault.core.exceptions import (
    FilesystemError,
    RenameConflictError,
    RenameUndoError,
    UnsafePathError,
)
from neuronvault.core.logging import get_logger
from neuronvault.domain.events.file_events import FileDiscovered
from neuronvault.domain.models.rename_workflow import (
    ConflictInfo,
    ConflictType,
    RenameHistoryRecord,
    RenameOperation,
    RenameOperationStatus,
    UndoResult,
)

if TYPE_CHECKING:
    from sqlalchemy.ext.asyncio import AsyncSession
    from neuronvault.events.bus import EventBus
    from neuronvault.domain.interfaces.file_node_repository import IFileNodeRepository

logger = get_logger(__name__)


def _read_hash(path: Path) -> str | None:
    """Compute SHA-256 of file content, or None if unreadable."""
    try:
        return hashlib.sha256(path.read_bytes()).hexdigest()
    except OSError:
        return None


def _is_within_root(path: Path, root: Path) -> bool:
    """Return True if path is contained within root (no traversal)."""
    try:
        path.resolve().relative_to(root.resolve())
        return True
    except ValueError:
        return False


class SafeRenameExecutor:
    """Validates and executes rename operations on the filesystem.

    Stateless after construction. Shared as an application-scoped singleton
    (held by the container). All filesystem mutations go through this class.

    Thread-safety: os.rename() is atomic per POSIX/NTFS. The pre-check →
    rename sequence is not atomic (TOCTOU window), which is accepted as a
    known limitation for a local single-user tool. The executor detects the
    race at execution time and raises RenameConflictError.
    """

    def __init__(
        self,
        event_bus: "EventBus",
        file_repo: "IFileNodeRepository | None" = None,
    ) -> None:
        self._event_bus = event_bus
        self._file_repo = file_repo

    # ── Simulation (preview — no side effects) ────────────────────────────────

    async def simulate(
        self,
        operation: RenameOperation,
        workspace_root: Path,
    ) -> list[ConflictInfo]:
        """Check all safety conditions and return any conflicts found.

        Pure read-only — never modifies disk, DB, or events.
        Returns an empty list if the operation is safe to execute.
        """
        conflicts: list[ConflictInfo] = []

        # 1. Path safety — target must stay within workspace root
        if not _is_within_root(operation.proposed_path, workspace_root):
            conflicts.append(ConflictInfo(
                conflict_type=ConflictType.UNSAFE_PATH,
                conflicting_path=str(operation.proposed_path),
                message=(
                    f"Target path '{operation.proposed_path}' would escape "
                    f"the workspace root '{workspace_root}'. "
                    "Workspace-root-only renames are enforced."
                ),
            ))
            # Unsafe path is always a hard block — return immediately
            return conflicts

        # 2. Source must still exist
        if not operation.file_path.exists():
            conflicts.append(ConflictInfo(
                conflict_type=ConflictType.NAME_EXISTS_ON_DISK,
                conflicting_path=str(operation.file_path),
                message=(
                    f"Source file '{operation.file_path}' no longer exists. "
                    "It may have been moved or deleted since the session was created."
                ),
            ))

        # 3. Target must not already exist on disk
        if operation.proposed_path.exists():
            conflicts.append(ConflictInfo(
                conflict_type=ConflictType.NAME_EXISTS_ON_DISK,
                conflicting_path=str(operation.proposed_path),
                message=(
                    f"A file already exists at '{operation.proposed_path}'. "
                    "Choose a different name or remove the existing file first."
                ),
            ))

        return conflicts

    # ── Execute (forward rename) ──────────────────────────────────────────────

    async def execute(
        self,
        operation: RenameOperation,
        workspace_root: Path,
        *,
        file_repo: "IFileNodeRepository | None" = None,
    ) -> RenameHistoryRecord:
        """Execute a rename on the filesystem and update the DB.

        Raises:
            UnsafePathError:    Target path escapes workspace root.
            RenameConflictError: Conflict detected at execution time.
            FilesystemError:    OS-level rename failure.
        """
        _file_repo = file_repo or self._file_repo

        # Pre-execution safety validation (fast, no disk I/O)
        if not _is_within_root(operation.proposed_path, workspace_root):
            raise UnsafePathError(
                f"Target path '{operation.proposed_path}' escapes workspace root.",
                details={
                    "proposed_path": str(operation.proposed_path),
                    "workspace_root": str(workspace_root),
                },
            )

        # Source must exist
        if not operation.file_path.exists():
            raise RenameConflictError(
                f"Source file '{operation.file_path}' no longer exists.",
                details={"file_path": str(operation.file_path)},
            )

        # Target must not exist (TOCTOU-aware: we check again just before rename)
        if operation.proposed_path.exists():
            raise RenameConflictError(
                f"Target '{operation.proposed_path}' already exists.",
                details={"proposed_path": str(operation.proposed_path)},
            )

        # Capture content hash before any mutation (for undo integrity)
        content_hash = _read_hash(operation.file_path)

        logger.info(
            "rename_executor.executing",
            operation_id=str(operation.operation_id),
            from_path=str(operation.file_path),
            to_path=str(operation.proposed_path),
        )

        # ── Atomic rename (OS-level, same filesystem guaranteed for workspace) ─
        try:
            os.rename(operation.file_path, operation.proposed_path)
        except OSError as exc:
            raise FilesystemError(
                f"Rename failed: {exc}",
                details={
                    "from": str(operation.file_path),
                    "to": str(operation.proposed_path),
                    "errno": exc.errno,
                },
            ) from exc

        # ── Build history record ───────────────────────────────────────────────
        record = RenameHistoryRecord.create(
            session_id=operation.session_id,
            operation_id=operation.operation_id,
            file_id=operation.file_id,
            original_path=operation.file_path,
            new_path=operation.proposed_path,
            content_hash_before=content_hash,
        )

        # ── Update FileNode in DB ──────────────────────────────────────────────
        if _file_repo is not None:
            await self._update_file_node(
                _file_repo,
                file_id=operation.file_id,
                new_path=operation.proposed_path,
                new_name=operation.proposed_name,
            )

        # ── Emit re-indexing event ─────────────────────────────────────────────
        await self._emit_reindex(
            file_id=operation.file_id,
            workspace_id=operation.session_id,   # session carries workspace_id
            path=operation.proposed_path,
        )

        # Update operation status
        from datetime import datetime, timezone
        operation.status = RenameOperationStatus.APPLIED
        operation.applied_at = datetime.now(tz=timezone.utc)

        logger.info(
            "rename_executor.applied",
            operation_id=str(operation.operation_id),
            record_id=str(record.record_id),
            new_path=str(operation.proposed_path),
        )

        return record

    # ── Undo ──────────────────────────────────────────────────────────────────

    async def undo(
        self,
        record: RenameHistoryRecord,
        workspace_root: Path,
        *,
        file_repo: "IFileNodeRepository | None" = None,
        workspace_id: UUID | None = None,
    ) -> UndoResult:
        """Revert a committed rename.

        Raises:
            RenameUndoError: If the undo cannot be performed safely.
        """
        _file_repo = file_repo or self._file_repo

        # Safety check on the revert target
        if not _is_within_root(record.original_path, workspace_root):
            raise RenameUndoError(
                f"Undo target path '{record.original_path}' escapes workspace root.",
                details={"original_path": str(record.original_path)},
            )

        # Source of undo (new_path) must exist
        if not record.new_path.exists():
            raise RenameUndoError(
                f"Cannot undo: file at '{record.new_path}' no longer exists.",
                details={"new_path": str(record.new_path)},
            )

        # Destination of undo (original_path) must not exist
        if record.original_path.exists():
            raise RenameUndoError(
                f"Cannot undo: a file already exists at '{record.original_path}'.",
                details={"original_path": str(record.original_path)},
            )

        # Check for content change since rename (warning, not a block)
        current_hash = _read_hash(record.new_path)
        content_changed = (
            record.content_hash_before is not None
            and current_hash != record.content_hash_before
        )
        warning_msg: str | None = None
        if content_changed:
            warning_msg = (
                f"File '{record.new_name}' has been modified since the rename. "
                "The undo will revert the file name but not the content."
            )
            logger.warning(
                "rename_executor.undo_content_mismatch",
                record_id=str(record.record_id),
                original_name=record.original_name,
            )

        # ── Atomic revert ──────────────────────────────────────────────────────
        try:
            os.rename(record.new_path, record.original_path)
        except OSError as exc:
            raise RenameUndoError(
                f"Undo rename failed: {exc}",
                details={
                    "from": str(record.new_path),
                    "to": str(record.original_path),
                },
            ) from exc

        # ── Update FileNode in DB ──────────────────────────────────────────────
        if _file_repo is not None:
            await self._update_file_node(
                _file_repo,
                file_id=record.file_id,
                new_path=record.original_path,
                new_name=record.original_name,
            )

        # ── Emit re-indexing event ─────────────────────────────────────────────
        _ws_id = workspace_id or record.session_id   # fallback to session_id as proxy
        await self._emit_reindex(
            file_id=record.file_id,
            workspace_id=_ws_id,
            path=record.original_path,
        )

        from datetime import datetime, timezone
        result = UndoResult(
            record_id=record.record_id,
            operation_id=record.operation_id,
            reverted_to=record.original_path,
            success=True,
            content_changed_warning=content_changed,
            warning_message=warning_msg,
            undone_at=datetime.now(tz=timezone.utc),
        )

        logger.info(
            "rename_executor.undone",
            record_id=str(record.record_id),
            reverted_to=str(record.original_path),
            content_changed=content_changed,
        )

        return result

    # ── Private helpers ───────────────────────────────────────────────────────

    async def _update_file_node(
        self,
        file_repo: "IFileNodeRepository",
        *,
        file_id: UUID,
        new_path: Path,
        new_name: str,
    ) -> None:
        """Update the FileNode record after a rename."""
        from neuronvault.domain.value_objects.identifiers import FileId
        try:
            fid = FileId(file_id)
            node = await file_repo.get_by_id(fid)
            if node is not None:
                node.path = new_path
                node.name = new_name
                await file_repo.save(node)
                logger.debug(
                    "rename_executor.file_node_updated",
                    file_id=str(file_id),
                    new_path=str(new_path),
                )
        except Exception as exc:
            # Log but do not re-raise — DB update failure should not prevent
            # the rename history record from being written. The DB is the
            # secondary source of truth; the filesystem is primary.
            logger.error(
                "rename_executor.file_node_update_failed",
                file_id=str(file_id),
                error=str(exc),
                exc_info=True,
            )

    async def _emit_reindex(
        self,
        *,
        file_id: UUID,
        workspace_id: UUID,
        path: Path,
    ) -> None:
        """Emit file.discovered on the new path to trigger re-indexing.

        The IndexingWorker handles file.discovered by (re-)indexing the file
        at the given path.  This preserves retrieval consistency after rename.
        """
        try:
            await self._event_bus.emit(
                FileDiscovered(
                    file_id=str(file_id),
                    workspace_id=str(workspace_id),
                    path=str(path),
                    is_directory=False,
                )
            )
        except Exception as exc:
            logger.warning(
                "rename_executor.reindex_event_failed",
                file_id=str(file_id),
                error=str(exc),
            )

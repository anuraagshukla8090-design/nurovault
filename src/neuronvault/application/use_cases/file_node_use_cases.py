"""
NeuronVault — FileNode Use Cases
==================================
Application-layer orchestration for FileNode operations.

Use cases:
- Depend on IFileNodeRepository + IWorkspaceRepository (domain interfaces).
- Depend on EventBus for domain event emission.
- Accept/return DTOs — never raw domain objects or ORM models.
- Are async-first.

Covered operations:
- RegisterFileNodeUseCase: register a new file/dir in the system
- GetFileNodeUseCase:      fetch a single file node by ID
- ListFileNodesUseCase:    paginated list of file nodes in a workspace
- ScanWorkspaceUseCase:   recursively scan workspace root_path and register files
"""

from __future__ import annotations

from neuronvault.application.dto.file_node import (
    FileNodeListOutput,
    FileNodeOutput,
    RegisterFileNodeInput,
)
from neuronvault.core.exceptions import ConflictError, NotFoundError
from neuronvault.core.logging import get_logger
from neuronvault.domain.interfaces.file_node_repository import IFileNodeRepository
from neuronvault.domain.interfaces.workspace_repository import IWorkspaceRepository
from neuronvault.domain.models.file_node import FileNode
from neuronvault.domain.value_objects.identifiers import FileId, WorkspaceId
from neuronvault.events.bus import EventBus

logger = get_logger(__name__)


# ── Register (Create) ─────────────────────────────────────────────────────────


class RegisterFileNodeUseCase:
    """Register a newly discovered file or directory in a workspace.

    Guards:
    1. Workspace must exist.
    2. Path must be unique within the workspace (no duplicate registration).

    On success:
    - Persists the FileNode to the database.
    - Emits FileDiscovered domain event (fire-and-forget).
    """

    def __init__(
        self,
        file_repo: IFileNodeRepository,
        workspace_repo: IWorkspaceRepository,
        event_bus: EventBus,
    ) -> None:
        self._file_repo = file_repo
        self._workspace_repo = workspace_repo
        self._bus = event_bus

    async def execute(self, input_dto: RegisterFileNodeInput) -> FileNodeOutput:
        from pathlib import Path as _Path

        # Validate workspace exists
        try:
            ws_id = WorkspaceId.from_str(input_dto.workspace_id)
        except (ValueError, AttributeError):
            raise NotFoundError(
                f"Workspace {input_dto.workspace_id!r} not found.",
                details={"workspace_id": input_dto.workspace_id},
            )

        workspace = await self._workspace_repo.get_by_id(ws_id)
        if workspace is None:
            raise NotFoundError(
                f"Workspace {input_dto.workspace_id!r} not found.",
                details={"workspace_id": input_dto.workspace_id},
            )

        path = _Path(input_dto.path)

        # Guard: duplicate path within workspace
        existing = await self._file_repo.get_by_path(ws_id, path)
        if existing is not None and not existing.is_deleted:
            raise ConflictError(
                f"A file at path {str(path)!r} is already registered in this workspace.",
                details={"path": str(path), "workspace_id": input_dto.workspace_id},
            )

        file_node = FileNode.create(
            file_id=FileId.generate(),
            workspace_id=ws_id,
            path=path,
            is_directory=input_dto.is_directory,
        )

        saved = await self._file_repo.save(file_node)
        logger.info(
            "file_node.registered",
            file_id=str(saved.id),
            workspace_id=str(saved.workspace_id),
            path=str(saved.path),
            is_directory=saved.is_directory,
        )

        # Emit domain event — fire-and-forget
        from neuronvault.domain.events.file_events import FileDiscovered
        await self._bus.emit(
            FileDiscovered(
                file_id=str(saved.id),
                workspace_id=str(saved.workspace_id),
                path=str(saved.path),
                is_directory=saved.is_directory,
            )
        )

        return FileNodeOutput.from_domain(saved)


# ── Get single ────────────────────────────────────────────────────────────────


class GetFileNodeUseCase:
    """Fetch a single FileNode by its ID.

    Raises NotFoundError (→ HTTP 404) if not found or soft-deleted.
    """

    def __init__(self, file_repo: IFileNodeRepository) -> None:
        self._repo = file_repo

    async def execute(self, file_id: str) -> FileNodeOutput:
        try:
            fid = FileId.from_str(file_id)
        except (ValueError, AttributeError):
            raise NotFoundError(
                f"File {file_id!r} not found.",
                details={"file_id": file_id},
            )

        node = await self._repo.get_by_id(fid)
        if node is None or node.is_deleted:
            raise NotFoundError(
                f"File {file_id!r} not found.",
                details={"file_id": file_id},
            )

        return FileNodeOutput.from_domain(node)


# ── List ──────────────────────────────────────────────────────────────────────


class ListFileNodesUseCase:
    """Return a paginated list of FileNodes for a given workspace."""

    def __init__(
        self,
        file_repo: IFileNodeRepository,
        workspace_repo: IWorkspaceRepository,
    ) -> None:
        self._file_repo = file_repo
        self._workspace_repo = workspace_repo

    async def execute(
        self,
        workspace_id: str,
        *,
        limit: int = 50,
        offset: int = 0,
    ) -> FileNodeListOutput:
        # Validate workspace
        try:
            ws_id = WorkspaceId.from_str(workspace_id)
        except (ValueError, AttributeError):
            raise NotFoundError(
                f"Workspace {workspace_id!r} not found.",
                details={"workspace_id": workspace_id},
            )

        workspace = await self._workspace_repo.get_by_id(ws_id)
        if workspace is None:
            raise NotFoundError(
                f"Workspace {workspace_id!r} not found.",
                details={"workspace_id": workspace_id},
            )

        # Clamp pagination
        limit = max(1, min(limit, 200))
        offset = max(0, offset)

        nodes = await self._file_repo.list_by_workspace(
            ws_id, limit=limit, offset=offset
        )
        total = await self._file_repo.count_by_workspace(ws_id)

        return FileNodeListOutput(
            items=[FileNodeOutput.from_domain(n) for n in nodes],
            total=total,
            limit=limit,
            offset=offset,
        )


# ── Scan workspace ────────────────────────────────────────────────────────────


# Directories to skip during recursive scan — never useful to index and can
# contain thousands of generated or binary files that overwhelm the system.
_IGNORE_DIRS: frozenset[str] = frozenset({
    ".git", ".hg", ".svn",
    "node_modules",
    "__pycache__", ".mypy_cache", ".ruff_cache", ".pytest_cache", ".tox",
    ".venv", "venv", ".env", "env",
    "dist", "build",
    ".next", ".nuxt",
    "coverage", ".coverage", "htmlcoverage",
    "__MACOSX", ".DS_Store",
})

# File extensions to skip (binary, media, generated artefacts)
_IGNORE_EXTENSIONS: frozenset[str] = frozenset({
    ".pyc", ".pyo", ".pyd",
    ".so", ".dll", ".dylib", ".exe",
    ".jpg", ".jpeg", ".png", ".gif", ".bmp", ".webp", ".ico", ".svg",
    ".mp4", ".mp3", ".wav", ".avi", ".mov",
    ".zip", ".tar", ".gz", ".bz2", ".xz", ".rar", ".7z",
    ".pdf", ".docx", ".xlsx", ".pptx",
    ".lock",   # package-lock.json, yarn.lock, Pipfile.lock
    ".map",    # JS source maps
})


class ScanWorkspaceUseCase:
    """Recursively scan a workspace root directory and register all files.

    Design:
    - Walks `workspace.root_path` using pathlib.Path.rglob.
    - Skips ignored directories (node_modules, .git, __pycache__, etc.).
    - Skips ignored file extensions (binary, media, lock files).
    - Skips files already registered — safe to re-run (idempotent).
    - Registers each new file via the standard FileNode persistence path.
    - Enqueues each new file for indexing via the provided indexing_worker.
    - Emits FileDiscovered events that feed the WebSocket LiveEventFeed.

    Returns counts: {"registered": N, "already_indexed": N, "skipped": N}.
    """

    def __init__(
        self,
        file_repo: IFileNodeRepository,
        workspace_repo: IWorkspaceRepository,
        event_bus: EventBus,
        indexing_worker,  # IndexingWorker — untyped to avoid circular import
    ) -> None:
        self._file_repo = file_repo
        self._workspace_repo = workspace_repo
        self._bus = event_bus
        self._indexing_worker = indexing_worker

    async def execute(self, workspace_id: str) -> dict[str, int]:
        """Scan and register files. Returns summary counts."""
        from pathlib import Path

        try:
            ws_id = WorkspaceId.from_str(workspace_id)
        except (ValueError, AttributeError):
            raise NotFoundError(
                f"Workspace {workspace_id!r} not found.",
                details={"workspace_id": workspace_id},
            )

        workspace = await self._workspace_repo.get_by_id(ws_id)
        if workspace is None:
            raise NotFoundError(
                f"Workspace {workspace_id!r} not found.",
                details={"workspace_id": workspace_id},
            )

        root = Path(workspace.root_path)
        if not root.exists():
            raise NotFoundError(
                f"Workspace root path {str(root)!r} does not exist on disk.",
                details={"root_path": str(root)},
            )

        registered = 0
        already_indexed = 0
        skipped = 0

        for entry in root.rglob("*"):
            # Only process files, not directory entries
            if entry.is_dir():
                continue

            # Skip if any path segment matches an ignored directory name
            if any(part in _IGNORE_DIRS for part in entry.parts):
                skipped += 1
                continue

            # Skip by file extension
            if entry.suffix.lower() in _IGNORE_EXTENSIONS:
                skipped += 1
                continue

            # Already registered and active — count but don't re-register
            existing = await self._file_repo.get_by_path(ws_id, entry)
            if existing is not None and not existing.is_deleted:
                already_indexed += 1
                continue

            # Register the file — never abort the whole scan on a single failure
            try:
                file_node = FileNode.create(
                    file_id=FileId.generate(),
                    workspace_id=ws_id,
                    path=entry,
                    is_directory=False,
                )
                saved = await self._file_repo.save(file_node)

                # Emit discovery event — visible in LiveEventFeed
                from neuronvault.domain.events.file_events import FileDiscovered
                await self._bus.emit(
                    FileDiscovered(
                        file_id=str(saved.id),
                        workspace_id=str(saved.workspace_id),
                        path=str(saved.path),
                        is_directory=False,
                    )
                )

                # Enqueue for background indexing + embedding
                self._indexing_worker.enqueue(str(saved.id))
                registered += 1

                logger.debug(
                    "workspace.scan.registered",
                    file_id=str(saved.id),
                    path=str(entry),
                )

            except Exception as exc:
                skipped += 1
                logger.warning(
                    "workspace.scan.skip_on_error",
                    path=str(entry),
                    error=str(exc),
                )

        logger.info(
            "workspace.scan.complete",
            workspace_id=workspace_id,
            registered=registered,
            already_indexed=already_indexed,
            skipped=skipped,
        )

        return {
            "registered": registered,
            "already_indexed": already_indexed,
            "skipped": skipped,
        }

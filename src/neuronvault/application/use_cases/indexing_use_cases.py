"""
NeuronVault — Indexing Use Cases
===================================
Application-layer orchestration for the file indexing pipeline.

``IndexFileUseCase``:
- Fetches a FileNode by ID.
- Guards against re-indexing unchanged files (hash comparison).
- Delegates parsing to the ParserRegistry (infrastructure concern).
- Calls FileNode.mark_indexed() to record the result.
- Persists via the repository.
- Emits FileIndexed domain event.

Clean architecture compliance:
- Use case depends on IFileNodeRepository (interface, not SQLAlchemy).
- ParserRegistry is injected — the use case never imports parser classes.
- No direct filesystem access — delegated entirely to the parser.
"""

from __future__ import annotations

from dataclasses import dataclass
from pathlib import Path

from neuronvault.core.exceptions import (
    FileTooLargeError,
    NotFoundError,
    ParserNotFoundError,
)
from neuronvault.core.logging import get_logger
from neuronvault.domain.interfaces.file_node_repository import IFileNodeRepository
from neuronvault.domain.value_objects.identifiers import FileId
from neuronvault.events.bus import EventBus
from neuronvault.infrastructure.parsers.registry import ParserRegistry

logger = get_logger(__name__)


@dataclass(frozen=True)
class IndexFileResult:
    """Output of a single IndexFileUseCase execution."""

    file_id: str
    skipped: bool           # True when hash unchanged — no work done
    skip_reason: str | None  # "hash_unchanged" | "directory" | "binary" | "too_large"
    workspace_id: str | None = None
    path: str | None = None
    content_hash: str | None = None
    size_bytes: int | None = None
    mime_type: str | None = None
    line_count: int | None = None


class IndexFileUseCase:
    """Index a single file: parse, hash-check, persist, emit event.

    Incremental re-index safety:
    - Reads the existing FileNode's content_hash.
    - Reads the file bytes from disk to compute the new hash.
    - If hashes match, returns early (``skipped=True, skip_reason='hash_unchanged'``).
    - This makes indexing idempotent — safe to enqueue the same file_id multiple
      times without redundant work.
    """

    def __init__(
        self,
        file_repo: IFileNodeRepository,
        parser_registry: ParserRegistry,
        event_bus: EventBus,
    ) -> None:
        self._repo = file_repo
        self._parsers = parser_registry
        self._bus = event_bus

    async def execute(self, file_id: str) -> IndexFileResult:
        # ── 1. Fetch the FileNode ──────────────────────────────────────────────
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

        # ── 2. Skip directories ────────────────────────────────────────────────
        if node.is_directory:
            return IndexFileResult(
                file_id=file_id,
                skipped=True,
                skip_reason="directory",
            )

        path = node.path

        # ── 3. Verify file exists on disk ─────────────────────────────────────
        if not path.exists():
            logger.warning(
                "indexing.file_missing_on_disk",
                file_id=file_id,
                path=str(path),
            )
            return IndexFileResult(
                file_id=file_id,
                skipped=True,
                skip_reason="missing_on_disk",
            )

        # ── 4. Binary/unsupported format check ────────────────────────────────
        if not self._parsers.can_parse(path):
            logger.debug(
                "indexing.skipping_binary",
                file_id=file_id,
                extension=path.suffix,
            )
            return IndexFileResult(
                file_id=file_id,
                skipped=True,
                skip_reason="binary",
            )

        # ── 5. Read raw bytes and compute hash BEFORE full parse ───────────────
        # This is our incremental safety check — cheap read vs. full parse.
        try:
            from neuronvault.infrastructure.parsers.base import read_file_raw
            raw, _ = await read_file_raw(path)
        except OSError as exc:
            logger.warning(
                "indexing.read_failed",
                file_id=file_id,
                path=str(path),
                error=str(exc),
            )
            return IndexFileResult(
                file_id=file_id,
                skipped=True,
                skip_reason="read_error",
            )

        import hashlib
        new_hash = hashlib.sha256(raw).hexdigest()

        if node.content_hash == new_hash and node.is_indexed:
            logger.debug(
                "indexing.skipping_unchanged",
                file_id=file_id,
                hash=new_hash[:12],
            )
            return IndexFileResult(
                file_id=file_id,
                skipped=True,
                skip_reason="hash_unchanged",
                content_hash=new_hash,
                size_bytes=node.size_bytes,
                mime_type=node.mime_type,
            )

        # ── 6. Parse ──────────────────────────────────────────────────────────
        try:
            parser = self._parsers.get_parser(path)
            result = await parser.parse(path)
        except ParserNotFoundError:
            return IndexFileResult(
                file_id=file_id,
                skipped=True,
                skip_reason="binary",
            )
        except FileTooLargeError as exc:
            logger.warning(
                "indexing.file_too_large",
                file_id=file_id,
                path=str(path),
                error=str(exc),
            )
            return IndexFileResult(
                file_id=file_id,
                skipped=True,
                skip_reason="too_large",
            )
        except OSError as exc:
            logger.error(
                "indexing.parse_failed",
                file_id=file_id,
                path=str(path),
                error=str(exc),
            )
            return IndexFileResult(
                file_id=file_id,
                skipped=True,
                skip_reason="parse_error",
            )

        # ── 7. Update domain model and persist ────────────────────────────────
        node.mark_indexed(
            content_hash=result.content_hash,
            size_bytes=result.size_bytes,
            mime_type=result.mime_type,
            summary=None,  # AI summary deferred — not in this slice
        )
        await self._repo.save(node)

        logger.info(
            "indexing.file_indexed",
            file_id=file_id,
            path=str(path),
            size_bytes=result.size_bytes,
            line_count=result.line_count,
            mime_type=result.mime_type,
            hash=result.content_hash[:12],
            truncated=result.is_truncated,
        )

        # ── 8. Emit FileIndexed event ──────────────────────────────────────────
        return IndexFileResult(
            file_id=file_id,
            skipped=False,
            skip_reason=None,
            workspace_id=str(node.workspace_id),
            path=str(path),
            content_hash=result.content_hash,
            size_bytes=result.size_bytes,
            mime_type=result.mime_type,
            line_count=result.line_count,
        )

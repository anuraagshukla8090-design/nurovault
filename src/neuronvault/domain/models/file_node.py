"""
NeuronVault — FileNode Domain Model
=====================================
The central domain entity representing any file or directory the platform knows about.

Domain rules:
- A FileNode is an observed fact about a path, not the file itself.
- It carries metadata computed at index time (hash, size, mime, category).
- Tags are sets — AI-generated and user-defined tags are distinguished by source.
- FileNode is immutable post-creation; mutations return new instances (value-like).
"""

from __future__ import annotations

import hashlib
from dataclasses import dataclass, field
from datetime import datetime, timezone
from enum import StrEnum
from pathlib import Path
from typing import TYPE_CHECKING

from neuronvault.domain.value_objects.file_type import FileCategory, FileExtension

if TYPE_CHECKING:
    from neuronvault.domain.value_objects.identifiers import FileId, WorkspaceId


def _utcnow() -> datetime:
    return datetime.now(tz=timezone.utc)


class TagSource(StrEnum):
    USER = "user"
    AI = "ai"
    SYSTEM = "system"


@dataclass(frozen=True)
class FileTag:
    """A semantic tag with a source attribution."""

    value: str
    source: TagSource = TagSource.USER

    def __str__(self) -> str:
        return self.value


@dataclass
class FileNode:
    """A known file or directory in the system.

    Not an ORM model — pure domain entity.  The repository layer maps
    between FileNode and the ORM models.
    """

    id: FileId
    workspace_id: WorkspaceId
    path: Path                          # Absolute path at time of indexing
    name: str
    extension: FileExtension
    category: FileCategory
    is_directory: bool = False

    # ── Computed metadata (populated after indexing) ──────────────────────────
    size_bytes: int | None = None
    content_hash: str | None = None     # SHA-256 of file content
    mime_type: str | None = None
    encoding: str | None = None         # e.g. "utf-8" for text files

    # ── Semantic metadata ─────────────────────────────────────────────────────
    tags: set[FileTag] = field(default_factory=set)
    summary: str | None = None          # AI-generated content summary
    is_indexed: bool = False
    is_embedded: bool = False

    # ── Lifecycle timestamps ──────────────────────────────────────────────────
    first_seen_at: datetime = field(default_factory=_utcnow)
    last_modified_at: datetime | None = None
    last_indexed_at: datetime | None = None
    deleted_at: datetime | None = None

    # ── Computed properties ───────────────────────────────────────────────────

    @property
    def is_deleted(self) -> bool:
        return self.deleted_at is not None

    @property
    def size_kb(self) -> float | None:
        if self.size_bytes is None:
            return None
        return self.size_bytes / 1024

    @property
    def user_tags(self) -> set[FileTag]:
        return {t for t in self.tags if t.source == TagSource.USER}

    @property
    def ai_tags(self) -> set[FileTag]:
        return {t for t in self.tags if t.source == TagSource.AI}

    def with_tag(self, tag: str, source: TagSource = TagSource.USER) -> "FileNode":
        """Return a new FileNode with the tag added (non-mutating)."""
        new_tags = self.tags | {FileTag(value=tag, source=source)}
        self.tags = new_tags
        return self

    def mark_indexed(
        self,
        *,
        content_hash: str,
        size_bytes: int,
        mime_type: str | None = None,
        summary: str | None = None,
    ) -> None:
        """Record indexing completion.  Mutates in-place (repository re-saves)."""
        self.content_hash = content_hash
        self.size_bytes = size_bytes
        self.mime_type = mime_type
        self.summary = summary
        self.is_indexed = True
        self.last_indexed_at = _utcnow()

    def mark_embedded(self) -> None:
        self.is_embedded = True

    def mark_deleted(self) -> None:
        self.deleted_at = _utcnow()

    @classmethod
    def create(
        cls,
        *,
        file_id: "FileId",
        workspace_id: "WorkspaceId",
        path: Path,
        is_directory: bool = False,
    ) -> "FileNode":
        """Factory — the canonical way to create a new FileNode."""
        from neuronvault.domain.value_objects.identifiers import FileId  # noqa: F811
        ext = FileExtension.from_path(path)
        return cls(
            id=file_id,
            workspace_id=workspace_id,
            path=path,
            name=path.name,
            extension=ext,
            category=FileCategory.DIRECTORY if is_directory else ext.category,
            is_directory=is_directory,
        )

    @staticmethod
    def compute_hash(content: bytes) -> str:
        """Compute SHA-256 content hash."""
        return hashlib.sha256(content).hexdigest()

    def __repr__(self) -> str:
        return f"FileNode(id={self.id}, path={self.path}, category={self.category})"

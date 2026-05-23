"""
NeuronVault — FileNode Application DTOs
========================================
Data Transfer Objects for FileNode use cases.

DTOs cross the application ↔ API boundary.  They:
- Are plain dataclasses (no SQLAlchemy, no Pydantic)
- Accept primitive types (str, Path, bool) — not domain value objects
- Are created from API request schemas by the router
- Are returned to the router which converts them to API response schemas

from_domain() factory methods convert FileNode → DTO for the return path.
"""

from __future__ import annotations

from dataclasses import dataclass, field
from datetime import datetime
from pathlib import Path


# ── Input DTOs ────────────────────────────────────────────────────────────────


@dataclass(frozen=True)
class RegisterFileNodeInput:
    """Input for creating/registering a new FileNode.

    Minimal set of fields needed to register a newly discovered file.
    Richer metadata (hash, mime, size) is populated later by the indexer.
    """

    workspace_id: str          # UUID string — validated by use case
    path: str                  # Absolute path as string
    is_directory: bool = False


# ── Output DTOs ───────────────────────────────────────────────────────────────


@dataclass
class FileNodeOutput:
    """Output DTO representing a persisted FileNode."""

    id: str
    workspace_id: str
    path: str
    name: str
    extension: str
    category: str
    is_directory: bool

    # Metadata (may be None pre-indexing)
    size_bytes: int | None
    content_hash: str | None
    mime_type: str | None
    encoding: str | None

    # Semantic
    is_indexed: bool
    is_embedded: bool
    tags: list[dict]        # [{"value": "...", "source": "user|ai|system"}]
    summary: str | None

    # Lifecycle
    first_seen_at: datetime
    last_modified_at: datetime | None
    last_indexed_at: datetime | None
    deleted_at: datetime | None

    @classmethod
    def from_domain(cls, node: "object") -> "FileNodeOutput":
        """Convert FileNode domain entity → FileNodeOutput DTO."""
        from neuronvault.domain.models.file_node import FileNode
        assert isinstance(node, FileNode)
        return cls(
            id=str(node.id),
            workspace_id=str(node.workspace_id),
            path=str(node.path),
            name=node.name,
            extension=str(node.extension),
            category=node.category.value,
            is_directory=node.is_directory,
            size_bytes=node.size_bytes,
            content_hash=node.content_hash,
            mime_type=node.mime_type,
            encoding=node.encoding,
            is_indexed=node.is_indexed,
            is_embedded=node.is_embedded,
            tags=[{"value": t.value, "source": t.source.value} for t in node.tags],
            summary=node.summary,
            first_seen_at=node.first_seen_at,
            last_modified_at=node.last_modified_at,
            last_indexed_at=node.last_indexed_at,
            deleted_at=node.deleted_at,
        )


@dataclass
class FileNodeListOutput:
    """Paginated list of FileNodes for a workspace."""

    items: list[FileNodeOutput]
    total: int
    limit: int
    offset: int

    @property
    def has_more(self) -> bool:
        return (self.offset + len(self.items)) < self.total

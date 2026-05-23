"""
NeuronVault — File Domain Events
===================================
Events emitted when files change on the filesystem or in the index.
"""

from __future__ import annotations

from typing import ClassVar

from neuronvault.domain.events.base import DomainEvent


class FileDiscovered(DomainEvent):
    """Emitted when a new file is found during a workspace scan."""
    topic: ClassVar[str] = "file.discovered"
    file_id: str
    workspace_id: str
    path: str
    is_directory: bool


class FileCreated(DomainEvent):
    """Emitted when a new file appears (via filesystem watcher)."""
    topic: ClassVar[str] = "file.created"
    file_id: str
    workspace_id: str
    path: str
    is_directory: bool


class FileModified(DomainEvent):
    """Emitted when a file's content changes."""
    topic: ClassVar[str] = "file.modified"
    file_id: str
    workspace_id: str
    path: str


class FileDeleted(DomainEvent):
    """Emitted when a file is removed from the filesystem."""
    topic: ClassVar[str] = "file.deleted"
    file_id: str
    workspace_id: str
    path: str


class FileMoved(DomainEvent):
    """Emitted after a successful file move operation."""
    topic: ClassVar[str] = "file.moved"
    file_id: str
    workspace_id: str
    source_path: str
    destination_path: str


class FileTagged(DomainEvent):
    """Emitted when tags are added to a file."""
    topic: ClassVar[str] = "file.tagged"
    file_id: str
    workspace_id: str
    tags: list[str]
    source: str   # "user" | "ai" | "system"


class FileIndexed(DomainEvent):
    """Emitted when a file has been fully indexed."""
    topic: ClassVar[str] = "file.indexed"
    file_id: str
    workspace_id: str
    path: str
    size_bytes: int
    content_hash: str


class FileEmbedded(DomainEvent):
    """Emitted when a file's embedding has been generated and stored."""
    topic: ClassVar[str] = "file.embedded"
    file_id: str
    workspace_id: str
    embedding_dimensions: int

"""
NeuronVault — Workspace Domain Model
======================================
A Workspace is a watched root directory — the unit of organisation.

Domain rules:
- Multiple workspaces can be active simultaneously.
- Each workspace has its own watch configuration and file index.
- A WatchTarget specifies exactly what within the workspace to monitor.
"""

from __future__ import annotations

from dataclasses import dataclass, field
from datetime import datetime, timezone
from enum import StrEnum
from pathlib import Path
from typing import TYPE_CHECKING

if TYPE_CHECKING:
    from neuronvault.domain.value_objects.identifiers import WorkspaceId


def _utcnow() -> datetime:
    return datetime.now(tz=timezone.utc)


class WorkspaceStatus(StrEnum):
    ACTIVE = "active"
    PAUSED = "paused"
    ARCHIVED = "archived"
    ERROR = "error"


@dataclass
class WatchConfiguration:
    """Configuration for filesystem monitoring within a workspace."""

    recursive: bool = True
    include_hidden: bool = False
    extensions_filter: set[str] = field(default_factory=set)  # Empty = all supported
    ignore_patterns: list[str] = field(default_factory=lambda: [
        "__pycache__", ".git", ".DS_Store", "node_modules", "*.pyc",
    ])
    debounce_ms: int = 500  # Milliseconds to wait before emitting a change event


@dataclass
class Workspace:
    """A monitored root directory and its configuration."""

    id: "WorkspaceId"
    name: str
    root_path: Path
    status: WorkspaceStatus = WorkspaceStatus.ACTIVE

    watch_config: WatchConfiguration = field(default_factory=WatchConfiguration)
    description: str | None = None
    icon: str | None = None             # emoji or icon slug for UI

    # ── Stats (updated by indexing service) ───────────────────────────────────
    total_files: int = 0
    total_size_bytes: int = 0
    indexed_files: int = 0

    # ── Lifecycle ─────────────────────────────────────────────────────────────
    created_at: datetime = field(default_factory=_utcnow)
    last_scanned_at: datetime | None = None
    last_modified_at: datetime | None = None

    # ── Computed ──────────────────────────────────────────────────────────────

    @property
    def is_active(self) -> bool:
        return self.status == WorkspaceStatus.ACTIVE

    @property
    def index_progress(self) -> float:
        """Indexing completion percentage 0.0–1.0."""
        if self.total_files == 0:
            return 1.0
        return self.indexed_files / self.total_files

    @property
    def total_size_mb(self) -> float:
        return self.total_size_bytes / (1024 * 1024)

    def pause(self) -> None:
        self.status = WorkspaceStatus.PAUSED
        self.last_modified_at = _utcnow()

    def resume(self) -> None:
        self.status = WorkspaceStatus.ACTIVE
        self.last_modified_at = _utcnow()

    def mark_error(self) -> None:
        self.status = WorkspaceStatus.ERROR
        self.last_modified_at = _utcnow()

    def record_scan(self, *, total_files: int, total_size_bytes: int) -> None:
        self.total_files = total_files
        self.total_size_bytes = total_size_bytes
        self.last_scanned_at = _utcnow()

    @classmethod
    def create(
        cls,
        *,
        workspace_id: "WorkspaceId",
        name: str,
        root_path: Path,
        description: str | None = None,
    ) -> "Workspace":
        return cls(
            id=workspace_id,
            name=name,
            root_path=root_path.resolve(),
            description=description,
        )

    def __repr__(self) -> str:
        return f"Workspace(id={self.id}, name={self.name!r}, path={self.root_path})"

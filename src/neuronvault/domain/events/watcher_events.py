"""
NeuronVault — Watcher Operational Events
==========================================
Operational (infrastructure) events emitted by the filesystem watcher service.

These are distinct from file domain events (file.created, file.deleted) which
represent changes to the file index.  These watcher events represent the health
and lifecycle of the watching infrastructure itself.
"""

from __future__ import annotations

from typing import ClassVar

from neuronvault.domain.events.base import DomainEvent


class WatcherStarted(DomainEvent):
    """Emitted when a workspace watcher begins monitoring."""

    topic: ClassVar[str] = "watcher.started"
    workspace_id: str
    root_path: str


class WatcherStopped(DomainEvent):
    """Emitted when a workspace watcher is stopped (normal or graceful)."""

    topic: ClassVar[str] = "watcher.stopped"
    workspace_id: str
    root_path: str
    reason: str  # "shutdown" | "unregistered" | "error"


class WatcherError(DomainEvent):
    """Emitted when the watcher encounters a non-fatal error (will retry)."""

    topic: ClassVar[str] = "watcher.error"
    workspace_id: str
    root_path: str
    error: str

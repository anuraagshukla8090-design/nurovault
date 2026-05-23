"""
NeuronVault — System Domain Events
=====================================
System-level lifecycle events for the application itself.
"""

from __future__ import annotations

from typing import ClassVar

from neuronvault.domain.events.base import DomainEvent


class SystemStarted(DomainEvent):
    """Emitted once when the application finishes startup."""
    topic: ClassVar[str] = "system.started"
    version: str
    environment: str
    pid: int


class SystemShuttingDown(DomainEvent):
    """Emitted when a graceful shutdown begins."""
    topic: ClassVar[str] = "system.shutting_down"
    reason: str = "graceful"


class HealthCheckPerformed(DomainEvent):
    """Emitted periodically by the telemetry worker."""
    topic: ClassVar[str] = "system.health_check"
    status: str            # "healthy" | "degraded" | "unhealthy"
    details: dict[str, object] = {}


class TaskStateChanged(DomainEvent):
    """Emitted whenever a task transitions to a new state."""
    topic: ClassVar[str] = "task.state_changed"
    task_id: str
    task_kind: str
    previous_state: str
    new_state: str
    workspace_id: str | None = None


class WorkspaceCreated(DomainEvent):
    """Emitted when a new workspace is registered."""
    topic: ClassVar[str] = "workspace.created"
    workspace_id: str
    name: str
    root_path: str


class WorkspaceStatusChanged(DomainEvent):
    """Emitted when a workspace is paused, resumed, or errors."""
    topic: ClassVar[str] = "workspace.status_changed"
    workspace_id: str
    previous_status: str
    new_status: str

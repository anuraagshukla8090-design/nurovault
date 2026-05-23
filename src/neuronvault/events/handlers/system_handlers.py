"""
NeuronVault — System Event Handlers
======================================
Built-in handlers for system-level events.
These are registered by the Container at startup.
"""

from __future__ import annotations

from neuronvault.core.logging import get_logger
from neuronvault.domain.events.base import DomainEvent
from neuronvault.domain.events.system_events import SystemStarted, TaskStateChanged

logger = get_logger(__name__)


async def log_system_started(event: DomainEvent) -> None:
    """Log a structured entry when the system finishes starting up."""
    if isinstance(event, SystemStarted):
        logger.info(
            "system.started",
            version=event.version,
            environment=event.environment,
            pid=event.pid,
        )


async def log_task_state_changed(event: DomainEvent) -> None:
    """Log task state transitions for audit visibility."""
    if isinstance(event, TaskStateChanged):
        logger.info(
            "task.state_changed",
            task_id=event.task_id,
            task_kind=event.task_kind,
            previous_state=event.previous_state,
            new_state=event.new_state,
            workspace_id=event.workspace_id,
        )

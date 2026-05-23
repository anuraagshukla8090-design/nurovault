"""
NeuronVault — Domain Event Base
==================================
All domain events share this base structure.

Design:
- Pydantic models (not dataclasses) — validated, serialisable, JSON-ready.
- correlation_id links events back to the originating request or task.
- event_id is a unique UUIDv4 per emission — enables deduplication.
- occurred_at is set at creation, not at handling.
- Every event has a `topic` string used by the event bus for routing.
"""

from __future__ import annotations

import uuid
from datetime import datetime, timezone
from typing import Any, ClassVar

from pydantic import BaseModel, Field


def _utcnow() -> datetime:
    return datetime.now(tz=timezone.utc)


class DomainEvent(BaseModel):
    """Base class for all domain events.

    Subclasses must declare a ``topic`` class variable for event bus routing.

    Example:
        class FileCreated(DomainEvent):
            topic: ClassVar[str] = "file.created"
            file_id: str
            path: str
    """

    # ── Routing ───────────────────────────────────────────────────────────────
    topic: ClassVar[str] = "domain.event"  # Overridden by each concrete event

    # ── Envelope ──────────────────────────────────────────────────────────────
    event_id: str = Field(default_factory=lambda: str(uuid.uuid4()))
    occurred_at: datetime = Field(default_factory=_utcnow)
    correlation_id: str | None = Field(default=None)
    schema_version: int = Field(default=1)

    model_config = {"frozen": True}

    def to_dict(self) -> dict[str, Any]:
        return {
            "topic": self.topic,
            **self.model_dump(mode="json"),
        }

    @property
    def event_topic(self) -> str:
        """Instance-level access to the class-level topic."""
        return self.__class__.topic

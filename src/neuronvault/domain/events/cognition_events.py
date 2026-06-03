"""
NeuronVault — Cognition Domain Events
=======================================
Events emitted by the background cognition system when workspace intelligence
is being refreshed incrementally in the background.

These events are broadcast via the existing 'workspace.cognition.*' WebSocket
subscription, giving the frontend live visibility into background intelligence.

Event flow per workspace:
    CognitionScheduled  →  debounce timer armed (not yet running)
    CognitionStarted    →  analysis pipeline begins
    CognitionCompleted  →  report refreshed, cache updated
    CognitionSkipped    →  cooldown / in-flight / min_files guard triggered
    CognitionFailed     →  unexpected error during background run

All events carry workspace_id so the frontend can scope updates correctly.
"""

from __future__ import annotations

from typing import ClassVar

from neuronvault.domain.events.base import DomainEvent


class CognitionScheduled(DomainEvent):
    """Emitted when a workspace analysis is debounce-scheduled.

    The analysis has not started yet — it will fire after the debounce
    delay unless another file change resets the timer first.
    """
    topic: ClassVar[str] = "workspace.cognition.scheduled"
    workspace_id: str
    trigger_event: str      # e.g. "file.modified", "file.created"
    debounce_s: float       # seconds until analysis fires (from this moment)


class CognitionStarted(DomainEvent):
    """Emitted when a background workspace analysis run begins."""
    topic: ClassVar[str] = "workspace.cognition.started"
    workspace_id: str
    run_id: str
    trigger_event: str      # event topic that caused this run


class CognitionCompleted(DomainEvent):
    """Emitted when a background analysis run completes successfully.

    The frontend should invalidate its workspace analysis query cache
    on receipt of this event to pick up the refreshed report.
    """
    topic: ClassVar[str] = "workspace.cognition.completed"
    workspace_id: str
    run_id: str
    analysis_time_ms: float
    groups_count: int
    health_score: float
    health_tier: str
    trigger_event: str


class CognitionSkipped(DomainEvent):
    """Emitted when a background analysis run is deliberately skipped.

    Reasons:
      - "cooldown"   : another run completed too recently
      - "in_flight"  : a run is already underway for this workspace
      - "min_files"  : workspace has fewer embedded files than required
    """
    topic: ClassVar[str] = "workspace.cognition.skipped"
    workspace_id: str
    reason: str             # "cooldown" | "in_flight" | "min_files"
    trigger_event: str
    next_eligible_s: float | None = None  # seconds until next eligible run


class CognitionFailed(DomainEvent):
    """Emitted when a background analysis run fails with an unexpected error."""
    topic: ClassVar[str] = "workspace.cognition.failed"
    workspace_id: str
    run_id: str
    trigger_event: str
    error_code: str
    error_message: str


class MemoryConsolidated(DomainEvent):
    """Emitted when workspace memory consolidation completes after a cognition run.

    Frontend can use this to refresh any memory/snapshot panels without
    polling the REST API.
    """
    topic: ClassVar[str] = "workspace.memory.consolidated"
    workspace_id: str
    run_id: str
    items_upserted: int           # number of memory items written/reinforced
    snapshot_version: str         # ISO 8601 UTC of the snapshot
    dominant_language: str | None = None
    project_maturity: str | None = None


class TimelineEntryRecorded(DomainEvent):
    """Emitted when a new timeline entry is written.

    Lightweight broadcast — lets the frontend append to its timeline view
    without a full page refresh.
    """
    topic: ClassVar[str] = "workspace.memory.timeline_entry"
    workspace_id: str
    entry_id: str
    event_type: str               # "file.created" | "cognition.summary" | ...
    summary: str                  # human-readable one-line summary

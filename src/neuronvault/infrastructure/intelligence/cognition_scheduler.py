"""
NeuronVault — Cognition Scheduler
===================================
Subscribes to file/rename/scan events and schedules debounced background
workspace analysis through BackgroundAnalysisRunner.

Architecture:
    CognitionScheduler (app-scoped singleton, held by Container)
      │
      ├─ subscribes to file.*      (created / modified / deleted / embedded)
      ├─ subscribes to rename.*    (committed rename invalidates groups)
      └─ subscribes to workspace.scan.completed (scan just added files)
      │
      ▼
    _schedule_for(workspace_id, trigger)
      • Cancels any existing asyncio.TimerHandle for this workspace
      • Schedules new call_later(DEBOUNCE_S, _fire)
      • Emits CognitionScheduled event immediately
      │
      ▼ (after DEBOUNCE_S seconds with no new changes)
    _fire(workspace_id, trigger)
      • asyncio.create_task(runner.run(workspace_id, trigger))
      │
      ▼
    BackgroundAnalysisRunner.run(...)
      • In-flight + cooldown guards
      • WorkspaceAnalysisPipeline.analyze(force_refresh=True)
      • Emits CognitionCompleted → WebSocket push → frontend auto-refresh

Debounce strategy:
    - Every new file event resets the timer for that workspace.
    - A burst of 100 rapid edits = exactly 1 background analysis fired
      DEBOUNCE_S seconds after the LAST edit.
    - This is implemented with asyncio's call_later() — no threads, no polls.

Cooldown strategy (in BackgroundAnalysisRunner):
    - Enforces minimum gap between completed analyses (60s default).
    - Prevents rapid workspace-wide renames from triggering constant re-analysis.
    - Independent per workspace — busy workspace doesn't delay quiet ones.

Cancellation:
    - shutdown() cancels all pending timers cleanly.
    - Handles already-cancelled handles gracefully (idempotent).
"""

from __future__ import annotations

import asyncio
from typing import TYPE_CHECKING, Any

from neuronvault.core.logging import get_logger
from neuronvault.domain.events.cognition_events import CognitionScheduled

if TYPE_CHECKING:
    from neuronvault.domain.events.base import DomainEvent
    from neuronvault.events.bus import EventBus
    from neuronvault.infrastructure.intelligence.background_analysis_runner import (
        BackgroundAnalysisRunner,
    )

logger = get_logger(__name__)

# Default debounce window — rapid changes coalesce into one analysis trigger
_DEFAULT_DEBOUNCE_S: float = 10.0


class CognitionScheduler:
    """Event-driven, per-workspace debounce scheduler for background cognition.

    Lifecycle:
        scheduler = CognitionScheduler(event_bus, runner)
        scheduler.wire()          # subscribe to event topics
        # ... app runs ...
        await scheduler.shutdown()  # cancel all pending timers
    """

    def __init__(
        self,
        event_bus: "EventBus",
        runner: "BackgroundAnalysisRunner",
        *,
        debounce_s: float = _DEFAULT_DEBOUNCE_S,
    ) -> None:
        self._bus = event_bus
        self._runner = runner
        self._debounce_s = debounce_s
        # Per-workspace pending asyncio.TimerHandle
        self._pending: dict[str, asyncio.TimerHandle] = {}

    # ── Public API ─────────────────────────────────────────────────────────────

    def wire(self) -> None:
        """Subscribe to all event topics that should trigger cognition.

        Topics chosen deliberately:
          file.*        — any filesystem change (created/modified/deleted/embedded)
          rename.*      — committed renames invalidate semantic groups + naming scores
          workspace.scan.completed — bulk file addition warrants a fresh analysis
        """
        self._bus.subscribe("file.*", self._on_file_event)
        self._bus.subscribe("rename.*", self._on_rename_event)
        self._bus.subscribe("workspace.scan.completed", self._on_scan_event)
        logger.info("cognition_scheduler.wired")

    async def shutdown(self) -> None:
        """Cancel all pending debounce timers. Safe to call multiple times."""
        cancelled = 0
        for handle in list(self._pending.values()):
            try:
                handle.cancel()
                cancelled += 1
            except Exception:
                pass
        self._pending.clear()
        if cancelled:
            logger.info("cognition_scheduler.shutdown", cancelled_timers=cancelled)

    # ── Event handlers ─────────────────────────────────────────────────────────

    async def _on_file_event(self, event: "DomainEvent") -> None:
        """Handle any file.* event — extract workspace_id and debounce."""
        workspace_id = getattr(event, "workspace_id", None)
        if not workspace_id:
            return
        # Skip pure discovery events from initial scan (they come in bulk;
        # workspace.scan.completed fires after all of them, which is the right trigger)
        if event.event_topic == "file.discovered":
            return
        self._schedule_for(workspace_id, trigger=event.event_topic)

    async def _on_rename_event(self, event: "DomainEvent") -> None:
        """Handle any rename.* event — committed renames invalidate org analysis."""
        workspace_id = getattr(event, "workspace_id", None)
        if not workspace_id:
            return
        # Only react to committed renames, not session creation/preview/abandon
        if event.event_topic not in ("rename.session.committed", "rename.operation.applied"):
            return
        self._schedule_for(workspace_id, trigger=event.event_topic)

    async def _on_scan_event(self, event: "DomainEvent") -> None:
        """Handle workspace scan completion — trigger analysis after bulk file add."""
        workspace_id = getattr(event, "workspace_id", None)
        if not workspace_id:
            return
        self._schedule_for(workspace_id, trigger=event.event_topic)

    # ── Debounce internals ─────────────────────────────────────────────────────

    def _schedule_for(self, workspace_id: str, trigger: str) -> None:
        """Debounce: cancel existing timer, set a fresh one for workspace_id."""
        # Cancel the existing pending timer if present
        existing = self._pending.get(workspace_id)
        if existing is not None:
            existing.cancel()

        # Emit CognitionScheduled so the UI can show a "pending" badge
        # We fire-and-forget because schedule_for is sync (called from call_later)
        loop = asyncio.get_event_loop()
        loop.create_task(
            self._bus.emit(CognitionScheduled(
                workspace_id=workspace_id,
                trigger_event=trigger,
                debounce_s=self._debounce_s,
            ))
        )

        # Schedule the actual analysis after debounce window
        handle = loop.call_later(
            self._debounce_s,
            self._fire_sync,
            workspace_id,
            trigger,
        )
        self._pending[workspace_id] = handle

        logger.debug(
            "cognition_scheduler.debounce_set",
            workspace_id=workspace_id,
            trigger=trigger,
            debounce_s=self._debounce_s,
        )

    def _fire_sync(self, workspace_id: str, trigger: str) -> None:
        """Called by call_later — creates an async task for the runner."""
        # Remove the now-expired handle
        self._pending.pop(workspace_id, None)
        loop = asyncio.get_event_loop()
        loop.create_task(
            self._run_async(workspace_id, trigger),
            name=f"cognition-{workspace_id[:8]}-{trigger}",
        )

    async def _run_async(self, workspace_id: str, trigger: str) -> None:
        """Invoke the BackgroundAnalysisRunner (never raises — fully guarded)."""
        try:
            await self._runner.run(workspace_id=workspace_id, trigger=trigger)
        except Exception as exc:
            # Defensive: runner.run() is already fully guarded, but belt + suspenders
            logger.error(
                "cognition_scheduler.unexpected_error",
                workspace_id=workspace_id,
                trigger=trigger,
                error=str(exc),
                exc_info=True,
            )

"""
NeuronVault — Background Analysis Runner
=========================================
Thin application-layer wrapper around WorkspaceAnalysisPipeline
for background (non-user-triggered) cognition runs.

Responsibilities:
    1. In-flight tracking — skip if analysis already running for this workspace.
    2. Cooldown enforcement — skip if last run completed too recently.
    3. Emit cognition lifecycle events before / after the pipeline.
    4. Gracefully handle InsufficientEmbeddingsError without crashing.
    5. Open a fresh DB session per run (independent of any request session).

Design constraints:
    - Stateless after construction; all mutable state in _in_flight / _last_run
      is protected within a single asyncio event loop (no threading needed).
    - Never blocks — all I/O is async.
    - Pipeline is constructed fresh per run (not shared) to avoid session reuse.
    - The factory callable `db_factory` must be an async context manager factory
      (identical pattern used by the existing DB session deps).
"""

from __future__ import annotations

import time
from collections.abc import AsyncGenerator, Callable
from contextlib import asynccontextmanager
from datetime import datetime, timezone
from typing import Any
from uuid import uuid4
from uuid import UUID

from neuronvault.core.exceptions import InsufficientEmbeddingsError, NotFoundError
from neuronvault.core.logging import get_logger
from neuronvault.domain.events.cognition_events import (
    CognitionCompleted,
    CognitionFailed,
    CognitionSkipped,
    CognitionStarted,
)

logger = get_logger(__name__)

# Default cooldown between background runs (seconds)
_DEFAULT_COOLDOWN_S: float = 60.0

# Minimum embedded files required to attempt a background run
# (lower than user-triggered threshold to be permissive with background runs)
_DEFAULT_MIN_FILES: int = 1


class BackgroundAnalysisRunner:
    """Executes background workspace analysis with guards and lifecycle events.

    Lifecycle:
        runner = BackgroundAnalysisRunner(
            pipeline_factory=container._build_workspace_analysis_pipeline,
            event_bus=container.event_bus,
            db_session_factory=get_session,
            cooldown_s=60.0,
        )
        await runner.run(workspace_id="...", trigger="file.modified")

    The ``pipeline_factory`` callable must accept a SQLAlchemy AsyncSession
    and return a WorkspaceAnalysisPipeline instance.
    """

    def __init__(
        self,
        pipeline_factory: Callable[..., Any],
        event_bus: Any,
        db_session_factory: Callable[[], Any],
        *,
        cooldown_s: float = _DEFAULT_COOLDOWN_S,
        min_files: int = _DEFAULT_MIN_FILES,
    ) -> None:
        self._pipeline_factory = pipeline_factory
        self._event_bus = event_bus
        self._db_session_factory = db_session_factory
        self._cooldown_s = cooldown_s
        self._min_files = min_files

        # Per-workspace in-flight flag (workspace_id str → bool)
        self._in_flight: set[str] = set()
        # Per-workspace last-completed timestamp (workspace_id → monotonic seconds)
        self._last_run: dict[str, float] = {}

    def is_in_flight(self, workspace_id: str) -> bool:
        """Return True if a background run is currently active for this workspace."""
        return workspace_id in self._in_flight

    def seconds_until_eligible(self, workspace_id: str) -> float:
        """Return seconds remaining in the cooldown, or 0.0 if eligible."""
        last = self._last_run.get(workspace_id)
        if last is None:
            return 0.0
        elapsed = time.monotonic() - last
        remaining = self._cooldown_s - elapsed
        return max(0.0, remaining)

    async def run(self, workspace_id: str, trigger: str) -> None:
        """Execute a background analysis run with all guards applied.

        This coroutine resolves immediately — it is safe to fire-and-forget
        via ``asyncio.create_task(runner.run(...))``.
        """
        run_id = str(uuid4())

        # ── Guard 1: In-flight check ──────────────────────────────────────────
        if workspace_id in self._in_flight:
            logger.debug(
                "cognition.skipped.in_flight",
                workspace_id=workspace_id,
                trigger=trigger,
            )
            await self._event_bus.emit(CognitionSkipped(
                workspace_id=workspace_id,
                reason="in_flight",
                trigger_event=trigger,
            ))
            return

        # ── Guard 2: Cooldown check ───────────────────────────────────────────
        remaining = self.seconds_until_eligible(workspace_id)
        if remaining > 0:
            logger.debug(
                "cognition.skipped.cooldown",
                workspace_id=workspace_id,
                trigger=trigger,
                remaining_s=round(remaining, 1),
            )
            await self._event_bus.emit(CognitionSkipped(
                workspace_id=workspace_id,
                reason="cooldown",
                trigger_event=trigger,
                next_eligible_s=remaining,
            ))
            return

        # ── Run ───────────────────────────────────────────────────────────────
        self._in_flight.add(workspace_id)
        await self._event_bus.emit(CognitionStarted(
            workspace_id=workspace_id,
            run_id=run_id,
            trigger_event=trigger,
        ))

        start = time.perf_counter()
        try:
            async with self._db_session_factory() as session:
                pipeline = self._pipeline_factory(session)
                report = await pipeline.analyze(
                    UUID(workspace_id),
                    force_refresh=True,
                    min_embedded_files=self._min_files,
                    triggered_by="background",
                )

            elapsed_ms = round((time.perf_counter() - start) * 1000, 2)
            self._last_run[workspace_id] = time.monotonic()

            await self._event_bus.emit(CognitionCompleted(
                workspace_id=workspace_id,
                run_id=run_id,
                analysis_time_ms=elapsed_ms,
                groups_count=len(report.semantic_groups),
                health_score=report.health_score.overall_score,
                health_tier=report.health_score.health_tier,
                trigger_event=trigger,
            ))

            logger.info(
                "cognition.completed",
                workspace_id=workspace_id,
                run_id=run_id,
                trigger=trigger,
                elapsed_ms=elapsed_ms,
                groups=len(report.semantic_groups),
                health_score=report.health_score.overall_score,
            )

        except InsufficientEmbeddingsError:
            logger.debug(
                "cognition.skipped.min_files",
                workspace_id=workspace_id,
                trigger=trigger,
                min_required=self._min_files,
            )
            await self._event_bus.emit(CognitionSkipped(
                workspace_id=workspace_id,
                reason="min_files",
                trigger_event=trigger,
            ))

        except NotFoundError:
            # Workspace deleted — stop silently
            logger.debug(
                "cognition.skipped.workspace_not_found",
                workspace_id=workspace_id,
            )

        except Exception as exc:
            logger.error(
                "cognition.failed",
                workspace_id=workspace_id,
                run_id=run_id,
                trigger=trigger,
                error=str(exc),
                exc_info=True,
            )
            await self._event_bus.emit(CognitionFailed(
                workspace_id=workspace_id,
                run_id=run_id,
                trigger_event=trigger,
                error_code="PIPELINE_ERROR",
                error_message=str(exc),
            ))

        finally:
            self._in_flight.discard(workspace_id)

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
    MemoryConsolidated,
)
from neuronvault.domain.models.memory import MemoryType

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
        cognition_engine: Any | None = None,
        memory_store: Any | None = None,
        relationship_graph: Any | None = None,
        timeline_recorder: Any | None = None,
        file_repo: Any | None = None,
    ) -> None:
        self._pipeline_factory = pipeline_factory
        self._event_bus = event_bus
        self._db_session_factory = db_session_factory
        self._cooldown_s = cooldown_s
        self._min_files = min_files
        # Phase 12: memory subsystem (all optional — degrade gracefully if absent)
        self._cognition_engine = cognition_engine
        self._memory_store = memory_store
        self._relationship_graph = relationship_graph
        self._timeline_recorder = timeline_recorder
        self._file_repo = file_repo

        # Per-workspace in-flight flag (workspace_id str → bool)
        self._in_flight: set[str] = set()
        # Per-workspace last-completed timestamp (workspace_id → monotonic seconds)
        self._last_run: dict[str, float] = {}
        # Per-workspace last health score (for timeline delta)
        self._last_health: dict[str, float] = {}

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

            health_score = report.health_score.overall_score
            group_count = len(report.semantic_groups)

            await self._event_bus.emit(CognitionCompleted(
                workspace_id=workspace_id,
                run_id=run_id,
                analysis_time_ms=elapsed_ms,
                groups_count=group_count,
                health_score=health_score,
                health_tier=report.health_score.health_tier,
                trigger_event=trigger,
            ))

            logger.info(
                "cognition.completed",
                workspace_id=workspace_id,
                run_id=run_id,
                trigger=trigger,
                elapsed_ms=elapsed_ms,
                groups=group_count,
                health_score=health_score,
            )

            # ── Phase 12: Memory consolidation ────────────────────────────────
            await self._consolidate_memory(
                workspace_id=workspace_id,
                run_id=run_id,
                report=report,
                health_score=health_score,
                group_count=group_count,
            )
            self._last_health[workspace_id] = health_score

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

    # ── Phase 12: Memory consolidation ───────────────────────────────────────

    async def _consolidate_memory(
        self,
        *,
        workspace_id: str,
        run_id: str,
        report: Any,
        health_score: float,
        group_count: int,
    ) -> None:
        """Run memory consolidation after a successful pipeline run.

        Fully guarded — any failure is logged but never propagates.
        """
        if not any([
            self._cognition_engine,
            self._memory_store,
            self._relationship_graph,
            self._timeline_recorder,
        ]):
            return  # Memory subsystem not wired — skip silently

        try:
            async with self._db_session_factory() as session:
                items_written = 0
                snapshot = None

                # ── 1. Project cognition ──────────────────────────────────────
                if self._cognition_engine and self._memory_store and self._file_repo:
                    try:
                        file_nodes = await self._load_file_node_dicts(
                            session, workspace_id
                        )
                        embedded_count = sum(
                            1 for fn in file_nodes if fn.get("is_embedded")
                        )
                        snapshot = self._cognition_engine.analyze(
                            workspace_id=workspace_id,
                            file_nodes=file_nodes,
                            embedded_count=embedded_count,
                            report_health=health_score,
                            report_group_count=group_count,
                        )

                        # Persist snapshot as structural_pattern memory
                        snap_value = self._cognition_engine.snapshot_to_memory_value(snapshot)
                        await self._memory_store.upsert_memory(
                            session,
                            workspace_id=workspace_id,
                            memory_type=MemoryType.STRUCTURAL_PATTERN,
                            key="_snapshot",
                            value=snap_value,
                            confidence=1.0,
                            evidence=[f"cognition_run:{run_id}"],
                            source="cognition_pipeline",
                        )
                        items_written += 1

                        # Persist tech stack signals as individual memory items
                        for tech in snapshot.tech_stack[:10]:
                            await self._memory_store.upsert_memory(
                                session,
                                workspace_id=workspace_id,
                                memory_type=MemoryType.TECH_STACK,
                                key=tech.name.lower().replace(" ", "_"),
                                value={"name": tech.name, "category": tech.category,
                                       "file_count": tech.file_count},
                                confidence=tech.confidence,
                                evidence=list(tech.evidence_files),
                                source="cognition_pipeline",
                            )
                            items_written += 1

                        # Persist project purpose if inferred
                        if snapshot.project_purpose:
                            await self._memory_store.upsert_memory(
                                session,
                                workspace_id=workspace_id,
                                memory_type=MemoryType.PROJECT_PURPOSE,
                                key="inferred",
                                value={"text": snapshot.project_purpose},
                                confidence=0.7,
                                evidence=[f"cognition_run:{run_id}"],
                                source="heuristic",
                            )
                            items_written += 1

                        # Activity areas from hotspots
                        for hotspot in snapshot.activity_hotspots[:5]:
                            await self._memory_store.upsert_memory(
                                session,
                                workspace_id=workspace_id,
                                memory_type=MemoryType.ACTIVE_AREA,
                                key=hotspot.path,
                                value={"activity_score": hotspot.activity_score,
                                       "is_directory": hotspot.is_directory},
                                confidence=hotspot.activity_score,
                                evidence=[f"cognition_run:{run_id}"],
                                source="cognition_pipeline",
                            )
                            items_written += 1

                        # Apply importance decay for activity items
                        await self._memory_store.decay_importance(
                            session, workspace_id=workspace_id
                        )
                        # Evict expired items
                        await self._memory_store.evict_expired(session)

                    except Exception as exc:
                        logger.warning(
                            "cognition.memory.project_cognition_failed",
                            workspace_id=workspace_id,
                            error=str(exc),
                        )

                # ── 2. Relationship graph rebuild ─────────────────────────────
                if self._relationship_graph:
                    try:
                        groups_data = [
                            {
                                "file_ids": [str(fid) for fid in group.file_ids],
                                "label": getattr(group, "label", ""),
                            }
                            for group in getattr(report, "semantic_groups", [])
                        ]
                        clusters_data = [
                            {
                                "file_ids": [str(fid) for fid in cluster.file_ids],
                                "cluster_type": getattr(cluster, "cluster_type", "duplicate"),
                            }
                            for cluster in getattr(report, "duplicate_clusters", [])
                        ]
                        # Build file_paths dict from file nodes if available
                        file_paths = {}
                        if self._file_repo:
                            file_paths = await self._load_file_paths(session, workspace_id)

                        await self._relationship_graph.build_from_report(
                            session,
                            workspace_id=workspace_id,
                            semantic_groups=groups_data,
                            duplicate_clusters=clusters_data,
                            semantic_neighbors=[],   # populated via context assembler
                            file_paths=file_paths,
                        )
                    except Exception as exc:
                        logger.warning(
                            "cognition.memory.relationship_graph_failed",
                            workspace_id=workspace_id,
                            error=str(exc),
                        )

                # ── 3. Timeline summary entry ─────────────────────────────────
                if self._timeline_recorder:
                    try:
                        file_count = len(getattr(report, "files", []) or [])
                        previous_health = self._last_health.get(workspace_id)
                        await self._timeline_recorder.record_cognition_summary(
                            session,
                            workspace_id=workspace_id,
                            health_score=health_score,
                            group_count=group_count,
                            previous_health=previous_health,
                            file_count=file_count,
                        )
                    except Exception as exc:
                        logger.warning(
                            "cognition.memory.timeline_failed",
                            workspace_id=workspace_id,
                            error=str(exc),
                        )

                # ── 4. Emit MemoryConsolidated event ──────────────────────────
                try:
                    await self._event_bus.emit(MemoryConsolidated(
                        workspace_id=workspace_id,
                        run_id=run_id,
                        items_upserted=items_written,
                        snapshot_version=datetime.now(tz=timezone.utc).isoformat(),
                        dominant_language=(
                            snapshot.dominant_language if snapshot else None
                        ),
                        project_maturity=(
                            snapshot.project_maturity if snapshot else None
                        ),
                    ))
                except Exception:
                    pass

                logger.info(
                    "cognition.memory.consolidated",
                    workspace_id=workspace_id,
                    run_id=run_id,
                    items_written=items_written,
                )

        except Exception as exc:
            logger.error(
                "cognition.memory.consolidation_failed",
                workspace_id=workspace_id,
                run_id=run_id,
                error=str(exc),
                exc_info=True,
            )

    async def _load_file_node_dicts(self, session: Any, workspace_id: str) -> list[dict]:
        """Load file node metadata as plain dicts for ProjectCognitionEngine."""
        try:
            from sqlalchemy import text
            result = await session.execute(
                text("""
                    SELECT id, path, name, extension, category,
                           size_bytes, last_modified_at, is_embedded, is_indexed
                    FROM file_nodes
                    WHERE workspace_id = :wid AND deleted_at IS NULL
                    LIMIT 1000
                """),
                {"wid": workspace_id},
            )
            rows = result.fetchall()
            return [
                {
                    "id": str(r[0]),
                    "path": r[1],
                    "name": r[2],
                    "extension": r[3],
                    "category": r[4],
                    "size_bytes": r[5],
                    "last_modified_at": r[6],
                    "is_embedded": bool(r[7]),
                    "is_indexed": bool(r[8]),
                }
                for r in rows
            ]
        except Exception as exc:
            logger.warning("runner.load_file_nodes_failed", error=str(exc))
            return []

    async def _load_file_paths(self, session: Any, workspace_id: str) -> dict[str, str]:
        """Load {file_id: relative_path} for relationship graph builds."""
        try:
            from sqlalchemy import text
            result = await session.execute(
                text("""
                    SELECT id, path FROM file_nodes
                    WHERE workspace_id = :wid AND deleted_at IS NULL
                    LIMIT 1000
                """),
                {"wid": workspace_id},
            )
            return {str(r[0]): r[1] for r in result.fetchall()}
        except Exception:
            return {}

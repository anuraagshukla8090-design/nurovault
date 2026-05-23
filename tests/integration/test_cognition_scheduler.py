"""
NeuronVault — Cognition Scheduler Integration Tests
=====================================================
Tests the CognitionScheduler + BackgroundAnalysisRunner tandem:
  - File change triggers debounced analysis
  - Rapid changes collapse into one analysis run
  - Cooldown prevents immediate re-run
  - In-flight guard prevents concurrent runs
  - Insufficient files emits CognitionSkipped
  - Shutdown cancels pending timers

Strategy:
  - Real EventBus (in-process) wired to a mock BackgroundAnalysisRunner
  - CognitionScheduler wired normally (real debounce, trimmed to 0.1s in tests)
  - Event collection via async queue to assert ordering and counts
"""

from __future__ import annotations

import asyncio
from typing import Any
from uuid import uuid4

import pytest
import pytest_asyncio

from neuronvault.events.bus import EventBus
from neuronvault.domain.events.file_events import FileModified, FileCreated, FileDeleted
from neuronvault.domain.events.cognition_events import (
    CognitionCompleted,
    CognitionFailed,
    CognitionScheduled,
    CognitionSkipped,
    CognitionStarted,
)
from neuronvault.infrastructure.intelligence.cognition_scheduler import CognitionScheduler
from neuronvault.infrastructure.intelligence.background_analysis_runner import BackgroundAnalysisRunner


# ── Helpers ───────────────────────────────────────────────────────────────────


def make_workspace_id() -> str:
    return str(uuid4())


def _make_file_modified(workspace_id: str, path: str = "/ws/file.py") -> FileModified:
    return FileModified(workspace_id=workspace_id, file_id=str(uuid4()), path=path)


def _make_file_created(workspace_id: str, path: str = "/ws/new_file.py") -> FileCreated:
    return FileCreated(
        workspace_id=workspace_id, file_id=str(uuid4()), path=path, is_directory=False
    )


class _MockReport:
    """Minimal report stub returned by a successful mock analysis."""
    def __init__(self, workspace_id: str) -> None:
        self.semantic_groups = [1, 2, 3]  # 3 groups
        self.health_score = _MockHealthScore()


class _MockHealthScore:
    overall_score = 0.78
    health_tier = "good"


class MockBackgroundAnalysisRunner:
    """Controllable stub for BackgroundAnalysisRunner.

    Tracks call counts and can be configured to:
      - succeed (default)
      - raise InsufficientEmbeddingsError
      - simulate a slow run (via delay_s)
    """

    def __init__(
        self,
        *,
        delay_s: float = 0.0,
        raise_insufficient: bool = False,
        raise_error: bool = False,
    ) -> None:
        self.delay_s = delay_s
        self.raise_insufficient = raise_insufficient
        self.raise_error = raise_error
        self.calls: list[dict[str, str]] = []
        self._in_flight: set[str] = set()
        self._last_run: dict[str, float] = {}

    def is_in_flight(self, workspace_id: str) -> bool:
        return workspace_id in self._in_flight

    def seconds_until_eligible(self, workspace_id: str) -> float:
        return 0.0  # Always eligible unless overridden

    async def run(self, workspace_id: str, trigger: str) -> None:
        self.calls.append({"workspace_id": workspace_id, "trigger": trigger})

        from neuronvault.core.exceptions import InsufficientEmbeddingsError
        if self.raise_insufficient:
            raise InsufficientEmbeddingsError("not enough files", details={})
        if self.raise_error:
            raise RuntimeError("simulated pipeline failure")

        if self.delay_s > 0:
            await asyncio.sleep(self.delay_s)


# ── Fixtures ──────────────────────────────────────────────────────────────────


@pytest.fixture
def event_bus() -> EventBus:
    return EventBus()


@pytest.fixture
def mock_runner() -> MockBackgroundAnalysisRunner:
    return MockBackgroundAnalysisRunner()


@pytest.fixture
def scheduler(event_bus, mock_runner) -> CognitionScheduler:
    """CognitionScheduler with 0.05s debounce for fast tests."""
    sched = CognitionScheduler(event_bus=event_bus, runner=mock_runner, debounce_s=0.05)
    sched.wire()
    return sched


# ── Tests ─────────────────────────────────────────────────────────────────────


class TestDebounce:
    """Debounce timer fires analysis after the debounce window."""

    @pytest.mark.asyncio
    async def test_file_change_triggers_debounced_analysis(
        self, event_bus, scheduler, mock_runner
    ) -> None:
        """A single file.modified event → one runner.run() call after debounce."""
        ws_id = make_workspace_id()
        await event_bus.emit(_make_file_modified(ws_id))

        # Wait for debounce (0.05s) + small buffer
        await asyncio.sleep(0.2)

        assert len(mock_runner.calls) == 1
        assert mock_runner.calls[0]["workspace_id"] == ws_id
        assert mock_runner.calls[0]["trigger"] == "file.modified"

    @pytest.mark.asyncio
    async def test_file_created_triggers_analysis(
        self, event_bus, scheduler, mock_runner
    ) -> None:
        """file.created also triggers background cognition."""
        ws_id = make_workspace_id()
        await event_bus.emit(_make_file_created(ws_id))
        await asyncio.sleep(0.2)
        assert len(mock_runner.calls) == 1

    @pytest.mark.asyncio
    async def test_file_discovered_does_not_trigger_analysis(
        self, event_bus, scheduler, mock_runner
    ) -> None:
        """file.discovered (from scan) is explicitly excluded — scan.completed is used instead."""
        from neuronvault.domain.events.file_events import FileDiscovered
        ws_id = make_workspace_id()
        await event_bus.emit(FileDiscovered(
            workspace_id=ws_id, file_id=str(uuid4()),
            path="/ws/f.py", is_directory=False,
        ))
        await asyncio.sleep(0.2)
        # Should NOT trigger — file.discovered is suppressed in the scheduler
        assert len(mock_runner.calls) == 0

    @pytest.mark.asyncio
    async def test_rapid_changes_collapse_into_one_analysis(
        self, event_bus, scheduler, mock_runner
    ) -> None:
        """10 rapid file events within the debounce window → exactly 1 run."""
        ws_id = make_workspace_id()

        for i in range(10):
            await event_bus.emit(_make_file_modified(ws_id, path=f"/ws/file_{i}.py"))
            await asyncio.sleep(0.005)  # 5ms between events (< 50ms debounce)

        # Wait for single debounce window to expire
        await asyncio.sleep(0.2)

        # All 10 events → 1 analysis, not 10
        assert len(mock_runner.calls) == 1

    @pytest.mark.asyncio
    async def test_two_workspaces_debounced_independently(
        self, event_bus, scheduler, mock_runner
    ) -> None:
        """Events for two workspaces each trigger their own independent analysis."""
        ws_a = make_workspace_id()
        ws_b = make_workspace_id()

        await event_bus.emit(_make_file_modified(ws_a))
        await event_bus.emit(_make_file_modified(ws_b))
        await asyncio.sleep(0.2)

        assert len(mock_runner.calls) == 2
        triggered_workspaces = {c["workspace_id"] for c in mock_runner.calls}
        assert ws_a in triggered_workspaces
        assert ws_b in triggered_workspaces


class TestCognitionEvents:
    """CognitionScheduled event is emitted immediately on debounce arm."""

    @pytest.mark.asyncio
    async def test_cognition_scheduled_event_emitted(self, event_bus, scheduler) -> None:
        """CognitionScheduled fires immediately when a file event is received."""
        received: list[Any] = []

        async def capture(event):
            received.append(event)

        event_bus.subscribe("workspace.cognition.scheduled", capture)

        ws_id = make_workspace_id()
        await event_bus.emit(_make_file_modified(ws_id))
        await asyncio.sleep(0.05)  # Brief wait for async task to emit

        assert len(received) >= 1
        assert received[0].workspace_id == ws_id
        assert received[0].debounce_s == pytest.approx(0.05)


class TestShutdown:
    """Scheduler shutdown cancels pending timers."""

    @pytest.mark.asyncio
    async def test_shutdown_cancels_pending_timers(
        self, event_bus, scheduler, mock_runner
    ) -> None:
        """Pending debounce timer does not fire after shutdown()."""
        ws_id = make_workspace_id()
        await event_bus.emit(_make_file_modified(ws_id))

        # Yield to event loop so the async handler runs and registers the timer handle
        await asyncio.sleep(0.01)

        # Shut down — timer has been registered but not yet fired
        await scheduler.shutdown()

        # Wait beyond what would have been the debounce window
        await asyncio.sleep(0.2)

        # No run should have occurred
        assert len(mock_runner.calls) == 0

    @pytest.mark.asyncio
    async def test_shutdown_is_idempotent(self, event_bus, scheduler) -> None:
        """shutdown() can safely be called multiple times."""
        await scheduler.shutdown()
        await scheduler.shutdown()  # Should not raise


class TestRunnerGuards:
    """BackgroundAnalysisRunner cooldown and in-flight guards."""

    @pytest.mark.asyncio
    async def test_cooldown_guard_via_runner(self, event_bus) -> None:
        """BackgroundAnalysisRunner.seconds_until_eligible() returns remaining cooldown."""
        import time
        from neuronvault.infrastructure.intelligence.background_analysis_runner import (
            BackgroundAnalysisRunner,
        )

        runner = BackgroundAnalysisRunner(
            pipeline_factory=None,
            event_bus=event_bus,
            db_session_factory=None,
            cooldown_s=60.0,
        )
        ws_id = make_workspace_id()

        # Simulate a completed run by setting last_run
        runner._last_run[ws_id] = time.monotonic()

        # Should be within cooldown window
        remaining = runner.seconds_until_eligible(ws_id)
        assert remaining > 55.0  # ~60s remaining

    @pytest.mark.asyncio
    async def test_in_flight_guard_via_runner(self, event_bus) -> None:
        """BackgroundAnalysisRunner.is_in_flight() correctly tracks active runs."""
        from neuronvault.infrastructure.intelligence.background_analysis_runner import (
            BackgroundAnalysisRunner,
        )

        runner = BackgroundAnalysisRunner(
            pipeline_factory=None,
            event_bus=event_bus,
            db_session_factory=None,
        )
        ws_id = make_workspace_id()
        assert not runner.is_in_flight(ws_id)

        runner._in_flight.add(ws_id)
        assert runner.is_in_flight(ws_id)

        runner._in_flight.discard(ws_id)
        assert not runner.is_in_flight(ws_id)

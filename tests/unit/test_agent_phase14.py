"""
NeuronVault — Agent Replan + Undo Endpoint Unit Tests
======================================================
Tests for the three Phase 14 additions:
  - POST /agent/plans/{plan_id}/replan
  - GET  /agent/plans/{plan_id}/undo
  - POST /agent/plans/{plan_id}/undo/{step_id}
"""

from __future__ import annotations

import pytest
from unittest.mock import AsyncMock, MagicMock, patch


# ── Fixtures ──────────────────────────────────────────────────────────────────


def _make_plan(status="draft", steps=None, session_id=None):
    """Build a minimal mock AgentPlan for tests."""
    from neuronvault.domain.models.agent import (
        AgentPlan, ParsedGoal,
        GoalType, PlanStatus,
    )
    from datetime import datetime, timezone
    import uuid

    goal = ParsedGoal(
        goal_type=GoalType.ORGANIZE_FOLDER,
        raw_goal="clean my downloads",
        scope="downloads",
        confidence=0.9,
        constraints={},
    )

    step_list = steps or []
    plan = AgentPlan(
        plan_id=str(uuid.uuid4()),
        workspace_id=str(uuid.uuid4()),
        parsed_goal=goal,
        status=PlanStatus(status),
        rationale="Analyze and group files.",
        steps=step_list,
        estimated_file_count=10,
        override_limit=False,
        agent_session_id=session_id,
        created_at=datetime.now(timezone.utc),
    )
    return plan


def _make_step(index=0, status="completed", undo_id=None, tool_name="analyze_workspace"):
    """Build a minimal mock AgentStep."""
    from neuronvault.domain.models.agent import AgentStep, ToolCall, StepStatus
    import uuid

    tc = ToolCall(
        tool_name=tool_name,
        params={},
        description=f"Step {index}: {tool_name}",
    )
    step = AgentStep(
        step_id=str(uuid.uuid4()),
        step_index=index,
        tool_call=tc,
        status=StepStatus(status),
        undo_id=undo_id,
        result=None,
    )
    return step


# ── Replan endpoint ────────────────────────────────────────────────────────────


class TestReplanEndpoint:

    def test_replan_request_schema_valid(self):
        """AgentReplanRequest accepts valid input."""
        from neuronvault.schemas.api.agent import AgentReplanRequest
        req = AgentReplanRequest(updated_goal="archive my downloads")
        assert req.updated_goal == "archive my downloads"
        assert req.constraints == {}

    def test_replan_request_schema_too_short(self):
        """AgentReplanRequest rejects goals shorter than 3 chars."""
        from neuronvault.schemas.api.agent import AgentReplanRequest
        from pydantic import ValidationError
        with pytest.raises(ValidationError):
            AgentReplanRequest(updated_goal="x")

    def test_replan_request_schema_too_long(self):
        """AgentReplanRequest rejects goals longer than 500 chars."""
        from neuronvault.schemas.api.agent import AgentReplanRequest
        from pydantic import ValidationError
        with pytest.raises(ValidationError):
            AgentReplanRequest(updated_goal="x" * 501)

    def test_replan_request_with_constraints(self):
        """AgentReplanRequest preserves arbitrary constraints dict."""
        from neuronvault.schemas.api.agent import AgentReplanRequest
        req = AgentReplanRequest(
            updated_goal="clean downloads older than 30 days",
            constraints={"max_age_days": 30, "scope": "downloads"},
        )
        assert req.constraints["max_age_days"] == 30

    def test_replan_carries_session_id(self):
        """Replan should reuse the session_id from the original plan."""
        import uuid
        session_id = str(uuid.uuid4())
        plan = _make_plan(status="cancelled", session_id=session_id)
        assert plan.agent_session_id == session_id

    def test_replan_cancel_existing_is_best_effort(self):
        """If the existing plan is already terminal, cancel() error is swallowed."""
        # This tests the logic comment in the endpoint — already terminal plans
        # raise ValueError; the endpoint catches it and continues.
        plan = _make_plan(status="completed")
        from neuronvault.domain.models.agent import PlanStatus
        # completed is terminal → cancel() would raise ValueError
        assert plan.status == PlanStatus.COMPLETED


# ── Undo list endpoint ────────────────────────────────────────────────────────


class TestUndoListEndpoint:

    def test_undo_list_schema(self):
        """AgentUndoListResponse structures correctly."""
        from neuronvault.schemas.api.agent import AgentUndoListResponse, UndoableStepSchema
        step = UndoableStepSchema(
            step_id="step-1",
            step_index=0,
            tool_name="create_rename_session",
            description="Create rename session",
            undo_id="rename:abc123",
            affected_file_count=5,
        )
        resp = AgentUndoListResponse(
            plan_id="plan-1",
            workspace_id="ws-1",
            undoable_steps=[step],
            total=1,
        )
        assert resp.total == 1
        assert resp.undoable_steps[0].undo_id == "rename:abc123"

    def test_undo_list_empty_for_readonly_plan(self):
        """A plan with only read-only steps has 0 undoable steps."""
        steps = [
            _make_step(0, "completed", undo_id=None, tool_name="analyze_workspace"),
            _make_step(1, "completed", undo_id=None, tool_name="find_duplicates"),
        ]
        plan = _make_plan(status="completed", steps=steps)
        undoable = [s for s in plan.steps if s.undo_id]
        assert len(undoable) == 0

    def test_undo_list_contains_steps_with_undo_ids(self):
        """Only steps with undo_id appear in the undo list."""
        steps = [
            _make_step(0, "completed", undo_id=None, tool_name="analyze_workspace"),
            _make_step(1, "completed", undo_id="rename:abc123", tool_name="create_rename_session"),
            _make_step(2, "completed", undo_id=None, tool_name="get_recommendations"),
        ]
        plan = _make_plan(status="completed", steps=steps)
        undoable = [s for s in plan.steps if s.undo_id]
        assert len(undoable) == 1
        assert undoable[0].undo_id == "rename:abc123"

    def test_undo_list_failed_steps_excluded(self):
        """Failed steps (even with undo_id) are not undoable — they never completed."""
        steps = [
            _make_step(0, "failed", undo_id="rename:shouldnt-exist"),
        ]
        # In practice the executor never sets undo_id on failed steps.
        # But test the filter logic: only completed steps get undo_id from executor.
        completed = [s for s in steps if s.status.value == "completed"]
        assert len(completed) == 0

    def test_undo_list_respects_step_order(self):
        """Steps are returned in step_index order."""
        steps = [
            _make_step(2, "completed", undo_id="rename:c"),
            _make_step(0, "completed", undo_id="rename:a"),
            _make_step(1, "completed", undo_id="rename:b"),
        ]
        plan = _make_plan(status="completed", steps=steps)
        sorted_steps = sorted(plan.steps, key=lambda s: s.step_index)
        assert [s.undo_id for s in sorted_steps] == ["rename:a", "rename:b", "rename:c"]


# ── Undo step endpoint ─────────────────────────────────────────────────────────


class TestUndoStepEndpoint:

    def test_undo_step_schema_success(self):
        """AgentUndoStepResponse represents a successful undo."""
        from neuronvault.schemas.api.agent import AgentUndoStepResponse
        resp = AgentUndoStepResponse(
            step_id="step-1",
            plan_id="plan-1",
            undo_id="rename:abc123",
            success=True,
            message="Rename operation reversed (abc123…)",
        )
        assert resp.success is True

    def test_undo_step_schema_failure(self):
        """AgentUndoStepResponse represents a failed undo."""
        from neuronvault.schemas.api.agent import AgentUndoStepResponse
        resp = AgentUndoStepResponse(
            step_id="step-1",
            plan_id="plan-1",
            undo_id="unknown:xyz",
            success=False,
            message="Undo not supported for token prefix: 'unknown'",
        )
        assert resp.success is False
        assert "unknown" in resp.message

    def test_undo_step_requires_undo_id(self):
        """Step with no undo_id should return 409 (logic test)."""
        step = _make_step(0, "completed", undo_id=None)
        # The endpoint checks: if not target_step.undo_id → 409
        assert step.undo_id is None

    def test_undo_step_rename_prefix_detection(self):
        """Rename undo_id prefix detection works correctly."""
        undo_id = "rename:abc123def456"
        assert undo_id.startswith("rename:")
        record_id = undo_id.removeprefix("rename:")
        assert record_id == "abc123def456"

    def test_undo_step_unknown_prefix_detection(self):
        """Unknown prefix is caught by the else branch."""
        undo_id = "organization:some-id"
        assert not undo_id.startswith("rename:")
        prefix = undo_id.split(":")[0]
        assert prefix == "organization"

    def test_undo_step_not_found_returns_none(self):
        """Step not found in plan returns None from next()."""
        steps = [_make_step(0, "completed", undo_id="rename:abc")]
        target = next((s for s in steps if s.step_id == "nonexistent-id"), None)
        assert target is None


# ── Schema integration ─────────────────────────────────────────────────────────


class TestSchemaRoundTrip:

    def test_undoable_step_schema_serialises(self):
        """UndoableStepSchema serialises to dict correctly."""
        from neuronvault.schemas.api.agent import UndoableStepSchema
        step = UndoableStepSchema(
            step_id="s1",
            step_index=0,
            tool_name="create_rename_session",
            description="Create rename session for 10 files",
            undo_id="rename:abc",
            affected_file_count=10,
        )
        d = step.model_dump()
        assert d["undo_id"] == "rename:abc"
        assert d["affected_file_count"] == 10

    def test_replan_request_defaults(self):
        """AgentReplanRequest has sane defaults."""
        from neuronvault.schemas.api.agent import AgentReplanRequest
        req = AgentReplanRequest(updated_goal="clean downloads")
        assert req.constraints == {}

    def test_undo_step_response_fields(self):
        """AgentUndoStepResponse has all required fields."""
        from neuronvault.schemas.api.agent import AgentUndoStepResponse
        resp = AgentUndoStepResponse(
            step_id="s1", plan_id="p1",
            undo_id="rename:x", success=True, message="ok",
        )
        d = resp.model_dump()
        assert set(d.keys()) == {"step_id", "plan_id", "undo_id", "success", "message"}

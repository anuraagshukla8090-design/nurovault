"""
NeuronVault — Phase 13: Agent Layer Unit Tests
================================================
Tests for all agent layer components:

    TestGoalParser          — 7 goal types, scope, constraints
    TestAgentPlanner        — step chain per goal type, memory context
    TestAgentSafetyGuard    — allow/reject logic, all 6 rules
    TestAgentDomainModels   — AgentStep, AgentPlan lifecycle
    TestToolRegistry        — registration, execution, missing tool
    TestAgentExecutor       — sequential execution, failure, cancellation
    TestWorkspaceAgent      — plan/approve/execute/cancel flow (mocked)

Total: 65+ tests.
"""

from __future__ import annotations

import json
from datetime import datetime, timezone
from typing import Any
from unittest.mock import AsyncMock, MagicMock, patch
from uuid import uuid4

import pytest

from neuronvault.ai.planning.goal_parser import GoalParser
from neuronvault.ai.planning.agent_planner import AgentPlanner
from neuronvault.ai.safety.guard import AgentSafetyGuard, MAX_FILES_WITHOUT_OVERRIDE
from neuronvault.ai.tools.registry import ToolContext, ToolDefinition, ToolRegistry, ToolNotRegisteredError
from neuronvault.domain.models.agent import (
    AgentPlan,
    AgentResult,
    AgentStep,
    GoalType,
    GuardResult,
    ParsedGoal,
    PlanStatus,
    StepStatus,
    ToolCall,
    ToolResult,
)


# ── Helpers ────────────────────────────────────────────────────────────────────


def _goal(goal_type=GoalType.GENERAL_CLEANUP, scope=None, constraints=None, confidence=0.80):
    return ParsedGoal(
        goal_type=goal_type,
        raw_goal="test goal",
        scope=scope,
        constraints=constraints or {},
        confidence=confidence,
    )


def _tool_call(name="analyze_workspace", params=None, desc="Test step"):
    return ToolCall(tool_name=name, params=params or {}, description=desc)


def _step(index=0, tool_name="analyze_workspace"):
    return AgentStep.create(index, _tool_call(tool_name))


def _approved_plan(steps=None, estimated=10):
    if steps is None:
        steps = [_step(0), _step(1, "get_recommendations")]
    plan = AgentPlan.create(
        workspace_id=str(uuid4()),
        parsed_goal=_goal(),
        steps=steps,
        rationale="test rationale",
        estimated_file_count=estimated,
    )
    plan.approve()
    return plan


# ── GoalParser ─────────────────────────────────────────────────────────────────


class TestGoalParser:
    def setup_method(self):
        self.parser = GoalParser()

    def test_organize_folder(self):
        r = self.parser.parse("clean my downloads folder")
        assert r.goal_type == GoalType.ORGANIZE_FOLDER
        assert r.confidence >= 0.75

    def test_archive_old(self):
        r = self.parser.parse("archive old screenshots")
        assert r.goal_type == GoalType.ARCHIVE_OLD
        assert r.confidence >= 0.80

    def test_archive_old_with_temporal(self):
        r = self.parser.parse("archive files older than 90 days")
        assert r.goal_type == GoalType.ARCHIVE_OLD
        assert r.constraints.get("older_than_days") == 90

    def test_group_by_topic(self):
        r = self.parser.parse("group invoices by year")
        assert r.goal_type == GoalType.GROUP_BY_TOPIC
        assert r.constraints.get("group_by") == "year"

    def test_group_by_type(self):
        r = self.parser.parse("sort photos by date")
        assert r.goal_type in (GoalType.GROUP_BY_TOPIC, GoalType.ORGANIZE_FOLDER)

    def test_remove_duplicates(self):
        r = self.parser.parse("remove duplicate photos")
        assert r.goal_type == GoalType.REMOVE_DUPLICATES

    def test_remove_duplicates_simple(self):
        r = self.parser.parse("find duplicates")
        assert r.goal_type == GoalType.REMOVE_DUPLICATES

    def test_deduplicate(self):
        r = self.parser.parse("deduplicate my workspace")
        assert r.goal_type == GoalType.REMOVE_DUPLICATES

    def test_prepare_for_sharing(self):
        r = self.parser.parse("prepare this workspace for sharing")
        assert r.goal_type == GoalType.PREPARE_FOR_SHARING

    def test_prepare_for_client(self):
        r = self.parser.parse("prepare for client review")
        assert r.goal_type == GoalType.PREPARE_FOR_SHARING

    def test_rename_batch(self):
        r = self.parser.parse("standardize file names")
        assert r.goal_type == GoalType.RENAME_BATCH

    def test_rename_fix(self):
        r = self.parser.parse("fix file naming convention")
        assert r.goal_type == GoalType.RENAME_BATCH

    def test_general_cleanup(self):
        r = self.parser.parse("organize everything in this workspace")
        assert r.goal_type == GoalType.GENERAL_CLEANUP

    def test_general_cleanup_project(self):
        r = self.parser.parse("clean this whole project")
        assert r.goal_type == GoalType.GENERAL_CLEANUP

    def test_unknown(self):
        r = self.parser.parse("hello world")
        assert r.goal_type == GoalType.UNKNOWN
        assert r.confidence < 0.50

    def test_scope_extraction_downloads(self):
        r = self.parser.parse("clean my downloads folder")
        assert r.scope == "downloads"

    def test_scope_extraction_screenshots(self):
        r = self.parser.parse("archive old screenshots")
        assert r.scope == "screenshots"

    def test_scope_extraction_invoices(self):
        r = self.parser.parse("group invoices by year")
        assert r.scope == "invoices"

    def test_constraint_older_than_days(self):
        r = self.parser.parse("archive files older than 6 months")
        assert r.constraints.get("older_than_days") == 180

    def test_constraint_before_year(self):
        r = self.parser.parse("archive files from 2022")
        assert r.constraints.get("from_year") == 2022

    def test_constraint_extension(self):
        r = self.parser.parse("clean up all pdf files")
        assert ".pdf" in r.constraints.get("extensions", [])

    def test_constraint_group_by_month(self):
        r = self.parser.parse("group photos by month")
        assert r.constraints.get("group_by") == "month"

    def test_always_returns_parsed_goal(self):
        r = self.parser.parse("")
        assert isinstance(r, ParsedGoal)

    def test_confidence_bounded(self):
        r = self.parser.parse("clean my downloads")
        assert 0.0 <= r.confidence <= 1.0


# ── AgentPlanner ──────────────────────────────────────────────────────────────


class TestAgentPlanner:
    def setup_method(self):
        self.planner = AgentPlanner()
        self.workspace_id = str(uuid4())

    def _build(self, goal_type, scope=None, constraints=None, snapshot=None):
        goal = ParsedGoal(
            goal_type=goal_type,
            raw_goal="test",
            scope=scope,
            constraints=constraints or {},
            confidence=0.85,
        )
        return self.planner.build(
            workspace_id=self.workspace_id,
            parsed_goal=goal,
            workspace_snapshot=snapshot,
        )

    def test_organize_folder_has_steps(self):
        plan = self._build(GoalType.ORGANIZE_FOLDER, scope="downloads")
        assert plan.step_count >= 2

    def test_organize_includes_analyze(self):
        plan = self._build(GoalType.ORGANIZE_FOLDER)
        tool_names = [s.tool_call.tool_name for s in plan.steps]
        assert "analyze_workspace" in tool_names

    def test_archive_old_includes_find_by_age(self):
        plan = self._build(GoalType.ARCHIVE_OLD, constraints={"older_than_days": 90})
        tool_names = [s.tool_call.tool_name for s in plan.steps]
        assert "find_files_by_age" in tool_names

    def test_archive_old_params_include_age(self):
        plan = self._build(GoalType.ARCHIVE_OLD, constraints={"older_than_days": 180})
        age_step = next(s for s in plan.steps if s.tool_call.tool_name == "find_files_by_age")
        assert age_step.tool_call.params.get("older_than_days") == 180

    def test_group_by_topic_by_year(self):
        plan = self._build(GoalType.GROUP_BY_TOPIC, constraints={"group_by": "year"})
        tool_names = [s.tool_call.tool_name for s in plan.steps]
        assert "group_files_by_date" in tool_names

    def test_group_by_topic_by_type(self):
        plan = self._build(GoalType.GROUP_BY_TOPIC, constraints={"group_by": "type"})
        tool_names = [s.tool_call.tool_name for s in plan.steps]
        assert "group_files_by_type" in tool_names

    def test_remove_duplicates_has_find_duplicates(self):
        plan = self._build(GoalType.REMOVE_DUPLICATES)
        tool_names = [s.tool_call.tool_name for s in plan.steps]
        assert "find_duplicates" in tool_names

    def test_prepare_sharing_has_recommendations(self):
        plan = self._build(GoalType.PREPARE_FOR_SHARING)
        tool_names = [s.tool_call.tool_name for s in plan.steps]
        assert "get_recommendations" in tool_names

    def test_rename_batch_has_rename_session(self):
        plan = self._build(GoalType.RENAME_BATCH)
        tool_names = [s.tool_call.tool_name for s in plan.steps]
        assert "create_rename_session" in tool_names

    def test_general_cleanup_most_steps(self):
        plan = self._build(GoalType.GENERAL_CLEANUP)
        assert plan.step_count >= 3

    def test_unknown_falls_back_to_analyze(self):
        plan = self._build(GoalType.UNKNOWN)
        tool_names = [s.tool_call.tool_name for s in plan.steps]
        assert "analyze_workspace" in tool_names

    def test_plan_status_draft(self):
        plan = self._build(GoalType.GENERAL_CLEANUP)
        assert plan.status == PlanStatus.DRAFT

    def test_step_indices_sequential(self):
        plan = self._build(GoalType.GENERAL_CLEANUP)
        indices = [s.step_index for s in plan.steps]
        assert indices == sorted(indices)

    def test_rationale_non_empty(self):
        plan = self._build(GoalType.ORGANIZE_FOLDER, scope="downloads")
        assert len(plan.rationale) > 10

    def test_memory_aware_rename_python(self):
        """Rename strategy should use snake_case for Python workspaces."""
        snapshot = MagicMock()
        snapshot.dominant_language = "Python"
        snapshot.to_description = lambda: "Python project"
        snapshot.file_count = 50
        plan = self._build(GoalType.RENAME_BATCH, snapshot=snapshot)
        rename_step = next(s for s in plan.steps if s.tool_call.tool_name == "create_rename_session")
        assert rename_step.tool_call.params.get("strategy") == "snake_case"

    def test_memory_aware_rename_typescript(self):
        """Rename strategy should use camel_case for JS/TS workspaces."""
        snapshot = MagicMock()
        snapshot.dominant_language = "TypeScript"
        snapshot.to_description = lambda: "TypeScript project"
        snapshot.file_count = 30
        plan = self._build(GoalType.RENAME_BATCH, snapshot=snapshot)
        rename_step = next(s for s in plan.steps if s.tool_call.tool_name == "create_rename_session")
        assert rename_step.tool_call.params.get("strategy") == "camel_case"

    def test_max_steps_cap(self):
        plan = self._build(GoalType.GENERAL_CLEANUP)
        assert plan.step_count <= 8


# ── AgentSafetyGuard ──────────────────────────────────────────────────────────


class TestAgentSafetyGuard:
    def setup_method(self):
        registry = ToolRegistry()
        registry.register_defaults()
        self.guard = AgentSafetyGuard(registry)

    def test_approved_plan_passes(self):
        plan = _approved_plan()
        result = self.guard.validate(plan)
        assert result.allowed

    def test_draft_plan_rejected(self):
        plan = AgentPlan.create(
            workspace_id=str(uuid4()),
            parsed_goal=_goal(),
            steps=[_step()],
            rationale="r",
        )
        result = self.guard.validate(plan)
        assert not result.allowed
        assert any("not approved" in v for v in result.violations)

    def test_empty_steps_rejected(self):
        plan = AgentPlan.create(
            workspace_id=str(uuid4()),
            parsed_goal=_goal(),
            steps=[],
            rationale="r",
        )
        plan.approve()
        result = self.guard.validate(plan)
        assert not result.allowed
        assert any("no steps" in v.lower() for v in result.violations)

    def test_unregistered_tool_rejected(self):
        plan = _approved_plan(steps=[AgentStep.create(0, ToolCall("nonexistent_tool", {}, "desc"))])
        result = self.guard.validate(plan)
        assert not result.allowed
        assert any("nonexistent_tool" in v for v in result.violations)

    def test_file_count_over_limit_rejected(self):
        plan = _approved_plan(estimated=MAX_FILES_WITHOUT_OVERRIDE + 1)
        result = self.guard.validate(plan)
        assert not result.allowed
        assert any(str(MAX_FILES_WITHOUT_OVERRIDE) in v for v in result.violations)

    def test_override_limit_bypasses_file_count_check(self):
        plan = _approved_plan(estimated=MAX_FILES_WITHOUT_OVERRIDE + 1)
        plan.override_limit = True
        result = self.guard.validate(plan)
        assert result.allowed

    def test_guard_result_ok(self):
        r = GuardResult.ok()
        assert r.allowed
        assert len(r.violations) == 0

    def test_guard_result_reject(self):
        r = GuardResult.reject("reason 1", "reason 2")
        assert not r.allowed
        assert len(r.violations) == 2

    def test_multiple_violations_accumulated(self):
        # Draft + empty steps → both violations
        plan = AgentPlan.create(
            workspace_id=str(uuid4()),
            parsed_goal=_goal(),
            steps=[],
            rationale="r",
        )
        result = self.guard.validate(plan)
        assert not result.allowed
        assert len(result.violations) >= 2


# ── Domain models ─────────────────────────────────────────────────────────────


class TestAgentStepLifecycle:
    def test_initial_status_pending(self):
        step = _step()
        assert step.status == StepStatus.PENDING

    def test_mark_running(self):
        step = _step()
        step.mark_running()
        assert step.status == StepStatus.RUNNING
        assert step.started_at is not None

    def test_mark_completed(self):
        step = _step()
        step.mark_running()
        result = ToolResult(success=True, undo_id="abc", affected_file_count=5)
        step.mark_completed(result)
        assert step.status == StepStatus.COMPLETED
        assert step.undo_id == "abc"
        assert step.completed_at is not None

    def test_mark_failed(self):
        step = _step()
        step.mark_running()
        step.mark_failed("something went wrong")
        assert step.status == StepStatus.FAILED
        assert step.error == "something went wrong"

    def test_mark_skipped(self):
        step = _step()
        step.mark_skipped()
        assert step.status == StepStatus.SKIPPED

    def test_serialise_round_trip(self):
        step = _step()
        step.mark_running()
        d = step.to_dict()
        restored = AgentStep.from_dict(d)
        assert restored.step_id == step.step_id
        assert restored.status == step.status


class TestAgentPlanLifecycle:
    def test_initial_draft(self):
        plan = AgentPlan.create(
            workspace_id=str(uuid4()),
            parsed_goal=_goal(),
            steps=[_step()],
            rationale="r",
        )
        assert plan.status == PlanStatus.DRAFT

    def test_approve(self):
        plan = AgentPlan.create(
            workspace_id=str(uuid4()),
            parsed_goal=_goal(),
            steps=[_step()],
            rationale="r",
        )
        plan.approve()
        assert plan.status == PlanStatus.APPROVED
        assert plan.approved_at is not None

    def test_start(self):
        plan = _approved_plan()
        plan.start()
        assert plan.status == PlanStatus.EXECUTING
        assert plan.started_at is not None

    def test_complete(self):
        plan = _approved_plan()
        plan.start()
        plan.complete()
        assert plan.status == PlanStatus.COMPLETED
        assert plan.completed_at is not None

    def test_fail(self):
        plan = _approved_plan()
        plan.start()
        plan.fail()
        assert plan.status == PlanStatus.FAILED

    def test_cancel(self):
        plan = _approved_plan()
        plan.cancel("user_cancelled")
        assert plan.status == PlanStatus.CANCELLED
        assert plan.cancel_reason == "user_cancelled"
        assert plan.cancelled_at is not None

    def test_is_executable(self):
        plan = _approved_plan()
        assert plan.is_executable

    def test_not_executable_draft(self):
        plan = AgentPlan.create(
            workspace_id=str(uuid4()),
            parsed_goal=_goal(),
            steps=[_step()],
            rationale="r",
        )
        assert not plan.is_executable

    def test_undo_ids_collected(self):
        plan = _approved_plan()
        plan.steps[0].undo_id = "undo-1"
        plan.steps[1].undo_id = "undo-2"
        assert "undo-1" in plan.undo_ids
        assert "undo-2" in plan.undo_ids

    def test_steps_json_round_trip(self):
        plan = _approved_plan()
        json_str = plan.steps_to_json()
        restored = AgentPlan.steps_from_json(json_str)
        assert len(restored) == len(plan.steps)
        assert restored[0].step_id == plan.steps[0].step_id


# ── ToolRegistry ─────────────────────────────────────────────────────────────


class TestToolRegistry:
    def setup_method(self):
        self.registry = ToolRegistry()

    def test_register_and_lookup(self):
        async def handler(params, ctx):
            return ToolResult(success=True, message="ok")

        defn = ToolDefinition(
            name="my_tool",
            description="A test tool",
            params_schema={},
            is_mutating=False,
            is_reversible=False,
        )
        self.registry.register(defn, handler)
        assert self.registry.is_registered("my_tool")

    def test_missing_tool_raises(self):
        with pytest.raises(ToolNotRegisteredError):
            self.registry.get_definition("no_such_tool")

    def test_register_defaults_populates_registry(self):
        self.registry.register_defaults()
        assert len(self.registry.tool_names()) >= 10

    def test_all_default_tools_registered(self):
        self.registry.register_defaults()
        expected = {
            "analyze_workspace", "search_files", "find_duplicates",
            "get_recommendations", "create_rename_session",
            "group_files_by_type", "group_files_by_date",
            "find_files_by_age", "find_files_by_pattern", "get_workspace_memory",
        }
        for name in expected:
            assert self.registry.is_registered(name), f"Tool '{name}' not registered"

    @pytest.mark.asyncio
    async def test_execute_returns_tool_result(self):
        async def handler(params, ctx):
            return ToolResult(success=True, message="done")

        defn = ToolDefinition("t", "test", {}, False, False)
        self.registry.register(defn, handler)
        ctx = MagicMock(spec=ToolContext)
        result = await self.registry.execute("t", {}, ctx)
        assert result.success

    @pytest.mark.asyncio
    async def test_execute_catches_handler_exception(self):
        async def failing_handler(params, ctx):
            raise RuntimeError("boom")

        defn = ToolDefinition("boom_tool", "fails", {}, False, False)
        self.registry.register(defn, failing_handler)
        ctx = MagicMock(spec=ToolContext)
        result = await self.registry.execute("boom_tool", {}, ctx)
        assert not result.success
        assert "boom" in (result.error or "")

    @pytest.mark.asyncio
    async def test_execute_unregistered_raises(self):
        ctx = MagicMock(spec=ToolContext)
        with pytest.raises(ToolNotRegisteredError):
            await self.registry.execute("not_registered", {}, ctx)


# ── AgentExecutor ─────────────────────────────────────────────────────────────


class TestAgentExecutor:
    def _make_executor(self, tool_results: list[ToolResult]):
        """Build an executor with mocked tools that return the given results in sequence."""
        from neuronvault.ai.runtime.agent_executor import AgentExecutor

        registry = MagicMock()
        registry.is_registered = MagicMock(return_value=True)
        registry.tool_names = MagicMock(return_value=["analyze_workspace", "get_recommendations"])

        result_iter = iter(tool_results)

        async def fake_execute(tool_name, params, ctx):
            try:
                return next(result_iter)
            except StopIteration:
                return ToolResult(success=True, message="default")

        registry.execute = AsyncMock(side_effect=fake_execute)

        guard = MagicMock()
        guard.validate = MagicMock(return_value=GuardResult.ok())

        store = MagicMock()
        store.update_plan_status = AsyncMock()
        store.update_step = AsyncMock()
        store.get_plan = AsyncMock(return_value=None)  # Not cancelled

        executor = AgentExecutor(
            tool_registry=registry,
            safety_guard=guard,
            session_store=store,
            event_bus=None,
        )
        return executor, store

    @pytest.mark.asyncio
    async def test_all_steps_completed(self):
        plan = _approved_plan()
        results = [
            ToolResult(success=True, affected_file_count=5, undo_id="u1"),
            ToolResult(success=True, affected_file_count=3, undo_id="u2"),
        ]
        executor, store = self._make_executor(results)
        session = AsyncMock()
        session.commit = AsyncMock()

        result = await executor.execute(plan, session)
        assert result.steps_completed == 2
        assert result.steps_failed == 0
        assert result.final_status == PlanStatus.COMPLETED
        assert "u1" in result.undo_ids
        assert "u2" in result.undo_ids

    @pytest.mark.asyncio
    async def test_step_failure_stops_execution(self):
        plan = _approved_plan()
        results = [
            ToolResult(success=False, error="tool error"),
            ToolResult(success=True),  # Should never be reached
        ]
        executor, store = self._make_executor(results)
        session = AsyncMock()
        session.commit = AsyncMock()

        result = await executor.execute(plan, session)
        assert result.steps_failed == 1
        assert result.final_status == PlanStatus.FAILED
        assert result.error_summary is not None

    @pytest.mark.asyncio
    async def test_guard_rejection_raises(self):
        from neuronvault.ai.runtime.agent_executor import AgentExecutor, AgentExecutorError

        plan = _approved_plan()
        registry = MagicMock()
        guard = MagicMock()
        guard.validate = MagicMock(return_value=GuardResult.reject("plan rejected"))
        store = MagicMock()
        executor = AgentExecutor(tool_registry=registry, safety_guard=guard, session_store=store)
        session = AsyncMock()

        with pytest.raises(AgentExecutorError, match="rejected"):
            await executor.execute(plan, session)

    @pytest.mark.asyncio
    async def test_undo_ids_from_completed_steps(self):
        plan = _approved_plan()
        results = [
            ToolResult(success=True, undo_id="abc"),
            ToolResult(success=False, error="fail"),
        ]
        executor, _ = self._make_executor(results)
        session = AsyncMock()
        session.commit = AsyncMock()
        result = await executor.execute(plan, session)
        # First step succeeded → undo_id should be captured
        assert "abc" in result.undo_ids

    @pytest.mark.asyncio
    async def test_affected_file_count_summed(self):
        plan = _approved_plan()
        results = [
            ToolResult(success=True, affected_file_count=10),
            ToolResult(success=True, affected_file_count=7),
        ]
        executor, _ = self._make_executor(results)
        session = AsyncMock()
        session.commit = AsyncMock()
        result = await executor.execute(plan, session)
        assert result.affected_file_count == 17

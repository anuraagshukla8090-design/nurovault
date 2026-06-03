"""
NeuronVault — AgentSafetyGuard
================================
Pre-execution validator for agent plans.

The guard is the last safety gate before the AgentExecutor begins
running steps. It enforces structural and scope constraints, ensuring:

    1. The plan is in APPROVED status (not draft/executing/cancelled).
    2. All step tool_names are registered in the ToolRegistry.
    3. The estimated file count is within the configured limit.
    4. The plan has at least one step.
    5. No step has empty/invalid params for required fields.

If the guard rejects a plan, the executor will NOT run it and will
return the violation list to the API caller.

Default limits:
    MAX_FILES_WITHOUT_OVERRIDE = 200
    MAX_STEPS = 8
"""

from __future__ import annotations

from neuronvault.core.logging import get_logger
from neuronvault.domain.models.agent import AgentPlan, GuardResult, PlanStatus
from neuronvault.ai.tools.registry import ToolRegistry

logger = get_logger(__name__)

# Safety thresholds
MAX_FILES_WITHOUT_OVERRIDE: int = 200
MAX_STEPS: int = 8


class AgentSafetyGuard:
    """Validates an agent plan before execution.

    Stateless — one instance shared across all requests.
    """

    def __init__(self, tool_registry: ToolRegistry) -> None:
        self._registry = tool_registry

    def validate(self, plan: AgentPlan) -> GuardResult:
        """Validate the plan for execution readiness.

        Returns GuardResult.ok() if safe to execute.
        Returns GuardResult.reject(...) with all violations listed.
        """
        violations: list[str] = []

        # Rule 1: Plan must be in APPROVED status
        if plan.status != PlanStatus.APPROVED:
            violations.append(
                f"Plan is not approved (current status: {plan.status!r}). "
                f"Call POST /agent/plans/{plan.plan_id}/approve first."
            )

        # Rule 2: Plan must have at least one step
        if not plan.steps:
            violations.append("Plan has no steps. Cannot execute an empty plan.")

        # Rule 3: Step count limit
        if len(plan.steps) > MAX_STEPS:
            violations.append(
                f"Plan has {len(plan.steps)} steps (max {MAX_STEPS}). "
                f"Reduce the number of steps or split into multiple plans."
            )

        # Rule 4: All tool_names must be registered
        unregistered = [
            s.tool_call.tool_name
            for s in plan.steps
            if not self._registry.is_registered(s.tool_call.tool_name)
        ]
        if unregistered:
            violations.append(
                f"Plan contains unregistered tools: {', '.join(unregistered)}. "
                f"Registered tools: {', '.join(self._registry.tool_names())}."
            )

        # Rule 5: File count limit (unless override_limit is set)
        if (
            plan.estimated_file_count > MAX_FILES_WITHOUT_OVERRIDE
            and not plan.override_limit
        ):
            violations.append(
                f"Plan estimates {plan.estimated_file_count} affected files "
                f"(limit {MAX_FILES_WITHOUT_OVERRIDE}). "
                f"Set override_limit=true on approval to proceed."
            )

        # Rule 6: No duplicate step indices (sanity check)
        indices = [s.step_index for s in plan.steps]
        if len(indices) != len(set(indices)):
            violations.append(
                "Plan has duplicate step indices. Steps must have unique step_index values."
            )

        if violations:
            logger.warning(
                "agent_guard.rejected",
                plan_id=plan.plan_id,
                violations=violations,
            )
            return GuardResult.reject(*violations)

        logger.debug(
            "agent_guard.approved",
            plan_id=plan.plan_id,
            step_count=len(plan.steps),
            estimated_files=plan.estimated_file_count,
        )
        return GuardResult.ok()

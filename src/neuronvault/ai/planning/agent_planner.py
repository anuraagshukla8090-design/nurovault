"""
NeuronVault — AgentPlanner
============================
Maps a ParsedGoal + workspace context → ordered list[AgentStep].

Design:
    - Pure Python. No LLM required for planning.
    - Uses a rule table (goal_type → step chain builder).
    - Consults workspace memory (ProjectSnapshot) for context personalization.
    - LLM is an optional enrichment hook for step rationale text ONLY —
      never for deciding which tools to call or in what order.
    - Returns a complete AgentPlan ready for storage and display.

Step chain logic per goal type:
    ORGANIZE_FOLDER     → analyze_workspace → group_files_by_type → [create_rename_session if naming issues]
    ARCHIVE_OLD         → find_files_by_age → [group_files_by_date] → search_files (archive target)
    GROUP_BY_TOPIC      → analyze_workspace → group_files_by_date|type depending on constraint
    REMOVE_DUPLICATES   → analyze_workspace → find_duplicates → get_recommendations
    PREPARE_FOR_SHARING → analyze_workspace → find_files_by_pattern → get_recommendations → create_rename_session
    RENAME_BATCH        → get_recommendations → create_rename_session
    GENERAL_CLEANUP     → get_workspace_memory → analyze_workspace → get_recommendations → group_files_by_type
    UNKNOWN             → analyze_workspace → get_recommendations (graceful fallback)
"""

from __future__ import annotations

from typing import Any, TYPE_CHECKING

from neuronvault.core.logging import get_logger
from neuronvault.domain.models.agent import (
    AgentPlan,
    AgentStep,
    GoalType,
    ParsedGoal,
    ToolCall,
)

if TYPE_CHECKING:
    pass

logger = get_logger(__name__)

# Maximum steps per plan (safety cap)
_MAX_STEPS = 8


class AgentPlanner:
    """Builds a multi-step AgentPlan from a ParsedGoal.

    Stateless — one instance is shared safely.

    Usage::
        planner = AgentPlanner(llm=None)
        plan = planner.build(
            workspace_id="...",
            parsed_goal=goal,
            workspace_snapshot=snapshot,  # from WorkspaceMemoryStore (optional)
        )
    """

    def __init__(self, llm: Any | None = None) -> None:
        self._llm = llm  # optional — only for rationale enrichment

    def build(
        self,
        workspace_id: str,
        parsed_goal: ParsedGoal,
        workspace_snapshot: Any | None = None,
        agent_session_id: str | None = None,
    ) -> AgentPlan:
        """Build a complete AgentPlan for the given goal.

        ``workspace_snapshot`` is a ProjectSnapshot from WorkspaceMemoryStore.
        It is used to personalize step descriptions and tune parameters
        (e.g., use appropriate category for a code workspace).

        Returns an AgentPlan with status=DRAFT.
        """
        steps = self._build_steps(parsed_goal, workspace_snapshot)
        rationale = self._build_rationale(parsed_goal, steps, workspace_snapshot)
        estimated_file_count = self._estimate_file_count(parsed_goal, workspace_snapshot)

        plan = AgentPlan.create(
            workspace_id=workspace_id,
            parsed_goal=parsed_goal,
            steps=steps[:_MAX_STEPS],
            rationale=rationale,
            estimated_file_count=estimated_file_count,
            agent_session_id=agent_session_id,
        )

        logger.info(
            "agent_planner.built",
            workspace_id=workspace_id,
            goal_type=parsed_goal.goal_type,
            step_count=len(steps),
            estimated_files=estimated_file_count,
        )
        return plan

    # ── Step chain builders ───────────────────────────────────────────────────

    def _build_steps(
        self,
        goal: ParsedGoal,
        snapshot: Any | None,
    ) -> list[AgentStep]:
        """Route to the correct step builder based on goal type."""
        builders = {
            GoalType.ORGANIZE_FOLDER: self._steps_organize_folder,
            GoalType.ARCHIVE_OLD: self._steps_archive_old,
            GoalType.GROUP_BY_TOPIC: self._steps_group_by_topic,
            GoalType.REMOVE_DUPLICATES: self._steps_remove_duplicates,
            GoalType.PREPARE_FOR_SHARING: self._steps_prepare_sharing,
            GoalType.RENAME_BATCH: self._steps_rename_batch,
            GoalType.GENERAL_CLEANUP: self._steps_general_cleanup,
            GoalType.UNKNOWN: self._steps_fallback,
        }
        builder = builders.get(goal.goal_type, self._steps_fallback)
        return builder(goal, snapshot)

    def _steps_organize_folder(
        self, goal: ParsedGoal, snapshot: Any | None
    ) -> list[AgentStep]:
        """ORGANIZE_FOLDER: analyze → group by type → optionally rename."""
        scope = goal.scope or "files"
        steps = [
            self._make_step(0, "analyze_workspace", {}, f"Analyze '{scope}' to understand current structure"),
            self._make_step(1, "group_files_by_type", {}, f"Group {scope} files by their type/category"),
        ]
        # Add a pattern search if scope is specific
        if goal.scope and goal.scope not in {"files", "everything", "workspace"}:
            steps.insert(1, self._make_step(
                1, "find_files_by_pattern",
                {"name_contains": goal.scope},
                f"Find files related to '{goal.scope}'"
            ))
            steps[2] = self._make_step(2, "group_files_by_type", {}, f"Group discovered files by type")
        # Reindex
        for i, s in enumerate(steps):
            s.step_index = i
        return steps

    def _steps_archive_old(
        self, goal: ParsedGoal, snapshot: Any | None
    ) -> list[AgentStep]:
        """ARCHIVE_OLD: find old files → group by date → plan."""
        older_than = goal.constraints.get("older_than_days", 90)
        scope = goal.scope
        params: dict = {"older_than_days": older_than}
        if scope and scope not in {"files", "everything"}:
            params["category"] = _scope_to_category(scope)

        steps = [
            self._make_step(
                0, "find_files_by_age", params,
                f"Find files not modified in {older_than} days"
                + (f" (scope: {scope})" if scope else "")
            ),
            self._make_step(
                1, "group_files_by_date", {"granularity": "year"},
                "Group found files by year for archive organization"
            ),
        ]
        return steps

    def _steps_group_by_topic(
        self, goal: ParsedGoal, snapshot: Any | None
    ) -> list[AgentStep]:
        """GROUP_BY_TOPIC: group by the dimension in constraints."""
        group_by = goal.constraints.get("group_by", "type")
        scope = goal.scope

        search_step = None
        if scope and scope not in {"files", "everything", "workspace"}:
            search_step = self._make_step(
                0, "find_files_by_pattern",
                {"name_contains": scope},
                f"Find files related to '{scope}'"
            )

        if group_by in ("year", "month", "quarter", "date"):
            group_step = self._make_step(
                0, "group_files_by_date",
                {"granularity": group_by if group_by in ("year", "month", "quarter") else "year"},
                f"Group files by {group_by}"
            )
        else:
            group_step = self._make_step(
                0, "group_files_by_type", {},
                f"Group files by {group_by}"
            )

        if search_step:
            steps = [search_step, group_step]
            steps[1].step_index = 1
            return steps
        return [group_step]

    def _steps_remove_duplicates(
        self, goal: ParsedGoal, snapshot: Any | None
    ) -> list[AgentStep]:
        """REMOVE_DUPLICATES: analyze → find → recommendations."""
        return [
            self._make_step(0, "analyze_workspace", {}, "Analyze workspace to detect duplicate files"),
            self._make_step(1, "find_duplicates", {}, "Identify all duplicate file clusters"),
            self._make_step(
                2, "get_recommendations", {"priority": "high"},
                "Get recommendations for resolving duplicate files"
            ),
        ]

    def _steps_prepare_sharing(
        self, goal: ParsedGoal, snapshot: Any | None
    ) -> list[AgentStep]:
        """PREPARE_FOR_SHARING: analyze → find sensitive → check naming → recommendations."""
        steps = [
            self._make_step(0, "analyze_workspace", {}, "Analyze workspace structure for sharing readiness"),
            self._make_step(
                1, "get_recommendations", {},
                "Identify organization issues to address before sharing"
            ),
            self._make_step(
                2, "find_duplicates", {},
                "Check for duplicate files that should be removed before sharing"
            ),
            self._make_step(
                3, "create_rename_session",
                {"file_ids": [], "strategy": "smart"},
                "Prepare rename session for files with unclear names"
            ),
        ]
        return steps

    def _steps_rename_batch(
        self, goal: ParsedGoal, snapshot: Any | None
    ) -> list[AgentStep]:
        """RENAME_BATCH: analyze conventions → get recommendations → rename session."""
        scope = goal.scope
        # Determine naming strategy from snapshot (prefer existing convention)
        strategy = "smart"
        if snapshot:
            dominant_lang = getattr(snapshot, "dominant_language", None)
            if dominant_lang in ("Python", "Go", "Rust"):
                strategy = "snake_case"
            elif dominant_lang in ("JavaScript", "TypeScript"):
                strategy = "camel_case"

        steps = [
            self._make_step(
                0, "get_recommendations", {"priority": "high"},
                "Get naming convention recommendations"
            ),
            self._make_step(
                1, "create_rename_session",
                {"file_ids": [], "strategy": strategy},
                f"Prepare rename session using '{strategy}' convention"
                + (f" for {scope}" if scope else "")
            ),
        ]
        return steps

    def _steps_general_cleanup(
        self, goal: ParsedGoal, snapshot: Any | None
    ) -> list[AgentStep]:
        """GENERAL_CLEANUP: memory → analyze → recommendations → group."""
        return [
            self._make_step(0, "get_workspace_memory", {}, "Load workspace project context from memory"),
            self._make_step(1, "analyze_workspace", {}, "Run full workspace organization analysis"),
            self._make_step(
                2, "get_recommendations", {},
                "Identify the most impactful cleanup actions"
            ),
            self._make_step(3, "find_duplicates", {}, "Check for duplicate files to clean up"),
            self._make_step(4, "group_files_by_type", {}, "Group files by type to assess organization"),
        ]

    def _steps_fallback(
        self, goal: ParsedGoal, snapshot: Any | None
    ) -> list[AgentStep]:
        """UNKNOWN goal: conservative fallback — analyze + recommend only."""
        return [
            self._make_step(0, "analyze_workspace", {}, "Analyze workspace to understand current state"),
            self._make_step(1, "get_recommendations", {}, "Get organization recommendations based on analysis"),
        ]

    # ── Helpers ───────────────────────────────────────────────────────────────

    @staticmethod
    def _make_step(index: int, tool_name: str, params: dict, description: str) -> AgentStep:
        return AgentStep.create(
            step_index=index,
            tool_call=ToolCall(
                tool_name=tool_name,
                params=params,
                description=description,
            ),
        )

    def _build_rationale(
        self,
        goal: ParsedGoal,
        steps: list[AgentStep],
        snapshot: Any | None,
    ) -> str:
        """Build a human-readable rationale for the plan."""
        parts = [f"Goal: {goal.raw_goal!r} (type={goal.goal_type}, confidence={goal.confidence:.0%})"]

        if goal.scope:
            parts.append(f"Target scope: {goal.scope!r}")

        if goal.constraints:
            c_parts = []
            if "older_than_days" in goal.constraints:
                c_parts.append(f"files older than {goal.constraints['older_than_days']} days")
            if "extensions" in goal.constraints:
                c_parts.append(f"file types: {', '.join(goal.constraints['extensions'])}")
            if "group_by" in goal.constraints:
                c_parts.append(f"group by {goal.constraints['group_by']}")
            if c_parts:
                parts.append(f"Constraints: {'; '.join(c_parts)}")

        if snapshot:
            desc = getattr(snapshot, "to_description", lambda: "")()
            if desc:
                parts.append(f"Workspace context: {desc}")

        step_summary = ", ".join(s.tool_call.tool_name for s in steps)
        parts.append(f"Steps ({len(steps)}): {step_summary}")

        return " | ".join(parts)

    def _estimate_file_count(
        self,
        goal: ParsedGoal,
        snapshot: Any | None,
    ) -> int:
        """Estimate how many files this plan may affect."""
        if snapshot is None:
            return 0
        total = getattr(snapshot, "file_count", 0)
        if goal.goal_type in (GoalType.GENERAL_CLEANUP, GoalType.REMOVE_DUPLICATES):
            return total
        if goal.goal_type in (GoalType.ARCHIVE_OLD,):
            return min(total // 3, 100)  # estimate ~33% are old
        if goal.scope:
            return min(total // 5, 50)
        return min(total // 2, 100)


# ── Utilities ─────────────────────────────────────────────────────────────────


def _scope_to_category(scope: str) -> str | None:
    """Map a scope word to a file category string."""
    mapping = {
        "images": "image", "image": "image",
        "photos": "image", "photo": "image",
        "screenshots": "image", "screenshot": "image",
        "videos": "video", "video": "video",
        "audio": "audio", "music": "audio",
        "documents": "document", "document": "document",
        "pdfs": "document", "pdf": "document",
        "code": "code", "scripts": "code",
        "archives": "archive", "archive": "archive",
        "data": "data",
    }
    return mapping.get(scope.lower())

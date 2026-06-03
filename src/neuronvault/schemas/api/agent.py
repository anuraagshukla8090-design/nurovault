"""
NeuronVault — Agent API Schemas
=================================
Pydantic v2 request/response schemas for the agent layer.

All mutations are preview-first:
    POST /agent/plan   → returns AgentPlanResponse (never executes)
    POST /agent/plans/{id}/approve → marks approved
    POST /agent/plans/{id}/execute → runs it (requires approved status)
    POST /agent/plans/{id}/cancel  → cancels it

Every AgentStepSchema exposes tool_name, params, description, and status
so the frontend can render a fully transparent step-by-step plan view.
"""

from __future__ import annotations

from typing import Annotated, Any
from pydantic import BaseModel, ConfigDict, Field


# ── Request schemas ───────────────────────────────────────────────────────────


class AgentPlanRequest(BaseModel):
    """POST /workspaces/{id}/agent/plan request body."""

    goal: Annotated[
        str,
        Field(
            min_length=3,
            max_length=500,
            description="Natural language workspace goal.",
            examples=[
                "clean my downloads folder",
                "organize this project workspace",
                "archive old screenshots",
                "group invoices by year",
                "prepare this workspace for sharing",
            ],
        ),
    ]
    agent_session_id: Annotated[
        str | None,
        Field(default=None, description="Existing agent session ID for grouping plans."),
    ] = None


class AgentApproveRequest(BaseModel):
    """POST /workspaces/{id}/agent/plans/{plan_id}/approve request body."""

    override_limit: Annotated[
        bool,
        Field(
            default=False,
            description=(
                "Set to true to approve plans affecting >200 files. "
                "Requires explicit acknowledgement that scope is large."
            ),
        ),
    ] = False


class AgentCancelRequest(BaseModel):
    """POST /workspaces/{id}/agent/plans/{plan_id}/cancel request body."""

    reason: Annotated[
        str,
        Field(default="user_cancelled", max_length=200),
    ] = "user_cancelled"


class AgentReplanRequest(BaseModel):
    """POST /workspaces/{id}/agent/plans/{plan_id}/replan request body."""

    updated_goal: Annotated[
        str,
        Field(
            min_length=3,
            max_length=500,
            description="Adjusted natural language goal for the new plan.",
        ),
    ]
    constraints: Annotated[
        dict[str, Any],
        Field(
            default_factory=dict,
            description="Optional constraint overrides (e.g. scope, file_types).",
        ),
    ]



# ── Sub-schemas ───────────────────────────────────────────────────────────────


class ToolCallSchema(BaseModel):
    """A single tool invocation descriptor."""

    tool_name: str
    params: dict[str, Any] = Field(default_factory=dict)
    description: str


class AgentStepSchema(BaseModel):
    """A step in an agent plan — visible to the user for preview."""
    model_config = ConfigDict(from_attributes=True)

    step_id: str
    step_index: int
    tool_name: str
    params: dict[str, Any] = Field(default_factory=dict)
    description: str
    status: str  # "pending" | "running" | "completed" | "failed" | "skipped"
    undo_id: str | None = None
    affected_file_count: int = 0
    error: str | None = None
    started_at: str | None = None
    completed_at: str | None = None


class ParsedGoalSchema(BaseModel):
    """Diagnostic: what the goal parser extracted."""

    goal_type: str
    scope: str | None = None
    constraints: dict[str, Any] = Field(default_factory=dict)
    confidence: float


class GuardResultSchema(BaseModel):
    """Safety guard validation result."""

    allowed: bool
    violations: list[str] = Field(default_factory=list)


# ── Plan response ─────────────────────────────────────────────────────────────


class AgentPlanResponse(BaseModel):
    """Response for plan creation and retrieval."""

    plan_id: str
    workspace_id: str
    goal: str
    parsed_goal: ParsedGoalSchema
    status: str  # PlanStatus value
    rationale: str
    steps: list[AgentStepSchema]
    step_count: int
    estimated_file_count: int
    override_limit: bool = False
    agent_session_id: str | None = None
    created_at: str
    approved_at: str | None = None
    started_at: str | None = None
    completed_at: str | None = None
    cancelled_at: str | None = None
    cancel_reason: str | None = None


# ── Execution response ────────────────────────────────────────────────────────


class AgentResultResponse(BaseModel):
    """Response after plan execution (success or failure)."""

    plan_id: str
    workspace_id: str
    final_status: str  # "completed" | "failed" | "cancelled"
    success: bool
    steps_completed: int
    steps_failed: int
    steps_skipped: int
    affected_file_count: int
    elapsed_ms: float
    undo_ids: list[str]
    error_summary: str | None = None
    # Refreshed plan for display
    plan: AgentPlanResponse | None = None


# ── List response ─────────────────────────────────────────────────────────────


class AgentPlanListResponse(BaseModel):
    """GET /workspaces/{id}/agent/plans response."""

    workspace_id: str
    plans: list[AgentPlanResponse]
    total: int
    offset: int
    limit: int


# ── Tool listing ──────────────────────────────────────────────────────────────


class ToolDefinitionSchema(BaseModel):
    """A registered tool descriptor (for observability/documentation)."""

    name: str
    description: str
    params_schema: dict[str, Any]
    is_mutating: bool
    is_reversible: bool


class AgentToolsResponse(BaseModel):
    """GET /workspaces/{id}/agent/tools response."""

    tools: list[ToolDefinitionSchema]
    total: int


# ── Agent session ─────────────────────────────────────────────────────────────


class AgentSessionResponse(BaseModel):
    """Response for session creation."""

    session_id: str
    workspace_id: str


# ── Undo list ─────────────────────────────────────────────────────────────────


class UndoableStepSchema(BaseModel):
    """A single step that can be undone."""

    step_id: str
    step_index: int
    tool_name: str
    description: str
    undo_id: str
    affected_file_count: int = 0


class AgentUndoListResponse(BaseModel):
    """GET /workspaces/{id}/agent/plans/{plan_id}/undo response."""

    plan_id: str
    workspace_id: str
    undoable_steps: list[UndoableStepSchema]
    total: int


class AgentUndoStepResponse(BaseModel):
    """POST /workspaces/{id}/agent/plans/{plan_id}/undo/{step_id} response."""

    step_id: str
    plan_id: str
    undo_id: str
    success: bool
    message: str

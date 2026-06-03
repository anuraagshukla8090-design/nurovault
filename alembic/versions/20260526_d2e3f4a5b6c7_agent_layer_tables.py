"""
NeuronVault — Phase 13: Agent Layer DB Tables
==============================================
Migration ID: d2e3f4a5b6c7
Down revision: c1d2e3f4a5b6  (workspace_memory)

New tables:
    agent_sessions  — tracks a conversation of agent interactions
    agent_plans     — a parsed + generated plan for a natural language goal
    agent_steps     — individual steps within a plan (one row per tool call)

Design:
    - All three tables are workspace-scoped.
    - agent_steps is a child of agent_plans (cascade delete).
    - plan_json / result_json / tool_params store structured data as TEXT (JSON).
    - Indexes target the most common query patterns:
        * plans by workspace + status (list active plans)
        * plans by agent_session_id (session-scoped plan history)
        * steps by plan_id (load all steps for a plan)
        * steps by status (find pending/running steps)
"""

from __future__ import annotations

from alembic import op
import sqlalchemy as sa

# revision identifiers
revision = "d2e3f4a5b6c7"
down_revision = "c1d2e3f4a5b6"
branch_labels = None
depends_on = None

_BANNER = """
==========================================================
Phase 13: Semi-Autonomous Workspace Agent Layer
Migration ID: d2e3f4a5b6c7
Down revision: c1d2e3f4a5b6  (workspace_memory)
==========================================================
"""


def upgrade() -> None:
    print(_BANNER)

    # ── agent_sessions ────────────────────────────────────────────────────────
    op.create_table(
        "agent_sessions",
        sa.Column("id", sa.Text(), nullable=False),
        sa.Column("workspace_id", sa.Text(), nullable=False),
        sa.Column("created_at", sa.Text(), nullable=False),
        sa.Column("last_active_at", sa.Text(), nullable=False),
        sa.Column("goal_history", sa.Text(), nullable=False, server_default="[]"),
        sa.PrimaryKeyConstraint("id"),
    )
    op.create_index("ix_agent_sessions_workspace", "agent_sessions", ["workspace_id"])

    # ── agent_plans ───────────────────────────────────────────────────────────
    op.create_table(
        "agent_plans",
        sa.Column("id", sa.Text(), nullable=False),
        sa.Column("workspace_id", sa.Text(), nullable=False),
        sa.Column("agent_session_id", sa.Text(), nullable=True),
        sa.Column("goal", sa.Text(), nullable=False),
        sa.Column("goal_type", sa.Text(), nullable=False),
        sa.Column("status", sa.Text(), nullable=False, server_default="draft"),
        # Human-readable rationale explaining the generated plan
        sa.Column("rationale", sa.Text(), nullable=False, server_default=""),
        # Full plan serialised to JSON (list of steps w/ params)
        sa.Column("plan_json", sa.Text(), nullable=False, server_default="{}"),
        # Goal parsing diagnostics
        sa.Column("goal_confidence", sa.Float(), nullable=False, server_default="0.0"),
        sa.Column("scope", sa.Text(), nullable=True),
        # Safety gate
        sa.Column("estimated_file_count", sa.Integer(), nullable=False, server_default="0"),
        sa.Column("override_limit", sa.Integer(), nullable=False, server_default="0"),
        # Lifecycle timestamps (stored as ISO 8601 text)
        sa.Column("created_at", sa.Text(), nullable=False),
        sa.Column("approved_at", sa.Text(), nullable=True),
        sa.Column("started_at", sa.Text(), nullable=True),
        sa.Column("completed_at", sa.Text(), nullable=True),
        sa.Column("cancelled_at", sa.Text(), nullable=True),
        sa.Column("cancel_reason", sa.Text(), nullable=True),
        sa.PrimaryKeyConstraint("id"),
    )
    op.create_index("ix_agent_plans_workspace_status", "agent_plans", ["workspace_id", "status"])
    op.create_index("ix_agent_plans_session", "agent_plans", ["agent_session_id"])
    op.create_index("ix_agent_plans_created", "agent_plans", ["created_at"])

    # ── agent_steps ───────────────────────────────────────────────────────────
    op.create_table(
        "agent_steps",
        sa.Column("id", sa.Text(), nullable=False),
        sa.Column("plan_id", sa.Text(), nullable=False),
        sa.Column("workspace_id", sa.Text(), nullable=False),
        # Ordering within the plan
        sa.Column("step_index", sa.Integer(), nullable=False),
        # Tool identity
        sa.Column("tool_name", sa.Text(), nullable=False),
        sa.Column("tool_params", sa.Text(), nullable=False, server_default="{}"),
        sa.Column("description", sa.Text(), nullable=False, server_default=""),
        # Execution state
        sa.Column("status", sa.Text(), nullable=False, server_default="pending"),
        sa.Column("result_json", sa.Text(), nullable=True),
        # Undo token produced by the underlying workflow (e.g., rename session ID)
        sa.Column("undo_id", sa.Text(), nullable=True),
        sa.Column("error", sa.Text(), nullable=True),
        # Timing
        sa.Column("started_at", sa.Text(), nullable=True),
        sa.Column("completed_at", sa.Text(), nullable=True),
        sa.PrimaryKeyConstraint("id"),
    )
    op.create_index("ix_agent_steps_plan_id", "agent_steps", ["plan_id", "step_index"])
    op.create_index("ix_agent_steps_status", "agent_steps", ["status"])


def downgrade() -> None:
    op.drop_table("agent_steps")
    op.drop_table("agent_plans")
    op.drop_table("agent_sessions")

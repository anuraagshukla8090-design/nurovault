"""Alembic migration — Phase 16: onboarding_state table."""
from __future__ import annotations
from alembic import op
import sqlalchemy as sa

revision = "f2a3b4c5d6e7"
down_revision = "e1f2a3b4c5d6"  # Phase 15 scheduler tables
branch_labels = None
depends_on = None


def upgrade() -> None:
    print("\n" + "=" * 50)
    print("Phase 16: Desktop First-Run Onboarding")
    print(f"Migration ID: {revision}")
    print(f"Down revision: {down_revision}")
    print("=" * 50 + "\n")

    op.create_table(
        "onboarding_state",
        # Single-row table — one onboarding state per installation
        sa.Column("id", sa.Integer, primary_key=True, autoincrement=True),
        sa.Column("completed", sa.Boolean, nullable=False, server_default="0"),
        sa.Column("skipped", sa.Boolean, nullable=False, server_default="0"),
        sa.Column("current_step", sa.Integer, nullable=False, server_default="1"),
        sa.Column("workspace_id", sa.String(36), nullable=True),
        sa.Column("workspace_name", sa.String(255), nullable=True),
        sa.Column("created_at", sa.String(32), nullable=True),
        sa.Column("completed_at", sa.String(32), nullable=True),
    )


def downgrade() -> None:
    op.drop_table("onboarding_state")

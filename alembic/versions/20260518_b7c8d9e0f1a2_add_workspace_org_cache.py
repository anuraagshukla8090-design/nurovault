"""
NeuronVault — Add workspace_organization_cache table
=====================================================
Phase 4c: Workspace Organization Intelligence
Migration ID: b7c8d9e0f1a2
Down revision: a1b2c3d4e5f6  (add_rename_history)

Adds the workspace_organization_cache table to store the latest
WorkspaceOrganizationReport per workspace. This enables the 30-minute
cache TTL optimization in WorkspaceAnalysisPipeline.

Table schema:
    workspace_id  TEXT PRIMARY KEY   — UUID of the workspace
    report_json   TEXT NOT NULL      — JSON-serialized report (BLOB-equivalent)
    analyzed_at   TEXT NOT NULL      — ISO 8601 UTC timestamp of analysis
    health_score  REAL NOT NULL      — overall health score (for quick dashboard reads)
"""

from __future__ import annotations

from alembic import op
import sqlalchemy as sa


# Revision identifiers
revision: str = "b7c8d9e0f1a2"
down_revision: str = "a1b2c3d4e5f6"
branch_labels = None
depends_on = None


def upgrade() -> None:
    """Create the workspace_organization_cache table."""
    op.create_table(
        "workspace_organization_cache",
        sa.Column("workspace_id", sa.Text(), nullable=False),
        sa.Column("report_json", sa.Text(), nullable=False),
        sa.Column(
            "analyzed_at",
            sa.Text(),
            nullable=False,
            comment="ISO 8601 UTC timestamp",
        ),
        sa.Column(
            "health_score",
            sa.Float(),
            nullable=False,
            comment="Overall health score [0, 1] for quick dashboard reads",
        ),
        sa.PrimaryKeyConstraint("workspace_id"),
    )

    # Index for efficient health score range queries (future dashboard)
    op.create_index(
        "ix_workspace_organization_cache_health_score",
        "workspace_organization_cache",
        ["health_score"],
    )


def downgrade() -> None:
    """Drop the workspace_organization_cache table."""
    op.drop_index(
        "ix_workspace_organization_cache_health_score",
        table_name="workspace_organization_cache",
    )
    op.drop_table("workspace_organization_cache")

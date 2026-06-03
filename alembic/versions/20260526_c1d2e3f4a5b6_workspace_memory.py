"""
NeuronVault — Workspace Memory + Project Cognition Tables
==========================================================
Phase 12: Workspace Memory + Project Cognition
Migration ID: c1d2e3f4a5b6
Down revision: b7c8d9e0f1a2  (add_workspace_org_cache)

Creates three new tables:

  workspace_memory
    Persistent semantic memory items per workspace. Typed observations
    (tech_stack, project_purpose, naming_pattern, etc.) with confidence,
    evidence tracing, and importance decay. Structural facts are permanent;
    activity-based items carry a TTL via expires_at.

  workspace_timeline
    Time-ordered log of workspace events for "what changed when" queries.
    Written on file.created/modified/deleted, rename.committed, and at
    the end of each cognition run.

  file_relationships
    Lightweight adjacency table for file-to-file relationships discovered
    by the cognition pipeline. Covers semantic similarity, co-modification,
    group membership, and directory co-location.
"""

from __future__ import annotations

from alembic import op
import sqlalchemy as sa


# Revision identifiers
revision: str = "c1d2e3f4a5b6"
down_revision: str = "b7c8d9e0f1a2"
branch_labels = None
depends_on = None


def upgrade() -> None:
    # ── workspace_memory ──────────────────────────────────────────────────────
    op.create_table(
        "workspace_memory",
        sa.Column("id", sa.Text(), nullable=False),
        sa.Column(
            "workspace_id",
            sa.Text(),
            sa.ForeignKey("workspaces.id", ondelete="CASCADE"),
            nullable=False,
        ),
        sa.Column(
            "memory_type",
            sa.Text(),
            nullable=False,
            comment="MemoryType: project_purpose|tech_stack|naming_pattern|frequent_topic|structural_pattern|active_area|duplicate_cluster",
        ),
        sa.Column(
            "key",
            sa.Text(),
            nullable=False,
            comment="Namespaced key within memory_type, e.g. 'python' for tech_stack",
        ),
        sa.Column(
            "value",
            sa.Text(),
            nullable=False,
            comment="JSON-serialized payload",
        ),
        sa.Column(
            "confidence",
            sa.Float(),
            nullable=False,
            comment="Confidence [0,1] based on evidence strength",
        ),
        sa.Column(
            "evidence",
            sa.Text(),
            nullable=False,
            comment="JSON array of file_ids or event topics that produced this",
        ),
        sa.Column(
            "source",
            sa.Text(),
            nullable=False,
            comment="cognition_pipeline|file_event|heuristic",
        ),
        sa.Column(
            "importance",
            sa.Float(),
            nullable=False,
            server_default="1.0",
            comment="Decays over time; structural facts remain at 1.0",
        ),
        sa.Column(
            "created_at",
            sa.Text(),
            nullable=False,
            comment="ISO 8601 UTC",
        ),
        sa.Column(
            "last_reinforced_at",
            sa.Text(),
            nullable=False,
            comment="Updated when evidence is re-observed",
        ),
        sa.Column(
            "expires_at",
            sa.Text(),
            nullable=True,
            comment="NULL = permanent (structural facts); ISO 8601 UTC for activity items",
        ),
        sa.PrimaryKeyConstraint("id"),
        sa.UniqueConstraint(
            "workspace_id",
            "memory_type",
            "key",
            name="uq_workspace_memory_type_key",
        ),
    )
    op.create_index(
        "ix_workspace_memory_workspace_id",
        "workspace_memory",
        ["workspace_id"],
    )
    op.create_index(
        "ix_workspace_memory_type",
        "workspace_memory",
        ["workspace_id", "memory_type"],
    )
    op.create_index(
        "ix_workspace_memory_importance",
        "workspace_memory",
        ["workspace_id", "importance"],
    )
    op.create_index(
        "ix_workspace_memory_expires_at",
        "workspace_memory",
        ["expires_at"],
    )

    # ── workspace_timeline ────────────────────────────────────────────────────
    op.create_table(
        "workspace_timeline",
        sa.Column("id", sa.Text(), nullable=False),
        sa.Column(
            "workspace_id",
            sa.Text(),
            sa.ForeignKey("workspaces.id", ondelete="CASCADE"),
            nullable=False,
        ),
        sa.Column(
            "event_type",
            sa.Text(),
            nullable=False,
            comment="file.created|file.modified|file.deleted|rename.committed|cognition.summary",
        ),
        sa.Column(
            "file_ids",
            sa.Text(),
            nullable=False,
            comment="JSON array of affected file UUIDs",
        ),
        sa.Column(
            "summary",
            sa.Text(),
            nullable=False,
            comment="Rule-generated human-readable summary",
        ),
        sa.Column(
            "health_score_at",
            sa.Float(),
            nullable=True,
            comment="Workspace health score at time of event (from latest report)",
        ),
        sa.Column(
            "group_count_at",
            sa.Integer(),
            nullable=True,
            comment="Semantic group count at time of event",
        ),
        sa.Column(
            "occurred_at",
            sa.Text(),
            nullable=False,
            comment="ISO 8601 UTC event timestamp",
        ),
        sa.PrimaryKeyConstraint("id"),
    )
    op.create_index(
        "ix_workspace_timeline_workspace_occurred",
        "workspace_timeline",
        ["workspace_id", "occurred_at"],
    )
    op.create_index(
        "ix_workspace_timeline_event_type",
        "workspace_timeline",
        ["workspace_id", "event_type"],
    )

    # ── file_relationships ────────────────────────────────────────────────────
    op.create_table(
        "file_relationships",
        sa.Column(
            "source_file_id",
            sa.Text(),
            sa.ForeignKey("file_nodes.id", ondelete="CASCADE"),
            nullable=False,
        ),
        sa.Column(
            "target_file_id",
            sa.Text(),
            sa.ForeignKey("file_nodes.id", ondelete="CASCADE"),
            nullable=False,
        ),
        sa.Column(
            "relationship_type",
            sa.Text(),
            nullable=False,
            comment="semantic_similar|co_modified|same_group|same_cluster|sibling",
        ),
        sa.Column(
            "strength",
            sa.Float(),
            nullable=False,
            comment="Relationship strength [0,1]: cosine similarity, co-mod frequency, etc.",
        ),
        sa.Column(
            "evidence",
            sa.Text(),
            nullable=False,
            comment="Human-readable trace: what produced this relationship",
        ),
        sa.Column(
            "discovered_at",
            sa.Text(),
            nullable=False,
            comment="ISO 8601 UTC",
        ),
        sa.PrimaryKeyConstraint(
            "source_file_id",
            "target_file_id",
            "relationship_type",
            name="pk_file_relationships",
        ),
    )
    op.create_index(
        "ix_file_relationships_source",
        "file_relationships",
        ["source_file_id", "relationship_type"],
    )
    op.create_index(
        "ix_file_relationships_target",
        "file_relationships",
        ["target_file_id", "relationship_type"],
    )
    op.create_index(
        "ix_file_relationships_strength",
        "file_relationships",
        ["source_file_id", "strength"],
    )


def downgrade() -> None:
    op.drop_index("ix_file_relationships_strength", table_name="file_relationships")
    op.drop_index("ix_file_relationships_target", table_name="file_relationships")
    op.drop_index("ix_file_relationships_source", table_name="file_relationships")
    op.drop_table("file_relationships")

    op.drop_index("ix_workspace_timeline_event_type", table_name="workspace_timeline")
    op.drop_index("ix_workspace_timeline_workspace_occurred", table_name="workspace_timeline")
    op.drop_table("workspace_timeline")

    op.drop_index("ix_workspace_memory_expires_at", table_name="workspace_memory")
    op.drop_index("ix_workspace_memory_importance", table_name="workspace_memory")
    op.drop_index("ix_workspace_memory_type", table_name="workspace_memory")
    op.drop_index("ix_workspace_memory_workspace_id", table_name="workspace_memory")
    op.drop_table("workspace_memory")

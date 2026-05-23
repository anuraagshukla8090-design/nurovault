"""Add rename_history and rename_audit_log tables

Revision ID: a1b2c3d4e5f6
Revises: 553686524475
Create Date: 2026-05-18 13:25:00.000000

"""
from __future__ import annotations

from typing import Sequence, Union

from alembic import op
import sqlalchemy as sa

# revision identifiers, used by Alembic.
revision: str = 'a1b2c3d4e5f6'
down_revision: Union[str, Sequence[str], None] = '553686524475'
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


def upgrade() -> None:
    # ── rename_history ─────────────────────────────────────────────────────────
    # Immutable append-only log of committed renames.
    # content_hash_before is nullable — may be None if the file was unreadable.
    # file_id uses SET NULL on delete — history is preserved if a file is removed.
    op.create_table(
        "rename_history",
        sa.Column("record_id", sa.String(36), nullable=False),
        sa.Column("session_id", sa.String(36), nullable=False),
        sa.Column("operation_id", sa.String(36), nullable=False),
        sa.Column("file_id", sa.String(36), nullable=True),
        sa.Column("original_path", sa.Text(), nullable=False),
        sa.Column("new_path", sa.Text(), nullable=False),
        sa.Column("original_name", sa.Text(), nullable=False),
        sa.Column("new_name", sa.Text(), nullable=False),
        sa.Column("content_hash_before", sa.String(64), nullable=True),
        sa.Column("committed_at", sa.Text(), nullable=False),
        sa.PrimaryKeyConstraint("record_id", name=op.f("pk_rename_history")),
    )
    with op.batch_alter_table("rename_history", schema=None) as batch_op:
        batch_op.create_index(
            batch_op.f("ix_rename_history_session_id"), ["session_id"], unique=False
        )
        batch_op.create_index(
            batch_op.f("ix_rename_history_file_id"), ["file_id"], unique=False
        )
        batch_op.create_index(
            batch_op.f("ix_rename_history_committed_at"), ["committed_at"], unique=False
        )

    # ── rename_audit_log ───────────────────────────────────────────────────────
    # Every rename decision — accepted, rejected, skipped, modified.
    # JSON columns stored as TEXT for SQLite compatibility.
    op.create_table(
        "rename_audit_log",
        sa.Column("entry_id", sa.String(36), nullable=False),
        sa.Column("session_id", sa.String(36), nullable=False),
        sa.Column("file_id", sa.String(36), nullable=True),
        sa.Column("original_name", sa.Text(), nullable=False),
        sa.Column("suggested_name", sa.Text(), nullable=False),
        sa.Column("decision", sa.String(20), nullable=False),
        sa.Column("confidence", sa.Float(), nullable=False),
        sa.Column("signal_sources", sa.Text(), nullable=False),      # JSON list
        sa.Column("reasoning", sa.Text(), nullable=False),
        sa.Column("score_breakdown", sa.Text(), nullable=False),     # JSON dict
        sa.Column("influencing_neighbors", sa.Text(), nullable=True), # JSON list
        sa.Column("decided_at", sa.Text(), nullable=False),
        sa.Column("decided_by", sa.String(64), nullable=False),
        sa.PrimaryKeyConstraint("entry_id", name=op.f("pk_rename_audit_log")),
    )
    with op.batch_alter_table("rename_audit_log", schema=None) as batch_op:
        batch_op.create_index(
            batch_op.f("ix_rename_audit_log_session_id"), ["session_id"], unique=False
        )
        batch_op.create_index(
            batch_op.f("ix_rename_audit_log_decision"), ["decision"], unique=False
        )
        batch_op.create_index(
            batch_op.f("ix_rename_audit_log_decided_at"), ["decided_at"], unique=False
        )


def downgrade() -> None:
    with op.batch_alter_table("rename_audit_log", schema=None) as batch_op:
        batch_op.drop_index(batch_op.f("ix_rename_audit_log_decided_at"))
        batch_op.drop_index(batch_op.f("ix_rename_audit_log_decision"))
        batch_op.drop_index(batch_op.f("ix_rename_audit_log_session_id"))
    op.drop_table("rename_audit_log")

    with op.batch_alter_table("rename_history", schema=None) as batch_op:
        batch_op.drop_index(batch_op.f("ix_rename_history_committed_at"))
        batch_op.drop_index(batch_op.f("ix_rename_history_file_id"))
        batch_op.drop_index(batch_op.f("ix_rename_history_session_id"))
    op.drop_table("rename_history")

"""
NeuronVault — SQLAlchemy ORM Models
======================================
Infrastructure-layer database models.

These are SEPARATE from domain models:
- ORM models: persistence concern (what goes in the DB)
- Domain models: business concern (what the system reasons about)

Repositories map between the two.  Domain logic never imports ORM models.
"""

from __future__ import annotations

import uuid
from datetime import datetime, timezone

from sqlalchemy import (
    BigInteger,
    Boolean,
    DateTime,
    Enum,
    Float,
    ForeignKey,
    Integer,
    String,
    Text,
    UniqueConstraint,
)
from sqlalchemy.dialects.sqlite import JSON
from sqlalchemy.orm import Mapped, mapped_column, relationship

from neuronvault.core.constants import DB_NAMING_CONVENTION
from neuronvault.domain.models.file_node import TagSource
from neuronvault.domain.models.task import TaskKind, TaskPriority, TaskState
from neuronvault.domain.models.workspace import WorkspaceStatus
from neuronvault.domain.value_objects.file_type import FileCategory
from neuronvault.infrastructure.database.engine import Base


def _utcnow() -> datetime:
    return datetime.now(tz=timezone.utc)


def _new_uuid() -> str:
    return str(uuid.uuid4())


# ── Workspace ─────────────────────────────────────────────────────────────────


class WorkspaceModel(Base):
    __tablename__ = "workspaces"

    id: Mapped[str] = mapped_column(String(36), primary_key=True, default=_new_uuid)
    name: Mapped[str] = mapped_column(String(255), nullable=False, index=True)
    root_path: Mapped[str] = mapped_column(Text, nullable=False)
    status: Mapped[str] = mapped_column(
        String(32), default=WorkspaceStatus.ACTIVE, nullable=False
    )
    description: Mapped[str | None] = mapped_column(Text, nullable=True)
    icon: Mapped[str | None] = mapped_column(String(64), nullable=True)

    # Watch configuration (stored as JSON)
    watch_config: Mapped[dict] = mapped_column(JSON, default=dict, nullable=False)

    # Stats
    total_files: Mapped[int] = mapped_column(Integer, default=0, nullable=False)
    total_size_bytes: Mapped[int] = mapped_column(BigInteger, default=0, nullable=False)
    indexed_files: Mapped[int] = mapped_column(Integer, default=0, nullable=False)

    # Timestamps
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=_utcnow)
    last_scanned_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    last_modified_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)

    # Relationships
    files: Mapped[list["FileNodeModel"]] = relationship("FileNodeModel", back_populates="workspace", lazy="select")
    tasks: Mapped[list["TaskModel"]] = relationship("TaskModel", back_populates="workspace", lazy="select")


# ── File Node ─────────────────────────────────────────────────────────────────


class FileNodeModel(Base):
    __tablename__ = "file_nodes"

    id: Mapped[str] = mapped_column(String(36), primary_key=True, default=_new_uuid)
    workspace_id: Mapped[str] = mapped_column(
        String(36), ForeignKey("workspaces.id", ondelete="CASCADE"), nullable=False, index=True
    )
    path: Mapped[str] = mapped_column(Text, nullable=False)
    name: Mapped[str] = mapped_column(String(512), nullable=False)
    extension: Mapped[str] = mapped_column(String(32), nullable=False, default="")
    category: Mapped[str] = mapped_column(String(32), default=FileCategory.UNKNOWN, nullable=False)
    is_directory: Mapped[bool] = mapped_column(Boolean, default=False, nullable=False)

    # Computed metadata
    size_bytes: Mapped[int | None] = mapped_column(BigInteger, nullable=True)
    content_hash: Mapped[str | None] = mapped_column(String(64), nullable=True, index=True)
    mime_type: Mapped[str | None] = mapped_column(String(255), nullable=True)
    encoding: Mapped[str | None] = mapped_column(String(64), nullable=True)

    # Semantic
    summary: Mapped[str | None] = mapped_column(Text, nullable=True)
    is_indexed: Mapped[bool] = mapped_column(Boolean, default=False, nullable=False)
    is_embedded: Mapped[bool] = mapped_column(Boolean, default=False, nullable=False)

    # Lifecycle
    first_seen_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=_utcnow)
    last_modified_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    last_indexed_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    deleted_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)

    # Relationships
    workspace: Mapped["WorkspaceModel"] = relationship("WorkspaceModel", back_populates="files")
    tags: Mapped[list["FileTagModel"]] = relationship(
        "FileTagModel", back_populates="file", cascade="all, delete-orphan", lazy="selectin"
    )

    __table_args__ = (
        UniqueConstraint("workspace_id", "path", name="uq_file_nodes_workspace_path"),
    )


# ── File Tags ─────────────────────────────────────────────────────────────────


class FileTagModel(Base):
    __tablename__ = "file_tags"

    id: Mapped[str] = mapped_column(String(36), primary_key=True, default=_new_uuid)
    file_id: Mapped[str] = mapped_column(
        String(36), ForeignKey("file_nodes.id", ondelete="CASCADE"), nullable=False, index=True
    )
    value: Mapped[str] = mapped_column(String(255), nullable=False)
    source: Mapped[str] = mapped_column(String(32), default=TagSource.USER, nullable=False)

    file: Mapped["FileNodeModel"] = relationship("FileNodeModel", back_populates="tags")

    __table_args__ = (
        UniqueConstraint("file_id", "value", "source", name="uq_file_tags_file_value_source"),
    )


# ── Document Chunks ─────────────────────────────────────────────────────────────


class DocumentChunkModel(Base):
    __tablename__ = "document_chunks"

    id: Mapped[str] = mapped_column(String(36), primary_key=True, default=_new_uuid)
    file_id: Mapped[str] = mapped_column(
        String(36), ForeignKey("file_nodes.id", ondelete="CASCADE"), nullable=False, index=True
    )
    text: Mapped[str] = mapped_column(Text, nullable=False)
    chunk_index: Mapped[int] = mapped_column(Integer, nullable=False)
    metadata_json: Mapped[dict] = mapped_column(JSON, default=dict, nullable=False)

    file: Mapped["FileNodeModel"] = relationship("FileNodeModel", backref="chunks")


# ── Tasks ─────────────────────────────────────────────────────────────────────


class TaskModel(Base):
    __tablename__ = "tasks"

    id: Mapped[str] = mapped_column(String(36), primary_key=True, default=_new_uuid)
    workspace_id: Mapped[str | None] = mapped_column(
        String(36), ForeignKey("workspaces.id", ondelete="SET NULL"), nullable=True, index=True
    )
    kind: Mapped[str] = mapped_column(String(64), nullable=False, index=True)
    state: Mapped[str] = mapped_column(String(32), default=TaskState.PENDING, nullable=False, index=True)
    priority: Mapped[str] = mapped_column(String(32), default=TaskPriority.NORMAL, nullable=False)

    payload: Mapped[dict] = mapped_column(JSON, default=dict, nullable=False)
    result: Mapped[dict | None] = mapped_column(JSON, nullable=True)

    correlation_id: Mapped[str | None] = mapped_column(String(36), nullable=True, index=True)
    progress: Mapped[float] = mapped_column(Float, default=0.0, nullable=False)
    progress_message: Mapped[str | None] = mapped_column(Text, nullable=True)

    attempt: Mapped[int] = mapped_column(Integer, default=0, nullable=False)
    max_attempts: Mapped[int] = mapped_column(Integer, default=3, nullable=False)

    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=_utcnow)
    queued_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    started_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    completed_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    error_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)

    workspace: Mapped["WorkspaceModel | None"] = relationship("WorkspaceModel", back_populates="tasks")


# ── Audit Log ─────────────────────────────────────────────────────────────────


class AuditLogModel(Base):
    __tablename__ = "audit_log"

    id: Mapped[str] = mapped_column(String(36), primary_key=True, default=_new_uuid)
    action: Mapped[str] = mapped_column(String(128), nullable=False, index=True)
    entity_type: Mapped[str] = mapped_column(String(64), nullable=False)
    entity_id: Mapped[str] = mapped_column(String(36), nullable=False, index=True)
    workspace_id: Mapped[str | None] = mapped_column(String(36), nullable=True, index=True)

    # Full snapshot of the operation for undo support
    undo_data: Mapped[dict | None] = mapped_column(JSON, nullable=True)
    context_data: Mapped[dict] = mapped_column(JSON, default=dict, nullable=False)

    correlation_id: Mapped[str | None] = mapped_column(String(36), nullable=True, index=True)
    performed_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=_utcnow, index=True)
    is_undone: Mapped[bool] = mapped_column(Boolean, default=False, nullable=False)
    undone_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)

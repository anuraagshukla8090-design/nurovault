"""
NeuronVault — Workspace API Schemas
=====================================
Pydantic models for the HTTP API layer (request/response shapes).

Separate from application DTOs:
- API schemas: what the HTTP client sees (camelCase optional, OpenAPI docs,
  example values, stricter HTTP-centric validation).
- Application DTOs: what use cases consume/produce (domain-oriented).

The router converts:  request_schema → input_dto → use_case → output_dto → response_schema

This double-mapping keeps the API contract decoupled from the internal
use-case contract, allowing them to evolve independently.
"""

from __future__ import annotations

from datetime import datetime

from pydantic import BaseModel, Field


# ── Request schemas ───────────────────────────────────────────────────────────


class WorkspaceCreateRequest(BaseModel):
    """Request body for POST /api/v1/workspaces."""

    name: str = Field(
        ...,
        min_length=1,
        max_length=255,
        description="Human-readable name for the workspace",
        examples=["My Project"],
    )
    root_path: str = Field(
        ...,
        description="Absolute path to the directory to monitor",
        examples=["/home/user/projects/myapp", "C:\\Users\\user\\myapp"],
    )
    description: str | None = Field(
        default=None,
        max_length=1000,
        description="Optional description of the workspace",
        examples=["Main development workspace for MyApp"],
    )
    icon: str | None = Field(
        default=None,
        max_length=64,
        description="Emoji or icon slug for UI display",
        examples=["🗂️", "folder-code"],
    )


# ── Response schemas ──────────────────────────────────────────────────────────


class WorkspaceResponse(BaseModel):
    """Response body for a single workspace."""

    id: str = Field(..., description="Unique workspace UUID")
    name: str
    root_path: str
    status: str = Field(..., description="active | paused | archived | error")
    description: str | None
    icon: str | None

    # Stats
    total_files: int = Field(..., description="Total files in the workspace")
    total_size_bytes: int = Field(..., description="Total size in bytes")
    indexed_files: int = Field(..., description="Files that have been indexed")
    index_progress: float = Field(..., ge=0.0, le=1.0, description="Indexing completion (0.0–1.0)")

    # Timestamps
    created_at: datetime
    last_scanned_at: datetime | None
    last_modified_at: datetime | None

    model_config = {"from_attributes": True}

    @classmethod
    def from_output(cls, output: object) -> "WorkspaceResponse":
        """Build from a WorkspaceOutput DTO."""
        from neuronvault.application.dto.workspace import WorkspaceOutput

        o: WorkspaceOutput = output  # type: ignore[assignment]
        return cls(
            id=o.id,
            name=o.name,
            root_path=o.root_path,
            status=o.status,
            description=o.description,
            icon=o.icon,
            total_files=o.total_files,
            total_size_bytes=o.total_size_bytes,
            indexed_files=o.indexed_files,
            index_progress=o.index_progress,
            created_at=o.created_at,
            last_scanned_at=o.last_scanned_at,
            last_modified_at=o.last_modified_at,
        )


class WorkspaceListResponse(BaseModel):
    """Response body for GET /api/v1/workspaces."""

    items: list[WorkspaceResponse]
    total: int = Field(..., description="Total number of workspaces")
    limit: int = Field(..., description="Page size used")
    offset: int = Field(..., description="Page offset used")
    has_more: bool = Field(..., description="True if more items exist beyond this page")

    @classmethod
    def from_output(cls, output: object) -> "WorkspaceListResponse":
        from neuronvault.application.dto.workspace import WorkspaceListOutput

        o: WorkspaceListOutput = output  # type: ignore[assignment]
        return cls(
            items=[WorkspaceResponse.from_output(item) for item in o.items],
            total=o.total,
            limit=o.limit,
            offset=o.offset,
            has_more=(o.offset + o.limit) < o.total,
        )

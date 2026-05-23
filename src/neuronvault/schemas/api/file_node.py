"""
NeuronVault — FileNode API Schemas
====================================
Pydantic models for the HTTP API boundary.

Separation from DTOs:
- Schemas validate and serialise HTTP request/response bodies.
- DTOs are internal application-layer contracts.
- Router converts: Request schema → DTO → use case → DTO → Response schema.

This keeps Pydantic out of the application and domain layers.
"""

from __future__ import annotations

from datetime import datetime

from pydantic import BaseModel, Field


# ── Request schemas ────────────────────────────────────────────────────────────


class FileNodeRegisterRequest(BaseModel):
    """Request body for POST /api/v1/workspaces/{workspace_id}/files."""

    path: str = Field(
        ...,
        min_length=1,
        description="Absolute path to the file or directory.",
        examples=["/home/user/projects/neuronvault/README.md"],
    )
    is_directory: bool = Field(
        default=False,
        description="True if this path is a directory.",
    )


# ── Response schemas ───────────────────────────────────────────────────────────


class FileTagResponse(BaseModel):
    value: str
    source: str  # "user" | "ai" | "system"


class FileNodeResponse(BaseModel):
    """Full FileNode representation returned by the API."""

    id: str
    workspace_id: str
    path: str
    name: str
    extension: str
    category: str
    is_directory: bool

    # Metadata (None until indexed)
    size_bytes: int | None = None
    content_hash: str | None = None
    mime_type: str | None = None
    encoding: str | None = None

    # Semantic
    is_indexed: bool
    is_embedded: bool
    tags: list[FileTagResponse] = Field(default_factory=list)
    summary: str | None = None

    # Lifecycle
    first_seen_at: datetime
    last_modified_at: datetime | None = None
    last_indexed_at: datetime | None = None
    deleted_at: datetime | None = None

    model_config = {"from_attributes": True}

    @classmethod
    def from_dto(cls, dto: "object") -> "FileNodeResponse":
        """Convert FileNodeOutput DTO → FileNodeResponse."""
        from neuronvault.application.dto.file_node import FileNodeOutput
        assert isinstance(dto, FileNodeOutput)
        return cls(
            id=dto.id,
            workspace_id=dto.workspace_id,
            path=dto.path,
            name=dto.name,
            extension=dto.extension,
            category=dto.category,
            is_directory=dto.is_directory,
            size_bytes=dto.size_bytes,
            content_hash=dto.content_hash,
            mime_type=dto.mime_type,
            encoding=dto.encoding,
            is_indexed=dto.is_indexed,
            is_embedded=dto.is_embedded,
            tags=[FileTagResponse(value=t["value"], source=t["source"]) for t in dto.tags],
            summary=dto.summary,
            first_seen_at=dto.first_seen_at,
            last_modified_at=dto.last_modified_at,
            last_indexed_at=dto.last_indexed_at,
            deleted_at=dto.deleted_at,
        )


class FileNodeListResponse(BaseModel):
    """Paginated list of FileNodes."""

    items: list[FileNodeResponse]
    total: int
    limit: int
    offset: int
    has_more: bool

    @classmethod
    def from_dto(cls, dto: "object") -> "FileNodeListResponse":
        from neuronvault.application.dto.file_node import FileNodeListOutput
        assert isinstance(dto, FileNodeListOutput)
        return cls(
            items=[FileNodeResponse.from_dto(item) for item in dto.items],
            total=dto.total,
            limit=dto.limit,
            offset=dto.offset,
            has_more=dto.has_more,
        )


class WorkspaceScanResponse(BaseModel):
    """Response body for POST /workspaces/{workspace_id}/scan."""

    workspace_id: str = Field(..., description="ID of the scanned workspace.")
    registered: int = Field(
        ..., description="Number of new files registered and enqueued for indexing."
    )
    already_indexed: int = Field(
        ..., description="Number of files already registered (skipped, idempotent)."
    )
    skipped: int = Field(
        ...,
        description=(
            "Number of files skipped due to ignore rules "
            "(ignored dirs, binary extensions, or errors)."
        ),
    )
    total_discovered: int = Field(
        ..., description="Total files discovered on disk (registered + already_indexed + skipped)."
    )


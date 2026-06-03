"""
NeuronVault — Workspace Application DTOs
=========================================
Data Transfer Objects used by use cases.

DTOs are the data contracts crossing layer boundaries:
- Input DTOs: structured data entering a use case (from the API layer)
- Output DTOs: structured data leaving a use case (to the API layer)

Rules:
- DTOs know nothing about HTTP, SQLAlchemy, or FastAPI.
- DTOs are validated Pydantic models — no ad-hoc dicts crossing layers.
- The API layer converts request schemas → input DTOs before calling use cases.
- Use cases return output DTOs, which the API layer converts to response schemas.
"""

from __future__ import annotations

from datetime import datetime
from pathlib import Path

from pydantic import BaseModel, Field, field_validator


# ── Input DTOs ────────────────────────────────────────────────────────────────


class CreateWorkspaceInput(BaseModel):
    """Input DTO for the CreateWorkspace use case.

    Validated before the use case is called — guarantees the use case
    always receives clean, type-safe data.
    """

    name: str = Field(..., min_length=1, max_length=255, description="Display name for the workspace")
    root_path: Path = Field(..., description="Absolute filesystem path to monitor")
    description: str | None = Field(default=None, max_length=1000)
    icon: str | None = Field(default=None, max_length=64)

    @field_validator("name")
    @classmethod
    def strip_name(cls, v: str) -> str:
        return v.strip()

    @field_validator("root_path", mode="before")
    @classmethod
    def resolve_path(cls, v: str | Path) -> Path:
        if isinstance(v, str):
            v = v.strip('"\'')
        return Path(v).expanduser().resolve()


class UpdateWorkspaceInput(BaseModel):
    """Input DTO for updating an existing workspace (partial update)."""

    name: str | None = Field(default=None, min_length=1, max_length=255)
    description: str | None = Field(default=None, max_length=1000)
    icon: str | None = Field(default=None, max_length=64)

    @field_validator("name")
    @classmethod
    def strip_name(cls, v: str | None) -> str | None:
        return v.strip() if v is not None else None


# ── Output DTOs ───────────────────────────────────────────────────────────────


class WatchConfigOutput(BaseModel):
    """Output DTO for watch configuration."""

    recursive: bool
    include_hidden: bool
    extensions_filter: list[str]
    ignore_patterns: list[str]
    debounce_ms: int

    model_config = {"from_attributes": True}


class WorkspaceOutput(BaseModel):
    """Output DTO for a single Workspace.

    Produced by use cases; consumed by the API layer to build HTTP responses.
    Uses flat types only — no domain objects cross layer boundaries.
    """

    id: str
    name: str
    root_path: str
    status: str
    description: str | None
    icon: str | None

    # Stats
    total_files: int
    total_size_bytes: int
    indexed_files: int
    index_progress: float

    # Timestamps
    created_at: datetime
    last_scanned_at: datetime | None
    last_modified_at: datetime | None

    model_config = {"from_attributes": True}

    @classmethod
    def from_domain(cls, workspace: object) -> "WorkspaceOutput":
        """Build output DTO from a domain Workspace instance.

        Keeps the mapping code here — the use case doesn't need to know
        about the DTO structure.
        """
        from neuronvault.domain.models.workspace import Workspace  # local import to avoid coupling at module level

        ws: Workspace = workspace  # type: ignore[assignment]
        return cls(
            id=str(ws.id),
            name=ws.name,
            root_path=str(ws.root_path),
            status=ws.status.value,
            description=ws.description,
            icon=ws.icon,
            total_files=ws.total_files,
            total_size_bytes=ws.total_size_bytes,
            indexed_files=ws.indexed_files,
            index_progress=ws.index_progress,
            created_at=ws.created_at,
            last_scanned_at=ws.last_scanned_at,
            last_modified_at=ws.last_modified_at,
        )


class WorkspaceListOutput(BaseModel):
    """Output DTO for a paginated list of workspaces."""

    items: list[WorkspaceOutput]
    total: int
    limit: int
    offset: int

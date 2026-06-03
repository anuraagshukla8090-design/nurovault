"""
NeuronVault — Memory API Endpoints
=====================================
REST endpoints for inspecting workspace memory, project snapshots,
the semantic timeline, and file relationships.

All endpoints are read-only except DELETE /memory — providing a fully
inspectable, observable memory layer with no opaque state.

Routes:
    GET  /workspaces/{workspace_id}/memory/snapshot
         → ProjectSnapshot JSON (latest project understanding)

    GET  /workspaces/{workspace_id}/memory/items
         → List of WorkspaceMemoryItems (filterable by type)

    GET  /workspaces/{workspace_id}/memory/timeline
         → List of TimelineEntries (last N days, filterable by event type)

    GET  /workspaces/{workspace_id}/memory/relationships/{file_id}
         → List of FileRelationships for a specific file

    DELETE /workspaces/{workspace_id}/memory
         → Clear all memory for a workspace (audit-logged)
"""

from __future__ import annotations

from typing import Annotated, Any

from fastapi import APIRouter, Depends, HTTPException, Query, status
from pydantic import BaseModel, ConfigDict, Field
from sqlalchemy.ext.asyncio import AsyncSession

from neuronvault.api.dependencies import get_db_session, get_workspace_or_404
from neuronvault.core.logging import get_logger
from neuronvault.domain.models.memory import MemoryType
from neuronvault.infrastructure.intelligence.memory_augmented_context import (
    MemoryAugmentedContextAssembler,
)
from neuronvault.infrastructure.intelligence.relationship_graph import RelationshipGraph
from neuronvault.infrastructure.intelligence.timeline_recorder import TimelineRecorder
from neuronvault.infrastructure.intelligence.workspace_memory_store import (
    WorkspaceMemoryStore,
)

logger = get_logger(__name__)
router = APIRouter(prefix="/workspaces/{workspace_id}/memory", tags=["memory"])


# ── Response schemas ──────────────────────────────────────────────────────────


class TechStackSignalSchema(BaseModel):
    name: str
    category: str
    confidence: float
    file_count: int
    evidence_files: list[str] = Field(default_factory=list)


class ActivityHotspotSchema(BaseModel):
    path: str
    is_directory: bool
    activity_score: float
    last_modified_at: str
    modification_count: int


class ProjectSnapshotResponse(BaseModel):
    workspace_id: str
    tech_stack: list[TechStackSignalSchema]
    project_purpose: str | None
    directory_map: dict[str, str]
    activity_hotspots: list[ActivityHotspotSchema]
    project_maturity: str
    file_count: int
    embedded_file_count: int
    dominant_language: str | None
    snapshoted_at: str
    description: str  # Human-readable summary for quick display


class MemoryItemResponse(BaseModel):
    id: str
    memory_type: str
    key: str
    value: Any
    confidence: float
    evidence: list[str]
    source: str
    importance: float
    created_at: str
    last_reinforced_at: str
    expires_at: str | None
    is_structural: bool
    is_expired: bool


class TimelineEntryResponse(BaseModel):
    id: str
    event_type: str
    file_ids: list[str]
    summary: str
    health_score_at: float | None
    group_count_at: int | None
    occurred_at: str


class FileRelationshipResponse(BaseModel):
    source_file_id: str
    target_file_id: str
    relationship_type: str
    strength: float
    evidence: str
    discovered_at: str


class MemoryClearResponse(BaseModel):
    workspace_id: str
    items_deleted: int
    message: str


# ── Dependency helpers ────────────────────────────────────────────────────────


def get_memory_store() -> WorkspaceMemoryStore:
    from neuronvault.core.container import get_container
    return get_container().memory_store


def get_timeline_recorder() -> TimelineRecorder:
    from neuronvault.core.container import get_container
    return get_container().timeline_recorder


def get_relationship_graph() -> RelationshipGraph:
    from neuronvault.core.container import get_container
    return get_container().relationship_graph


# ── Endpoints ─────────────────────────────────────────────────────────────────


@router.get(
    "/snapshot",
    response_model=ProjectSnapshotResponse,
    summary="Get workspace project snapshot",
    description=(
        "Returns the latest ProjectSnapshot — the system's understanding of this "
        "workspace's tech stack, project purpose, directory roles, and activity hotspots. "
        "Returns 404 if no cognition run has completed yet."
    ),
)
async def get_project_snapshot(
    workspace_id: str,
    session: AsyncSession = Depends(get_db_session),
    memory_store: WorkspaceMemoryStore = Depends(get_memory_store),
    workspace: Any = Depends(get_workspace_or_404),
) -> ProjectSnapshotResponse:
    snapshot = await memory_store.get_project_snapshot(session, workspace_id=workspace_id)
    if snapshot is None:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail={
                "code": "SNAPSHOT_NOT_FOUND",
                "message": (
                    "No project snapshot available. "
                    "Wait for a background cognition run to complete."
                ),
            },
        )

    return ProjectSnapshotResponse(
        workspace_id=snapshot.workspace_id,
        tech_stack=[
            TechStackSignalSchema(
                name=t.name,
                category=t.category,
                confidence=t.confidence,
                file_count=t.file_count,
                evidence_files=list(t.evidence_files),
            )
            for t in snapshot.tech_stack
        ],
        project_purpose=snapshot.project_purpose,
        directory_map=snapshot.directory_map,
        activity_hotspots=[
            ActivityHotspotSchema(
                path=h.path,
                is_directory=h.is_directory,
                activity_score=h.activity_score,
                last_modified_at=h.last_modified_at.isoformat(),
                modification_count=h.modification_count,
            )
            for h in snapshot.activity_hotspots
        ],
        project_maturity=snapshot.project_maturity,
        file_count=snapshot.file_count,
        embedded_file_count=snapshot.embedded_file_count,
        dominant_language=snapshot.dominant_language,
        snapshoted_at=snapshot.snapshoted_at.isoformat(),
        description=snapshot.to_description(),
    )


@router.get(
    "/items",
    response_model=list[MemoryItemResponse],
    summary="List workspace memory items",
    description=(
        "Returns typed memory items for this workspace. "
        "Filter by memory_type (project_purpose, tech_stack, naming_pattern, "
        "frequent_topic, structural_pattern, active_area, duplicate_cluster). "
        "Results ordered by importance DESC."
    ),
)
async def list_memory_items(
    workspace_id: str,
    memory_type: Annotated[str | None, Query(description="Filter by memory type")] = None,
    min_confidence: Annotated[float, Query(ge=0.0, le=1.0)] = 0.0,
    include_expired: Annotated[bool, Query()] = False,
    limit: Annotated[int, Query(ge=1, le=200)] = 50,
    session: AsyncSession = Depends(get_db_session),
    memory_store: WorkspaceMemoryStore = Depends(get_memory_store),
    workspace: Any = Depends(get_workspace_or_404),
) -> list[MemoryItemResponse]:
    mt = MemoryType(memory_type) if memory_type else None
    items = await memory_store.get_memory(
        session,
        workspace_id=workspace_id,
        memory_type=mt,
        min_confidence=min_confidence,
        include_expired=include_expired,
        limit=limit,
    )
    return [
        MemoryItemResponse(
            id=item.id,
            memory_type=item.memory_type,
            key=item.key,
            value=item.parse_value(),
            confidence=item.confidence,
            evidence=item.parse_evidence(),
            source=item.source,
            importance=item.importance,
            created_at=item.created_at.isoformat(),
            last_reinforced_at=item.last_reinforced_at.isoformat(),
            expires_at=item.expires_at.isoformat() if item.expires_at else None,
            is_structural=item.is_structural,
            is_expired=item.is_expired,
        )
        for item in items
    ]


@router.get(
    "/timeline",
    response_model=list[TimelineEntryResponse],
    summary="Get workspace semantic timeline",
    description=(
        "Returns a time-ordered log of workspace events. "
        "Supports filtering by event type and time window (days). "
        "Useful for answering 'what changed this week?' queries."
    ),
)
async def get_timeline(
    workspace_id: str,
    days: Annotated[int, Query(ge=1, le=365, description="Look-back window in days")] = 7,
    event_type: Annotated[
        list[str] | None,
        Query(description="Filter by event type(s): file.created, rename.committed, cognition.summary, etc.")
    ] = None,
    limit: Annotated[int, Query(ge=1, le=500)] = 100,
    session: AsyncSession = Depends(get_db_session),
    timeline: TimelineRecorder = Depends(get_timeline_recorder),
    workspace: Any = Depends(get_workspace_or_404),
) -> list[TimelineEntryResponse]:
    entries = await timeline.get_recent(
        session,
        workspace_id=workspace_id,
        days=days,
        event_types=event_type,
        limit=limit,
    )
    return [
        TimelineEntryResponse(
            id=entry.id,
            event_type=entry.event_type,
            file_ids=entry.parse_file_ids(),
            summary=entry.summary,
            health_score_at=entry.health_score_at,
            group_count_at=entry.group_count_at,
            occurred_at=entry.occurred_at.isoformat(),
        )
        for entry in entries
    ]


@router.get(
    "/relationships/{file_id}",
    response_model=list[FileRelationshipResponse],
    summary="Get file relationships",
    description=(
        "Returns known relationships for a specific file: semantic similarity, "
        "co-modification, group membership, duplicate clusters, and sibling relationships. "
        "Results ordered by strength DESC."
    ),
)
async def get_file_relationships(
    workspace_id: str,
    file_id: str,
    relationship_type: Annotated[
        list[str] | None,
        Query(description="Filter: semantic_similar, co_modified, same_group, same_cluster, sibling")
    ] = None,
    min_strength: Annotated[float, Query(ge=0.0, le=1.0)] = 0.0,
    limit: Annotated[int, Query(ge=1, le=100)] = 20,
    session: AsyncSession = Depends(get_db_session),
    graph: RelationshipGraph = Depends(get_relationship_graph),
    workspace: Any = Depends(get_workspace_or_404),
) -> list[FileRelationshipResponse]:
    from neuronvault.domain.models.memory import RelationshipType

    rt_filter = None
    if relationship_type:
        try:
            rt_filter = [RelationshipType(rt) for rt in relationship_type]
        except ValueError as exc:
            raise HTTPException(
                status_code=status.HTTP_422_UNPROCESSABLE_ENTITY,
                detail={"code": "INVALID_RELATIONSHIP_TYPE", "message": str(exc)},
            )

    relationships = await graph.get_related(
        session,
        file_id=file_id,
        relationship_types=rt_filter,
        min_strength=min_strength,
        limit=limit,
    )
    return [
        FileRelationshipResponse(
            source_file_id=r.source_file_id,
            target_file_id=r.target_file_id,
            relationship_type=r.relationship_type,
            strength=r.strength,
            evidence=r.evidence,
            discovered_at=r.discovered_at.isoformat(),
        )
        for r in relationships
    ]


@router.delete(
    "",
    response_model=MemoryClearResponse,
    summary="Clear workspace memory",
    description=(
        "Deletes all memory items, timeline entries, and relationships for this workspace. "
        "This action is audit-logged and irreversible (but memory will be rebuilt "
        "on the next background cognition run). "
        "Use with caution."
    ),
)
async def clear_workspace_memory(
    workspace_id: str,
    session: AsyncSession = Depends(get_db_session),
    memory_store: WorkspaceMemoryStore = Depends(get_memory_store),
    workspace: Any = Depends(get_workspace_or_404),
) -> MemoryClearResponse:
    deleted = await memory_store.clear_workspace_memory(session, workspace_id=workspace_id)
    logger.info(
        "api.memory.cleared",
        workspace_id=workspace_id,
        deleted=deleted,
    )
    return MemoryClearResponse(
        workspace_id=workspace_id,
        items_deleted=deleted,
        message=(
            f"Cleared {deleted} memory items. "
            "Memory will be rebuilt on the next background cognition run."
        ),
    )

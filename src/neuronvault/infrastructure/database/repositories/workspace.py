"""
NeuronVault — Workspace SQLAlchemy Repository
=============================================
Concrete implementation of IWorkspaceRepository.

Responsibility: map between Workspace (domain) ↔ WorkspaceModel (ORM).

Rules enforced here:
- Only this file knows about WorkspaceModel — domain layer never sees it.
- Mapping is done inline (_to_domain / _to_orm / _update_orm).
- All queries are async via SQLAlchemy's async session.
- Extra domain-specific query methods (get_by_name) added beyond BaseRepository.
"""

from __future__ import annotations

import json
from pathlib import Path

from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from neuronvault.domain.models.workspace import (
    WatchConfiguration,
    Workspace,
    WorkspaceStatus,
)
from neuronvault.domain.value_objects.identifiers import WorkspaceId
from neuronvault.infrastructure.database.models import WorkspaceModel
from neuronvault.infrastructure.database.repositories.base import BaseRepository


class WorkspaceRepository(BaseRepository[Workspace, WorkspaceModel]):
    """Async repository for Workspace persistence.

    Extends BaseRepository with workspace-specific queries and
    domain ↔ ORM mapping.

    Usage (per-request, injected via FastAPI Depends):
        repo = WorkspaceRepository(session)
        workspace = await repo.get_by_id(workspace_id)
    """

    def __init__(self, session: AsyncSession) -> None:
        super().__init__(session)

    # ── BaseRepository contract ────────────────────────────────────────────────

    @property
    def model_class(self) -> type[WorkspaceModel]:
        return WorkspaceModel

    def _get_id(self, domain: Workspace) -> str:
        return str(domain.id)

    def _to_domain(self, orm: WorkspaceModel) -> Workspace:
        """Map ORM model → domain entity.

        watch_config is stored as a JSON dict — deserialise back to the
        WatchConfiguration dataclass.
        """
        raw_cfg: dict = orm.watch_config or {}
        watch_config = WatchConfiguration(
            recursive=raw_cfg.get("recursive", True),
            include_hidden=raw_cfg.get("include_hidden", False),
            extensions_filter=set(raw_cfg.get("extensions_filter", [])),
            ignore_patterns=raw_cfg.get(
                "ignore_patterns",
                ["__pycache__", ".git", ".DS_Store", "node_modules", "*.pyc"],
            ),
            debounce_ms=raw_cfg.get("debounce_ms", 500),
        )

        return Workspace(
            id=WorkspaceId.from_str(orm.id),
            name=orm.name,
            root_path=Path(orm.root_path),
            status=WorkspaceStatus(orm.status),
            description=orm.description,
            icon=orm.icon,
            watch_config=watch_config,
            total_files=orm.total_files,
            total_size_bytes=orm.total_size_bytes,
            indexed_files=orm.indexed_files,
            created_at=orm.created_at,
            last_scanned_at=orm.last_scanned_at,
            last_modified_at=orm.last_modified_at,
        )

    def _to_orm(self, domain: Workspace) -> WorkspaceModel:
        """Map domain entity → new ORM model (for inserts)."""
        return WorkspaceModel(
            id=str(domain.id),
            name=domain.name,
            root_path=str(domain.root_path),
            status=domain.status.value,
            description=domain.description,
            icon=domain.icon,
            watch_config=self._serialise_watch_config(domain.watch_config),
            total_files=domain.total_files,
            total_size_bytes=domain.total_size_bytes,
            indexed_files=domain.indexed_files,
            created_at=domain.created_at,
            last_scanned_at=domain.last_scanned_at,
            last_modified_at=domain.last_modified_at,
        )

    def _update_orm(self, orm: WorkspaceModel, domain: Workspace) -> None:
        """Apply domain mutations onto an existing ORM row (for updates)."""
        orm.name = domain.name
        orm.root_path = str(domain.root_path)
        orm.status = domain.status.value
        orm.description = domain.description
        orm.icon = domain.icon
        orm.watch_config = self._serialise_watch_config(domain.watch_config)
        orm.total_files = domain.total_files
        orm.total_size_bytes = domain.total_size_bytes
        orm.indexed_files = domain.indexed_files
        orm.last_scanned_at = domain.last_scanned_at
        orm.last_modified_at = domain.last_modified_at

    # ── Extra domain-specific queries ─────────────────────────────────────────

    async def get_by_name(self, name: str) -> Workspace | None:
        """Return the workspace with the given name, or None."""
        stmt = select(WorkspaceModel).where(WorkspaceModel.name == name)
        result = await self._session.execute(stmt)
        orm = result.scalar_one_or_none()
        return self._to_domain(orm) if orm is not None else None

    async def delete(self, workspace_id: WorkspaceId) -> bool:
        """Delete by WorkspaceId.  Returns True if a row was removed."""
        return await self.delete_by_id(str(workspace_id))

    # ── Private helpers ────────────────────────────────────────────────────────

    @staticmethod
    def _serialise_watch_config(cfg: WatchConfiguration) -> dict:
        """Convert WatchConfiguration dataclass → JSON-serialisable dict."""
        return {
            "recursive": cfg.recursive,
            "include_hidden": cfg.include_hidden,
            "extensions_filter": sorted(cfg.extensions_filter),
            "ignore_patterns": cfg.ignore_patterns,
            "debounce_ms": cfg.debounce_ms,
        }

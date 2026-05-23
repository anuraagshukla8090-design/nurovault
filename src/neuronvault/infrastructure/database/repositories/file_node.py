"""
NeuronVault — FileNode SQLAlchemy Repository
=============================================
Concrete implementation of IFileNodeRepository.

Responsibility: map between FileNode (domain) ↔ FileNodeModel (ORM).

Rules enforced here:
- Only this file knows about FileNodeModel — domain layer never sees it.
- Tags are loaded eagerly (joined via selectinload) on every fetch to
  avoid N+1 queries.  Tags are small sets so this is safe.
- Soft-delete: mark deleted_at instead of removing rows, so filesystem
  reconciliation can detect "file was deleted during downtime".
- All queries are async via SQLAlchemy's async session.
"""

from __future__ import annotations

from pathlib import Path
from uuid import UUID

from sqlalchemy import and_, select
from sqlalchemy.ext.asyncio import AsyncSession
from sqlalchemy.orm import selectinload

from neuronvault.domain.models.file_node import FileNode, FileTag, TagSource
from neuronvault.domain.value_objects.file_type import FileCategory, FileExtension
from neuronvault.domain.value_objects.identifiers import FileId, WorkspaceId
from neuronvault.infrastructure.database.models import FileNodeModel, FileTagModel
from neuronvault.infrastructure.database.repositories.base import BaseRepository


class FileNodeRepository(BaseRepository[FileNode, FileNodeModel]):
    """Async repository for FileNode persistence.

    Extends BaseRepository with FileNode-specific queries and
    domain ↔ ORM mapping.

    Usage (per-request, injected via FastAPI Depends):
        repo = FileNodeRepository(session)
        node = await repo.get_by_id(file_id)
    """

    def __init__(self, session: AsyncSession) -> None:
        super().__init__(session)

    # ── BaseRepository contract ────────────────────────────────────────────────

    @property
    def model_class(self) -> type[FileNodeModel]:
        return FileNodeModel

    def _get_id(self, domain: FileNode) -> str:
        return str(domain.id)

    def _to_domain(self, orm: FileNodeModel) -> FileNode:
        """Map ORM model → domain entity including tags."""
        tags: set[FileTag] = {
            FileTag(value=t.value, source=TagSource(t.source))
            for t in (orm.tags or [])
        }
        # FileExtension stores the normalized string — construct directly from
        # the stored value (no from_str — use the dataclass constructor).
        ext = FileExtension(value=orm.extension)
        return FileNode(
            id=FileId.from_str(orm.id),
            workspace_id=WorkspaceId.from_str(orm.workspace_id),
            path=Path(orm.path),
            name=orm.name,
            extension=ext,
            category=FileCategory(orm.category),
            is_directory=orm.is_directory,
            size_bytes=orm.size_bytes,
            content_hash=orm.content_hash,
            mime_type=orm.mime_type,
            encoding=orm.encoding,
            summary=orm.summary,
            is_indexed=orm.is_indexed,
            is_embedded=orm.is_embedded,
            tags=tags,
            first_seen_at=orm.first_seen_at,
            last_modified_at=orm.last_modified_at,
            last_indexed_at=orm.last_indexed_at,
            deleted_at=orm.deleted_at,
        )

    def _to_orm(self, domain: FileNode) -> FileNodeModel:
        """Map domain entity → new ORM model (for inserts)."""
        orm = FileNodeModel(
            id=str(domain.id),
            workspace_id=str(domain.workspace_id),
            path=str(domain.path),
            name=domain.name,
            extension=str(domain.extension),
            category=domain.category.value,
            is_directory=domain.is_directory,
            size_bytes=domain.size_bytes,
            content_hash=domain.content_hash,
            mime_type=domain.mime_type,
            encoding=domain.encoding,
            summary=domain.summary,
            is_indexed=domain.is_indexed,
            is_embedded=domain.is_embedded,
            first_seen_at=domain.first_seen_at,
            last_modified_at=domain.last_modified_at,
            last_indexed_at=domain.last_indexed_at,
            deleted_at=domain.deleted_at,
        )
        # Persist tags as child rows
        orm.tags = [
            FileTagModel(
                file_id=str(domain.id),
                value=t.value,
                source=t.source.value,
            )
            for t in domain.tags
        ]
        return orm

    def _update_orm(self, orm: FileNodeModel, domain: FileNode) -> None:
        """Apply domain mutations onto an existing ORM row (for updates)."""
        orm.path = str(domain.path)
        orm.name = domain.name
        orm.extension = str(domain.extension)
        orm.category = domain.category.value
        orm.is_directory = domain.is_directory
        orm.size_bytes = domain.size_bytes
        orm.content_hash = domain.content_hash
        orm.mime_type = domain.mime_type
        orm.encoding = domain.encoding
        orm.summary = domain.summary
        orm.is_indexed = domain.is_indexed
        orm.is_embedded = domain.is_embedded
        orm.last_modified_at = domain.last_modified_at
        orm.last_indexed_at = domain.last_indexed_at
        orm.deleted_at = domain.deleted_at
        # Replace tag rows (cascade delete-orphan handles cleanup)
        orm.tags = [
            FileTagModel(
                file_id=str(domain.id),
                value=t.value,
                source=t.source.value,
            )
            for t in domain.tags
        ]

    # ── Override get methods to eager-load tags ────────────────────────────────

    async def get_by_id(self, file_id: FileId) -> FileNode | None:
        """Fetch by FileId with tags eager-loaded."""
        stmt = (
            select(FileNodeModel)
            .where(FileNodeModel.id == str(file_id))
            .options(selectinload(FileNodeModel.tags))
        )
        result = await self._session.execute(stmt)
        orm = result.scalar_one_or_none()
        return self._to_domain(orm) if orm is not None else None

    # ── Domain-specific queries ────────────────────────────────────────────────

    async def get_by_path(
        self, workspace_id: WorkspaceId, path: Path
    ) -> FileNode | None:
        """Return the FileNode at the given path within a workspace, or None."""
        stmt = (
            select(FileNodeModel)
            .where(
                and_(
                    FileNodeModel.workspace_id == str(workspace_id),
                    FileNodeModel.path == str(path),
                )
            )
            .options(selectinload(FileNodeModel.tags))
        )
        result = await self._session.execute(stmt)
        orm = result.scalar_one_or_none()
        return self._to_domain(orm) if orm is not None else None

    async def delete(self, file_id: FileId) -> bool:
        """Soft-delete: set deleted_at timestamp.

        Physical rows are preserved for audit trail and watcher reconciliation.
        """
        stmt = select(FileNodeModel).where(FileNodeModel.id == str(file_id))
        result = await self._session.execute(stmt)
        orm = result.scalar_one_or_none()
        if orm is None:
            return False

        from datetime import datetime, timezone
        orm.deleted_at = datetime.now(tz=timezone.utc)
        await self._session.flush()
        return True

    async def list_by_workspace(
        self,
        workspace_id: WorkspaceId,
        *,
        limit: int = 100,
        offset: int = 0,
        include_deleted: bool = False,
    ) -> list[FileNode]:
        """Paginated list of FileNodes for a workspace."""
        stmt = (
            select(FileNodeModel)
            .where(FileNodeModel.workspace_id == str(workspace_id))
            .options(selectinload(FileNodeModel.tags))
            .order_by(FileNodeModel.path)
            .limit(limit)
            .offset(offset)
        )
        if not include_deleted:
            stmt = stmt.where(FileNodeModel.deleted_at.is_(None))

        result = await self._session.execute(stmt)
        return [self._to_domain(row) for row in result.scalars().all()]

    async def count_by_workspace(
        self,
        workspace_id: WorkspaceId,
        *,
        include_deleted: bool = False,
    ) -> int:
        """Total FileNode count for a workspace."""
        from sqlalchemy import func
        stmt = select(func.count()).select_from(FileNodeModel).where(
            FileNodeModel.workspace_id == str(workspace_id)
        )
        if not include_deleted:
            stmt = stmt.where(FileNodeModel.deleted_at.is_(None))
        result = await self._session.execute(stmt)
        return result.scalar_one()

    async def count_indexed_by_workspace(self, workspace_id: WorkspaceId) -> int:
        """Count indexed, non-deleted files in a workspace."""
        from sqlalchemy import func
        stmt = (
            select(func.count())
            .select_from(FileNodeModel)
            .where(
                FileNodeModel.workspace_id == str(workspace_id),
                FileNodeModel.deleted_at.is_(None),
                FileNodeModel.is_directory.is_(False),
                FileNodeModel.is_indexed.is_(True),
            )
        )
        result = await self._session.execute(stmt)
        return result.scalar_one()

    async def count_embedded_by_workspace(self, workspace_id: WorkspaceId) -> int:
        """Count embedded, non-deleted files in a workspace."""
        from sqlalchemy import func
        stmt = (
            select(func.count())
            .select_from(FileNodeModel)
            .where(
                FileNodeModel.workspace_id == str(workspace_id),
                FileNodeModel.deleted_at.is_(None),
                FileNodeModel.is_directory.is_(False),
                FileNodeModel.is_embedded.is_(True),
            )
        )
        result = await self._session.execute(stmt)
        return result.scalar_one()

    async def get_file_info_batch(
        self, file_ids: list[UUID]
    ) -> dict[UUID, tuple[str, str]]:
        """Return {file_id: (name, path)} for all requested IDs in one query.

        Performs a single SELECT IN query — O(1) DB round-trips regardless of
        how many file_ids are requested.  Designed for enriching semantic
        retrieval hits where the vector store returns chunk.file_id but not
        the file name/path.

        Files not found (e.g., deleted since indexing) are simply absent from
        the returned dict — callers must handle missing keys gracefully.
        """
        if not file_ids:
            return {}

        id_strings = [str(fid) for fid in file_ids]
        stmt = (
            select(FileNodeModel.id, FileNodeModel.name, FileNodeModel.path)
            .where(FileNodeModel.id.in_(id_strings))
        )
        result = await self._session.execute(stmt)
        return {
            UUID(row.id): (row.name, row.path)
            for row in result
        }


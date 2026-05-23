"""
NeuronVault — IFileNodeRepository Interface
============================================
Domain-layer contract for FileNode persistence.

Design rules (from dependency_rules.md):
- Lives in the domain layer — imports only domain types.
- Application layer depends on THIS interface, not SQLAlchemy.
- Infrastructure layer provides the concrete implementation.
- Protocol (structural subtyping) — no ABC/framework coupling.
"""

from __future__ import annotations

from pathlib import Path
from typing import TYPE_CHECKING, Protocol, runtime_checkable
from uuid import UUID

if TYPE_CHECKING:
    from neuronvault.domain.models.file_node import FileNode
    from neuronvault.domain.value_objects.identifiers import FileId, WorkspaceId



@runtime_checkable
class IFileNodeRepository(Protocol):
    """Repository interface for FileNode persistence.

    All methods are async — the database layer is always non-blocking.
    """

    async def get_by_id(self, file_id: "FileId") -> "FileNode | None":
        """Return the FileNode with the given ID, or None if not found."""
        ...

    async def get_by_path(
        self, workspace_id: "WorkspaceId", path: Path
    ) -> "FileNode | None":
        """Return the FileNode at the given workspace-relative path, or None."""
        ...

    async def save(self, file_node: "FileNode") -> "FileNode":
        """Persist a FileNode (insert or update).

        Returns the saved domain model (may carry DB-assigned defaults).
        """
        ...

    async def delete(self, file_id: "FileId") -> bool:
        """Soft-delete by setting deleted_at timestamp.

        Returns True if the record was found and updated.
        """
        ...

    async def list_by_workspace(
        self,
        workspace_id: "WorkspaceId",
        *,
        limit: int = 100,
        offset: int = 0,
        include_deleted: bool = False,
    ) -> "list[FileNode]":
        """Return a paginated list of FileNodes for a workspace."""
        ...

    async def count_by_workspace(
        self,
        workspace_id: "WorkspaceId",
        *,
        include_deleted: bool = False,
    ) -> int:
        """Return the total number of FileNodes for a workspace."""
        ...

    async def count_indexed_by_workspace(self, workspace_id: "WorkspaceId") -> int:
        """Return indexed, non-deleted file count for a workspace."""
        ...

    async def count_embedded_by_workspace(self, workspace_id: "WorkspaceId") -> int:
        """Return embedded, non-deleted file count for a workspace."""
        ...

    async def get_file_info_batch(
        self, file_ids: list[UUID]
    ) -> "dict[UUID, tuple[str, str]]":
        """Return a mapping of file_id → (name, path) for the given IDs.

        Used by SemanticRetrievalProvider to enrich vector-search hits with
        file metadata without loading full FileNode domain objects (avoids N+1
        queries and eager-loading tags for every hit).

        Returns:
            Dict mapping file UUID to (file_name, file_path) tuple.
            File IDs not found in the database are omitted from the result.
        """
        ...


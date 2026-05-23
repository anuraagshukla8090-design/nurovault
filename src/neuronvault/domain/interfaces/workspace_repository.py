"""
NeuronVault — IWorkspaceRepository Interface
=============================================
Domain-layer contract for workspace persistence.

Key design rules (from dependency_rules.md):
- This file lives in the domain layer and imports ONLY domain types.
- The application layer depends on THIS interface, not on SQLAlchemy.
- The infrastructure layer provides the concrete implementation.
- Using Protocol (structural subtyping) — no ABC inheritance required,
  which keeps the domain clean of any framework coupling.
"""

from __future__ import annotations

from typing import TYPE_CHECKING, Protocol, runtime_checkable

if TYPE_CHECKING:
    from neuronvault.domain.models.workspace import Workspace
    from neuronvault.domain.value_objects.identifiers import WorkspaceId


@runtime_checkable
class IWorkspaceRepository(Protocol):
    """Repository interface for Workspace persistence.

    Implementations must support all these methods.  Callers (use cases)
    programme against this interface, never against the concrete class.

    All methods are async — the database layer is always non-blocking.
    """

    async def get_by_id(self, workspace_id: "WorkspaceId") -> "Workspace | None":
        """Return the Workspace with the given ID, or None if not found."""
        ...

    async def get_by_name(self, name: str) -> "Workspace | None":
        """Return the Workspace with the given name, or None if not found."""
        ...

    async def save(self, workspace: "Workspace") -> "Workspace":
        """Persist a workspace (insert or update).

        Returns the saved domain model (may carry DB-assigned defaults).
        """
        ...

    async def delete(self, workspace_id: "WorkspaceId") -> bool:
        """Delete the workspace by ID.  Returns True if a row was removed."""
        ...

    async def list_all(self, *, limit: int = 100, offset: int = 0) -> "list[Workspace]":
        """Return a paginated list of all workspaces."""
        ...

    async def count(self) -> int:
        """Return the total number of workspaces in the store."""
        ...

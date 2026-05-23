"""
NeuronVault — Generic Async Repository Base
============================================
All repositories extend this.  The generic type parameter T is the
domain model type; M is the ORM model type.

Provides standard CRUD operations with:
- Type-safe generics
- Consistent async session usage
- Abstract mapping methods (domain ↔ ORM)
- Structured logging on all operations
"""

from __future__ import annotations

from abc import ABC, abstractmethod
from typing import Generic, TypeVar
from uuid import UUID

from sqlalchemy import delete, select
from sqlalchemy.ext.asyncio import AsyncSession

from neuronvault.core.logging import get_logger

T = TypeVar("T")          # Domain model
M = TypeVar("M")          # ORM model


class BaseRepository(ABC, Generic[T, M]):
    """Generic async repository.

    Subclasses must implement:
    - `model_class` property → the SQLAlchemy ORM class
    - `_to_domain(orm: M) → T` → map ORM → domain
    - `_to_orm(domain: T) → M` → map domain → ORM (for create)
    - `_update_orm(orm: M, domain: T) → None` → apply domain mutations to ORM
    """

    def __init__(self, session: AsyncSession) -> None:
        self._session = session
        self._logger = get_logger(self.__class__.__module__)

    # ── Abstract contract ─────────────────────────────────────────────────────

    @property
    @abstractmethod
    def model_class(self) -> type[M]:
        """The SQLAlchemy ORM model class."""
        ...

    @abstractmethod
    def _to_domain(self, orm: M) -> T:
        """Map an ORM model instance to a domain model instance."""
        ...

    @abstractmethod
    def _to_orm(self, domain: T) -> M:
        """Map a domain model to a new ORM model instance (for inserts)."""
        ...

    @abstractmethod
    def _update_orm(self, orm: M, domain: T) -> None:
        """Apply mutations from a domain model onto an existing ORM instance."""
        ...

    @abstractmethod
    def _get_id(self, domain: T) -> str:
        """Extract the string ID from a domain model."""
        ...

    # ── Standard CRUD ─────────────────────────────────────────────────────────

    async def get_by_id(self, entity_id: str | UUID) -> T | None:
        """Return the entity with the given ID, or None."""
        result = await self._session.get(self.model_class, str(entity_id))
        if result is None:
            return None
        return self._to_domain(result)

    async def save(self, domain: T) -> T:
        """Upsert: insert if new, update if existing.

        Checks for an existing ORM row by ID.  If found, updates it;
        otherwise inserts a new one.
        """
        entity_id = self._get_id(domain)
        existing = await self._session.get(self.model_class, entity_id)
        if existing is None:
            orm = self._to_orm(domain)
            self._session.add(orm)
            self._logger.debug(
                "repository.inserted",
                model=self.model_class.__name__,
                id=entity_id,
            )
        else:
            self._update_orm(existing, domain)
            self._logger.debug(
                "repository.updated",
                model=self.model_class.__name__,
                id=entity_id,
            )
        return domain

    async def delete_by_id(self, entity_id: str | UUID) -> bool:
        """Delete by ID.  Returns True if a row was deleted."""
        stmt = delete(self.model_class).where(
            self.model_class.id == str(entity_id)  # type: ignore[attr-defined]
        )
        result = await self._session.execute(stmt)
        deleted = result.rowcount > 0
        if deleted:
            self._logger.debug(
                "repository.deleted",
                model=self.model_class.__name__,
                id=str(entity_id),
            )
        return deleted

    async def list_all(self, *, limit: int = 100, offset: int = 0) -> list[T]:
        """Paginated list of all entities."""
        stmt = select(self.model_class).limit(limit).offset(offset)
        result = await self._session.execute(stmt)
        return [self._to_domain(row) for row in result.scalars().all()]

    async def count(self) -> int:
        """Count total entities."""
        from sqlalchemy import func
        stmt = select(func.count()).select_from(self.model_class)
        result = await self._session.execute(stmt)
        return result.scalar_one()

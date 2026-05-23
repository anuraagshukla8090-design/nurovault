
"""
NeuronVault — Unified Async Database Engine
=============================================
Single source of truth for ALL database access.

Architectural rules (non-negotiable):
1. ONE AsyncEngine per process — created once, shared everywhere.
2. ONE async_sessionmaker — produces all AsyncSession instances.
3. ALL repositories receive an AsyncSession via dependency injection.
4. NO raw sqlite3 connections anywhere in the codebase.
5. NO synchronous SQLAlchemy patterns.
6. NO session created outside this module's factories.

The session factory is a context manager:
    async with get_session() as session:
        result = await session.execute(...)

In FastAPI endpoints, inject via:
    async def route(session: AsyncSession = Depends(get_db_session)):
        ...
"""

from __future__ import annotations

from collections.abc import AsyncGenerator
from contextlib import asynccontextmanager

from sqlalchemy import MetaData
from sqlalchemy.ext.asyncio import (
    AsyncEngine,
    AsyncSession,
    async_sessionmaker,
    create_async_engine,
)
from sqlalchemy.orm import DeclarativeBase

from neuronvault.core.config import get_settings
from neuronvault.core.constants import DB_NAMING_CONVENTION
from neuronvault.core.logging import get_logger

logger = get_logger(__name__)

# ── Module-level singletons (initialised by DatabaseManager.init()) ───────────
_engine: AsyncEngine | None = None
_session_factory: async_sessionmaker[AsyncSession] | None = None


# ── ORM declarative base ──────────────────────────────────────────────────────

class Base(DeclarativeBase):
    """SQLAlchemy declarative base.

    naming_convention ensures every constraint (PK, FK, IX, UQ, CK) gets a
    deterministic name in migrations — required for reliable downgrade support
    and cross-database portability.

    Imported by alembic/env.py for migration autogeneration.
    """

    metadata = MetaData(naming_convention=DB_NAMING_CONVENTION)


# ── Engine factory ────────────────────────────────────────────────────────────


def _build_engine(settings_override: dict | None = None) -> AsyncEngine:
    """Build the async engine from current settings."""
    settings = get_settings()
    db = settings.database

    connect_args: dict = {}
    kwargs: dict = {
        "echo": db.echo,
        "pool_pre_ping": db.pool_pre_ping,
    }

    if db.is_sqlite:
        # SQLite: disable connection pool (StaticPool for in-memory / NullPool for file)
        # check_same_thread=False required for async usage
        connect_args["check_same_thread"] = False
        # Use NullPool for SQLite — the async driver manages its own connections
        from sqlalchemy.pool import NullPool
        kwargs["poolclass"] = NullPool
    else:
        # PostgreSQL: use proper connection pool
        kwargs["pool_size"] = db.pool_size
        kwargs["max_overflow"] = db.max_overflow

    engine = create_async_engine(
        db.url,
        connect_args=connect_args,
        **kwargs,
    )
    return engine


# ── Public interface ──────────────────────────────────────────────────────────


class DatabaseManager:
    """Lifecycle manager for the database engine and session factory.

    Called by the DI container during application startup/shutdown.
    """

    @staticmethod
    async def init() -> None:
        """Initialise the engine and session factory.

        Must be called once before any DB access.
        """
        global _engine, _session_factory
        if _engine is not None:
            logger.warning("database.already_initialized")
            return

        _engine = _build_engine()
        _session_factory = async_sessionmaker(
            _engine,
            class_=AsyncSession,
            expire_on_commit=False,   # Avoids lazy-load errors after commit
            autoflush=False,
            autocommit=False,
        )
        logger.info("database.initialized", url=get_settings().database.url)

    @staticmethod
    async def create_tables() -> None:
        """Create all tables defined in ORM models.

        Used in development / tests.  Production uses Alembic migrations.
        """
        if _engine is None:
            raise RuntimeError("DatabaseManager.init() must be called first.")
        # Import all models to register them with Base.metadata
        from neuronvault.infrastructure.database import models as _  # noqa: F401
        async with _engine.begin() as conn:
            await conn.run_sync(Base.metadata.create_all)
        logger.info("database.tables_created")

    @staticmethod
    async def drop_tables() -> None:
        """Drop all tables — for testing only."""
        if _engine is None:
            raise RuntimeError("DatabaseManager.init() must be called first.")
        async with _engine.begin() as conn:
            await conn.run_sync(Base.metadata.drop_all)

    @staticmethod
    async def shutdown() -> None:
        """Dispose the engine, closing all pooled connections."""
        global _engine, _session_factory
        if _engine is not None:
            await _engine.dispose()
            _engine = None
            _session_factory = None
            logger.info("database.shutdown")


def get_engine() -> AsyncEngine:
    """Return the singleton async engine."""
    if _engine is None:
        raise RuntimeError("DatabaseManager.init() has not been called.")
    return _engine


@asynccontextmanager
async def get_session() -> AsyncGenerator[AsyncSession, None]:
    """Provide an AsyncSession as an async context manager.

    Automatically commits on success and rolls back on exception.

    Usage:
        async with get_session() as session:
            result = await session.execute(select(FileModel))
    """
    if _session_factory is None:
        raise RuntimeError("DatabaseManager.init() has not been called.")

    async with _session_factory() as session:
        try:
            yield session
            await session.commit()
        except Exception:
            await session.rollback()
            raise


async def get_db_session() -> AsyncGenerator[AsyncSession, None]:
    """FastAPI Depends-compatible session provider.

    Usage:
        async def route(session: AsyncSession = Depends(get_db_session)):
    """
    async with get_session() as session:
        yield session

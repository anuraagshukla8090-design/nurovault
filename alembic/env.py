"""
NeuronVault — Alembic Migration Environment
============================================
Async-native Alembic env.py using SQLAlchemy's async engine pattern.

Key design decisions:
1. DATABASE_URL is read from NeuronVault's Settings (pydantic-settings),
   NOT from alembic.ini — single source of truth for connection config.

2. Async migrations via run_async_migrations():
   Alembic's default env.py is synchronous.  We use the async pattern
   (AsyncEngine + run_sync) to stay consistent with the rest of the codebase.

3. All ORM models are imported here to ensure Base.metadata is fully
   populated before autogenerate runs.  This is the ONLY place that
   imports all models explicitly for migration purposes.

4. include_schemas = False — single schema (default) for SQLite/Postgres.

5. render_as_batch = True for SQLite:
   SQLite doesn't support ALTER TABLE natively.  Batch mode rewrites
   the table, preserving all data — essential for schema changes on SQLite.

Usage:
    # From project root (where alembic.ini lives):
    alembic revision --autogenerate -m "description"
    alembic upgrade head
    alembic downgrade -1
    alembic history --verbose
    alembic current
"""

from __future__ import annotations

import asyncio
import sys
from logging.config import fileConfig
from pathlib import Path

from alembic import context
from sqlalchemy import pool
from sqlalchemy.engine import Connection
from sqlalchemy.ext.asyncio import create_async_engine

# ── Ensure src/ is on the path when running via `alembic` CLI ────────────────
# The CLI may be invoked from the project root without the package installed.
_project_root = Path(__file__).parent.parent
_src = _project_root / "src"
if str(_src) not in sys.path:
    sys.path.insert(0, str(_src))

# ── NeuronVault imports ───────────────────────────────────────────────────────
from neuronvault.core.config import get_settings  # noqa: E402
from neuronvault.infrastructure.database.engine import Base  # noqa: E402

# Import ALL ORM models so Base.metadata is fully populated.
# Alembic autogenerate only sees tables registered with Base.metadata.
# Add new model modules here as they are created.
import neuronvault.infrastructure.database.models  # noqa: F401, E402

# ── Alembic config ────────────────────────────────────────────────────────────
config = context.config

# Configure stdlib logging from alembic.ini [loggers] section.
if config.config_file_name is not None:
    fileConfig(config.config_file_name)

# Point Alembic at our metadata for autogenerate support.
target_metadata = Base.metadata


# ── Database URL resolution ───────────────────────────────────────────────────

def _get_database_url() -> str:
    """Read the database URL from NeuronVault Settings.

    This is the ONLY source of truth for the connection string.
    Overrides any sqlalchemy.url set in alembic.ini (which we leave blank).
    """
    settings = get_settings()
    url = settings.database.url

    # Alembic uses synchronous drivers for migration; swap the async driver.
    # aiosqlite → pysqlite,  asyncpg → psycopg2 (or pg8000)
    sync_url = (
        url
        .replace("sqlite+aiosqlite", "sqlite")
        .replace("postgresql+asyncpg", "postgresql+psycopg2")
    )
    return sync_url


# ── Offline migration (generate SQL without a live DB connection) ─────────────

def run_migrations_offline() -> None:
    """Run migrations in 'offline' mode.

    Generates SQL statements to stdout without connecting to the database.
    Useful for reviewing changes or applying migrations via a DBA.

    Usage: alembic upgrade head --sql
    """
    url = _get_database_url()
    settings = get_settings()

    context.configure(
        url=url,
        target_metadata=target_metadata,
        literal_binds=True,
        dialect_opts={"paramstyle": "named"},
        # SQLite requires batch mode for ALTER TABLE support
        render_as_batch=settings.database.is_sqlite,
        compare_type=True,
        compare_server_default=True,
    )

    with context.begin_transaction():
        context.run_migrations()


# ── Online migration (connect to live DB and apply changes) ───────────────────

def do_run_migrations(connection: Connection) -> None:
    """Execute migrations against an active database connection."""
    settings = get_settings()

    context.configure(
        connection=connection,
        target_metadata=target_metadata,
        # SQLite requires batch mode for ALTER TABLE support
        render_as_batch=settings.database.is_sqlite,
        compare_type=True,
        compare_server_default=True,
        # Include table names in autogenerate output for clarity
        include_schemas=False,
    )

    with context.begin_transaction():
        context.run_migrations()


async def run_async_migrations() -> None:
    """Create an async engine and run migrations via run_sync.

    Alembic's migration operations are synchronous (they use DBAPI directly),
    but we need an async engine to match our connection string.
    run_sync bridges the two worlds safely.
    """
    settings = get_settings()
    url = _get_database_url()

    connect_args: dict = {}
    kwargs: dict = {}

    if settings.database.is_sqlite:
        connect_args["check_same_thread"] = False
        kwargs["poolclass"] = pool.NullPool
    else:
        # Use NullPool for migrations — we don't need connection pooling
        # during a one-shot migration run.
        kwargs["poolclass"] = pool.NullPool

    connectable = create_async_engine(
        # Use async URL for the engine creation (run_sync handles the bridge)
        settings.database.url,
        connect_args=connect_args,
        **kwargs,
    )

    async with connectable.connect() as connection:
        await connection.run_sync(do_run_migrations)

    await connectable.dispose()


def run_migrations_online() -> None:
    """Entry point for online migration mode."""
    asyncio.run(run_async_migrations())


# ── Dispatch ──────────────────────────────────────────────────────────────────

if context.is_offline_mode():
    run_migrations_offline()
else:
    run_migrations_online()

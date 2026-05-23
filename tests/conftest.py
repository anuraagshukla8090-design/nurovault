"""
NeuronVault — Shared Test Fixtures
====================================
Provides reusable pytest fixtures for all test layers.

Fixture hierarchy:
  test_settings  →  test_app  →  async_client
  test_settings  →  engine  →  db_session

Key design:
- In-memory SQLite per test session (fast, isolated, no file cleanup needed).
- Each integration test gets a fresh AsyncClient tied to a real FastAPI instance.
- get_settings() is patched via lru_cache.cache_clear() so each test module
  starts with clean config.
- DB tables are created once per session (not per-test), but each integration
  test runs inside the same DB (reset is done at the suite level).
"""

from __future__ import annotations

import pytest
import pytest_asyncio
from httpx import ASGITransport, AsyncClient

from neuronvault.core.config import get_settings

# ── Settings override ─────────────────────────────────────────────────────────


@pytest.fixture(scope="session")
def anyio_backend() -> str:
    return "asyncio"


@pytest.fixture(scope="session", autouse=True)
def override_settings(tmp_path_factory):
    """Override DATABASE_URL to in-memory SQLite for all tests.

    Uses tmp_path_factory to get a shared temp dir so the same DB file
    is shared across the test session (tables created once).
    We use a file-based SQLite rather than :memory: because :memory: doesn't
    persist across multiple connections (async engine opens multiple).

    Vector store is forced to "memory" so tests never require chromadb.
    Embedding provider is forced to "mock" so tests never require
    sentence-transformers.  Both are injected via env vars that the
    pydantic-settings EmbeddingSettings and VectorStoreSettings read.
    """
    import os

    tmp = tmp_path_factory.mktemp("neuronvault_test")
    db_path = tmp / "test.db"

    os.environ["DATABASE_URL"] = f"sqlite+aiosqlite:///{db_path}"
    os.environ["APP_ENV"] = "development"
    os.environ["APP_LOG_LEVEL"] = "ERROR"  # silence logs during tests
    # Force lightweight in-process backends — no external deps required
    os.environ["VECTOR_STORE_BACKEND"] = "memory"
    os.environ["EMBEDDING_PROVIDER"] = "mock"

    get_settings.cache_clear()
    yield
    get_settings.cache_clear()
    # Clean env
    os.environ.pop("DATABASE_URL", None)
    os.environ.pop("APP_ENV", None)
    os.environ.pop("APP_LOG_LEVEL", None)
    os.environ.pop("VECTOR_STORE_BACKEND", None)
    os.environ.pop("EMBEDDING_PROVIDER", None)



# ── App + HTTP client ─────────────────────────────────────────────────────────


@pytest_asyncio.fixture(scope="session")
async def test_app(override_settings):
    """Create an isolated FastAPI app instance for the test session.

    The lifespan runs once: engine initialised, alembic upgrade head applied,
    container wired.  This validates the actual migration file, not just
    SQLAlchemy's create_all.
    """
    # Reset singletons so each test session gets a fresh state
    from neuronvault.core import container as container_module
    container_module._container = container_module.Container()

    from neuronvault.infrastructure.database import engine as engine_module
    engine_module._engine = None
    engine_module._session_factory = None

    from neuronvault.main import create_app
    app = create_app()

    async with app.router.lifespan_context(app):
        yield app


@pytest_asyncio.fixture(scope="session")
async def async_client(test_app):
    """Async HTTP test client for integration tests."""
    async with AsyncClient(
        transport=ASGITransport(app=test_app),
        base_url="http://testserver",
    ) as client:
        yield client


@pytest_asyncio.fixture(autouse=True, loop_scope="session")
async def drain_background_workers(request):
    """Keep app-scoped background workers from leaking work across tests."""
    yield

    if "test_app" in request.fixturenames:
        app = request.getfixturevalue("test_app")
        await app.state.container.indexing_worker.wait_until_idle(timeout=5.0)
        await app.state.container.semantic_worker.wait_until_idle(timeout=5.0)


# ── Database session ──────────────────────────────────────────────────────────


@pytest_asyncio.fixture
async def db_session(test_app):
    """Provide a per-test AsyncSession.

    Does NOT rollback automatically — integration tests use a shared DB.
    Use this for setup/teardown in fixtures that need direct DB access.
    """
    from neuronvault.infrastructure.database.engine import get_session
    async with get_session() as session:
        yield session

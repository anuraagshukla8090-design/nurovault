"""
NeuronVault — Configuration Management
=======================================
Single source of truth for all application configuration.

Design decisions:
- Pydantic Settings: type-safe, env-var-driven, IDE-completable.
- Nested model groups: each concern (DB, queue, observability) is a
  self-contained Settings model. Adding a new concern = new model.
- Singleton via lru_cache: config is read once at startup, shared everywhere.
  Never import raw `os.environ` outside this module.
- Environment-aware defaults: development favors console logs + SQLite;
  production silently switches to JSON logs + larger pools.
"""

from __future__ import annotations

import json
from enum import StrEnum
from functools import lru_cache
from pathlib import Path
from typing import Annotated

from pydantic import Field, field_validator, model_validator
from pydantic_settings import BaseSettings, SettingsConfigDict


# ── Enumerations ──────────────────────────────────────────────────────────────


class Environment(StrEnum):
    DEVELOPMENT = "development"
    STAGING = "staging"
    PRODUCTION = "production"


class LogLevel(StrEnum):
    DEBUG = "DEBUG"
    INFO = "INFO"
    WARNING = "WARNING"
    ERROR = "ERROR"
    CRITICAL = "CRITICAL"


class LogFormat(StrEnum):
    CONSOLE = "console"  # Human-readable coloured output
    JSON = "json"        # Machine-readable structured output


class QueueBackend(StrEnum):
    MEMORY = "memory"
    REDIS = "redis"


class VectorStoreBackend(StrEnum):
    MEMORY = "memory"      # In-process, ephemeral (tests and no-ML dev)
    CHROMADB = "chromadb"  # Persistent local store (default for production)
    QDRANT = "qdrant"      # Remote/managed vector DB (Phase 3)


class EmbeddingProvider(StrEnum):
    """Selects the embedding backend wired by the DI container.

    - MOCK: deterministic hash-based pseudo-vectors; no ML dependency.
      Use in tests and early development.
    - SENTENCE_TRANSFORMERS: local model via sentence-transformers library.
      Requires ``pip install neuronvault[embeddings]``.
    - OPENAI: OpenAI text-embedding-* models via HTTPS API.
      Requires OPENAI_API_KEY in environment.
    """

    MOCK = "mock"
    SENTENCE_TRANSFORMERS = "sentence_transformers"
    OPENAI = "openai"


class LLMProvider(StrEnum):
    """Selects the optional LLM refinement backend.

    - NONE:   LLM refinement disabled (default). Zero overhead.
    - OLLAMA: Local Ollama HTTP API (local-first, recommended).
    - OPENAI: OpenAI /v1/chat/completions or any compatible endpoint.
    """

    NONE   = "none"
    OLLAMA = "ollama"
    OPENAI = "openai"


# ── Sub-configuration models ──────────────────────────────────────────────────


class DatabaseSettings(BaseSettings):
    """Async database configuration.

    All DB access flows through a single async engine.  Swapping SQLite for
    PostgreSQL is a one-line change in DATABASE_URL — nothing else changes.
    """

    model_config = SettingsConfigDict(env_prefix="DATABASE_", extra="ignore")

    url: str = "sqlite+aiosqlite:///./data/neuronvault.db"
    echo: bool = False
    pool_size: int = 5
    max_overflow: int = 10
    pool_pre_ping: bool = True  # Detect stale connections automatically

    @property
    def is_sqlite(self) -> bool:
        return self.url.startswith("sqlite")

    @property
    def is_postgres(self) -> bool:
        return self.url.startswith("postgresql")


class QueueSettings(BaseSettings):
    """Task queue configuration.

    Abstraction allows swapping in-memory queue for Redis without any
    application-layer changes.
    """

    model_config = SettingsConfigDict(env_prefix="QUEUE_", extra="ignore")

    backend: QueueBackend = QueueBackend.MEMORY
    max_size: int = 1000
    redis_url: str = "redis://localhost:6379/0"


class VectorStoreSettings(BaseSettings):
    """Vector store configuration.

    ``backend`` selects the concrete IVectorStore implementation that the
    container wires at startup.  ``persist_path`` is the root directory for
    any locally-persisted vector index (ChromaDB, etc.).
    """

    model_config = SettingsConfigDict(env_prefix="VECTOR_STORE_", extra="ignore")

    backend: VectorStoreBackend = VectorStoreBackend.MEMORY
    persist_path: Path = Path("./data/vectorstore")
    qdrant_url: str = "http://localhost:6333"

    @field_validator("persist_path", mode="before")
    @classmethod
    def resolve_persist_path(cls, v: str | Path) -> Path:
        return Path(v).resolve()


class EmbeddingSettings(BaseSettings):
    """Embedding provider configuration.

    All env vars use the ``EMBEDDING_`` prefix, e.g. ``EMBEDDING_PROVIDER``.
    The ``provider`` value selects the concrete IEmbeddingProvider wired by the
    container; all other fields are provider-specific and ignored when the
    provider does not use them.
    """

    model_config = SettingsConfigDict(env_prefix="EMBEDDING_", extra="ignore")

    provider: EmbeddingProvider = EmbeddingProvider.MOCK
    model_name: str = "all-MiniLM-L6-v2"
    # Number of texts embedded in a single model forward-pass.
    # Larger batches use more RAM but are faster on GPU.
    batch_size: int = 32
    # Inference device: "cpu" | "cuda" | "cuda:0" | "mps" (Apple Silicon)
    device: str = "cpu"
    # Optional local directory for caching downloaded model weights.
    # Defaults to the HuggingFace hub cache (~/.cache/huggingface).
    cache_dir: Path | None = None

    @field_validator("cache_dir", mode="before")
    @classmethod
    def resolve_cache_dir(cls, v: str | Path | None) -> Path | None:
        if v is None:
            return None
        return Path(v).resolve()


class ObservabilitySettings(BaseSettings):
    """Observability flags — metrics, tracing, telemetry."""

    model_config = SettingsConfigDict(env_prefix="", extra="ignore")

    metrics_enabled: bool = True
    tracing_enabled: bool = True
    telemetry_enabled: bool = True


class FilesystemSettings(BaseSettings):
    """Filesystem safety configuration."""

    model_config = SettingsConfigDict(env_prefix="FS_", extra="ignore")

    trash_dir: Path = Path("./data/trash")
    safe_mode: bool = True       # Require approval for destructive ops
    max_file_size_mb: int = 500

    @field_validator("trash_dir", mode="before")
    @classmethod
    def resolve_trash_dir(cls, v: str | Path) -> Path:
        return Path(v).resolve()


class LLMSettings(BaseSettings):
    """Optional LLM refinement layer configuration.

    All env vars use the ``LLM_`` prefix.

    When ``provider=none`` (default), zero network calls are made and all
    deterministic pipelines behave identically to pre-Phase-6 behaviour.
    """

    model_config = SettingsConfigDict(env_prefix="LLM_", extra="ignore")

    provider: LLMProvider = LLMProvider.NONE

    # Ollama settings
    ollama_base_url: str = "http://localhost:11434"
    ollama_model: str    = "llama3.2:3b"

    # OpenAI / OpenAI-compatible settings
    openai_api_key:  str = ""
    openai_base_url: str = "https://api.openai.com/v1"
    openai_model:    str = "gpt-4o-mini"

    # Shared constraints
    request_timeout_seconds: float = 10.0
    max_tokens: int = 300
    temperature: float = 0.2  # Low temperature for deterministic-ish outputs

    @property
    def enabled(self) -> bool:
        return self.provider != LLMProvider.NONE


class APISettings(BaseSettings):
    """API-layer configuration."""

    model_config = SettingsConfigDict(env_prefix="", extra="ignore")

    api_v1_prefix: str = "/api/v1"
    cors_origins: list[str] = ["http://localhost:3000", "http://localhost:5173"]
    cors_allow_credentials: bool = True

    @field_validator("cors_origins", mode="before")
    @classmethod
    def parse_cors_origins(cls, v: str | list[str]) -> list[str]:
        if isinstance(v, str):
            return json.loads(v)
        return v


# ── Root settings ─────────────────────────────────────────────────────────────


class Settings(BaseSettings):
    """Root application configuration.

    Composed from domain-scoped sub-settings.  Each sub-settings model reads
    its own env-prefix so settings stay isolated and non-colliding.

    Usage:
        from neuronvault.core.config import get_settings
        settings = get_settings()
        print(settings.app_name, settings.database.url)
    """

    model_config = SettingsConfigDict(
        env_file=".env",
        env_file_encoding="utf-8",
        case_sensitive=False,
        extra="ignore",
    )

    # ── Application identity ──────────────────────────────────────────────────
    app_name: str = "NeuronVault"
    app_version: str = "0.1.0"
    app_env: Environment = Environment.DEVELOPMENT
    app_debug: bool = True
    app_host: str = "127.0.0.1"
    app_port: Annotated[int, Field(ge=1, le=65535)] = 8000
    app_workers: Annotated[int, Field(ge=1)] = 1
    app_log_level: LogLevel = LogLevel.DEBUG
    app_log_format: LogFormat = LogFormat.CONSOLE

    # ── Nested settings (composed, not inherited) ─────────────────────────────
    database: DatabaseSettings = Field(default_factory=DatabaseSettings)
    queue: QueueSettings = Field(default_factory=QueueSettings)
    vector_store: VectorStoreSettings = Field(default_factory=VectorStoreSettings)
    embedding: EmbeddingSettings = Field(default_factory=EmbeddingSettings)
    observability: ObservabilitySettings = Field(default_factory=ObservabilitySettings)
    filesystem: FilesystemSettings = Field(default_factory=FilesystemSettings)
    api: APISettings = Field(default_factory=APISettings)
    llm: LLMSettings = Field(default_factory=LLMSettings)

    # ── Derived properties ────────────────────────────────────────────────────

    @property
    def is_development(self) -> bool:
        return self.app_env == Environment.DEVELOPMENT

    @property
    def is_production(self) -> bool:
        return self.app_env == Environment.PRODUCTION

    @property
    def effective_log_format(self) -> LogFormat:
        """Production always uses JSON regardless of explicit setting."""
        if self.is_production:
            return LogFormat.JSON
        return self.app_log_format

    @model_validator(mode="after")
    def _validate_production_constraints(self) -> "Settings":
        """Enforce production safety rules at startup."""
        if self.is_production:
            if self.app_debug:
                raise ValueError("DEBUG mode must be disabled in production.")
            if self.database.is_sqlite:
                raise ValueError(
                    "SQLite is not supported in production. "
                    "Set DATABASE_URL to a PostgreSQL connection string."
                )
        return self

    def ensure_data_dirs(self) -> None:
        """Create required runtime data directories if absent."""
        dirs = [
            Path("./data"),
            Path("./data/logs"),
            Path("./data/cache"),
            self.filesystem.trash_dir,
            self.vector_store.persist_path,
        ]
        for d in dirs:
            d.mkdir(parents=True, exist_ok=True)


@lru_cache(maxsize=1)
def get_settings() -> Settings:
    """Return the singleton Settings instance.

    Cached after first call — safe to call from anywhere without performance
    concerns.  In tests, call `get_settings.cache_clear()` before overriding.
    """
    return Settings()

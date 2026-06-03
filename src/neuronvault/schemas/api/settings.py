"""
NeuronVault — Settings API Schemas
====================================
Pydantic v2 schemas for the settings REST API.

Only exposes the subset of Settings that are safe and meaningful for
a non-technical user to change at runtime. Internal infrastructure
settings (pool_size, DB URL, host/port) are read-only.
"""

from __future__ import annotations

from typing import Literal

from pydantic import BaseModel, ConfigDict, Field


# ── LLM provider enum mirror ──────────────────────────────────────────────────

LLMProviderLiteral = Literal["none", "ollama", "openai"]
EmbeddingProviderLiteral = Literal["mock", "sentence_transformers", "openai"]


# ── Current settings snapshot ─────────────────────────────────────────────────


class LLMSettingsSnapshot(BaseModel):
    """Read-safe LLM settings (API key redacted)."""
    model_config = ConfigDict(from_attributes=True)

    provider: LLMProviderLiteral
    ollama_base_url: str
    ollama_model: str
    openai_base_url: str
    openai_model: str
    request_timeout_seconds: float
    max_tokens: int
    temperature: float
    has_openai_key: bool  # True if openai_api_key is non-empty (key itself never returned)


class DiagnosticsSnapshot(BaseModel):
    """System diagnostics for the Settings > Diagnostics tab."""
    app_version: str
    app_env: str
    python_version: str
    db_url_display: str          # Sanitised — never includes credentials
    data_dir: str
    log_format: str
    embedding_provider: str
    llm_provider: str


class SettingsResponse(BaseModel):
    """GET /api/v1/settings response."""
    llm: LLMSettingsSnapshot
    diagnostics: DiagnosticsSnapshot


# ── Patch request ─────────────────────────────────────────────────────────────


class LLMSettingsPatch(BaseModel):
    """PATCH /api/v1/settings/llm — fields are all optional."""
    provider: LLMProviderLiteral | None = None
    ollama_base_url: str | None = None
    ollama_model: str | None = None
    openai_api_key: str | None = None     # Write-only; never returned
    openai_base_url: str | None = None
    openai_model: str | None = None
    request_timeout_seconds: float | None = Field(default=None, ge=1.0, le=120.0)
    max_tokens: int | None = Field(default=None, ge=50, le=4096)
    temperature: float | None = Field(default=None, ge=0.0, le=2.0)


class SettingsPatchRequest(BaseModel):
    """PATCH /api/v1/settings request body."""
    llm: LLMSettingsPatch | None = None


class SettingsPatchResponse(BaseModel):
    """PATCH /api/v1/settings response — echoes updated values."""
    ok: bool = True
    updated_fields: list[str]
    settings: SettingsResponse


# ── Connection test ───────────────────────────────────────────────────────────


class ConnectionTestRequest(BaseModel):
    """POST /api/v1/settings/test-llm request."""
    provider: LLMProviderLiteral
    ollama_base_url: str | None = None
    ollama_model: str | None = None
    openai_api_key: str | None = None
    openai_base_url: str | None = None
    openai_model: str | None = None


class ConnectionTestResponse(BaseModel):
    """POST /api/v1/settings/test-llm response."""
    ok: bool
    provider: LLMProviderLiteral
    latency_ms: float | None = None
    error: str | None = None
    model_info: str | None = None

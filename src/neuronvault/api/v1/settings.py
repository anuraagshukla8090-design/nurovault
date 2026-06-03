"""
NeuronVault — Settings REST API
=================================
Exposes a safe, non-technical subset of application settings for runtime
configuration from the desktop Settings UI.

All LLM provider settings are persisted in-memory for the current process
lifetime (the Tauri sidecar restarts on app relaunch, which re-reads from env).
A future phase will persist changes to a user settings file.

Design:
  - GET  /settings          → current snapshot (API key redacted)
  - PATCH /settings         → update LLM settings
  - POST  /settings/test-llm → test LLM connectivity
"""

from __future__ import annotations

import sys
import time
from typing import Annotated

from fastapi import APIRouter, HTTPException, Request, status

from neuronvault.core.config import get_settings, LLMProvider
from neuronvault.core.logging import get_logger
from neuronvault.schemas.api.settings import (
    ConnectionTestRequest,
    ConnectionTestResponse,
    DiagnosticsSnapshot,
    LLMSettingsPatch,
    LLMSettingsSnapshot,
    SettingsPatchRequest,
    SettingsPatchResponse,
    SettingsResponse,
)

logger = get_logger(__name__)

router = APIRouter(prefix="/settings", tags=["Settings"])


# ── Helpers ───────────────────────────────────────────────────────────────────


def _build_settings_response() -> SettingsResponse:
    """Build a settings response from the current singleton settings."""
    s = get_settings()
    import os
    data_dir = os.environ.get("NEURONVAULT_DATA_DIR", str(s.database.url))

    # Sanitise DB URL for display — strip credentials and aiosqlite prefix
    db_display = s.database.url
    if "://" in db_display:
        db_display = db_display.split("///", 1)[-1]

    return SettingsResponse(
        llm=LLMSettingsSnapshot(
            provider=s.llm.provider.value,
            ollama_base_url=s.llm.ollama_base_url,
            ollama_model=s.llm.ollama_model,
            openai_base_url=s.llm.openai_base_url,
            openai_model=s.llm.openai_model,
            request_timeout_seconds=s.llm.request_timeout_seconds,
            max_tokens=s.llm.max_tokens,
            temperature=s.llm.temperature,
            has_openai_key=bool(s.llm.openai_api_key),
        ),
        diagnostics=DiagnosticsSnapshot(
            app_version=s.app_version,
            app_env=s.app_env.value,
            python_version=sys.version.split()[0],
            db_url_display=db_display,
            data_dir=data_dir,
            log_format=s.app_log_format.value,
            embedding_provider=s.embedding.provider.value,
            llm_provider=s.llm.provider.value,
        ),
    )


# ── Routes ────────────────────────────────────────────────────────────────────


@router.get(
    "",
    response_model=SettingsResponse,
    summary="Get current application settings",
)
async def get_current_settings() -> SettingsResponse:
    """Return the safe, non-sensitive subset of current settings."""
    return _build_settings_response()


@router.patch(
    "",
    response_model=SettingsPatchResponse,
    summary="Update runtime settings",
)
async def patch_settings(body: SettingsPatchRequest) -> SettingsPatchResponse:
    """Update LLM provider and related settings at runtime.

    Changes take effect immediately for new requests.
    Settings are lost on server restart (persisted config file is a Phase 17 feature).
    """
    s = get_settings()
    updated: list[str] = []

    if body.llm:
        llm_patch: LLMSettingsPatch = body.llm

        if llm_patch.provider is not None:
            s.llm.provider = LLMProvider(llm_patch.provider)
            updated.append("llm.provider")

        if llm_patch.ollama_base_url is not None:
            s.llm.ollama_base_url = llm_patch.ollama_base_url
            updated.append("llm.ollama_base_url")

        if llm_patch.ollama_model is not None:
            s.llm.ollama_model = llm_patch.ollama_model
            updated.append("llm.ollama_model")

        if llm_patch.openai_api_key is not None:
            s.llm.openai_api_key = llm_patch.openai_api_key
            updated.append("llm.openai_api_key")  # redacted in response

        if llm_patch.openai_base_url is not None:
            s.llm.openai_base_url = llm_patch.openai_base_url
            updated.append("llm.openai_base_url")

        if llm_patch.openai_model is not None:
            s.llm.openai_model = llm_patch.openai_model
            updated.append("llm.openai_model")

        if llm_patch.request_timeout_seconds is not None:
            s.llm.request_timeout_seconds = llm_patch.request_timeout_seconds
            updated.append("llm.request_timeout_seconds")

        if llm_patch.max_tokens is not None:
            s.llm.max_tokens = llm_patch.max_tokens
            updated.append("llm.max_tokens")

        if llm_patch.temperature is not None:
            s.llm.temperature = llm_patch.temperature
            updated.append("llm.temperature")

    logger.info("settings.patched", fields=updated)

    return SettingsPatchResponse(
        ok=True,
        updated_fields=updated,
        settings=_build_settings_response(),
    )


@router.post(
    "/test-llm",
    response_model=ConnectionTestResponse,
    summary="Test LLM provider connectivity",
)
async def test_llm_connection(
    body: ConnectionTestRequest,
    request: Request,
) -> ConnectionTestResponse:
    """Test whether the specified LLM provider can be reached.

    Returns latency and model info on success, or an error message on failure.
    Never mutates settings — this is a pure read-only diagnostic.
    """
    provider = body.provider
    start = time.monotonic()

    try:
        if provider == "none":
            return ConnectionTestResponse(
                ok=True,
                provider="none",
                latency_ms=0.0,
                model_info="No LLM — deterministic mode active",
            )

        if provider == "ollama":
            import httpx
            base_url = (body.ollama_base_url or "http://localhost:11434").rstrip("/")
            model = body.ollama_model or "llama3.2:3b"
            async with httpx.AsyncClient(timeout=5.0) as client:
                resp = await client.get(f"{base_url}/api/tags")
            latency = (time.monotonic() - start) * 1000
            if resp.status_code == 200:
                models = [m.get("name") for m in resp.json().get("models", [])]
                return ConnectionTestResponse(
                    ok=True,
                    provider="ollama",
                    latency_ms=round(latency, 1),
                    model_info=f"Ollama reachable — {len(models)} model(s) available",
                )
            return ConnectionTestResponse(
                ok=False, provider="ollama", latency_ms=round(latency, 1),
                error=f"Ollama returned HTTP {resp.status_code}",
            )

        if provider == "openai":
            import httpx
            api_key = body.openai_api_key or ""
            base_url = (body.openai_base_url or "https://api.openai.com/v1").rstrip("/")
            if not api_key:
                return ConnectionTestResponse(ok=False, provider="openai", error="API key is required")
            async with httpx.AsyncClient(timeout=8.0) as client:
                resp = await client.get(
                    f"{base_url}/models",
                    headers={"Authorization": f"Bearer {api_key}"},
                )
            latency = (time.monotonic() - start) * 1000
            if resp.status_code == 200:
                return ConnectionTestResponse(
                    ok=True, provider="openai",
                    latency_ms=round(latency, 1),
                    model_info="OpenAI API reachable",
                )
            return ConnectionTestResponse(
                ok=False, provider="openai",
                error=f"OpenAI returned HTTP {resp.status_code}",
            )

    except Exception as exc:  # noqa: BLE001
        latency = (time.monotonic() - start) * 1000
        return ConnectionTestResponse(
            ok=False,
            provider=provider,
            latency_ms=round(latency, 1),
            error=str(exc)[:200],
        )

    return ConnectionTestResponse(ok=False, provider=provider, error="Unknown provider")

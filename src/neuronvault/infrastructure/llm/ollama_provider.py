"""
NeuronVault — Ollama LLM Provider
===================================
ILLMRefinementProvider backed by a local Ollama HTTP server.

Ollama API: POST /api/generate (non-streaming JSON response).
Model: configurable, default llama3.2:3b.

Failure contract:
- Any HTTP error, connection error, timeout, or JSON parse error → returns None.
- All errors logged at DEBUG level (never WARNING — LLM is optional).
- Never raises exceptions to callers.

Timeout:
- Uses httpx's built-in timeout (connect + read).
- Hard ceiling from LLMSettings.request_timeout_seconds.
"""

from __future__ import annotations

import json
import re

from neuronvault.core.logging import get_logger
from neuronvault.infrastructure.llm.prompt_builder import PromptBuilder

logger = get_logger(__name__)

# Regex to extract JSON from a response that may have surrounding text
_RE_JSON = re.compile(r'\{[^{}]*\}', re.DOTALL)


def _extract_json_field(text: str, field: str) -> str | None:
    """Extract a single string field from a JSON-ish response string."""
    # Try clean JSON parse first
    try:
        data = json.loads(text.strip())
        if isinstance(data, dict) and field in data:
            value = data[field]
            return str(value).strip() if value else None
    except (json.JSONDecodeError, ValueError):
        pass

    # Fallback: regex scan for any JSON object in the response
    for m in _RE_JSON.finditer(text):
        try:
            data = json.loads(m.group())
            if isinstance(data, dict) and field in data:
                value = data[field]
                return str(value).strip() if value else None
        except (json.JSONDecodeError, ValueError):
            continue

    return None


class OllamaLLMProvider:
    """ILLMRefinementProvider backed by a local Ollama HTTP server.

    Requires httpx to be installed (``pip install neuronvault[llm]``).
    Falls back to None on all errors if httpx is unavailable.
    """

    def __init__(
        self,
        base_url: str = "http://localhost:11434",
        model: str = "llama3.2:3b",
        timeout_seconds: float = 10.0,
        max_tokens: int = 300,
        temperature: float = 0.2,
    ) -> None:
        self._base_url = base_url.rstrip("/")
        self._model = model
        self._timeout = timeout_seconds
        self._max_tokens = max_tokens
        self._temperature = temperature
        self._client = None  # Lazy-initialised

    @property
    def is_enabled(self) -> bool:
        return True

    def _get_client(self):
        """Lazy-init httpx.AsyncClient. Returns None if httpx unavailable."""
        if self._client is not None:
            return self._client
        try:
            import httpx  # noqa: PLC0415
            self._client = httpx.AsyncClient(
                base_url=self._base_url,
                timeout=httpx.Timeout(self._timeout),
            )
            return self._client
        except ImportError:
            logger.debug("llm.ollama.httpx_unavailable", model=self._model)
            return None

    async def _generate(self, system: str, user: str) -> str | None:
        """Call Ollama /api/generate and return the raw response text."""
        client = self._get_client()
        if client is None:
            return None

        # Build the combined prompt (Ollama uses a single prompt field for non-chat models)
        prompt = f"[SYSTEM]\n{system}\n\n[USER]\n{user}"

        payload = {
            "model": self._model,
            "prompt": prompt,
            "stream": False,
            "options": {
                "temperature": self._temperature,
                "num_predict": self._max_tokens,
            },
        }

        try:
            response = await client.post("/api/generate", json=payload)
            response.raise_for_status()
            data = response.json()
            return data.get("response", "").strip() or None
        except Exception as exc:
            logger.debug(
                "llm.ollama.request_failed",
                model=self._model,
                error=str(exc)[:120],
            )
            return None

    async def refine_rename_reasoning(
        self,
        original_reasoning: str,
        candidate_name: str,
        file_name: str,
        neighbor_names: list[str],
        content_excerpt: str,
    ) -> str | None:
        system, user = PromptBuilder.rename_reasoning(
            candidate_name=candidate_name,
            file_name=file_name,
            neighbor_names=neighbor_names,
            content_excerpt=content_excerpt,
            original_reasoning=original_reasoning,
        )
        raw = await self._generate(system, user)
        if raw is None:
            return None
        result = _extract_json_field(raw, "reasoning")
        logger.debug(
            "llm.ollama.rename_reasoning",
            file=file_name, candidate=candidate_name,
            refined=bool(result),
        )
        return result

    async def refine_group_label(
        self,
        current_label: str,
        member_file_names: list[str],
        cohesion_score: float,
    ) -> str | None:
        system, user = PromptBuilder.group_label(
            current_label=current_label,
            member_file_names=member_file_names,
            cohesion_score=cohesion_score,
        )
        raw = await self._generate(system, user)
        if raw is None:
            return None
        result = _extract_json_field(raw, "label")
        logger.debug(
            "llm.ollama.group_label",
            original=current_label, refined=result,
        )
        return result

    async def refine_recommendation_reasoning(
        self,
        original_reasoning: str,
        recommendation_type: str,
        priority: str,
        affected_file_names: list[str],
    ) -> str | None:
        system, user = PromptBuilder.recommendation_reasoning(
            original_reasoning=original_reasoning,
            recommendation_type=recommendation_type,
            priority=priority,
            affected_file_names=affected_file_names,
        )
        raw = await self._generate(system, user)
        if raw is None:
            return None
        result = _extract_json_field(raw, "reasoning")
        logger.debug(
            "llm.ollama.rec_reasoning",
            type=recommendation_type, refined=bool(result),
        )
        return result

    async def generate_workspace_summary(
        self,
        health_tier: str,
        overall_score: float,
        group_count: int,
        duplicate_count: int,
        top_recommendation_titles: list[str],
        file_count: int,
        embedded_file_count: int,
    ) -> str | None:
        system, user = PromptBuilder.workspace_summary(
            health_tier=health_tier,
            overall_score=overall_score,
            group_count=group_count,
            duplicate_count=duplicate_count,
            top_recommendation_titles=top_recommendation_titles,
            file_count=file_count,
            embedded_file_count=embedded_file_count,
        )
        raw = await self._generate(system, user)
        if raw is None:
            return None
        result = _extract_json_field(raw, "summary")
        logger.debug(
            "llm.ollama.workspace_summary",
            tier=health_tier, generated=bool(result),
        )
        return result

    async def aclose(self) -> None:
        """Close the underlying httpx client. Call on app shutdown."""
        if self._client is not None:
            await self._client.aclose()
            self._client = None

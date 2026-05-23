"""
NeuronVault — OpenAI-Compatible LLM Provider
=============================================
ILLMRefinementProvider backed by any OpenAI /v1/chat/completions endpoint.

Compatible with:
- OpenAI API (gpt-4o-mini, gpt-4o, etc.)
- Groq (llama-3.1-8b-instant, etc.)
- Together AI
- LM Studio (local)
- Any other OpenAI-compatible API

Failure contract: identical to OllamaLLMProvider — all errors → None.
"""

from __future__ import annotations

import json
import re

from neuronvault.core.logging import get_logger
from neuronvault.infrastructure.llm.prompt_builder import PromptBuilder

logger = get_logger(__name__)

_RE_JSON = re.compile(r'\{[^{}]*\}', re.DOTALL)


def _extract_json_field(text: str, field: str) -> str | None:
    try:
        data = json.loads(text.strip())
        if isinstance(data, dict) and field in data:
            value = data[field]
            return str(value).strip() if value else None
    except (json.JSONDecodeError, ValueError):
        pass
    for m in _RE_JSON.finditer(text):
        try:
            data = json.loads(m.group())
            if isinstance(data, dict) and field in data:
                value = data[field]
                return str(value).strip() if value else None
        except (json.JSONDecodeError, ValueError):
            continue
    return None


class OpenAICompatibleLLMProvider:
    """ILLMRefinementProvider backed by an OpenAI-compatible chat completions API."""

    def __init__(
        self,
        api_key: str,
        model: str = "gpt-4o-mini",
        base_url: str = "https://api.openai.com/v1",
        timeout_seconds: float = 10.0,
        max_tokens: int = 300,
        temperature: float = 0.2,
    ) -> None:
        self._api_key = api_key
        self._model = model
        self._base_url = base_url.rstrip("/")
        self._timeout = timeout_seconds
        self._max_tokens = max_tokens
        self._temperature = temperature
        self._client = None

    @property
    def is_enabled(self) -> bool:
        return bool(self._api_key)

    def _get_client(self):
        if self._client is not None:
            return self._client
        try:
            import httpx
            self._client = httpx.AsyncClient(
                base_url=self._base_url,
                headers={
                    "Authorization": f"Bearer {self._api_key}",
                    "Content-Type": "application/json",
                },
                timeout=httpx.Timeout(self._timeout),
            )
            return self._client
        except ImportError:
            logger.debug("llm.openai.httpx_unavailable")
            return None

    async def _chat(self, system: str, user: str) -> str | None:
        client = self._get_client()
        if client is None or not self._api_key:
            return None

        payload = {
            "model": self._model,
            "messages": [
                {"role": "system", "content": system},
                {"role": "user", "content": user},
            ],
            "max_tokens": self._max_tokens,
            "temperature": self._temperature,
        }

        try:
            response = await client.post("/chat/completions", json=payload)
            response.raise_for_status()
            data = response.json()
            content = (
                data.get("choices", [{}])[0]
                .get("message", {})
                .get("content", "")
                .strip()
            )
            return content or None
        except Exception as exc:
            logger.debug(
                "llm.openai.request_failed",
                model=self._model, error=str(exc)[:120],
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
            candidate_name=candidate_name, file_name=file_name,
            neighbor_names=neighbor_names, content_excerpt=content_excerpt,
            original_reasoning=original_reasoning,
        )
        raw = await self._chat(system, user)
        return _extract_json_field(raw, "reasoning") if raw else None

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
        raw = await self._chat(system, user)
        return _extract_json_field(raw, "label") if raw else None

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
        raw = await self._chat(system, user)
        return _extract_json_field(raw, "reasoning") if raw else None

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
            health_tier=health_tier, overall_score=overall_score,
            group_count=group_count, duplicate_count=duplicate_count,
            top_recommendation_titles=top_recommendation_titles,
            file_count=file_count, embedded_file_count=embedded_file_count,
        )
        raw = await self._chat(system, user)
        return _extract_json_field(raw, "summary") if raw else None

    async def aclose(self) -> None:
        if self._client is not None:
            await self._client.aclose()
            self._client = None

"""
Tests for the LLM provider infrastructure layer.

Tests:
- NullLLMProvider: is_enabled=False, all methods return None
- PromptBuilder: produces expected prompt structure for each refinement type
- _extract_json_field: correct extraction from clean JSON and messy text
"""

from __future__ import annotations

import pytest

from neuronvault.infrastructure.llm.null_provider import NullLLMProvider
from neuronvault.infrastructure.llm.prompt_builder import PromptBuilder
from neuronvault.infrastructure.llm.ollama_provider import _extract_json_field


# ── NullLLMProvider ───────────────────────────────────────────────────────────


class TestNullLLMProvider:
    def setup_method(self):
        self.provider = NullLLMProvider()

    def test_is_enabled_false(self):
        assert self.provider.is_enabled is False

    @pytest.mark.asyncio
    async def test_refine_rename_reasoning_returns_none(self):
        result = await self.provider.refine_rename_reasoning(
            original_reasoning="Some reasoning",
            candidate_name="auth_service",
            file_name="authSvc.py",
            neighbor_names=["auth_handler.py"],
            content_excerpt="JWT token validation logic",
        )
        assert result is None

    @pytest.mark.asyncio
    async def test_refine_group_label_returns_none(self):
        result = await self.provider.refine_group_label(
            current_label="auth",
            member_file_names=["auth_service.py", "auth_handler.py", "auth_middleware.py"],
            cohesion_score=0.82,
        )
        assert result is None

    @pytest.mark.asyncio
    async def test_refine_recommendation_reasoning_returns_none(self):
        result = await self.provider.refine_recommendation_reasoning(
            original_reasoning="Found 2 files with high similarity.",
            recommendation_type="review_duplicate",
            priority="critical",
            affected_file_names=["auth_service.py", "auth_service_copy.py"],
        )
        assert result is None

    @pytest.mark.asyncio
    async def test_generate_workspace_summary_returns_none(self):
        result = await self.provider.generate_workspace_summary(
            health_tier="good",
            overall_score=0.73,
            group_count=4,
            duplicate_count=1,
            top_recommendation_titles=["Review duplicates"],
            file_count=52,
            embedded_file_count=48,
        )
        assert result is None


# ── PromptBuilder ─────────────────────────────────────────────────────────────


class TestPromptBuilder:
    def test_rename_reasoning_returns_tuple(self):
        system, user = PromptBuilder.rename_reasoning(
            candidate_name="auth_service",
            file_name="authSvc.py",
            neighbor_names=["auth_handler.py", "token_store.py"],
            content_excerpt="Validates JWT tokens.",
            original_reasoning="Noun phrase found in content.",
        )
        assert isinstance(system, str) and len(system) > 0
        assert isinstance(user, str) and len(user) > 0
        assert "auth_service" in user
        assert "authSvc.py" in user
        assert "auth_handler.py" in user
        assert '{"reasoning"' in system

    def test_rename_reasoning_truncates_excerpt(self):
        long_excerpt = "a" * 500
        _, user = PromptBuilder.rename_reasoning(
            candidate_name="x",
            file_name="x.py",
            neighbor_names=[],
            content_excerpt=long_excerpt,
            original_reasoning="r",
        )
        # Excerpt is capped at 200 chars
        assert "a" * 201 not in user

    def test_group_label_includes_file_names(self):
        system, user = PromptBuilder.group_label(
            current_label="auth",
            member_file_names=["auth_service.py", "auth_handler.py", "jwt_utils.py"],
            cohesion_score=0.78,
        )
        assert "auth_service.py" in user
        assert "78" in user  # cohesion percentage
        assert '{"label"' in system

    def test_recommendation_reasoning_caps_files(self):
        many_files = [f"file_{i}.py" for i in range(20)]
        _, user = PromptBuilder.recommendation_reasoning(
            original_reasoning="Found issues.",
            recommendation_type="review_duplicate",
            priority="critical",
            affected_file_names=many_files,
        )
        # Only first 8 shown, plus (+12 more)
        assert "+12 more" in user

    def test_workspace_summary_includes_all_fields(self):
        system, user = PromptBuilder.workspace_summary(
            health_tier="fair",
            overall_score=0.58,
            group_count=6,
            duplicate_count=2,
            top_recommendation_titles=["Review duplicates", "Fix naming"],
            file_count=80,
            embedded_file_count=72,
        )
        assert "fair" in user
        assert "58" in user  # overall score %
        assert "6" in user   # group count
        assert "2" in user   # dup count
        assert '{"summary"' in system


# ── JSON field extraction ──────────────────────────────────────────────────────


class TestExtractJsonField:
    def test_clean_json(self):
        text = '{"reasoning": "This file should be renamed."}'
        result = _extract_json_field(text, "reasoning")
        assert result == "This file should be renamed."

    def test_json_embedded_in_text(self):
        text = 'Here is my response: {"label": "Authentication Layer"} and some trailing text.'
        result = _extract_json_field(text, "label")
        assert result == "Authentication Layer"

    def test_wrong_field_returns_none(self):
        text = '{"reasoning": "some text"}'
        result = _extract_json_field(text, "label")
        assert result is None

    def test_no_json_returns_none(self):
        result = _extract_json_field("plain text response with no JSON", "reasoning")
        assert result is None

    def test_empty_string_returns_none(self):
        result = _extract_json_field("", "reasoning")
        assert result is None

    def test_empty_value_returns_none(self):
        result = _extract_json_field('{"reasoning": ""}', "reasoning")
        assert result is None

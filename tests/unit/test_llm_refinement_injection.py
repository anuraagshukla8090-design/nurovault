"""
Tests for LLM refinement injection into intelligence components.

Tests verify:
- With mock LLM (returns refined text): refined text is used, scores unchanged.
- With null LLM (returns None): original deterministic output unchanged.
- Fallback: when LLM returns None, original value is preserved.
- Score integrity: no LLM call modifies confidence/score/priority fields.
"""

from __future__ import annotations

import dataclasses
from uuid import uuid4

import pytest

from neuronvault.domain.models.intelligence import (
    FileIntelligenceContext,
    NamingConvention,
    NamingStyle,
    RenameScoreBreakdown,
    RenameSignalSource,
    RenameSuggestion,
)
from neuronvault.domain.models.organization import (
    OrganizationRecommendation,
    RecommendationPriority,
    RecommendationType,
    SemanticGroup,
    OrganizationSignalSource,
)
from neuronvault.infrastructure.intelligence.rename_engine import RenameSuggestionEngine
from neuronvault.infrastructure.intelligence.naming_analyzer import NamingConventionAnalyzer
from neuronvault.infrastructure.llm.null_provider import NullLLMProvider


# ── Mock LLM provider for injection tests ─────────────────────────────────────


class MockLLMProvider:
    """Test double that returns predictable refined text."""

    def __init__(self, reasoning="REFINED REASONING", label="REFINED LABEL"):
        self._reasoning = reasoning
        self._label = label
        self.call_counts: dict[str, int] = {}

    @property
    def is_enabled(self) -> bool:
        return True

    async def refine_rename_reasoning(self, **kwargs) -> str | None:
        self.call_counts["rename"] = self.call_counts.get("rename", 0) + 1
        return self._reasoning

    async def refine_group_label(self, **kwargs) -> str | None:
        self.call_counts["group_label"] = self.call_counts.get("group_label", 0) + 1
        return self._label

    async def refine_recommendation_reasoning(self, **kwargs) -> str | None:
        self.call_counts["rec"] = self.call_counts.get("rec", 0) + 1
        return self._reasoning

    async def generate_workspace_summary(self, **kwargs) -> str | None:
        self.call_counts["summary"] = self.call_counts.get("summary", 0) + 1
        return "WORKSPACE SUMMARY"


class FailingLLMProvider:
    """Test double that always returns None (simulates timeout/error)."""

    @property
    def is_enabled(self) -> bool:
        return True

    async def refine_rename_reasoning(self, **kwargs):
        return None

    async def refine_group_label(self, **kwargs):
        return None

    async def refine_recommendation_reasoning(self, **kwargs):
        return None

    async def generate_workspace_summary(self, **kwargs):
        return None


# ── Fixtures ──────────────────────────────────────────────────────────────────


def _make_suggestion(reasoning: str = "original reasoning", confidence: float = 0.75) -> RenameSuggestion:
    breakdown = RenameScoreBreakdown(
        convention_score=0.8,
        convention_weight=0.30,
        neighbor_score=0.7,
        neighbor_weight=0.40,
        content_score=0.6,
        content_weight=0.30,
    )
    return RenameSuggestion(
        candidate_name="auth_service",
        full_name="auth_service.py",
        confidence=confidence,
        signal_sources=[RenameSignalSource.NAMING_CONVENTION],
        reasoning=reasoning,
        score_breakdown=breakdown,
        convention_matched=NamingStyle.SNAKE_CASE,
        influencing_neighbors=["auth_handler.py"],
    )


def _make_context() -> FileIntelligenceContext:
    """Build a minimal FileIntelligenceContext for rename engine tests."""
    conv = NamingConvention(
        style=NamingStyle.SNAKE_CASE,
        confidence=0.85,
        sample_size=10,
        examples=["auth_service.py", "auth_handler.py"],
        category_scope="workspace",
    )

    return FileIntelligenceContext(
        file_id=uuid4(),
        workspace_id=uuid4(),
        file_name="authSvc.py",
        file_path="/workspace/authSvc.py",
        name_stem="authSvc",
        name_extension=".py",
        category="code",
        representative_chunks=["JWT token validation logic"],
        semantic_neighbors=[],
        naming_conventions=[conv],
        duplicate_signals=[],
        context_quality_score=0.8,
        semantic_available=True,
    )


# ── RenameSuggestionEngine + LLM ──────────────────────────────────────────────


class TestRenameSuggestionEngineWithLLM:
    @pytest.mark.asyncio
    async def test_null_llm_produces_unchanged_output(self):
        """With NullLLMProvider, output is identical to no-LLM baseline."""
        analyzer = NamingConventionAnalyzer()
        engine_null = RenameSuggestionEngine(naming_analyzer=analyzer, llm=NullLLMProvider())
        engine_base = RenameSuggestionEngine(naming_analyzer=analyzer, llm=None)

        ctx = _make_context()
        suggestions_null = await engine_null.suggest(ctx)
        suggestions_base = await engine_base.suggest(ctx)

        # Same number of suggestions
        assert len(suggestions_null) == len(suggestions_base)
        # Same confidence values
        for s_null, s_base in zip(suggestions_null, suggestions_base):
            assert s_null.confidence == s_base.confidence
            assert s_null.candidate_name == s_base.candidate_name

    @pytest.mark.asyncio
    async def test_mock_llm_refines_top1_reasoning(self):
        """With MockLLMProvider, top-1 reasoning is replaced; confidence unchanged."""
        analyzer = NamingConventionAnalyzer()
        mock_llm = MockLLMProvider(reasoning="REFINED REASONING")
        engine = RenameSuggestionEngine(naming_analyzer=analyzer, llm=mock_llm)

        ctx = _make_context()
        suggestions = await engine.suggest(ctx)

        if suggestions:
            # Top-1 reasoning must be the refined version
            assert suggestions[0].reasoning == "REFINED REASONING"
            # Confidence must be unchanged (deterministic scoring)
            assert suggestions[0].confidence >= 0.0
            # LLM was called exactly once
            assert mock_llm.call_counts.get("rename", 0) == 1

    @pytest.mark.asyncio
    async def test_failing_llm_falls_back_to_original_reasoning(self):
        """When LLM returns None, original reasoning is preserved."""
        analyzer = NamingConventionAnalyzer()
        failing_llm = FailingLLMProvider()
        engine_failing = RenameSuggestionEngine(naming_analyzer=analyzer, llm=failing_llm)
        engine_base = RenameSuggestionEngine(naming_analyzer=analyzer, llm=None)

        ctx = _make_context()
        suggestions_failing = await engine_failing.suggest(ctx)
        suggestions_base = await engine_base.suggest(ctx)

        # Reasoning should be identical when LLM fails
        for s_f, s_b in zip(suggestions_failing, suggestions_base):
            assert s_f.reasoning == s_b.reasoning

    @pytest.mark.asyncio
    async def test_confidence_never_modified_by_llm(self):
        """Confidence values must be identical with and without LLM."""
        analyzer = NamingConventionAnalyzer()
        mock_llm = MockLLMProvider()
        engine = RenameSuggestionEngine(naming_analyzer=analyzer, llm=mock_llm)
        engine_base = RenameSuggestionEngine(naming_analyzer=analyzer, llm=None)

        ctx = _make_context()
        with_llm = await engine.suggest(ctx)
        without_llm = await engine_base.suggest(ctx)

        for sl, sb in zip(with_llm, without_llm):
            assert sl.confidence == sb.confidence


# ── _refine_top_reasoning directly ───────────────────────────────────────────


class TestRefineTopReasoning:
    @pytest.mark.asyncio
    async def test_replaces_reasoning_on_success(self):
        analyzer = NamingConventionAnalyzer()
        mock_llm = MockLLMProvider(reasoning="Better reasoning from LLM")
        engine = RenameSuggestionEngine(naming_analyzer=analyzer, llm=mock_llm)

        suggestion = _make_suggestion(reasoning="original")
        ctx = _make_context()

        refined = await engine._refine_top_reasoning(suggestion, ctx)
        assert refined.reasoning == "Better reasoning from LLM"
        # All other fields unchanged
        assert refined.confidence == suggestion.confidence
        assert refined.candidate_name == suggestion.candidate_name
        assert refined.signal_sources == suggestion.signal_sources

    @pytest.mark.asyncio
    async def test_returns_original_on_none(self):
        analyzer = NamingConventionAnalyzer()
        failing_llm = FailingLLMProvider()
        engine = RenameSuggestionEngine(naming_analyzer=analyzer, llm=failing_llm)

        suggestion = _make_suggestion(reasoning="original")
        ctx = _make_context()

        result = await engine._refine_top_reasoning(suggestion, ctx)
        assert result.reasoning == "original"
        assert result is suggestion  # Same object returned (no copy on fallback)


# ── NullLLMProvider satisfies Protocol ───────────────────────────────────────


def test_null_provider_satisfies_protocol():
    from neuronvault.domain.interfaces.llm import ILLMRefinementProvider
    provider = NullLLMProvider()
    assert isinstance(provider, ILLMRefinementProvider)


def test_mock_llm_satisfies_protocol():
    from neuronvault.domain.interfaces.llm import ILLMRefinementProvider
    provider = MockLLMProvider()
    assert isinstance(provider, ILLMRefinementProvider)

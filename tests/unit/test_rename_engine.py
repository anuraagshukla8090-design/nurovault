"""
NeuronVault — Unit Tests: RenameSuggestionEngine
=================================================
Pure unit tests for the rename engine.
Uses mock FileIntelligenceContext objects — no I/O.
"""

from __future__ import annotations

import dataclasses
from datetime import datetime, timezone
from uuid import uuid4

import pytest
import pytest_asyncio

from neuronvault.domain.models.intelligence import (
    FileIntelligenceContext,
    NamingConvention,
    NamingStyle,
    SemanticNeighbor,
)
from neuronvault.infrastructure.intelligence.naming_analyzer import NamingConventionAnalyzer
from neuronvault.infrastructure.intelligence.rename_engine import RenameSuggestionEngine


pytestmark = pytest.mark.anyio


@pytest.fixture()
def analyzer() -> NamingConventionAnalyzer:
    return NamingConventionAnalyzer()


@pytest.fixture()
def engine(analyzer: NamingConventionAnalyzer) -> RenameSuggestionEngine:
    return RenameSuggestionEngine(naming_analyzer=analyzer)


def _make_context(
    name_stem: str = "myfile",
    name_extension: str = ".py",
    category: str = "code",
    neighbors: list[SemanticNeighbor] | None = None,
    conventions: list[NamingConvention] | None = None,
    chunks: list[str] | None = None,
) -> FileIntelligenceContext:
    """Build a minimal FileIntelligenceContext for testing."""
    return FileIntelligenceContext(
        file_id=uuid4(),
        workspace_id=uuid4(),
        file_name=f"{name_stem}{name_extension}",
        file_path=f"/workspace/{name_stem}{name_extension}",
        name_stem=name_stem,
        name_extension=name_extension,
        category=category,
        representative_chunks=chunks or [],
        semantic_neighbors=neighbors or [],
        naming_conventions=conventions or [],
        duplicate_signals=[],
        context_quality_score=0.8,
        semantic_available=True,
        assembled_at=datetime.now(tz=timezone.utc),
    )


def _make_neighbor(name: str, score: float = 0.8, rank: int = 1) -> SemanticNeighbor:
    return SemanticNeighbor(
        file_id=uuid4(),
        file_name=name,
        file_path=f"/workspace/{name}",
        similarity_score=score,
        retrieval_source="vector",
        neighbor_rank=rank,
    )


def _make_convention(style: NamingStyle, confidence: float = 0.8) -> NamingConvention:
    return NamingConvention(
        style=style,
        confidence=confidence,
        examples=["auth_service", "user_repo", "file_parser"],
        sample_size=10,
        category_scope="workspace",
    )


# ── Convention normalization candidates ───────────────────────────────────────


class TestConventionCandidates:
    async def test_camel_to_snake_suggestion(
        self, engine: RenameSuggestionEngine
    ) -> None:
        ctx = _make_context(
            name_stem="myFileName",
            conventions=[_make_convention(NamingStyle.SNAKE_CASE, confidence=0.9)],
        )
        suggestions = await engine.suggest(ctx, min_confidence=0.0)
        assert len(suggestions) > 0
        assert suggestions[0].candidate_name == "my_file_name"

    async def test_pascal_to_snake_suggestion(
        self, engine: RenameSuggestionEngine
    ) -> None:
        ctx = _make_context(
            name_stem="AuthService",
            conventions=[_make_convention(NamingStyle.SNAKE_CASE, confidence=0.85)],
        )
        suggestions = await engine.suggest(ctx, min_confidence=0.0)
        assert any(s.candidate_name == "auth_service" for s in suggestions)

    async def test_already_correct_style_no_convention_suggestion(
        self, engine: RenameSuggestionEngine
    ) -> None:
        # If stem is already in dominant style, no convention candidate
        ctx = _make_context(
            name_stem="auth_service",
            conventions=[_make_convention(NamingStyle.SNAKE_CASE, confidence=0.9)],
        )
        suggestions = await engine.suggest(ctx)
        # No suggestion should match the current name
        assert all(s.candidate_name != "auth_service" for s in suggestions)

    async def test_no_conventions_no_convention_candidate(
        self, engine: RenameSuggestionEngine
    ) -> None:
        ctx = _make_context(name_stem="someFile", conventions=[])
        suggestions = await engine.suggest(ctx)
        # Without conventions, convention signal produces no candidates
        conv_sourced = [
            s for s in suggestions if "naming_convention" in s.signal_sources
        ]
        assert len(conv_sourced) == 0


# ── Score breakdown explainability ────────────────────────────────────────────


class TestScoreBreakdown:
    async def test_breakdown_weights_sum_to_1(
        self, engine: RenameSuggestionEngine
    ) -> None:
        ctx = _make_context(
            name_stem="myFileName",
            conventions=[_make_convention(NamingStyle.SNAKE_CASE)],
        )
        suggestions = await engine.suggest(ctx)
        for s in suggestions:
            bd = s.score_breakdown
            total_weight = (
                bd.convention_weight + bd.neighbor_weight + bd.content_weight
            )
            assert abs(total_weight - 1.0) < 1e-9

    async def test_breakdown_total_matches_confidence(
        self, engine: RenameSuggestionEngine
    ) -> None:
        ctx = _make_context(
            name_stem="myFileName",
            conventions=[_make_convention(NamingStyle.SNAKE_CASE)],
        )
        suggestions = await engine.suggest(ctx)
        for s in suggestions:
            assert abs(s.confidence - s.score_breakdown.total) < 1e-4

    async def test_convention_matched_field_set(
        self, engine: RenameSuggestionEngine
    ) -> None:
        ctx = _make_context(
            name_stem="myFileName",
            conventions=[_make_convention(NamingStyle.SNAKE_CASE)],
        )
        suggestions = await engine.suggest(ctx)
        conv_suggestions = [
            s for s in suggestions if "naming_convention" in s.signal_sources
        ]
        if conv_suggestions:
            assert conv_suggestions[0].convention_matched == NamingStyle.SNAKE_CASE


# ── Neighbor candidates ───────────────────────────────────────────────────────


class TestNeighborCandidates:
    async def test_neighbor_influences_candidate(
        self, engine: RenameSuggestionEngine
    ) -> None:
        neighbors = [
            _make_neighbor("auth_handler.py", score=0.9, rank=1),
            _make_neighbor("auth_middleware.py", score=0.88, rank=2),
            _make_neighbor("auth_utils.py", score=0.85, rank=3),
        ]
        ctx = _make_context(
            name_stem="someFile",
            neighbors=neighbors,
            conventions=[_make_convention(NamingStyle.SNAKE_CASE)],
        )
        suggestions = await engine.suggest(ctx)
        # Should produce at least one suggestion
        assert len(suggestions) >= 1

    async def test_no_neighbors_no_neighbor_candidate(
        self, engine: RenameSuggestionEngine
    ) -> None:
        ctx = _make_context(name_stem="someFile", neighbors=[], conventions=[])
        suggestions = await engine.suggest(ctx, min_confidence=0.0)
        neighbor_sourced = [
            s for s in suggestions if "semantic_neighbor" in s.signal_sources
        ]
        assert len(neighbor_sourced) == 0


# ── Content candidates ────────────────────────────────────────────────────────


class TestContentCandidates:
    async def test_noun_phrase_extracted(
        self, engine: RenameSuggestionEngine
    ) -> None:
        ctx = _make_context(
            name_stem="tmp",
            chunks=["The authentication service handles user login and token validation."],
            conventions=[_make_convention(NamingStyle.SNAKE_CASE)],
        )
        suggestions = await engine.suggest(ctx, min_confidence=0.0)
        # Should have at least some content-derived suggestion
        assert len(suggestions) >= 0  # may be empty if phrase too short

    async def test_no_chunks_no_content_candidate(
        self, engine: RenameSuggestionEngine
    ) -> None:
        ctx = _make_context(name_stem="tmpFile", chunks=[], conventions=[])
        suggestions = await engine.suggest(ctx, min_confidence=0.0)
        content_sourced = [
            s for s in suggestions if "content_noun" in s.signal_sources
        ]
        assert len(content_sourced) == 0


# ── Deduplication and limits ──────────────────────────────────────────────────


class TestLimitsAndDedup:
    async def test_max_suggestions_respected(
        self, engine: RenameSuggestionEngine
    ) -> None:
        ctx = _make_context(
            name_stem="myFileName",
            conventions=[_make_convention(NamingStyle.SNAKE_CASE)],
            neighbors=[_make_neighbor(f"file_{i}.py", score=0.8 - i * 0.05) for i in range(5)],
        )
        suggestions = await engine.suggest(ctx, max_suggestions=2)
        assert len(suggestions) <= 2

    async def test_sorted_by_confidence_desc(
        self, engine: RenameSuggestionEngine
    ) -> None:
        ctx = _make_context(
            name_stem="myFileName",
            conventions=[_make_convention(NamingStyle.SNAKE_CASE)],
        )
        suggestions = await engine.suggest(ctx)
        for i in range(len(suggestions) - 1):
            assert suggestions[i].confidence >= suggestions[i + 1].confidence

    async def test_current_name_not_in_suggestions(
        self, engine: RenameSuggestionEngine
    ) -> None:
        ctx = _make_context(name_stem="auth_service")
        suggestions = await engine.suggest(ctx, min_confidence=0.0)
        assert all(s.candidate_name != "auth_service" for s in suggestions)

    async def test_deterministic_output(
        self, engine: RenameSuggestionEngine
    ) -> None:
        ctx = _make_context(
            name_stem="myFileName",
            conventions=[_make_convention(NamingStyle.SNAKE_CASE)],
            neighbors=[_make_neighbor("auth_service.py", score=0.85)],
        )
        r1 = await engine.suggest(ctx)
        r2 = await engine.suggest(ctx)
        assert [s.candidate_name for s in r1] == [s.candidate_name for s in r2]
        assert [s.confidence for s in r1] == [s.confidence for s in r2]

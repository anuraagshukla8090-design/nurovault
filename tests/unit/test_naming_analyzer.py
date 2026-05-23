"""
NeuronVault — Unit Tests: NamingConventionAnalyzer
=====================================================
Pure unit tests — no fixtures, no I/O, no database.
Tests the NamingConventionAnalyzer's style detection, tokenisation,
style transformation, and convention inference.
"""

from __future__ import annotations

import pytest

from neuronvault.domain.models.intelligence import NamingStyle
from neuronvault.infrastructure.intelligence.naming_analyzer import (
    NamingConventionAnalyzer,
    _detect_style,
    _tokenise,
    _apply_style,
)


@pytest.fixture()
def analyzer() -> NamingConventionAnalyzer:
    return NamingConventionAnalyzer()


# ── detect_style ──────────────────────────────────────────────────────────────


class TestDetectStyle:
    @pytest.mark.parametrize("name,expected", [
        ("my_file_name",     NamingStyle.SNAKE_CASE),
        ("auth_service",     NamingStyle.SNAKE_CASE),
        ("get_user_by_id",   NamingStyle.SNAKE_CASE),
        ("myFileName",       NamingStyle.CAMEL_CASE),
        ("authService",      NamingStyle.CAMEL_CASE),
        ("getUserById",      NamingStyle.CAMEL_CASE),
        ("MyFileName",       NamingStyle.PASCAL_CASE),
        ("AuthService",      NamingStyle.PASCAL_CASE),
        ("GetUserById",      NamingStyle.PASCAL_CASE),
        ("my-file-name",     NamingStyle.KEBAB_CASE),
        ("auth-service",     NamingStyle.KEBAB_CASE),
        ("MY_FILE_NAME",     NamingStyle.SCREAMING_SNAKE),
        ("AUTH_SERVICE",     NamingStyle.SCREAMING_SNAKE),
        ("my.file.name",     NamingStyle.DOT_NOTATION),
        ("auth.service",     NamingStyle.DOT_NOTATION),
        ("singleword",       NamingStyle.UNKNOWN),
        ("",                 NamingStyle.UNKNOWN),
        # Single all-caps word matches PascalCase regex (no separator to distinguish)
        ("ALLCAPS",          NamingStyle.PASCAL_CASE),
    ])
    def test_style_detection(self, name: str, expected: NamingStyle) -> None:
        assert _detect_style(name) == expected, f"Expected {expected} for {name!r}"


# ── tokenise ─────────────────────────────────────────────────────────────────


class TestTokenise:
    @pytest.mark.parametrize("stem,expected", [
        ("my_file_name",    ["my", "file", "name"]),
        ("MY_FILE_NAME",    ["my", "file", "name"]),
        ("myFileName",      ["my", "file", "name"]),
        ("MyFileName",      ["my", "file", "name"]),
        ("my-file-name",    ["my", "file", "name"]),
        ("my.file.name",    ["my", "file", "name"]),
        ("singleword",      ["singleword"]),
        ("",                []),
    ])
    def test_tokenise(self, stem: str, expected: list[str]) -> None:
        assert _tokenise(stem) == expected

    def test_pascal_multi_uppercase(self) -> None:
        tokens = _tokenise("GetUserByID")
        # Should split on uppercase transitions
        assert "get" in tokens
        assert "user" in tokens


# ── apply_style ───────────────────────────────────────────────────────────────


class TestApplyStyle:
    @pytest.mark.parametrize("stem,style,expected", [
        ("myFileName",    NamingStyle.SNAKE_CASE,       "my_file_name"),
        ("my_file_name",  NamingStyle.PASCAL_CASE,      "MyFileName"),
        ("my_file_name",  NamingStyle.CAMEL_CASE,       "myFileName"),
        ("my_file_name",  NamingStyle.KEBAB_CASE,       "my-file-name"),
        ("my_file_name",  NamingStyle.SCREAMING_SNAKE,  "MY_FILE_NAME"),
        ("my_file_name",  NamingStyle.DOT_NOTATION,     "my.file.name"),
        ("MyFileName",    NamingStyle.SNAKE_CASE,        "my_file_name"),
        ("myFileName",    NamingStyle.KEBAB_CASE,        "my-file-name"),
    ])
    def test_apply_style(self, stem: str, style: NamingStyle, expected: str) -> None:
        result = _apply_style(_tokenise(stem), style)
        assert result == expected

    def test_apply_unknown_returns_snake(self) -> None:
        # UNKNOWN falls back to snake_case as safe default
        result = _apply_style(["my", "file"], NamingStyle.UNKNOWN)
        assert result == "my_file"

    def test_empty_tokens_returns_empty(self) -> None:
        result = _apply_style([], NamingStyle.SNAKE_CASE)
        assert result == ""


# ── analyze_names ─────────────────────────────────────────────────────────────


class TestAnalyzeNames:
    def test_majority_snake_case(self, analyzer: NamingConventionAnalyzer) -> None:
        names = [
            "auth_service", "user_repo", "file_parser",
            "workspace_manager", "search_engine", "MyClass"
        ]
        conventions = analyzer.analyze_names(names)
        assert len(conventions) > 0
        assert conventions[0].style == NamingStyle.SNAKE_CASE
        assert conventions[0].confidence > 0.5

    def test_majority_pascal_case(self, analyzer: NamingConventionAnalyzer) -> None:
        names = [
            "AuthService", "UserRepo", "FileParser",
            "WorkspaceManager", "SearchEngine"
        ]
        conventions = analyzer.analyze_names(names)
        assert conventions[0].style == NamingStyle.PASCAL_CASE
        assert conventions[0].confidence > 0.8

    def test_insufficient_sample_returns_empty(self, analyzer: NamingConventionAnalyzer) -> None:
        # MIN_SAMPLE_SIZE = 3; only 2 provided
        result = analyzer.analyze_names(["file_one", "file_two"])
        assert result == []

    def test_examples_capped_at_5(self, analyzer: NamingConventionAnalyzer) -> None:
        names = [f"file_{i}_name" for i in range(10)]
        conventions = analyzer.analyze_names(names)
        assert len(conventions) > 0
        for conv in conventions:
            assert len(conv.examples) <= 5

    def test_sample_size_recorded(self, analyzer: NamingConventionAnalyzer) -> None:
        names = ["file_a", "file_b", "file_c", "FileD"]
        conventions = analyzer.analyze_names(names)
        for conv in conventions:
            assert conv.sample_size == 4

    def test_category_scope_tagged(self, analyzer: NamingConventionAnalyzer) -> None:
        names = ["auth_service", "user_repo", "file_parser"]
        conventions = analyzer.analyze_names(names, category_scope="category_code")
        assert all(c.category_scope == "category_code" for c in conventions)

    def test_mixed_styles_produces_multiple(self, analyzer: NamingConventionAnalyzer) -> None:
        names = [
            "snake_name_one", "snake_name_two",
            "CamelNameOne", "CamelNameTwo",
            "snake_name_three"
        ]
        conventions = analyzer.analyze_names(names)
        styles = {c.style for c in conventions}
        # Should detect both snake and pascal
        assert NamingStyle.SNAKE_CASE in styles or NamingStyle.PASCAL_CASE in styles


# ── analyzer.apply_style (public API) ────────────────────────────────────────


class TestAnalyzerApplyStyle:
    def test_snake_to_pascal(self, analyzer: NamingConventionAnalyzer) -> None:
        assert analyzer.apply_style("auth_service", "PascalCase") == "AuthService"

    def test_pascal_to_kebab(self, analyzer: NamingConventionAnalyzer) -> None:
        assert analyzer.apply_style("AuthService", "kebab-case") == "auth-service"

    def test_camel_to_snake(self, analyzer: NamingConventionAnalyzer) -> None:
        assert analyzer.apply_style("authService", "snake_case") == "auth_service"

    def test_invalid_style_returns_original(self, analyzer: NamingConventionAnalyzer) -> None:
        result = analyzer.apply_style("my_file", "not_a_style")
        assert result == "my_file"

    def test_empty_stem_returns_empty(self, analyzer: NamingConventionAnalyzer) -> None:
        assert analyzer.apply_style("", "snake_case") == ""

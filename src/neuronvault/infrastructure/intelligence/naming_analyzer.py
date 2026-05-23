"""
NeuronVault — Naming Convention Analyzer
==========================================
Pure deterministic analysis of file naming patterns.

Zero I/O — this module has no database, filesystem, or network calls.
All methods are synchronous and deterministic: same input → same output.
This makes the analyzer fully unit-testable without fixtures.

Pattern detection uses a cascade of regular expressions, each matched
against the normalised file name stem.  The patterns are mutually
exclusive and ordered from most specific to most general.

Style transformation converts any detected style to any target style by:
1. Tokenising the stem into lowercase words
2. Joining the words with the target style's separator/casing rules

Tokenisation handles all six detected styles correctly:
  snake_case       → split on _
  SCREAMING_SNAKE  → split on _, lowercase
  camelCase        → split on uppercase letters
  PascalCase       → split on uppercase letters
  kebab-case       → split on -
  dot.notation     → split on .
"""

from __future__ import annotations

import re
from collections import Counter
from typing import Sequence

from neuronvault.domain.models.intelligence import NamingConvention, NamingStyle

# ── Regex patterns for style detection ───────────────────────────────────────

# SCREAMING_SNAKE must be checked before snake_case (it's a subset)
_RE_SCREAMING_SNAKE = re.compile(r"^[A-Z][A-Z0-9]*(_[A-Z0-9]+)+$")
_RE_SNAKE_CASE = re.compile(r"^[a-z][a-z0-9]*(_[a-z0-9]+)+$")
_RE_PASCAL_CASE = re.compile(r"^[A-Z][a-z0-9]*([A-Z][a-z0-9]*)+$")
_RE_CAMEL_CASE = re.compile(r"^[a-z][a-z0-9]*([A-Z][a-z0-9]*)+$")
_RE_KEBAB_CASE = re.compile(r"^[a-z][a-z0-9]*(-[a-z0-9]+)+$")
_RE_DOT_NOTATION = re.compile(r"^[a-z][a-z0-9]*(\.[a-z0-9]+)+$")

# Tokenisers for each style
_RE_SPLIT_CAMEL_OR_PASCAL = re.compile(r"(?<=[a-z0-9])(?=[A-Z])|(?<=[A-Z])(?=[A-Z][a-z])")


def _detect_style(stem: str) -> NamingStyle:
    """Classify a single file name stem into a NamingStyle.

    The stem must have no extension (no leading dot).
    Returns NamingStyle.UNKNOWN for single-word names (no separator/casing
    variation detectable).
    """
    if not stem:
        return NamingStyle.UNKNOWN
    if _RE_SCREAMING_SNAKE.match(stem):
        return NamingStyle.SCREAMING_SNAKE
    if _RE_SNAKE_CASE.match(stem):
        return NamingStyle.SNAKE_CASE
    if _RE_PASCAL_CASE.match(stem):
        return NamingStyle.PASCAL_CASE
    if _RE_CAMEL_CASE.match(stem):
        return NamingStyle.CAMEL_CASE
    if _RE_KEBAB_CASE.match(stem):
        return NamingStyle.KEBAB_CASE
    if _RE_DOT_NOTATION.match(stem):
        return NamingStyle.DOT_NOTATION
    return NamingStyle.UNKNOWN


def _tokenise(stem: str) -> list[str]:
    """Split a file name stem into lowercase word tokens regardless of style.

    Examples:
        "my_file_name"    → ["my", "file", "name"]
        "myFileName"      → ["my", "file", "name"]
        "MyFileName"      → ["my", "file", "name"]
        "my-file-name"    → ["my", "file", "name"]
        "MY_FILE_NAME"    → ["my", "file", "name"]
        "my.file.name"    → ["my", "file", "name"]
        "singleword"      → ["singleword"]
    """
    if not stem:
        return []
    # Try separator-based splits first
    if "_" in stem:
        return [t.lower() for t in stem.split("_") if t]
    if "-" in stem:
        return [t.lower() for t in stem.split("-") if t]
    if "." in stem:
        return [t.lower() for t in stem.split(".") if t]
    # CamelCase / PascalCase split
    parts = _RE_SPLIT_CAMEL_OR_PASCAL.split(stem)
    return [p.lower() for p in parts if p]


def _apply_style(tokens: list[str], style: NamingStyle) -> str:
    """Join a list of lowercase tokens into the target naming style.

    Returns the original stem unchanged if tokens is empty.
    """
    if not tokens:
        return ""
    if style == NamingStyle.SNAKE_CASE:
        return "_".join(tokens)
    if style == NamingStyle.SCREAMING_SNAKE:
        return "_".join(t.upper() for t in tokens)
    if style == NamingStyle.PASCAL_CASE:
        return "".join(t.capitalize() for t in tokens)
    if style == NamingStyle.CAMEL_CASE:
        return tokens[0] + "".join(t.capitalize() for t in tokens[1:])
    if style == NamingStyle.KEBAB_CASE:
        return "-".join(tokens)
    if style == NamingStyle.DOT_NOTATION:
        return ".".join(tokens)
    # MIXED / UNKNOWN — return snake_case as safe default
    return "_".join(tokens)


# ── Public analyzer class ─────────────────────────────────────────────────────


class NamingConventionAnalyzer:
    """Infers naming conventions from file name samples and transforms names.

    Implements INamingAnalyzer (structural Protocol — no import needed).

    Thread-safe: all methods are pure functions with no shared state.
    """

    # Minimum number of file names needed to infer a convention
    MIN_SAMPLE_SIZE: int = 3

    def detect_style(self, name: str) -> str:
        """Classify a single file name stem into a NamingStyle.

        Args:
            name: File name stem (no extension, no path separators).

        Returns:
            NamingStyle value string.
        """
        return _detect_style(name)

    def tokenise(self, name: str) -> list[str]:
        """Public tokeniser — used by the rename engine."""
        return _tokenise(name)

    def apply_style(self, stem: str, target_style: str) -> str:
        """Rewrite ``stem`` to conform to ``target_style``.

        Args:
            stem:         Name stem to transform.
            target_style: A NamingStyle value string.

        Returns:
            Transformed stem.  Returns original stem if target_style is
            UNKNOWN or transformation would produce an empty string.
        """
        tokens = _tokenise(stem)
        if not tokens:
            return stem
        try:
            style = NamingStyle(target_style)
        except ValueError:
            return stem
        result = _apply_style(tokens, style)
        return result if result else stem

    def analyze_names(
        self,
        names: Sequence[str],
        *,
        category_scope: str = "workspace",
    ) -> list[NamingConvention]:
        """Infer naming conventions from a sequence of file name stems.

        Args:
            names:          File name stems (no extensions, no paths).
            category_scope: Descriptive scope tag for the returned conventions.

        Returns:
            list[NamingConvention] sorted by confidence descending.
            Returns empty list if fewer than MIN_SAMPLE_SIZE names provided
            or if no detectable pattern is found.
        """
        # Filter out empty strings
        valid = [n for n in names if n and n.strip()]
        if len(valid) < self.MIN_SAMPLE_SIZE:
            return []

        # Classify every name
        style_map: dict[str, list[str]] = {s: [] for s in NamingStyle}
        for name in valid:
            style = _detect_style(name)
            style_map[style].append(name)

        total = len(valid)
        conventions: list[NamingConvention] = []

        for style_val, matched_names in style_map.items():
            if style_val in {NamingStyle.UNKNOWN, NamingStyle.MIXED}:
                continue
            if not matched_names:
                continue
            confidence = len(matched_names) / total
            if confidence < 0.10:
                # Less than 10% of sample — not a real convention
                continue
            conventions.append(
                NamingConvention(
                    style=NamingStyle(style_val),
                    confidence=round(confidence, 4),
                    examples=matched_names[:5],
                    sample_size=total,
                    category_scope=category_scope,
                )
            )

        return sorted(conventions, key=lambda c: c.confidence, reverse=True)

    def analyze_workspace_conventions(
        self,
        all_names: Sequence[str],
        category_names: Sequence[str],
        *,
        target_category: str,
    ) -> list[NamingConvention]:
        """Run convention analysis at both workspace and category scope.

        Returns combined list, category-scope conventions first (higher
        relevance for per-file intelligence).
        """
        category_convs = self.analyze_names(
            category_names, category_scope=f"category_{target_category}"
        )
        workspace_convs = self.analyze_names(all_names, category_scope="workspace")

        # Deduplicate: if a style appears in both, prefer category-scope
        seen_styles = {c.style for c in category_convs}
        merged = list(category_convs)
        for conv in workspace_convs:
            if conv.style not in seen_styles:
                merged.append(conv)
        return merged

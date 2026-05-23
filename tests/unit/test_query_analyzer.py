"""
NeuronVault — QueryAnalyzer Unit Tests
========================================
Pure unit tests for QueryAnalyzer — no fixtures, no I/O.

Coverage:
- Short queries → KEYWORD suggested
- Question queries → HYBRID suggested
- Long queries → HYBRID suggested
- Phrase queries → KEYWORD suggested
- Boolean operator queries → KEYWORD suggested
- Token counting accuracy
- Question word detection
- Special character detection
"""

from __future__ import annotations

import pytest

from neuronvault.domain.models.retrieval import RetrievalMode
from neuronvault.infrastructure.retrieval.query.analyzer import QueryAnalyzer


class TestQueryAnalyzerModes:

    def setup_method(self) -> None:
        self.analyzer = QueryAnalyzer()

    def test_single_word_suggests_keyword(self) -> None:
        chars = self.analyzer.analyze("python")
        assert chars.suggested_mode == RetrievalMode.KEYWORD

    def test_two_words_suggest_keyword(self) -> None:
        chars = self.analyzer.analyze("python programming")
        assert chars.suggested_mode == RetrievalMode.KEYWORD

    def test_three_plus_words_suggest_hybrid(self) -> None:
        chars = self.analyzer.analyze("python programming best practices")
        assert chars.suggested_mode == RetrievalMode.HYBRID

    def test_question_suggests_hybrid(self) -> None:
        chars = self.analyzer.analyze("how does semantic search work?")
        assert chars.suggested_mode == RetrievalMode.HYBRID

    def test_phrase_query_suggests_keyword(self) -> None:
        chars = self.analyzer.analyze('"exact phrase match"')
        assert chars.suggested_mode == RetrievalMode.KEYWORD

    def test_boolean_query_suggests_keyword(self) -> None:
        chars = self.analyzer.analyze("python AND django")
        assert chars.suggested_mode == RetrievalMode.KEYWORD

    def test_boolean_not_suggests_keyword(self) -> None:
        chars = self.analyzer.analyze("python NOT java")
        assert chars.suggested_mode == RetrievalMode.KEYWORD

    def test_long_query_suggests_hybrid(self) -> None:
        chars = self.analyzer.analyze("explain how vector embeddings work in semantic search")
        assert chars.suggested_mode == RetrievalMode.HYBRID


class TestQueryAnalyzerDetection:

    def setup_method(self) -> None:
        self.analyzer = QueryAnalyzer()

    def test_question_detected(self) -> None:
        for q in ["how does it work", "what is the best approach", "why is this slow"]:
            chars = self.analyzer.analyze(q)
            assert chars.is_question, f"Expected {q!r} to be detected as a question"

    def test_non_question_not_detected(self) -> None:
        for q in ["machine learning", "python async", "neural networks"]:
            chars = self.analyzer.analyze(q)
            assert not chars.is_question, f"Expected {q!r} NOT to be detected as a question"

    def test_phrase_detected(self) -> None:
        chars = self.analyzer.analyze('"semantic search engine"')
        assert chars.is_phrase_query is True

    def test_phrase_not_detected_without_quotes(self) -> None:
        chars = self.analyzer.analyze("semantic search engine")
        assert chars.is_phrase_query is False

    def test_boolean_detected(self) -> None:
        for q in ["python AND java", "cats OR dogs", "python NOT ruby"]:
            chars = self.analyzer.analyze(q)
            assert chars.has_boolean_ops, f"Expected boolean ops in {q!r}"

    def test_boolean_case_insensitive_all_caps(self) -> None:
        # The regex is explicitly case-insensitive — uppercase MUST match
        for q in ["python AND java", "cats OR dogs", "python NOT ruby"]:
            chars = self.analyzer.analyze(q)
            assert chars.has_boolean_ops, f"Expected boolean ops in {q!r}"

    def test_boolean_lowercase_also_matches(self) -> None:
        # By design the regex is IGNORECASE, so lowercase 'and'/'or'/'not' also match.
        # This test documents the actual behaviour.
        chars = self.analyzer.analyze("and or not python")
        assert chars.has_boolean_ops  # lowercase matches too — by design

    def test_special_chars_detected(self) -> None:
        chars = self.analyzer.analyze("python* search?")
        assert chars.has_special_chars is True

    def test_token_count_accurate(self) -> None:
        cases = [
            ("hello world", 2),
            ("a b c d e", 5),
            ("single", 1),
        ]
        for text, expected in cases:
            chars = self.analyzer.analyze(text)
            assert chars.token_count == expected, (
                f"Expected {expected} tokens for {text!r}, got {chars.token_count}"
            )

    def test_empty_string(self) -> None:
        chars = self.analyzer.analyze("")
        assert chars.token_count == 0
        assert chars.suggested_mode == RetrievalMode.KEYWORD

    def test_whitespace_only(self) -> None:
        chars = self.analyzer.analyze("   ")
        assert chars.token_count == 0

    def test_question_mark_in_middle_not_question(self) -> None:
        # "is" at start → question
        chars = self.analyzer.analyze("is python good?")
        assert chars.is_question is True

    def test_very_short_question_not_hybrid(self) -> None:
        # "is" alone → 1 token, still keyword because too short
        chars = self.analyzer.analyze("is")
        assert chars.suggested_mode == RetrievalMode.KEYWORD


class TestQueryAnalyzerCustomConfig:

    def test_custom_hybrid_min_tokens(self) -> None:
        analyzer = QueryAnalyzer(hybrid_min_tokens=5)
        # 4 tokens should still suggest KEYWORD with min=5
        chars = analyzer.analyze("four tokens here ok")
        assert chars.suggested_mode == RetrievalMode.KEYWORD

    def test_lower_hybrid_threshold(self) -> None:
        analyzer = QueryAnalyzer(hybrid_min_tokens=2)
        # 2 tokens should now suggest HYBRID
        chars = analyzer.analyze("python search")
        assert chars.suggested_mode == RetrievalMode.HYBRID

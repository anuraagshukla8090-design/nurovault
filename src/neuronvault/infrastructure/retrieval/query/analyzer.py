"""
NeuronVault — Query Analyzer
==============================
Stateless linguistic analysis of search queries.

Responsibilities:
- Detect query characteristics (length, phrases, boolean operators, questions)
- Suggest an optimal retrieval mode given the characteristics and workspace state
- Inform the orchestrator's mode selection when ``mode=AUTO`` is requested

Design:
- Pure Python, no I/O, no async.  Suitable for unit testing without fixtures.
- Stateless: QueryAnalyzer instances carry only static config.
- All heuristics are tunable via constructor parameters so they can be
  overridden in tests or via future configuration without code changes.

Mode selection heuristics (applied in order):
  1. Short queries (1-2 tokens) → KEYWORD
     Rationale: single keywords are very precise; vector ANN adds noise.
  2. Phrase queries (quoted) → KEYWORD
     Rationale: quoted strings request exact-match semantics.
  3. Boolean operators → KEYWORD
     Rationale: AND/OR/NOT are FTS-specific; vectors ignore them.
  4. Question queries (≥ 3 tokens) → HYBRID (if semantic available)
     Rationale: natural-language questions benefit most from semantic search.
  5. Long queries (≥ 5 tokens) → HYBRID (if semantic available)
     Rationale: multi-word queries have richer semantic signal.
  6. Default → KEYWORD
"""

from __future__ import annotations

import re

from neuronvault.domain.models.retrieval import QueryCharacteristics, RetrievalMode

# --- Compile patterns once at module level (zero runtime cost per call) ---

# Interrogative words that signal a question-type query
_QUESTION_WORDS = frozenset({
    "who", "what", "when", "where", "why", "how", "which", "whose", "whom",
    "is", "are", "was", "were", "can", "could", "will", "would", "should",
    "does", "do", "did",
})

# FTS5 boolean operators (case-insensitive)
_BOOLEAN_OP_RE = re.compile(r"\b(AND|OR|NOT)\b", re.IGNORECASE)

# Quoted phrase detection
_PHRASE_RE = re.compile(r'"[^"]{2,}"')

# Characters that have special meaning in FTS5 or regex-style queries
_SPECIAL_CHARS_RE = re.compile(r"[*?^~]")


class QueryAnalyzer:
    """Analyses a query string to produce QueryCharacteristics.

    Usage::

        analyzer = QueryAnalyzer()
        chars = analyzer.analyze("how does semantic search work?")
        # chars.is_question == True
        # chars.suggested_mode == RetrievalMode.HYBRID
    """

    def __init__(
        self,
        *,
        hybrid_min_tokens: int = 3,
        long_query_min_tokens: int = 5,
    ) -> None:
        """
        Args:
            hybrid_min_tokens: Minimum token count before hybrid mode is
                suggested (when semantic is available).
            long_query_min_tokens: Minimum token count to be considered a
                "long query" — always suggests hybrid if semantic is ready.
        """
        self._hybrid_min = hybrid_min_tokens
        self._long_min = long_query_min_tokens

    def analyze(self, text: str) -> QueryCharacteristics:
        """Return QueryCharacteristics for the given query text.

        Args:
            text: Raw query string from the user.

        Returns:
            A frozen QueryCharacteristics value object.
        """
        normalised = text.strip()
        tokens = normalised.split()
        token_count = len(tokens)

        is_phrase = bool(_PHRASE_RE.search(normalised))
        has_boolean = bool(_BOOLEAN_OP_RE.search(normalised))
        has_special = bool(_SPECIAL_CHARS_RE.search(normalised))

        first_token = tokens[0].lower().rstrip("?,.!") if tokens else ""
        is_question = (
            first_token in _QUESTION_WORDS
            and token_count >= 2
            and not has_boolean
        )

        suggested = self._suggest_mode(
            token_count=token_count,
            is_phrase=is_phrase,
            has_boolean=has_boolean,
            is_question=is_question,
        )

        return QueryCharacteristics(
            token_count=token_count,
            is_phrase_query=is_phrase,
            has_boolean_ops=has_boolean,
            is_question=is_question,
            has_special_chars=has_special,
            suggested_mode=suggested,
        )

    def _suggest_mode(
        self,
        *,
        token_count: int,
        is_phrase: bool,
        has_boolean: bool,
        is_question: bool,
    ) -> RetrievalMode:
        """Apply heuristics to suggest the best retrieval mode."""
        # Exact-match requests → keyword only
        if is_phrase or has_boolean:
            return RetrievalMode.KEYWORD

        # Very short queries → keyword (insufficient semantic signal)
        if token_count < self._hybrid_min:
            return RetrievalMode.KEYWORD

        # Questions always benefit from semantic understanding
        if is_question:
            return RetrievalMode.HYBRID

        # Long queries have rich semantic signal
        if token_count >= self._long_min:
            return RetrievalMode.HYBRID

        # Medium queries → hybrid is still better than keyword-only
        return RetrievalMode.HYBRID

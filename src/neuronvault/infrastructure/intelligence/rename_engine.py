"""
NeuronVault — Rename Suggestion Engine
========================================
Generates ranked, explainable rename candidates from FileIntelligenceContext.

Scoring model:
    Each candidate is scored via RenameScoreBreakdown with three signals:

    convention_score (weight 0.30):
        Does the candidate match the dominant naming convention?
        1.0 if it conforms perfectly.  0.5 if it matches a secondary
        convention.  0.0 if it doesn't match any detected convention.

    neighbor_score (weight 0.40):
        What fraction of semantic neighbors use the same naming pattern
        as this candidate?  Higher = more aligned with the neighborhood.
        This is the heaviest signal because the neighborhood is the most
        direct evidence of "what this file should look like."

    content_score (weight 0.30):
        Does the candidate stem appear in the file's own representative
        chunks?  Uses simple noun-phrase extraction — a Phase 4b LLM
        will replace this with a proper abstractive signal without
        changing the schema.

Candidate generation strategy:
    1. Convention normalization:
       Take the current stem, apply the dominant naming convention.
       If the stem is already in the correct style, skip (score < threshold).

    2. Neighbor pattern alignment:
       Find the most common name-token patterns among semantic neighbors.
       Generate candidates by applying the dominant convention to these
       token sets.

    3. Content noun extraction:
       Extract multi-word noun-like phrases from representative chunks
       (simple regex — not NLP).  Apply naming convention.

    4. Deduplication:
       Candidates that produce the same full_name are merged, keeping
       the highest-scoring version.

Determinism guarantee:
    Given the same FileIntelligenceContext, this engine always produces
    the same set of candidates in the same order.  The scoring is a
    deterministic weighted sum — no random components.
"""

from __future__ import annotations

import re
from pathlib import Path

from neuronvault.core.logging import get_logger
from neuronvault.domain.models.intelligence import (
    FileIntelligenceContext,
    NamingStyle,
    RenameScoreBreakdown,
    RenameSignalSource,
    RenameSuggestion,
)
from neuronvault.infrastructure.intelligence.naming_analyzer import (
    NamingConventionAnalyzer,
    _tokenise,
)

logger = get_logger(__name__)

# Scoring weights — must sum to 1.0
_CONVENTION_WEIGHT = 0.30
_NEIGHBOR_WEIGHT = 0.40
_CONTENT_WEIGHT = 0.30

# Noun phrase extraction pattern (simple, no NLP dependency)
# Matches: 2–4 consecutive lowercase/hyphenated words that look noun-like
_RE_NOUN_PHRASE = re.compile(
    r"\b([a-z][a-z_-]{2,20}(?:\s+[a-z][a-z_-]{2,20}){1,3})\b"
)

# Min confidence below which candidates are silently filtered
_MIN_PUBLISHABLE_CONFIDENCE = 0.30


def _extract_noun_phrases(text: str, max_phrases: int = 10) -> list[str]:
    """Extract simple noun-like phrases from text.

    Returns a list of phrase strings (space-separated words).
    Each phrase is already lowercase and cleaned.
    """
    if not text:
        return []
    # Lowercase and clean punctuation except spaces and hyphens
    cleaned = re.sub(r"[^a-zA-Z\s-]", " ", text.lower())
    matches = _RE_NOUN_PHRASE.findall(cleaned)
    # Deduplicate, preserve order
    seen: set[str] = set()
    phrases: list[str] = []
    for m in matches:
        norm = m.strip()
        if norm not in seen:
            seen.add(norm)
            phrases.append(norm)
        if len(phrases) >= max_phrases:
            break
    return phrases


class RenameSuggestionEngine:
    """Generates ranked RenameSuggestion objects from FileIntelligenceContext.

    Implements IRenameEngine (structural Protocol — no base class import).

    Stateless after construction.  Thread-safe.

    Args:
        naming_analyzer: Convention analysis helper (required).
        llm:             Optional LLM refinement provider.  When provided and
                         enabled, the top-1 suggestion's reasoning string is
                         replaced with an LLM-generated explanation.  Scores,
                         confidence, and signal sources are never modified.
    """

    def __init__(
        self,
        naming_analyzer: NamingConventionAnalyzer,
        llm=None,  # ILLMRefinementProvider | None
    ) -> None:
        self._analyzer = naming_analyzer
        self._llm = llm

    async def suggest(
        self,
        context: FileIntelligenceContext,
        *,
        max_suggestions: int = 5,
        min_confidence: float = _MIN_PUBLISHABLE_CONFIDENCE,
    ) -> list[RenameSuggestion]:
        """Generate rename suggestions sorted by confidence descending."""
        candidates: list[RenameSuggestion] = []

        dominant = context.dominant_convention
        dominant_style = dominant.style if dominant else NamingStyle.UNKNOWN

        # ── Signal 1: Convention normalisation ────────────────────────────
        candidates.extend(
            self._convention_candidates(context, dominant_style)
        )

        # ── Signal 2: Neighbor pattern alignment ──────────────────────────
        candidates.extend(
            self._neighbor_candidates(context, dominant_style)
        )

        # ── Signal 3: Content noun extraction ─────────────────────────────
        candidates.extend(
            self._content_candidates(context, dominant_style)
        )

        # ── Deduplicate by full_name, keep highest confidence ─────────────
        best: dict[str, RenameSuggestion] = {}
        for c in candidates:
            if c.full_name not in best or c.confidence > best[c.full_name].confidence:
                best[c.full_name] = c

        # ── Filter, sort, cap ─────────────────────────────────────────────
        filtered = [
            s for s in best.values()
            if s.confidence >= min_confidence
            # Don't suggest the same name the file already has
            and s.candidate_name != context.name_stem
        ]
        filtered.sort(key=lambda s: s.confidence, reverse=True)
        results = filtered[:max_suggestions]

        # ── Optional LLM refinement: top-1 only ───────────────────────────
        if results and self._llm is not None and self._llm.is_enabled:
            results[0] = await self._refine_top_reasoning(results[0], context)

        logger.debug(
            "intelligence.rename_engine.complete",
            file_id=str(context.file_id),
            total_candidates=len(best),
            after_filter=len(filtered),
            llm_refined=bool(results and self._llm and self._llm.is_enabled),
        )
        return results

    async def _refine_top_reasoning(
        self,
        suggestion: "RenameSuggestion",
        context: "FileIntelligenceContext",
    ) -> "RenameSuggestion":
        """Replace top suggestion's reasoning with LLM-generated text.

        Confidence, score breakdown, signal sources: never modified.
        Falls back to original suggestion on any LLM failure.
        """
        import dataclasses
        content_excerpt = " ".join(context.representative_chunks[:1])[:200]
        refined = await self._llm.refine_rename_reasoning(
            original_reasoning=suggestion.reasoning,
            candidate_name=suggestion.candidate_name,
            file_name=context.file_name,
            neighbor_names=context.neighbor_names[:5],
            content_excerpt=content_excerpt,
        )
        if not refined:
            return suggestion
        return dataclasses.replace(suggestion, reasoning=refined)

    # ── Private candidate generators ──────────────────────────────────────────

    def _convention_candidates(
        self,
        context: FileIntelligenceContext,
        dominant_style: NamingStyle,
    ) -> list[RenameSuggestion]:
        """Generate candidates by applying naming conventions to the current stem."""
        if dominant_style in {NamingStyle.UNKNOWN, NamingStyle.MIXED}:
            return []

        stem = context.name_stem
        transformed = self._analyzer.apply_style(stem, dominant_style)

        if not transformed or transformed == stem:
            return []

        # Convention score: 1.0 if the dominant convention is strong
        dominant = context.dominant_convention
        conv_confidence = dominant.confidence if dominant else 0.5

        breakdown = RenameScoreBreakdown(
            convention_score=conv_confidence,
            convention_weight=_CONVENTION_WEIGHT,
            neighbor_score=self._neighbor_alignment_score(
                transformed, context.neighbor_names
            ),
            neighbor_weight=_NEIGHBOR_WEIGHT,
            content_score=self._content_presence_score(
                transformed, context.representative_chunks
            ),
            content_weight=_CONTENT_WEIGHT,
        )

        return [
            RenameSuggestion(
                candidate_name=transformed,
                full_name=transformed + context.name_extension,
                confidence=round(breakdown.total, 4),
                signal_sources=[RenameSignalSource.NAMING_CONVENTION],
                reasoning=(
                    f"Current name '{stem}' transformed to {dominant_style} "
                    f"(dominant convention in workspace, "
                    f"{round(conv_confidence * 100)}% of files)."
                ),
                score_breakdown=breakdown,
                convention_matched=dominant_style,
                influencing_neighbors=self._top_influencing_neighbors(
                    context.semantic_neighbors, n=3
                ),
            )
        ]

    def _neighbor_candidates(
        self,
        context: FileIntelligenceContext,
        dominant_style: NamingStyle,
    ) -> list[RenameSuggestion]:
        """Generate candidates from common token patterns in semantic neighbors."""
        if not context.semantic_neighbors:
            return []

        # Count how often each token appears in neighbor stems
        token_counter: dict[str, int] = {}
        for neighbor in context.semantic_neighbors:
            stem = Path(neighbor.file_name).stem
            for token in _tokenise(stem):
                if len(token) >= 3:  # ignore tiny particles
                    token_counter[token] = token_counter.get(token, 0) + 1

        if not token_counter:
            return []

        # Take the top tokens that appear in ≥ 30% of neighbors
        min_freq = max(2, len(context.semantic_neighbors) * 0.3)
        frequent_tokens = [
            tok for tok, cnt in token_counter.items()
            if cnt >= min_freq
        ]

        if not frequent_tokens:
            # Fall back to just the most common single token
            frequent_tokens = [max(token_counter, key=lambda k: token_counter[k])]

        # Build the candidate stem from current tokens + frequent neighbor tokens
        current_tokens = _tokenise(context.name_stem)
        # Merge: prioritise current tokens, then add highly frequent tokens
        merged_tokens = list(dict.fromkeys(current_tokens + frequent_tokens))[:6]

        if dominant_style not in {NamingStyle.UNKNOWN, NamingStyle.MIXED}:
            candidate_stem = self._analyzer.apply_style(
                "_".join(merged_tokens), dominant_style
            )
        else:
            candidate_stem = "_".join(merged_tokens)

        if not candidate_stem or candidate_stem == context.name_stem:
            return []

        neighbor_score = self._neighbor_alignment_score(
            candidate_stem, context.neighbor_names
        )
        breakdown = RenameScoreBreakdown(
            convention_score=self._convention_score(candidate_stem, context.naming_conventions),
            convention_weight=_CONVENTION_WEIGHT,
            neighbor_score=neighbor_score,
            neighbor_weight=_NEIGHBOR_WEIGHT,
            content_score=self._content_presence_score(
                candidate_stem, context.representative_chunks
            ),
            content_weight=_CONTENT_WEIGHT,
        )

        top_neighbors = self._top_influencing_neighbors(context.semantic_neighbors, n=3)
        return [
            RenameSuggestion(
                candidate_name=candidate_stem,
                full_name=candidate_stem + context.name_extension,
                confidence=round(breakdown.total, 4),
                signal_sources=[RenameSignalSource.SEMANTIC_NEIGHBOR],
                reasoning=(
                    f"Neighbor files ({', '.join(repr(n) for n in top_neighbors)}) "
                    f"share tokens: {', '.join(frequent_tokens[:3])}."
                ),
                score_breakdown=breakdown,
                convention_matched=dominant_style if dominant_style != NamingStyle.UNKNOWN else None,
                influencing_neighbors=top_neighbors,
            )
        ]

    def _content_candidates(
        self,
        context: FileIntelligenceContext,
        dominant_style: NamingStyle,
    ) -> list[RenameSuggestion]:
        """Generate candidates from noun phrases found in the file's own chunks."""
        if not context.representative_chunks:
            return []

        combined_text = " ".join(context.representative_chunks[:2])
        phrases = _extract_noun_phrases(combined_text, max_phrases=5)

        if not phrases:
            return []

        candidates = []
        for phrase in phrases[:3]:
            phrase_tokens = phrase.split()
            if len(phrase_tokens) < 2:
                continue

            if dominant_style not in {NamingStyle.UNKNOWN, NamingStyle.MIXED}:
                candidate_stem = self._analyzer.apply_style(
                    "_".join(phrase_tokens), dominant_style
                )
            else:
                candidate_stem = "_".join(phrase_tokens)

            if not candidate_stem or candidate_stem == context.name_stem:
                continue

            content_score = min(1.0, len(phrase_tokens) / 3.0)
            breakdown = RenameScoreBreakdown(
                convention_score=self._convention_score(
                    candidate_stem, context.naming_conventions
                ),
                convention_weight=_CONVENTION_WEIGHT,
                neighbor_score=self._neighbor_alignment_score(
                    candidate_stem, context.neighbor_names
                ),
                neighbor_weight=_NEIGHBOR_WEIGHT,
                content_score=content_score,
                content_weight=_CONTENT_WEIGHT,
            )

            candidates.append(
                RenameSuggestion(
                    candidate_name=candidate_stem,
                    full_name=candidate_stem + context.name_extension,
                    confidence=round(breakdown.total, 4),
                    signal_sources=[RenameSignalSource.CONTENT_NOUN],
                    reasoning=(
                        f"Noun phrase '{phrase}' extracted from file content, "
                        f"applied as {dominant_style}."
                    ),
                    score_breakdown=breakdown,
                    convention_matched=(
                        dominant_style
                        if dominant_style != NamingStyle.UNKNOWN
                        else None
                    ),
                    influencing_neighbors=self._top_influencing_neighbors(
                        context.semantic_neighbors, n=2
                    ),
                )
            )

        return candidates

    # ── Scoring helpers (pure functions) ─────────────────────────────────────

    @staticmethod
    def _neighbor_alignment_score(
        candidate_stem: str,
        neighbor_names: list[str],
    ) -> float:
        """Fraction of neighbors whose stem contains ≥1 token from the candidate."""
        if not neighbor_names:
            return 0.0
        candidate_tokens = set(_tokenise(candidate_stem))
        matching = sum(
            1 for name in neighbor_names
            if candidate_tokens & set(_tokenise(name))
        )
        return round(matching / len(neighbor_names), 4)

    @staticmethod
    def _content_presence_score(
        candidate_stem: str,
        chunks: list[str],
    ) -> float:
        """Check if candidate tokens appear in the file's own content."""
        if not chunks:
            return 0.0
        combined = " ".join(chunks).lower()
        tokens = _tokenise(candidate_stem)
        if not tokens:
            return 0.0
        found = sum(1 for t in tokens if len(t) >= 3 and t in combined)
        return round(found / len(tokens), 4)

    @staticmethod
    def _convention_score(
        candidate_stem: str,
        conventions: list,
    ) -> float:
        """Score how well the candidate matches the detected conventions."""
        if not conventions:
            return 0.0
        from neuronvault.infrastructure.intelligence.naming_analyzer import _detect_style
        detected_style = _detect_style(candidate_stem)
        for conv in conventions:
            if conv.style == detected_style:
                return conv.confidence
        return 0.0

    @staticmethod
    def _top_influencing_neighbors(
        neighbors: list,
        n: int,
    ) -> list[str]:
        """Return the names of the top-n semantic neighbors."""
        return [nb.file_name for nb in neighbors[:n]]

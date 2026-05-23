"""
NeuronVault — LLM Refinement Provider Interface
================================================
Domain-level Protocol for the optional LLM refinement layer.

Design rules:
- All methods return ``str | None``.  ``None`` signals "no refinement available"
  and the caller **must** fall back to the original deterministic value.
- ``is_enabled`` is checked once per call-site before any async call.
- All concrete providers must honour the configured timeout ceiling and swallow
  all exceptions — callers never handle LLM errors.
- The interface is structural (Protocol) — no inheritance required.

Injection contract (call-site pattern):
    refined = await llm.refine_rename_reasoning(...) if llm.is_enabled else None
    reasoning = refined or original_reasoning
"""

from __future__ import annotations

from typing import Protocol, runtime_checkable


@runtime_checkable
class ILLMRefinementProvider(Protocol):
    """Optional LLM post-processing layer over deterministic intelligence outputs.

    Implementations must be:
    - Async-safe and stateless after construction.
    - Failure-transparent: every method returns ``None`` on any error.
    - Timeout-bounded: never block longer than the configured ceiling.
    """

    @property
    def is_enabled(self) -> bool:
        """True iff LLM calls will be attempted."""
        ...

    async def refine_rename_reasoning(
        self,
        original_reasoning: str,
        candidate_name: str,
        file_name: str,
        neighbor_names: list[str],
        content_excerpt: str,
    ) -> str | None:
        """Return a richer natural-language explanation for a rename suggestion.

        Args:
            original_reasoning: Deterministic reasoning string (always valid fallback).
            candidate_name:     The proposed filename stem.
            file_name:          Current filename.
            neighbor_names:     Up to 5 semantic neighbor filenames.
            content_excerpt:    First 200 chars of representative file content.

        Returns:
            Refined reasoning string, or ``None`` to use ``original_reasoning``.
        """
        ...

    async def refine_group_label(
        self,
        current_label: str,
        member_file_names: list[str],
        cohesion_score: float,
    ) -> str | None:
        """Return a descriptive label for a semantic file cluster.

        Args:
            current_label:      Token-frequency label (always valid fallback).
            member_file_names:  All filenames in the cluster (≥ 3).
            cohesion_score:     Float 0–1 cohesion of the cluster.

        Returns:
            Descriptive label string (title-cased phrase), or ``None``.
        """
        ...

    async def refine_recommendation_reasoning(
        self,
        original_reasoning: str,
        recommendation_type: str,
        priority: str,
        affected_file_names: list[str],
    ) -> str | None:
        """Return a richer explanation for an organization recommendation.

        Args:
            original_reasoning:   Deterministic reasoning (always valid fallback).
            recommendation_type:  e.g. "review_duplicate", "rename_for_consistency".
            priority:             "critical" | "high" | "medium" | "low".
            affected_file_names:  Files involved in the recommendation.

        Returns:
            Refined explanation, or ``None`` to use ``original_reasoning``.
        """
        ...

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
        """Generate a concise plain-English workspace summary.

        This has no deterministic equivalent — returns ``None`` when LLM is
        disabled and the field is omitted from the report.

        Returns:
            2–3 sentence workspace summary, or ``None``.
        """
        ...

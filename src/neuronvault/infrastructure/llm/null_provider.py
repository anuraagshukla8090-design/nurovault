"""
NeuronVault — Null LLM Provider
================================
No-op implementation of ILLMRefinementProvider.

Used when LLM_PROVIDER=none (default). Returns None on every call so
all callers immediately fall back to deterministic outputs.

Zero overhead: no HTTP clients, no imports, no network activity.
"""

from __future__ import annotations


class NullLLMProvider:
    """ILLMRefinementProvider implementation that does nothing.

    Satisfies the structural Protocol without any LLM dependency.
    This is the default provider and requires no configuration.
    """

    @property
    def is_enabled(self) -> bool:
        return False

    async def refine_rename_reasoning(
        self,
        original_reasoning: str,
        candidate_name: str,
        file_name: str,
        neighbor_names: list[str],
        content_excerpt: str,
    ) -> None:
        return None

    async def refine_group_label(
        self,
        current_label: str,
        member_file_names: list[str],
        cohesion_score: float,
    ) -> None:
        return None

    async def refine_recommendation_reasoning(
        self,
        original_reasoning: str,
        recommendation_type: str,
        priority: str,
        affected_file_names: list[str],
    ) -> None:
        return None

    async def generate_workspace_summary(
        self,
        health_tier: str,
        overall_score: float,
        group_count: int,
        duplicate_count: int,
        top_recommendation_titles: list[str],
        file_count: int,
        embedded_file_count: int,
    ) -> None:
        return None

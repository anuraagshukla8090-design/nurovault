"""
NeuronVault — LLM Prompt Builder
=================================
Stateless factory for all LLM prompts used by the refinement layer.

Design rules:
- Every prompt is a self-contained string (no Langchain / template engines).
- Input context is always tightly capped (never dump full file content).
- Prompts request JSON output for reliable structured extraction.
- Each method returns a (system_prompt, user_prompt) tuple.
- Prompts are deterministic given the same inputs (auditable).
"""

from __future__ import annotations


class PromptBuilder:
    """Builds all LLM prompts for the NeuronVault refinement layer.

    All methods are static — no state, no dependencies, fully testable.
    """

    # Max characters to include from content excerpts
    _MAX_EXCERPT_CHARS = 200
    # Max neighbor names to include
    _MAX_NEIGHBORS = 5
    # Max affected files to include
    _MAX_AFFECTED = 8

    @staticmethod
    def rename_reasoning(
        candidate_name: str,
        file_name: str,
        neighbor_names: list[str],
        content_excerpt: str,
        original_reasoning: str,
    ) -> tuple[str, str]:
        """Build prompts to refine a rename suggestion reasoning string."""
        neighbors_str = ", ".join(
            f"'{n}'" for n in neighbor_names[:PromptBuilder._MAX_NEIGHBORS]
        ) or "none"
        excerpt = content_excerpt[:PromptBuilder._MAX_EXCERPT_CHARS].strip()

        system = (
            "You are a file organization assistant. Your task is to write a single "
            "clear, specific sentence explaining why a file should be renamed. "
            "Be concrete and reference the actual file names. "
            'Respond with JSON: {"reasoning": "<one sentence>"}'
        )
        user = (
            f"Current filename: '{file_name}'\n"
            f"Suggested rename: '{candidate_name}'\n"
            f"Semantically similar neighbors: {neighbors_str}\n"
            f"Content excerpt: {excerpt or '(not available)'}\n"
            f"Initial reasoning: {original_reasoning}\n\n"
            "Write a single sentence explaining why this rename makes sense. "
            "Be specific about what the file does and how the name aligns with neighbors."
        )
        return system, user

    @staticmethod
    def group_label(
        current_label: str,
        member_file_names: list[str],
        cohesion_score: float,
    ) -> tuple[str, str]:
        """Build prompts to generate a descriptive semantic group label."""
        names_str = ", ".join(f"'{n}'" for n in member_file_names[:10])
        pct = round(cohesion_score * 100)

        system = (
            "You are a file organization assistant. Given a list of related files, "
            "provide a short, descriptive label (3–6 words, title case) that describes "
            "what these files collectively represent. "
            'Respond with JSON: {"label": "<short title-case label>"}'
        )
        user = (
            f"Files in this semantic cluster ({pct}% cohesion): {names_str}\n"
            f"Current label: '{current_label}'\n\n"
            "Provide a concise, descriptive title-case label (e.g. 'Authentication & JWT', "
            "'Database Migration Scripts', 'API Request Handlers')."
        )
        return system, user

    @staticmethod
    def recommendation_reasoning(
        original_reasoning: str,
        recommendation_type: str,
        priority: str,
        affected_file_names: list[str],
    ) -> tuple[str, str]:
        """Build prompts to enrich a recommendation explanation."""
        files_str = ", ".join(
            f"'{n}'" for n in affected_file_names[:PromptBuilder._MAX_AFFECTED]
        )
        extra = (
            f" (+{len(affected_file_names) - PromptBuilder._MAX_AFFECTED} more)"
            if len(affected_file_names) > PromptBuilder._MAX_AFFECTED else ""
        )

        system = (
            "You are a workspace organization advisor. Rewrite the given recommendation "
            "explanation to be clear and actionable in 1–2 sentences. "
            "Reference the specific files involved. "
            'Respond with JSON: {"reasoning": "<1-2 sentences>"}'
        )
        user = (
            f"Recommendation type: {recommendation_type}\n"
            f"Priority: {priority}\n"
            f"Affected files: {files_str}{extra}\n"
            f"Original explanation: {original_reasoning}\n\n"
            "Rewrite as a clear 1–2 sentence explanation that tells the developer "
            "exactly what the issue is and what action to take."
        )
        return system, user

    @staticmethod
    def workspace_summary(
        health_tier: str,
        overall_score: float,
        group_count: int,
        duplicate_count: int,
        top_recommendation_titles: list[str],
        file_count: int,
        embedded_file_count: int,
    ) -> tuple[str, str]:
        """Build prompts to generate a workspace health summary."""
        recs_str = "; ".join(f"'{t}'" for t in top_recommendation_titles[:3]) or "none"
        pct = round(overall_score * 100)
        emb_pct = round(embedded_file_count / max(file_count, 1) * 100)

        system = (
            "You are a workspace intelligence assistant. Write a concise 2–3 sentence "
            "summary of a developer workspace's organization health. "
            "Be specific and actionable. "
            'Respond with JSON: {"summary": "<2-3 sentences>"}'
        )
        user = (
            f"Workspace health: {health_tier} ({pct}%)\n"
            f"Total files: {file_count} ({emb_pct}% semantically indexed)\n"
            f"Semantic groups: {group_count}\n"
            f"Duplicate clusters detected: {duplicate_count}\n"
            f"Top recommendations: {recs_str}\n\n"
            "Write 2–3 sentences summarising the workspace's organization health, "
            "key strengths or weaknesses, and the most important action to take."
        )
        return system, user

"""
NeuronVault — Memory-Augmented Context Assembler
=================================================
Enriches conversational retrieval context with persistent workspace memory.

Architecture:
    MemoryAugmentedContextAssembler
      │
      ├── assemble_with_memory()      Wrap base ContextAssembler + inject memory
      ├── build_project_preamble()    Build project context intro for chat responses
      └── _expand_via_relationships() Add related file IDs from graph traversal

Design principles:
    - The base ContextAssembler retains full authority over retrieval.
      Memory only adds — it never replaces or overrides retrieval results.
    - The project preamble is injected into ConversationalEngine responses
      as a prefix, not as a retrieval hit. The response is still grounded
      in the actual file retrieval results.
    - Relationship expansion adds candidate file IDs for the retrieval
      layer to consider — the ConversationalEngine still scores and ranks.
    - All memory operations are guarded — failures degrade gracefully to
      the base context without crashing the conversational flow.

Preamble generation:
    "This appears to be a Python/FastAPI project. " +
    "Dominant language: Python (142 files). Maturity: developing. "
    Kept concise (<200 chars) to avoid overwhelming conversational responses.

Memory activation:
    A memory item is "activated" by a query if its key or value contains
    words from the query. Activated items are listed in MemoryContext for
    observability — letting operators see which memory influenced a response.
"""

from __future__ import annotations

from typing import TYPE_CHECKING, Any

from neuronvault.core.logging import get_logger
from neuronvault.domain.models.memory import (
    MemoryContext,
    MemoryType,
    ProjectSnapshot,
    WorkspaceMemoryItem,
)

if TYPE_CHECKING:
    from sqlalchemy.ext.asyncio import AsyncSession
    from neuronvault.infrastructure.intelligence.workspace_memory_store import (
        WorkspaceMemoryStore,
    )
    from neuronvault.infrastructure.intelligence.relationship_graph import (
        RelationshipGraph,
    )

logger = get_logger(__name__)

# Max memory items to load for a query
_MAX_MEMORY_ITEMS = 30
# Max expanded file IDs from relationship graph
_MAX_EXPANDED = 15
# Minimum importance to include a memory item in context
_MIN_IMPORTANCE = 0.20
# Minimum words in query to attempt activation matching
_MIN_QUERY_WORDS = 2


class MemoryAugmentedContextAssembler:
    """Enriches chat responses with persistent workspace memory context.

    One instance is held as an application-scoped singleton by Container.

    This class does NOT inherit from ContextAssembler — it wraps it.
    It is injected into ConversationalEngine to enrich the message text
    and to provide expanded file candidate sets.
    """

    def __init__(
        self,
        memory_store: "WorkspaceMemoryStore",
        relationship_graph: "RelationshipGraph",
    ) -> None:
        self._memory = memory_store
        self._graph = relationship_graph

    async def build_memory_context(
        self,
        session: "AsyncSession",
        *,
        workspace_id: str,
        query: str = "",
        result_file_ids: list[str] | None = None,
    ) -> MemoryContext:
        """Build a MemoryContext for a conversational query.

        1. Load workspace memory items (project snapshot + tech stack + active areas).
        2. Filter to items activated by the query terms.
        3. Expand related file IDs via relationship graph (for result_file_ids).
        4. Build a concise project preamble for chat response prefixing.

        All operations are guarded — returns a minimal MemoryContext on failure.
        """
        snapshot: ProjectSnapshot | None = None
        all_items: list[WorkspaceMemoryItem] = []
        activated: list[WorkspaceMemoryItem] = []
        expanded_ids: list[str] = []

        try:
            snapshot = await self._memory.get_project_snapshot(
                session, workspace_id=workspace_id
            )
        except Exception as exc:
            logger.debug("memory_context.snapshot_load_failed", error=str(exc))

        try:
            all_items = await self._memory.get_memory(
                session,
                workspace_id=workspace_id,
                min_importance=_MIN_IMPORTANCE,
                limit=_MAX_MEMORY_ITEMS,
            )
        except Exception as exc:
            logger.debug("memory_context.items_load_failed", error=str(exc))

        # Activate items relevant to the query
        if query and len(query.split()) >= _MIN_QUERY_WORDS:
            activated = self._activate_items(all_items, query)
        else:
            # No query filtering — return top items by importance
            activated = all_items[:10]

        # Expand related files via relationship graph
        if result_file_ids:
            try:
                expanded_ids = await self._expand_via_relationships(
                    session,
                    file_ids=result_file_ids,
                    exclude=set(result_file_ids),
                )
            except Exception as exc:
                logger.debug("memory_context.expand_failed", error=str(exc))

        preamble = self._build_preamble(snapshot, activated, query)
        quality = self._compute_memory_quality(snapshot, all_items)

        logger.debug(
            "memory_context.built",
            workspace_id=workspace_id,
            snapshot=snapshot is not None,
            activated=len(activated),
            expanded=len(expanded_ids),
            quality=round(quality, 3),
        )

        return MemoryContext(
            workspace_id=workspace_id,
            snapshot=snapshot,
            activated_items=tuple(activated),
            project_preamble=preamble,
            relationship_expanded_ids=tuple(expanded_ids),
            memory_quality=round(quality, 3),
        )

    def build_response_prefix(self, memory_context: MemoryContext, query: str) -> str:
        """Build a short project context prefix for a chat response.

        Returns an empty string if no meaningful context is available.
        The prefix is intentionally brief — ≤ 2 sentences.

        Example: "This appears to be a Python/FastAPI project (142 files, developing). "
        """
        if not memory_context.has_project_context:
            return ""
        preamble = memory_context.project_preamble
        if not preamble:
            return ""
        return preamble + " "

    # ── Private helpers ───────────────────────────────────────────────────────

    def _activate_items(
        self,
        items: list[WorkspaceMemoryItem],
        query: str,
    ) -> list[WorkspaceMemoryItem]:
        """Return memory items whose key or value text overlaps with query words.

        Activation is lexical — no embeddings, no LLM. A memory item is
        activated if any query word (>3 chars) appears in the item's key
        or serialized value.
        """
        query_words = {
            w.lower().strip(".,;:!?\"'")
            for w in query.split()
            if len(w.strip(".,;:!?\"'")) > 3
        }
        if not query_words:
            return items[:5]

        activated = []
        for item in items:
            item_text = (item.key + " " + item.value).lower()
            if any(word in item_text for word in query_words):
                activated.append(item)

        # Always include structural facts (tech_stack, project_purpose) if available
        structural = [
            i for i in items
            if i.memory_type in (MemoryType.TECH_STACK, MemoryType.PROJECT_PURPOSE)
            and i not in activated
        ]
        return (activated + structural)[:10]

    async def _expand_via_relationships(
        self,
        session: "AsyncSession",
        *,
        file_ids: list[str],
        exclude: set[str],
    ) -> list[str]:
        """Expand a set of file IDs via the relationship graph.

        For each input file_id, loads related file IDs (same_group,
        semantic_similar). Returns deduplicated IDs not in ``exclude``.
        """
        from neuronvault.domain.models.memory import RelationshipType

        expanded: set[str] = set()
        for fid in file_ids[:5]:  # limit graph traversal to 5 seeds
            related = await self._graph.get_related(
                session,
                file_id=fid,
                relationship_types=[
                    RelationshipType.SAME_GROUP,
                    RelationshipType.SEMANTIC_SIMILAR,
                ],
                min_strength=0.70,
                limit=5,
            )
            for rel in related:
                if rel.target_file_id not in exclude:
                    expanded.add(rel.target_file_id)
            if len(expanded) >= _MAX_EXPANDED:
                break
        return list(expanded)[:_MAX_EXPANDED]

    def _build_preamble(
        self,
        snapshot: ProjectSnapshot | None,
        activated_items: list[WorkspaceMemoryItem],
        query: str,
    ) -> str:
        """Build a concise project context preamble for chat responses."""
        if snapshot is None and not activated_items:
            return ""

        parts = []
        if snapshot:
            desc = snapshot.to_description()
            if desc:
                parts.append(desc)

        # Add activated topic hints
        topic_items = [
            i for i in activated_items
            if i.memory_type == MemoryType.FREQUENT_TOPIC
        ]
        if topic_items:
            topics = [i.key for i in topic_items[:3]]
            parts.append(f"Related topics: {', '.join(topics)}")

        if not parts:
            return ""

        return " | ".join(parts)

    def _compute_memory_quality(
        self,
        snapshot: ProjectSnapshot | None,
        items: list[WorkspaceMemoryItem],
    ) -> float:
        """Compute a quality score [0, 1] for available memory richness."""
        score = 0.0
        if snapshot is not None:
            score += 0.5
            if snapshot.has_tech_stack:
                score += 0.2
            if snapshot.project_purpose:
                score += 0.1
        if items:
            item_score = min(len(items) / 10.0, 0.2)
            score += item_score
        return min(score, 1.0)

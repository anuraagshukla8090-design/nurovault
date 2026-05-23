"""
NeuronVault — In-Memory Vector Store
=======================================
A lightweight, ephemeral vector store for local testing and development.

When to use:
- Unit and integration tests (no file I/O, no external deps)
- Local development without chromadb installed

Limitations:
- Data is lost on process restart.
- Memory usage grows linearly with number of indexed chunks.
- No HNSW index — full linear scan O(n) per query.
  Acceptable for small workspaces (<50k chunks); ChromaDB for production.

Workspace isolation:
    Vectors are partitioned by workspace_id, matching the IVectorStore
    contract.  Each workspace has its own dict so deletes and searches
    never cross workspace boundaries.
"""

from __future__ import annotations

import math
from uuid import UUID

from neuronvault.domain.interfaces.search import IVectorStore
from neuronvault.domain.models.document import DocumentChunk


def _cosine_similarity(v1: list[float], v2: list[float]) -> float:
    """Compute cosine similarity between two equal-length vectors."""
    if not v1 or not v2 or len(v1) != len(v2):
        return 0.0
    dot = sum(a * b for a, b in zip(v1, v2))
    norm_a = math.sqrt(sum(a * a for a in v1))
    norm_b = math.sqrt(sum(b * b for b in v2))
    if norm_a == 0 or norm_b == 0:
        return 0.0
    return dot / (norm_a * norm_b)


class InMemoryVectorStore(IVectorStore):
    """In-memory, workspace-partitioned vector store.

    Storage layout::

        _store[workspace_id][chunk_id] = (DocumentChunk, embedding_vector)
    """

    def __init__(self) -> None:
        # workspace_id -> chunk_id -> (chunk, vector)
        self._store: dict[UUID, dict[UUID, tuple[DocumentChunk, list[float]]]] = {}

    async def upsert(
        self,
        chunks: list[DocumentChunk],
        embeddings: list[list[float]],
        workspace_id: UUID,
    ) -> None:
        if len(chunks) != len(embeddings):
            raise ValueError("chunks and embeddings must have the same length.")
        ws_store = self._store.setdefault(workspace_id, {})
        for chunk, vec in zip(chunks, embeddings):
            ws_store[chunk.id] = (chunk, vec)

    async def delete_for_file(self, file_id: UUID, workspace_id: UUID) -> None:
        ws_store = self._store.get(workspace_id)
        if ws_store is None:
            return
        to_delete = [
            chunk_id
            for chunk_id, (chunk, _) in ws_store.items()
            if chunk.file_id == file_id
        ]
        for chunk_id in to_delete:
            del ws_store[chunk_id]

    async def search_semantic(
        self,
        query_embedding: list[float],
        workspace_id: UUID,
        limit: int = 10,
    ) -> list[tuple[DocumentChunk, float]]:
        ws_store = self._store.get(workspace_id, {})
        results: list[tuple[DocumentChunk, float]] = []
        for chunk, vec in ws_store.values():
            score = _cosine_similarity(query_embedding, vec)
            results.append((chunk, score))

        results.sort(key=lambda x: x[1], reverse=True)
        return results[:limit]

    # ── Diagnostics ───────────────────────────────────────────────────────────

    def chunk_count(self, workspace_id: UUID | None = None) -> int:
        """Return total stored chunks, optionally filtered to one workspace."""
        if workspace_id is not None:
            return len(self._store.get(workspace_id, {}))
        return sum(len(ws) for ws in self._store.values())

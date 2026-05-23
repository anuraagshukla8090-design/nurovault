"""
NeuronVault — ChromaDB Persistent Vector Store
================================================
Implements IVectorStore using ChromaDB's PersistentClient for durable
semantic vector storage that survives process restarts.

Collection strategy:
    One Chroma collection per workspace, named ``ws_{workspace_id_hex}``.
    Using the hex UUID (no hyphens) avoids Chroma's collection-name
    restrictions while keeping names deterministic and human-readable.

    Example: workspace "3f2504e0-4f89-11d3-9a0c-0305e82c3301"
             → collection "ws_3f2504e04f8911d39a0c0305e82c3301"

Metadata stored per vector:
    - ``chunk_id``    (str): UUID of the DocumentChunk
    - ``file_id``     (str): UUID of the source FileNode
    - ``chunk_index`` (int): sequential position within the file
    - ``start_char``  (int): character offset in original source (for highlighting)

Thread-safety:
    chromadb.PersistentClient is *not* thread-safe for concurrent writes to
    the same collection.  We rely on the SemanticWorker's asyncio.Semaphore to
    serialise concurrent upserts for the same file.  Cross-file, cross-workspace
    concurrency is safe because each goes to a different collection.

    All blocking Chroma calls are executed in an executor (never on event loop).

Optional dependency:
    pip install "neuronvault[vector]"
    # or: pip install chromadb>=0.5.0

If chromadb is not installed, instantiation raises ImportError with a clear hint.
"""

from __future__ import annotations

import asyncio
from pathlib import Path
from typing import TYPE_CHECKING
from uuid import UUID

from neuronvault.core.logging import get_logger
from neuronvault.domain.interfaces.search import IVectorStore
from neuronvault.domain.models.document import DocumentChunk

if TYPE_CHECKING:
    pass  # chromadb imported lazily below

logger = get_logger(__name__)


def _workspace_collection_name(workspace_id: UUID) -> str:
    """Derive a Chroma-safe collection name from a workspace UUID."""
    return f"ws_{workspace_id.hex}"


class ChromaVectorStore(IVectorStore):
    """Persistent, workspace-partitioned vector store backed by ChromaDB.

    Implements the IVectorStore ABC.  All Chroma I/O runs in a thread-pool
    executor to keep the asyncio event loop non-blocking.
    """

    def __init__(self, persist_path: str | Path) -> None:
        self._persist_path = Path(persist_path)
        # Lazy — client created on first use
        self._client: object | None = None

    # ── IVectorStore implementation ───────────────────────────────────────────

    async def upsert(
        self,
        chunks: list[DocumentChunk],
        embeddings: list[list[float]],
        workspace_id: UUID,
    ) -> None:
        """Persist chunks and their embeddings to the workspace collection.

        Idempotent: calling again with the same chunk IDs overwrites the
        existing vectors (Chroma's ``upsert`` semantics).
        """
        if not chunks:
            return
        if len(chunks) != len(embeddings):
            raise ValueError("chunks and embeddings must have the same length.")

        ids = [str(c.id) for c in chunks]
        documents = [c.text for c in chunks]
        metadatas = [
            {
                "file_id": str(c.file_id),
                "chunk_index": c.index,
                "start_char": c.metadata.get("start_char_index", 0),
            }
            for c in chunks
        ]

        collection_name = _workspace_collection_name(workspace_id)
        loop = asyncio.get_running_loop()

        def _do_upsert() -> None:
            col = self._get_or_create_collection(collection_name)
            col.upsert(  # type: ignore[attr-defined]
                ids=ids,
                embeddings=embeddings,
                documents=documents,
                metadatas=metadatas,
            )

        await loop.run_in_executor(None, _do_upsert)
        logger.debug(
            "vector_store.upserted",
            backend="chromadb",
            workspace_id=str(workspace_id),
            num_chunks=len(chunks),
        )

    async def delete_for_file(self, file_id: UUID, workspace_id: UUID) -> None:
        """Remove all vectors for a given file from its workspace collection."""
        collection_name = _workspace_collection_name(workspace_id)
        loop = asyncio.get_running_loop()

        def _do_delete() -> None:
            col = self._get_or_create_collection(collection_name)
            col.delete(where={"file_id": str(file_id)})  # type: ignore[attr-defined]

        await loop.run_in_executor(None, _do_delete)
        logger.debug(
            "vector_store.deleted_file",
            backend="chromadb",
            workspace_id=str(workspace_id),
            file_id=str(file_id),
        )

    async def search_semantic(
        self,
        query_embedding: list[float],
        workspace_id: UUID,
        limit: int = 10,
    ) -> list[tuple[DocumentChunk, float]]:
        """Perform ANN similarity search within a workspace.

        Returns:
            List of (DocumentChunk, cosine_distance) tuples sorted by
            distance ascending (lower = more similar).

            Note: Chroma returns *distances* (not similarities) by default.
            We convert to a similarity score in [0, 1]:
                similarity = 1 - distance   (for cosine distance ∈ [0, 2])
            Values are clamped to [0, 1].
        """
        collection_name = _workspace_collection_name(workspace_id)
        loop = asyncio.get_running_loop()
        n_results = min(limit, max(1, limit))

        def _do_query() -> dict:  # type: ignore[type-arg]
            col = self._get_or_create_collection(collection_name)
            # Guard: can't query more results than items in collection
            count = col.count()  # type: ignore[attr-defined]
            if count == 0:
                return {"ids": [[]], "documents": [[]], "metadatas": [[]], "distances": [[]]}
            actual_n = min(n_results, count)
            return col.query(  # type: ignore[attr-defined]
                query_embeddings=[query_embedding],
                n_results=actual_n,
                include=["documents", "metadatas", "distances"],
            )

        raw = await loop.run_in_executor(None, _do_query)

        results: list[tuple[DocumentChunk, float]] = []
        ids = raw.get("ids", [[]])[0]
        documents = raw.get("documents", [[]])[0]
        metadatas = raw.get("metadatas", [[]])[0]
        distances = raw.get("distances", [[]])[0]

        for chunk_id_str, doc_text, meta, dist in zip(ids, documents, metadatas, distances):
            # Convert cosine distance → similarity score
            similarity = max(0.0, min(1.0, 1.0 - (dist / 2.0)))
            chunk = DocumentChunk(
                id=UUID(chunk_id_str),
                file_id=UUID(meta["file_id"]),
                text=doc_text,
                index=int(meta.get("chunk_index", 0)),
                metadata={"start_char_index": int(meta.get("start_char", 0))},
            )
            results.append((chunk, similarity))

        # Already sorted by distance ascending from Chroma, so similarity is descending
        return results

    # ── Private helpers ───────────────────────────────────────────────────────

    def _get_client(self) -> object:
        """Return (or create) the Chroma persistent client."""
        if self._client is None:
            try:
                import chromadb  # type: ignore[import]
            except ImportError as exc:
                raise ImportError(
                    "chromadb is not installed. "
                    "Run: pip install 'neuronvault[vector]'  "
                    "or:  pip install chromadb>=0.5.0"
                ) from exc

            self._persist_path.mkdir(parents=True, exist_ok=True)
            self._client = chromadb.PersistentClient(path=str(self._persist_path))
            logger.info(
                "vector_store.client_ready",
                backend="chromadb",
                path=str(self._persist_path),
            )
        return self._client

    def _get_or_create_collection(self, name: str) -> object:
        """Return the named collection, creating it if it does not exist."""
        client = self._get_client()
        return client.get_or_create_collection(  # type: ignore[attr-defined]
            name=name,
            metadata={"hnsw:space": "cosine"},
        )

    # ── Diagnostics ───────────────────────────────────────────────────────────

    async def chunk_count(self, workspace_id: UUID) -> int:
        """Return the number of stored vectors for a workspace (for debugging)."""
        collection_name = _workspace_collection_name(workspace_id)
        loop = asyncio.get_running_loop()

        def _count() -> int:
            col = self._get_or_create_collection(collection_name)
            return col.count()  # type: ignore[attr-defined, no-any-return]

        return await loop.run_in_executor(None, _count)

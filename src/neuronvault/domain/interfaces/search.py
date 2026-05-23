"""
NeuronVault — Search and Retrieval Interfaces
================================================
Defines abstractions for keyword search, semantic search,
chunking, and embedding generation.

Design note on IVectorStore:
    All vector operations are scoped to a workspace_id.  This is required
    because different vector backends implement workspace isolation in
    different ways:
    - ChromaDB: one collection per workspace
    - Qdrant: one collection per workspace or payload-filtered queries
    - pgvector: workspace_id column filter

    Passing workspace_id explicitly (rather than baking it into instance
    state) keeps each provider stateless and allows a single IVectorStore
    instance to serve multiple workspaces concurrently — which matches the
    real usage pattern (one store, N workspaces).

Design note on ISearchScorer:
    The scorer slot is intentionally a Protocol (not an ABC) so lightweight
    re-ranking functions (pure lambdas, dataclass methods) can satisfy it
    without inheriting from a base class.  This will be used in Phase 2
    for Reciprocal Rank Fusion (RRF) and cross-encoder re-ranking.
"""

from __future__ import annotations

from abc import ABC, abstractmethod
from typing import Protocol
from uuid import UUID

from neuronvault.domain.models.document import DocumentChunk, SearchHit


class IChunker(Protocol):
    """Protocol for splitting text into granular DocumentChunks."""

    def split_text(self, text: str, file_id: UUID) -> list[DocumentChunk]:
        """Split a raw string into a list of chunks."""
        ...


class IEmbeddingProvider(Protocol):
    """Protocol for generating vector embeddings.

    All implementations must be safe to call from an async context.
    Synchronous model inference MUST be wrapped in run_in_executor.
    """

    @property
    def dimensions(self) -> int:
        """The dimensionality of the vectors produced by this provider."""
        ...

    async def embed_query(self, text: str) -> list[float]:
        """Embed a single query string."""
        ...

    async def embed_documents(self, texts: list[str]) -> list[list[float]]:
        """Embed a batch of document strings."""
        ...


class ISearchRepository(ABC):
    """Interface for keyword-based retrieval and chunk persistence (FTS)."""

    @abstractmethod
    async def save_chunks(self, chunks: list[DocumentChunk]) -> None:
        """Persist chunks to the database and update the FTS index."""
        ...

    @abstractmethod
    async def delete_chunks_for_file(self, file_id: UUID) -> None:
        """Delete all chunks associated with a specific file."""
        ...

    @abstractmethod
    async def get_chunks_for_file(
        self, file_id: UUID, *, limit: int | None = None
    ) -> list[DocumentChunk]:
        """Return stored chunks for a specific file, ordered by chunk_index.

        Args:
            file_id: The file whose chunks to retrieve.
            limit:   Optional cap on number of chunks returned (None = all).

        Returns:
            List of DocumentChunk ordered by chunk_index ascending.
            Empty list if the file has not been indexed yet.

        Used by ContextAssembler to extract representative content from a
        file's indexed chunks without loading the full file from disk.
        Keeps the assembler infrastructure-agnostic — no direct ORM access.
        """
        ...

    @abstractmethod
    async def search_keyword(
        self, query: str, workspace_id: UUID, limit: int = 10, offset: int = 0
    ) -> list[SearchHit]:
        """Perform a full-text search against the persisted chunks in a workspace."""
        ...


class ISearchScorer(Protocol):
    """Protocol for scoring or fusing search results.

    Implementations include:
    - Reciprocal Rank Fusion (RRF) for keyword+semantic fusion
    - Cross-encoder re-ranking (Phase 3)
    - Simple score normalisation

    Each scorer receives hits from one or more retrieval paths and returns
    a single merged, re-ranked list.
    """

    def score(
        self,
        keyword_hits: list[SearchHit],
        semantic_hits: list[SearchHit],
    ) -> list[SearchHit]:
        """Fuse and re-rank keyword and semantic hits into one ordered list."""
        ...


class IVectorStore(ABC):
    """Interface for workspace-scoped semantic vector retrieval.

    All methods accept a ``workspace_id`` so the store can route to the
    correct backend partition (collection, namespace, or filtered index)
    without needing one store instance per workspace.

    All implementations must be async-safe.  Synchronous backends
    (e.g. chromadb PersistentClient) MUST wrap calls in run_in_executor.
    """

    @abstractmethod
    async def upsert(
        self,
        chunks: list[DocumentChunk],
        embeddings: list[list[float]],
        workspace_id: UUID,
    ) -> None:
        """Store chunks and their corresponding vectors.

        Must be idempotent — re-upserting the same chunk.id is safe.
        """
        ...

    @abstractmethod
    async def delete_for_file(self, file_id: UUID, workspace_id: UUID) -> None:
        """Delete all vectors associated with a specific file."""
        ...

    @abstractmethod
    async def search_semantic(
        self,
        query_embedding: list[float],
        workspace_id: UUID,
        limit: int = 10,
    ) -> list[tuple[DocumentChunk, float]]:
        """Perform a similarity search within a workspace.

        Returns:
            List of (chunk, score) tuples sorted by score descending.
            Score is cosine similarity in [0, 1] or provider-equivalent.
        """
        ...

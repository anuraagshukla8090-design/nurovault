"""
NeuronVault — Semantic Indexing Use Cases
===========================================
Orchestrates the chunking, embedding, and storing of file content into
both the FTS repository (keyword search) and the vector store (semantic search).

Flow:
    SemanticWorker receives FileIndexed event
        → IndexChunksUseCase.execute(file_id)
            1. Load FileNode from DB (is_indexed=True guaranteed by event ordering)
            2. Read raw text from disk (in executor, non-blocking)
            3. Delete stale chunks/vectors for this file (idempotent safety)
            4. IChunker.split_text() → list[DocumentChunk]
            5. IEmbeddingProvider.embed_documents() → list[list[float]]
            6. ISearchRepository.save_chunks() → FTS index updated
            7. IVectorStore.upsert(workspace_id) → vectors persisted
            8. node.mark_embedded(), file_repo.save(node)

Workspace routing:
    The workspace_id is extracted from the FileNode domain entity and passed
    explicitly to vector_store.upsert() / delete_for_file() so the store can
    route to the correct backend partition without needing per-workspace instances.

Debug metadata added to each chunk:
    - ``start_char_index``: character offset within original file (from chunker)
    - ``num_chunks``: total chunks produced from this file
    Both are logged at INFO level for observability.
"""

from __future__ import annotations

import asyncio
from uuid import UUID

from neuronvault.core.exceptions import NotFoundError
from neuronvault.core.logging import get_logger
from neuronvault.domain.interfaces.file_node_repository import IFileNodeRepository
from neuronvault.domain.interfaces.search import (
    IChunker,
    IEmbeddingProvider,
    ISearchRepository,
    IVectorStore,
)
from neuronvault.domain.value_objects.identifiers import FileId

logger = get_logger(__name__)


class IndexChunksUseCase:
    """Processes a parsed file into search chunks and semantic vectors.

    Triggered asynchronously by the SemanticWorker when a FileIndexed event
    arrives (i.e. after the indexing worker has committed is_indexed=True).

    This use case is idempotent: re-running it for the same file_id clears
    old chunks and vectors before writing new ones.
    """

    def __init__(
        self,
        file_repo: IFileNodeRepository,
        search_repo: ISearchRepository,
        vector_store: IVectorStore,
        chunker: IChunker,
        embedding_provider: IEmbeddingProvider,
    ) -> None:
        self._file_repo = file_repo
        self._search_repo = search_repo
        self._vector_store = vector_store
        self._chunker = chunker
        self._embedding_provider = embedding_provider

    async def execute(self, file_id: str) -> None:
        """Run the full semantic indexing pipeline for a single file.

        Args:
            file_id: String UUID of the FileNode to process.

        Raises:
            NotFoundError: If the file does not exist in the DB or on disk.
        """
        fid = FileId.from_str(file_id)

        # ── 1. Fetch file node ────────────────────────────────────────────────
        node = await self._file_repo.get_by_id(fid)
        if node is None or node.is_deleted:
            raise NotFoundError(f"File {file_id!r} not found or deleted.")

        workspace_uuid: UUID = UUID(str(node.workspace_id))

        # Directories and binary files that the parser could not extract text
        # from will never have is_indexed=True.  Skip silently.
        if node.is_directory or not node.is_indexed:
            logger.debug(
                "semantic_indexing.skipped_unindexable",
                file_id=file_id,
                is_directory=node.is_directory,
                is_indexed=node.is_indexed,
            )
            return

        # ── 2. Read raw text from disk (non-blocking) ─────────────────────────
        path = node.path
        if not path.exists():
            raise NotFoundError(f"File path {path} does not exist on disk.")

        loop = asyncio.get_running_loop()
        try:
            content: str = await loop.run_in_executor(
                None, lambda: path.read_text(encoding="utf-8", errors="ignore")
            )
        except Exception as exc:
            logger.error(
                "semantic_indexing.read_failed",
                file_id=file_id,
                path=str(path),
                error=str(exc),
            )
            return

        # ── 3. Clear stale chunks/vectors (idempotent safety) ─────────────────
        await self._search_repo.delete_chunks_for_file(fid.value)
        await self._vector_store.delete_for_file(fid.value, workspace_uuid)

        # ── 4. Chunk text ─────────────────────────────────────────────────────
        chunks = self._chunker.split_text(content, fid.value)
        if not chunks:
            logger.debug("semantic_indexing.no_chunks_extracted", file_id=file_id)
            # Mark as embedded even if no text — processing is complete
            node.mark_embedded()
            await self._file_repo.save(node)
            return

        logger.debug(
            "semantic_indexing.chunks_produced",
            file_id=file_id,
            num_chunks=len(chunks),
            avg_chunk_len=sum(len(c.text) for c in chunks) // len(chunks),
        )

        # ── 5. Embed chunks ───────────────────────────────────────────────────
        texts_to_embed = [chunk.text for chunk in chunks]
        try:
            embeddings = await self._embedding_provider.embed_documents(texts_to_embed)
        except Exception as exc:
            logger.error(
                "semantic_indexing.embed_failed",
                file_id=file_id,
                num_chunks=len(chunks),
                error=str(exc),
            )
            return

        if len(embeddings) != len(chunks):
            logger.error(
                "semantic_indexing.embedding_count_mismatch",
                file_id=file_id,
                expected=len(chunks),
                got=len(embeddings),
            )
            return

        # ── 6. Persist to FTS (keyword search) ───────────────────────────────
        await self._search_repo.save_chunks(chunks)

        # ── 7. Persist to vector store (semantic search) ──────────────────────
        await self._vector_store.upsert(chunks, embeddings, workspace_uuid)

        # ── 8. Update FileNode status ─────────────────────────────────────────
        node.mark_embedded()
        await self._file_repo.save(node)

        logger.info(
            "semantic_indexing.completed",
            file_id=file_id,
            workspace_id=str(workspace_uuid),
            num_chunks=len(chunks),
            embedding_dims=len(embeddings[0]) if embeddings else 0,
        )

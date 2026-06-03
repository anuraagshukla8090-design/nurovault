"""
NeuronVault — Semantic Indexing Use Cases
===========================================
Orchestrates the chunking, embedding, and storing of file content into
both the FTS repository (keyword search) and the vector store (semantic search).

Flow:
    SemanticWorker receives FileIndexed event
        → IndexChunksUseCase.execute(file_id)
            1. Load FileNode from DB (is_indexed=True guaranteed by event ordering)
            2. Re-parse the file to get accurate content + source_format
               (uses ParserRegistry if available, falls back to text read)
            3. Delete stale chunks/vectors for this file (idempotent safety)
            4. FormatAwareChunker.split_parsed(content, fid, source_format) OR
               IChunker.split_text() for legacy chunkers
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
from pathlib import Path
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

        # ── 2. Obtain file content + source_format ────────────────────────────
        path = node.path
        if not path.exists():
            raise NotFoundError(f"File path {path} does not exist on disk.")

        content, source_format = await self._get_content(path, node.mime_type)
        if content is None:
            return

        # ── 3. Clear stale chunks/vectors (idempotent safety) ─────────────────
        await self._search_repo.delete_chunks_for_file(fid.value)
        await self._vector_store.delete_for_file(fid.value, workspace_uuid)

        # ── 4. Chunk text (format-aware if FormatAwareChunker is available) ──
        chunks = self._chunk_content(content, fid.value, source_format)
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
            source_format=source_format,
        )

    # ── Private helpers ───────────────────────────────────────────────────────

    async def _get_content(
        self,
        path: Path,
        mime_type: str | None,
    ) -> tuple[str | None, str]:
        """Obtain file content and source_format for chunking.

        For binary/document formats (PDF, DOCX, etc.), re-parses via
        ParserRegistry to get structured content. For plain text/code files,
        reads as UTF-8 text (fast path, avoids double-parsing).

        Returns:
            (content, source_format) — content is None if extraction failed.
        """
        source_format = _mime_to_source_format(mime_type)
        _TEXT_FORMATS = {"text", "code", "structured"}

        # Fast path: text/code content can be read directly
        if source_format in _TEXT_FORMATS:
            try:
                loop = asyncio.get_running_loop()
                content: str = await loop.run_in_executor(
                    None, lambda: path.read_text(encoding="utf-8", errors="ignore")
                )
                return content, source_format
            except Exception as exc:
                logger.error(
                    "semantic_indexing.read_failed",
                    path=str(path),
                    error=str(exc),
                )
                return None, source_format

        # Document/image formats — re-parse for accurate structured content
        try:
            from neuronvault.infrastructure.parsers.registry import ParserRegistry
            registry = ParserRegistry.build_default()
            if registry.can_parse(path):
                parser = registry.get_parser(path)
                parse_result = await parser.parse(path)
                return parse_result.content, parse_result.source_format
        except Exception as exc:
            logger.warning(
                "semantic_indexing.reparse_failed",
                path=str(path),
                error=str(exc),
            )

        # Final fallback: raw text read
        try:
            loop = asyncio.get_running_loop()
            content = await loop.run_in_executor(
                None, lambda: path.read_text(encoding="utf-8", errors="ignore")
            )
            return content, source_format
        except Exception as exc:
            logger.error(
                "semantic_indexing.read_failed_fallback",
                path=str(path),
                error=str(exc),
            )
            return None, source_format

    def _chunk_content(
        self,
        content: str,
        file_id: UUID,
        source_format: str,
    ) -> list:
        """Chunk content using format-aware strategy if available.

        Detects FormatAwareChunker by duck-typing (split_parsed method).
        Falls back to split_text() for RuleBasedChunker compatibility.
        """
        from neuronvault.infrastructure.indexing.chunkers import FormatAwareChunker

        if isinstance(self._chunker, FormatAwareChunker):
            return self._chunker.split_parsed(content, file_id, source_format)
        # Legacy chunker: use plain split_text
        return self._chunker.split_text(content, file_id)


# ── Utilities ─────────────────────────────────────────────────────────────────


def _mime_to_source_format(mime_type: str | None) -> str:
    """Derive source_format string from a MIME type.

    Used by IndexChunksUseCase to determine which chunking strategy to apply
    based on the mime_type stored in FileNode after initial indexing.
    """
    if not mime_type:
        return "text"

    _MIME_MAP: dict[str, str] = {
        "application/pdf": "pdf",
        "application/vnd.openxmlformats-officedocument.wordprocessingml.document": "docx",
        "application/vnd.openxmlformats-officedocument.spreadsheetml.sheet": "xlsx",
        "application/vnd.openxmlformats-officedocument.presentationml.presentation": "pptx",
        "application/vnd.oasis.opendocument.text": "odt",
        "application/vnd.oasis.opendocument.spreadsheet": "xlsx",
        "application/json": "structured",
        "text/csv": "structured",
        "text/tab-separated-values": "structured",
        "application/xml": "structured",
        "image/png": "image",
        "image/jpeg": "image",
        "image/gif": "image",
        "image/bmp": "image",
        "image/webp": "image",
        "image/tiff": "image",
        "image/svg+xml": "image",
        "text/x-python": "code",
        "application/javascript": "code",
        "application/typescript": "code",
        "text/x-go": "code",
        "text/x-rust": "code",
        "text/x-java": "code",
        "text/x-c++": "code",
        "text/x-c": "code",
        "text/x-csharp": "code",
        "text/markdown": "text",
        "text/plain": "text",
        "text/html": "code",
        "text/css": "code",
        "application/sql": "code",
    }
    return _MIME_MAP.get(mime_type, "text")


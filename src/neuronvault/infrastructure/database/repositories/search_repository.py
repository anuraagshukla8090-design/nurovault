"""
NeuronVault — Search Repository
================================
Implements ISearchRepository using SQLAlchemy and SQLite FTS5.
"""

from __future__ import annotations

import json
import re as _re
from uuid import UUID

from sqlalchemy import delete, text
from sqlalchemy.ext.asyncio import AsyncSession

from neuronvault.domain.interfaces.search import ISearchRepository
from neuronvault.domain.models.document import DocumentChunk, SearchHit
from neuronvault.infrastructure.database.models import DocumentChunkModel


# ── FTS5 query sanitisation ────────────────────────────────────────────────────

# FTS5 reserved characters that cause parse errors in natural-language queries
_FTS5_SPECIAL_CHARS = _re.compile(r'[*^~()\[\]]')
# Remove trailing punctuation characters (e.g. "?" in "how does X work?")
_FTS5_TRAILING_PUNCT = _re.compile(r'[?!.,]+')
# Collapse multiple whitespace runs
_FTS5_COLLAPSE_SPACES = _re.compile(r'\s+')


def _sanitise_fts5_query(query: str) -> str:
    """Strip FTS5 special characters from a natural-language query.

    Removes characters that cause FTS5 syntax errors when the query comes
    from a natural-language question (e.g., "how does X work?").

    Double-quoted phrases are preserved only when they form valid pairs.
    Returns the cleaned string, or an empty string if nothing remains.
    """
    sanitised = _FTS5_SPECIAL_CHARS.sub(' ', query)
    sanitised = _FTS5_TRAILING_PUNCT.sub(' ', sanitised)
    # Remove unpaired double-quotes
    if sanitised.count('"') % 2 != 0:
        sanitised = sanitised.replace('"', '')
    sanitised = _FTS5_COLLAPSE_SPACES.sub(' ', sanitised).strip()
    return sanitised


class SearchRepository(ISearchRepository):
    """SQLAlchemy implementation of ISearchRepository."""

    def __init__(self, session: AsyncSession) -> None:
        self._session = session

    async def save_chunks(self, chunks: list[DocumentChunk]) -> None:
        if not chunks:
            return

        # Insert chunks. Triggers automatically update the FTS table.
        for chunk in chunks:
            model = DocumentChunkModel(
                id=str(chunk.id),
                file_id=str(chunk.file_id),
                text=chunk.text,
                chunk_index=chunk.index,
                metadata_json=chunk.metadata,
            )
            self._session.add(model)

    async def delete_chunks_for_file(self, file_id: UUID) -> None:
        stmt = delete(DocumentChunkModel).where(DocumentChunkModel.file_id == str(file_id))
        await self._session.execute(stmt)

    async def get_chunks_for_file(
        self, file_id: UUID, *, limit: int | None = None
    ) -> list[DocumentChunk]:
        """Return all stored chunks for a file, ordered by chunk_index."""
        sql_text = """
            SELECT id, file_id, text, chunk_index, metadata_json
            FROM document_chunks
            WHERE file_id = :file_id
            ORDER BY chunk_index ASC
        """
        if limit is not None:
            sql_text += f" LIMIT {int(limit)}"

        result = await self._session.execute(
            text(sql_text), {"file_id": str(file_id)}
        )
        chunks: list[DocumentChunk] = []
        for row in result.mappings():
            chunks.append(
                DocumentChunk(
                    id=UUID(row["id"]),
                    file_id=UUID(row["file_id"]),
                    text=row["text"],
                    index=row["chunk_index"],
                    metadata=(
                        json.loads(row["metadata_json"])
                        if isinstance(row["metadata_json"], str)
                        else (row["metadata_json"] or {})
                    ),
                )
            )
        return chunks

    async def search_keyword(
        self, query: str, workspace_id: UUID, limit: int = 10, offset: int = 0
    ) -> list[SearchHit]:
        """Perform full-text search using SQLite FTS5 MATCH scoped to a workspace.

        The query is sanitised before being sent to FTS5 to avoid syntax errors
        from natural-language punctuation (question marks, wildcards, etc.).
        """
        sanitised = _sanitise_fts5_query(query)
        if not sanitised:
            return []

        # Join FTS table with main chunks table and file_nodes table.
        # FTS5 rank is negative BM25 by default, so we negate it for a positive score.
        sql = text(
            """
            SELECT 
                c.id, c.file_id, c.text, c.chunk_index, c.metadata_json,
                fn.name as file_name, fn.path as file_path,
                -fts.rank as score
            FROM document_chunks c
            JOIN document_chunks_fts fts ON c.id = fts.id
            JOIN file_nodes fn ON c.file_id = fn.id
            WHERE document_chunks_fts MATCH :query
              AND fn.workspace_id = :workspace_id
              AND fn.deleted_at IS NULL
            ORDER BY fts.rank
            LIMIT :limit OFFSET :offset
            """
        )

        result = await self._session.execute(
            sql,
            {
                "query": sanitised,
                "workspace_id": str(workspace_id),
                "limit": limit,
                "offset": offset,
            },
        )

        hits = []
        for row in result.mappings():
            chunk = DocumentChunk(
                id=UUID(row["id"]),
                file_id=UUID(row["file_id"]),
                text=row["text"],
                index=row["chunk_index"],
                metadata=(
                    json.loads(row["metadata_json"])
                    if isinstance(row["metadata_json"], str)
                    else row["metadata_json"]
                ),
            )
            hits.append(
                SearchHit(
                    chunk=chunk,
                    score=float(row["score"]),
                    file_name=row["file_name"],
                    file_path=row["file_path"],
                )
            )

        return hits

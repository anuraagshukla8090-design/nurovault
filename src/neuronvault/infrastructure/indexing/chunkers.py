"""
NeuronVault --- Rule-Based Chunker
===================================
A deterministic text splitter based on paragraph boundaries and character counts.

Root-cause note (fixed here):
    The previous version used r"\\\\n\\\\s*\\\\n" which --- inside a raw string --- is a
    4-character literal sequence: backslash, n, backslash, s... It never matched
    actual newlines (\n) in real files.  The correct pattern is r"\n\s*\n".
    Similarly, the accumulator joined paragraphs with the literal string "\\\\n\\\\n"
    (two escaped chars) instead of a real double-newline.  Both are fixed below.

Chunk metadata:
    Each DocumentChunk carries ``start_char_index`` in its metadata dict, which
    records the character offset of the chunk's first character in the original
    source text.  This enables future features like result highlighting and
    source attribution without re-reading the file.

Overlap behaviour:
    When a paragraph boundary forces a new chunk, the last ``chunk_overlap``
    characters of the previous chunk are prepended as context to the next one.
    This ensures sentence-level continuity across chunk boundaries.
"""

from __future__ import annotations

import re
from uuid import UUID

from neuronvault.domain.interfaces.search import IChunker
from neuronvault.domain.models.document import DocumentChunk


class RuleBasedChunker(IChunker):
    """Splits text deterministically by paragraphs, falling back to character limits.

    Provides configurable chunk size and overlap without relying on tokenizer models.
    Paragraph boundaries (double-newlines) are always preferred split points; hard
    character-limit splits are a fallback for very long paragraphs.
    """

    # Regex for one or more blank lines (handles \\r\\n too)
    _PARA_SPLIT = re.compile(r"\n\s*\n")

    def __init__(self, chunk_size: int = 1000, chunk_overlap: int = 200) -> None:
        if chunk_overlap >= chunk_size:
            raise ValueError(
                f"chunk_overlap ({chunk_overlap}) must be less than chunk_size ({chunk_size})"
            )
        self.chunk_size = chunk_size
        self.chunk_overlap = chunk_overlap

    # ── Public API ────────────────────────────────────────────────────────────

    def split_text(self, text: str, file_id: UUID) -> list[DocumentChunk]:
        """Split text into overlapping chunks respecting paragraph boundaries.

        Args:
            text: Raw file content (UTF-8 string).
            file_id: UUID of the source FileNode, embedded in each chunk.

        Returns:
            Ordered list of DocumentChunk objects.  Empty list if text is blank.
        """
        if not text or not text.strip():
            return []

        paragraphs = self._split_into_paragraphs(text)
        return self._assemble_chunks(paragraphs, file_id, original_text=text)

    # ── Internal helpers ──────────────────────────────────────────────────────

    def _split_into_paragraphs(self, text: str) -> list[tuple[str, int]]:
        """Return (paragraph_text, start_char_offset) pairs."""
        paragraphs: list[tuple[str, int]] = []
        cursor = 0

        for match in self._PARA_SPLIT.finditer(text):
            para = text[cursor : match.start()].strip()
            if para:
                # Record offset of stripped content within the original text
                offset = text.index(para, cursor)
                paragraphs.append((para, offset))
            cursor = match.end()

        # Trailing paragraph after last blank-line separator
        tail = text[cursor:].strip()
        if tail:
            offset = text.index(tail, cursor)
            paragraphs.append((tail, offset))

        return paragraphs

    def _assemble_chunks(
        self,
        paragraphs: list[tuple[str, int]],
        file_id: UUID,
        *,
        original_text: str,
    ) -> list[DocumentChunk]:
        """Greedily accumulate paragraphs into fixed-size chunks with overlap."""
        chunks: list[DocumentChunk] = []
        current_parts: list[str] = []    # paragraph texts in the current chunk
        current_len = 0
        current_start: int = 0            # char offset of this chunk's first char
        chunk_index = 0

        for para, para_offset in paragraphs:
            # --- paragraph is wider than chunk_size: hard-split it ---
            if len(para) > self.chunk_size:
                # Flush whatever is accumulated first
                if current_parts:
                    chunk_text = "\n\n".join(current_parts)
                    chunks.append(
                        self._make_chunk(
                            chunk_text, chunk_index, file_id, current_start
                        )
                    )
                    chunk_index += 1
                    current_parts = []
                    current_len = 0

                # Hard-split the oversized paragraph with stride
                stride = max(1, self.chunk_size - self.chunk_overlap)
                start = 0
                while start < len(para):
                    piece = para[start : start + self.chunk_size]
                    piece_offset = para_offset + start
                    chunks.append(
                        self._make_chunk(piece, chunk_index, file_id, piece_offset)
                    )
                    chunk_index += 1
                    start += stride

                # Begin new accumulation with the overlap tail of this paragraph
                overlap_text = para[-(self.chunk_overlap) :] if len(para) > self.chunk_overlap else para
                current_parts = [overlap_text]
                current_len = len(overlap_text)
                # Start offset of the overlap prefix in the original text
                current_start = para_offset + max(0, len(para) - self.chunk_overlap)
                continue

            # --- paragraph fits in chunk_size ---
            # Separator cost: "\n\n" = 2 chars if accumulator is non-empty
            sep_cost = 2 if current_parts else 0
            if current_len + sep_cost + len(para) > self.chunk_size and current_parts:
                # Flush current accumulation
                chunk_text = "\n\n".join(current_parts)
                chunks.append(
                    self._make_chunk(chunk_text, chunk_index, file_id, current_start)
                )
                chunk_index += 1

                # Carry overlap: take last ``chunk_overlap`` chars of current text
                overlap_tail = chunk_text[-self.chunk_overlap :]
                current_parts = [overlap_tail, para]
                current_len = len(overlap_tail) + 2 + len(para)
                # Offset of the overlap tail within the original text
                current_start = max(0, current_start + len(chunk_text) - self.chunk_overlap)
            else:
                if not current_parts:
                    current_start = para_offset
                current_parts.append(para)
                current_len += sep_cost + len(para)

        # Flush final accumulation
        if current_parts:
            chunk_text = "\n\n".join(current_parts)
            chunks.append(
                self._make_chunk(chunk_text, chunk_index, file_id, current_start)
            )

        return chunks

    @staticmethod
    def _make_chunk(
        text: str,
        index: int,
        file_id: UUID,
        start_char_index: int,
    ) -> DocumentChunk:
        return DocumentChunk(
            file_id=file_id,
            text=text.strip(),
            index=index,
            metadata={"start_char_index": start_char_index},
        )

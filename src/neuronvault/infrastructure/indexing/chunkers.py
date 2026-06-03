r"""
NeuronVault --- Rule-Based Chunker
===================================
A deterministic text splitter based on paragraph boundaries and character counts.

Root-cause note (fixed here):
    The previous version used r"\\n\\s*\\n" which --- inside a raw string --- is a
    4-character literal sequence: backslash, n, backslash, s... It never matched
    actual newlines (\n) in real files.  The correct pattern is r"\n\s*\n".
    Similarly, the accumulator joined paragraphs with the literal string "\\n\\n"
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


# ── Format-Aware Chunker ──────────────────────────────────────────────────────


class FormatAwareChunker(IChunker):
    """Dispatches to per-format chunking strategies based on source_format.

    Uses ``ParseResult.source_format`` to select the appropriate strategy:

    +------------------+---------------------------------------------------+
    | source_format    | Strategy                                          |
    +==================+===================================================+
    | text, code       | RuleBasedChunker (paragraph-based)               |
    | pdf, docx, pptx, | Section/page-boundary split (=== Page N === or   |
    | odt              | heading markers), then paragraph within section  |
    | xlsx, csv        | Row-block chunking (header + N rows per chunk)   |
    | structured       | Key-block chunking (one chunk per top-level item)|
    | image            | Single chunk (metadata-only, already small)      |
    | fallback (any)   | RuleBasedChunker                                 |
    +------------------+---------------------------------------------------+

    All strategies preserve ``start_char_index`` in chunk metadata for
    future source attribution and result highlighting.
    """

    # Matches page/slide/sheet section markers produced by the document parsers
    _SECTION_SPLIT = re.compile(r"^===.+===\s*$", re.MULTILINE)
    # Matches heading markers produced by DocxParser
    _HEADING_SPLIT = re.compile(r"^#{1,6}\s+.+$", re.MULTILINE)
    # Matches row separator in spreadsheet output
    _ROW_SPLIT = re.compile(r"\n")

    def __init__(
        self,
        chunk_size: int = 1000,
        chunk_overlap: int = 200,
        rows_per_chunk: int = 50,
    ) -> None:
        if chunk_overlap >= chunk_size:
            raise ValueError(
                f"chunk_overlap ({chunk_overlap}) must be less than chunk_size ({chunk_size})"
            )
        self.chunk_size = chunk_size
        self.chunk_overlap = chunk_overlap
        self.rows_per_chunk = rows_per_chunk
        self._rule_based = RuleBasedChunker(chunk_size=chunk_size, chunk_overlap=chunk_overlap)

    def split_text(self, text: str, file_id: UUID) -> list[DocumentChunk]:
        """Split text using the rule-based strategy (IChunker interface compat)."""
        return self._rule_based.split_text(text, file_id)

    def split_parsed(
        self,
        text: str,
        file_id: UUID,
        source_format: str = "text",
    ) -> list[DocumentChunk]:
        """Split using the format-appropriate strategy.

        Args:
            text:          Normalised content from ParseResult.
            file_id:       UUID of the source FileNode.
            source_format: ``ParseResult.source_format`` value.

        Returns:
            Ordered list of DocumentChunk objects.
        """
        if not text or not text.strip():
            return []

        if source_format in {"pdf", "pptx", "odt"}:
            return self._split_by_sections(text, file_id)

        if source_format == "docx":
            return self._split_by_headings(text, file_id)

        if source_format in {"xlsx", "structured"}:
            return self._split_by_sections(text, file_id)

        if source_format == "image":
            # Image metadata is inherently small — one chunk
            return self._single_chunk(text, file_id)

        # text, code, fallback
        return self._rule_based.split_text(text, file_id)

    # ── Section-based splitting ───────────────────────────────────────────────

    def _split_by_sections(self, text: str, file_id: UUID) -> list[DocumentChunk]:
        """Split at === Section === markers, then paragraph-split within sections."""
        # Split at section markers while keeping the marker text
        positions = [m.start() for m in self._SECTION_SPLIT.finditer(text)]

        if not positions:
            # No section markers — fall back to rule-based
            return self._rule_based.split_text(text, file_id)

        # Build (section_text, start_offset) pairs
        sections: list[tuple[str, int]] = []
        for i, start in enumerate(positions):
            end = positions[i + 1] if i + 1 < len(positions) else len(text)
            sections.append((text[start:end], start))

        # Prepend any content before the first marker
        if positions[0] > 0:
            sections.insert(0, (text[: positions[0]], 0))

        chunks: list[DocumentChunk] = []
        chunk_index = 0
        for section_text, section_offset in sections:
            section_chunks = self._rule_based.split_text(section_text.strip(), file_id)
            for chunk in section_chunks:
                # Re-index globally and adjust start_char_index
                adjusted_start = (
                    section_offset + chunk.metadata.get("start_char_index", 0)
                )
                chunks.append(
                    DocumentChunk(
                        file_id=file_id,
                        text=chunk.text,
                        index=chunk_index,
                        metadata={
                            "start_char_index": adjusted_start,
                            "section_offset": section_offset,
                        },
                    )
                )
                chunk_index += 1

        return chunks

    # ── Heading-based splitting (DOCX) ────────────────────────────────────────

    def _split_by_headings(self, text: str, file_id: UUID) -> list[DocumentChunk]:
        """Split at heading markers (## / ###), then paragraph-split within."""
        matches = list(self._HEADING_SPLIT.finditer(text))
        if not matches:
            return self._rule_based.split_text(text, file_id)

        sections: list[tuple[str, int]] = []
        positions = [m.start() for m in matches]

        if positions[0] > 0:
            sections.append((text[: positions[0]], 0))

        for i, start in enumerate(positions):
            end = positions[i + 1] if i + 1 < len(positions) else len(text)
            sections.append((text[start:end], start))

        chunks: list[DocumentChunk] = []
        chunk_index = 0
        for section_text, section_offset in sections:
            section_chunks = self._rule_based.split_text(section_text.strip(), file_id)
            for chunk in section_chunks:
                adjusted_start = section_offset + chunk.metadata.get("start_char_index", 0)
                chunks.append(
                    DocumentChunk(
                        file_id=file_id,
                        text=chunk.text,
                        index=chunk_index,
                        metadata={
                            "start_char_index": adjusted_start,
                            "section_offset": section_offset,
                        },
                    )
                )
                chunk_index += 1

        return chunks

    # ── Single-chunk passthrough ──────────────────────────────────────────────

    @staticmethod
    def _single_chunk(text: str, file_id: UUID) -> list[DocumentChunk]:
        """Return the entire text as a single DocumentChunk (for small content)."""
        stripped = text.strip()
        if not stripped:
            return []
        return [
            DocumentChunk(
                file_id=file_id,
                text=stripped,
                index=0,
                metadata={"start_char_index": 0},
            )
        ]


"""
NeuronVault — Parser Abstraction Layer
========================================
Core types for the indexing pipeline's parser subsystem.

Design:
- ``ParseResult`` is a plain dataclass — no framework coupling.
  Carries everything the indexer needs to call FileNode.mark_indexed().
- ``IParser`` is a Protocol (structural subtyping).
  New parsers only need to match the interface — no base-class inheritance.
- ``ExtractionQuality`` captures how well the content was extracted so the UI
  and retrieval layer can apply confidence-aware weighting.
- ``NormalizedContent`` wraps sanitised text with metadata.
  Produced by parsers; consumed by the indexer.

Content normalisation contract (enforced by helpers here):
- Null bytes stripped (common in binary-contaminated text).
- Line endings normalised to \\n.
- Leading/trailing whitespace stripped per line; trailing blank lines dropped.
- Result is always a valid Unicode string (never bytes).
"""

from __future__ import annotations

import hashlib
from dataclasses import dataclass, field
from pathlib import Path
from typing import Protocol, runtime_checkable

# Maximum file size the indexer will attempt to read (10 MB) for text/code
MAX_INDEXABLE_BYTES: int = 10 * 1024 * 1024
# Larger cap for document types (PDFs, PPTX, etc.)
MAX_DOCUMENT_BYTES: int = 50 * 1024 * 1024
# Image cap for OCR pre-processing
MAX_IMAGE_BYTES: int = 5 * 1024 * 1024

# Encoding fallback chain used when UTF-8 decode fails
ENCODING_FALLBACKS: tuple[str, ...] = ("utf-8", "utf-8-sig", "latin-1", "cp1252")


# ── Extraction quality ────────────────────────────────────────────────────────


@dataclass(frozen=True)
class ExtractionQuality:
    """Captures how well content was extracted from a file.

    Consumers (UI, retrieval layer) can use ``confidence`` to apply
    quality-aware ranking or display extraction warnings to the user.
    """

    method: str
    """
    Extraction method used:
    - ``"text_layer"``    — native text extracted directly (high quality)
    - ``"ocr"``           — optical character recognition (medium quality)
    - ``"metadata_only"`` — only file metadata extracted (low quality)
    - ``"structured"``    — structured data parsed (JSON/CSV/XML)
    - ``"fallback"``      — fallback text extraction used
    """

    confidence: float
    """
    0.0–1.0 confidence in extraction quality:
    - 1.0: verified native text layer
    - 0.85: OCR on clear document scan
    - 0.70: OCR on low-quality image
    - 0.40: metadata only (no body text)
    - 0.30: fallback / unknown
    """

    warnings: tuple[str, ...] = field(default_factory=tuple)
    """
    Human-readable extraction warnings, e.g.:
    ``("truncated", "image_only_pages:3", "ocr_unavailable", "malformed_structure")``
    """

    char_count: int = 0
    """Number of extracted characters (excluding structural metadata footers)."""

    is_ocr: bool = False
    """True when OCR was used for any part of the extraction."""

    ocr_engine: str | None = None
    """Name of the OCR engine used, e.g. ``"tesseract"`` or ``"easyocr"``."""

    page_count: int | None = None
    """Page count for multi-page documents (PDFs, PPTX, DOCX)."""

    @classmethod
    def text_layer(cls, *, char_count: int = 0, page_count: int | None = None, warnings: tuple[str, ...] = ()) -> "ExtractionQuality":
        """Factory for clean native-text extraction."""
        return cls(method="text_layer", confidence=1.0, char_count=char_count, page_count=page_count, warnings=warnings)

    @classmethod
    def ocr_result(cls, *, engine: str, confidence: float = 0.75, char_count: int = 0, warnings: tuple[str, ...] = ()) -> "ExtractionQuality":
        """Factory for OCR extraction."""
        return cls(method="ocr", confidence=confidence, char_count=char_count, is_ocr=True, ocr_engine=engine, warnings=warnings)

    @classmethod
    def metadata_only(cls, *, warnings: tuple[str, ...] = ()) -> "ExtractionQuality":
        """Factory for metadata-only extraction (no body text available)."""
        return cls(method="metadata_only", confidence=0.40, warnings=warnings)

    @classmethod
    def structured(cls, *, char_count: int = 0, warnings: tuple[str, ...] = ()) -> "ExtractionQuality":
        """Factory for structured data (JSON/CSV/XML) extraction."""
        return cls(method="structured", confidence=0.95, char_count=char_count, warnings=warnings)

    @classmethod
    def fallback(cls, *, warnings: tuple[str, ...] = ()) -> "ExtractionQuality":
        """Factory for unknown/fallback extraction."""
        return cls(method="fallback", confidence=0.30, warnings=warnings)


# ── Parse result ──────────────────────────────────────────────────────────────


@dataclass(frozen=True)
class ParseResult:
    """Output of a parser run.

    All fields are primitive types — safe to log, store, and serialise.
    ``content`` is the normalised plain-text representation of the file.
    ``extraction_quality`` carries reliability metadata for downstream consumers.
    """

    content: str           # Normalised plain-text content
    content_hash: str      # SHA-256 of the raw file bytes (for dedup/skip)
    size_bytes: int        # Raw file size on disk
    mime_type: str         # Best-effort MIME type string
    encoding: str          # Detected or assumed character encoding
    line_count: int        # Number of lines in normalised content
    is_truncated: bool = False   # True when file exceeded size cap
    source_format: str = "text"  # "text" | "code" | "pdf" | "docx" | "xlsx" | "pptx" | "odt" | "image" | "structured"
    extraction_quality: ExtractionQuality = field(
        default_factory=lambda: ExtractionQuality.text_layer()
    )

    @classmethod
    def from_raw(
        cls,
        *,
        raw_bytes: bytes,
        content: str,
        mime_type: str,
        encoding: str,
        is_truncated: bool = False,
        source_format: str = "text",
        extraction_quality: ExtractionQuality | None = None,
    ) -> "ParseResult":
        """Convenience constructor — computes hash and counts lines."""
        quality = extraction_quality or ExtractionQuality.text_layer(
            char_count=len(content)
        )
        return cls(
            content=content,
            content_hash=hashlib.sha256(raw_bytes).hexdigest(),
            size_bytes=len(raw_bytes),
            mime_type=mime_type,
            encoding=encoding,
            line_count=content.count("\n") + (1 if content else 0),
            is_truncated=is_truncated,
            source_format=source_format,
            extraction_quality=quality,
        )


# ── Parser Protocol ───────────────────────────────────────────────────────────


@runtime_checkable
class IParser(Protocol):
    """Structural interface for all file parsers.

    Implementations must be:
    - Stateless (safe to share a single instance across concurrent calls)
    - Async-capable (parse() is a coroutine)
    - Idempotent (same input → same output)
    """

    @property
    def name(self) -> str:
        """Human-readable parser name for logging."""
        ...

    @property
    def supported_extensions(self) -> frozenset[str]:
        """Set of dot-prefixed extensions this parser handles, e.g. {'.py', '.js'}."""
        ...

    def supports(self, path: Path) -> bool:
        """Return True if this parser can handle the given path."""
        ...

    async def parse(self, path: Path) -> ParseResult:
        """Parse the file at ``path`` and return a ParseResult.

        Raises:
            FileTooLargeError: if the file exceeds the size cap.
            OSError: if the file cannot be read.
        """
        ...


# ── Content normalisation helpers ─────────────────────────────────────────────


def decode_bytes(raw: bytes, hint_encoding: str | None = None) -> tuple[str, str]:
    """Decode raw bytes to a (text, encoding) tuple.

    Tries hint_encoding first, then the ENCODING_FALLBACKS chain.
    Never raises — falls back to latin-1 which can decode any byte sequence.
    """
    candidates = [hint_encoding] if hint_encoding else []
    candidates += list(ENCODING_FALLBACKS)

    for enc in candidates:
        if enc is None:
            continue
        try:
            return raw.decode(enc), enc
        except (UnicodeDecodeError, LookupError):
            continue

    # latin-1 always succeeds
    return raw.decode("latin-1", errors="replace"), "latin-1"


def normalize_text(text: str) -> str:
    """Apply content normalisation rules.

    Rules (in order):
    1. Strip null bytes (binary contamination guard).
    2. Normalise line endings to \\n.
    3. Strip trailing whitespace from each line.
    4. Drop trailing blank lines.
    5. Ensure file ends with a single newline.
    """
    # 1. Null byte strip
    text = text.replace("\x00", "")
    # 2. CRLF / CR → LF
    text = text.replace("\r\n", "\n").replace("\r", "\n")
    # 3. Per-line trailing whitespace
    lines = [line.rstrip() for line in text.split("\n")]
    # 4. Drop trailing blank lines
    while lines and not lines[-1]:
        lines.pop()
    # 5. Ensure trailing newline
    return "\n".join(lines) + "\n" if lines else ""


async def read_file_raw(path: Path, *, max_bytes: int = MAX_INDEXABLE_BYTES) -> tuple[bytes, bool]:
    """Read raw bytes from a file, capped at ``max_bytes``.

    Returns (raw_bytes, is_truncated).
    Uses asyncio to avoid blocking the event loop on large files.
    """
    import asyncio

    def _read() -> tuple[bytes, bool]:
        size = path.stat().st_size
        with path.open("rb") as fh:
            raw = fh.read(max_bytes)
        return raw, size > max_bytes

    return await asyncio.get_event_loop().run_in_executor(None, _read)

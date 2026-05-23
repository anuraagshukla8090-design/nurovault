"""
NeuronVault — Parser Abstraction Layer
========================================
Core types for the indexing pipeline's parser subsystem.

Design:
- ``ParseResult`` is a plain dataclass — no framework coupling.
  Carries everything the indexer needs to call FileNode.mark_indexed().
- ``IParser`` is a Protocol (structural subtyping).
  New parsers only need to match the interface — no base-class inheritance.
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

# Maximum file size the indexer will attempt to read (10 MB)
MAX_INDEXABLE_BYTES: int = 10 * 1024 * 1024

# Encoding fallback chain used when UTF-8 decode fails
ENCODING_FALLBACKS: tuple[str, ...] = ("utf-8", "utf-8-sig", "latin-1", "cp1252")


# ── Parse result ──────────────────────────────────────────────────────────────


@dataclass(frozen=True)
class ParseResult:
    """Output of a parser run.

    All fields are primitive types — safe to log, store, and serialise.
    ``content`` is the normalised plain-text representation of the file.
    """

    content: str           # Normalised plain-text content
    content_hash: str      # SHA-256 of the raw file bytes (for dedup/skip)
    size_bytes: int        # Raw file size on disk
    mime_type: str         # Best-effort MIME type string
    encoding: str          # Detected or assumed character encoding
    line_count: int        # Number of lines in normalised content
    is_truncated: bool = False   # True when file exceeded MAX_INDEXABLE_BYTES

    @classmethod
    def from_raw(
        cls,
        *,
        raw_bytes: bytes,
        content: str,
        mime_type: str,
        encoding: str,
        is_truncated: bool = False,
    ) -> "ParseResult":
        """Convenience constructor — computes hash and counts lines."""
        return cls(
            content=content,
            content_hash=hashlib.sha256(raw_bytes).hexdigest(),
            size_bytes=len(raw_bytes),
            mime_type=mime_type,
            encoding=encoding,
            line_count=content.count("\n") + (1 if content else 0),
            is_truncated=is_truncated,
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
            FileTooLargeError: if the file exceeds MAX_INDEXABLE_BYTES.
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


async def read_file_raw(path: Path) -> tuple[bytes, bool]:
    """Read raw bytes from a file, capped at MAX_INDEXABLE_BYTES.

    Returns (raw_bytes, is_truncated).
    Uses asyncio to avoid blocking the event loop on large files.
    """
    import asyncio

    def _read() -> tuple[bytes, bool]:
        size = path.stat().st_size
        with path.open("rb") as fh:
            raw = fh.read(MAX_INDEXABLE_BYTES)
        return raw, size > MAX_INDEXABLE_BYTES

    return await asyncio.get_event_loop().run_in_executor(None, _read)

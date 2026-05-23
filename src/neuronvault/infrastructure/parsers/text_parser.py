"""
NeuronVault — Plain-Text Parser
=================================
Handles all human-readable text formats that require no special processing:
Markdown, reStructuredText, plain text, CSV, config files, logs, etc.

Strategy:
- Read raw bytes → detect encoding → normalize → return content as-is.
- No markup stripping — the raw text is the content (summaries are AI's job).
- MIME type inferred from extension.
"""

from __future__ import annotations

from pathlib import Path

from neuronvault.core.constants import SUPPORTED_TEXT_EXTENSIONS
from neuronvault.core.exceptions import FileTooLargeError
from neuronvault.infrastructure.parsers.base import (
    MAX_INDEXABLE_BYTES,
    ParseResult,
    decode_bytes,
    normalize_text,
    read_file_raw,
)

# Extension → MIME map for text types
_TEXT_MIME: dict[str, str] = {
    ".txt":  "text/plain",
    ".md":   "text/markdown",
    ".rst":  "text/x-rst",
    ".csv":  "text/csv",
    ".json": "application/json",
    ".yaml": "application/x-yaml",
    ".yml":  "application/x-yaml",
    ".toml": "application/toml",
    ".ini":  "text/plain",
    ".cfg":  "text/plain",
    ".log":  "text/plain",
    ".env":  "text/plain",
    ".xml":  "application/xml",
    ".html": "text/html",
    ".htm":  "text/html",
}

# Text parser handles text extensions plus a few extra "plain" types
_SUPPORTED: frozenset[str] = SUPPORTED_TEXT_EXTENSIONS | frozenset({
    ".env", ".xml",
})


class PlainTextParser:
    """Parser for plain-text and markup formats.

    Stateless — safe to share a single instance.
    """

    @property
    def name(self) -> str:
        return "plain_text"

    @property
    def supported_extensions(self) -> frozenset[str]:
        return _SUPPORTED

    def supports(self, path: Path) -> bool:
        return path.suffix.lower() in _SUPPORTED

    async def parse(self, path: Path) -> ParseResult:
        """Read, decode, and normalise a text file."""
        raw, is_truncated = await read_file_raw(path)

        if not raw and not is_truncated and path.stat().st_size > MAX_INDEXABLE_BYTES:
            raise FileTooLargeError(
                f"File {path.name!r} exceeds maximum indexable size "
                f"({MAX_INDEXABLE_BYTES // (1024*1024)} MB).",
                details={"path": str(path), "max_bytes": MAX_INDEXABLE_BYTES},
            )

        text, encoding = decode_bytes(raw)
        content = normalize_text(text)
        ext = path.suffix.lower()
        mime = _TEXT_MIME.get(ext, "text/plain")

        return ParseResult.from_raw(
            raw_bytes=raw,
            content=content,
            mime_type=mime,
            encoding=encoding,
            is_truncated=is_truncated,
        )

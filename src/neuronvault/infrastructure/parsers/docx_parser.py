"""
NeuronVault — DOCX Parser
===========================
Extracts text content from Microsoft Word documents (.docx).

Strategy:
- Uses python-docx for structured extraction.
- Preserves heading hierarchy (converts to ## markers for search context).
- Extracts table content as pipe-delimited rows.
- Appends document metadata (author, title, created) as a searchable footer.
- Availability-gated: gracefully degrades if python-docx not installed.

Install:
    pip install -e ".[ingestion]"
"""

from __future__ import annotations

import asyncio
import hashlib
from pathlib import Path

from neuronvault.core.logging import get_logger
from neuronvault.infrastructure.parsers.base import (
    ExtractionQuality,
    ParseResult,
    normalize_text,
)

logger = get_logger(__name__)

_SUPPORTED: frozenset[str] = frozenset({".docx", ".doc"})


def _is_docx_available() -> bool:
    try:
        import docx  # noqa: F401
        return True
    except ImportError:
        return False


class DocxParser:
    """Parser for Microsoft Word documents (.docx).

    Stateless — safe to share a single instance across concurrent calls.
    Falls back to metadata-only if python-docx is not installed.
    """

    @staticmethod
    def is_available() -> bool:
        """Return True if python-docx is installed."""
        return _is_docx_available()

    @property
    def name(self) -> str:
        return "docx"

    @property
    def supported_extensions(self) -> frozenset[str]:
        return _SUPPORTED

    def supports(self, path: Path) -> bool:
        return path.suffix.lower() in _SUPPORTED

    async def parse(self, path: Path) -> ParseResult:
        """Extract text from a Word document."""
        raw_bytes = await asyncio.to_thread(path.read_bytes)
        content_hash = hashlib.sha256(raw_bytes).hexdigest()
        size_bytes = len(raw_bytes)

        if not _is_docx_available():
            logger.warning("docx_parser.python_docx_unavailable", path=str(path))
            content = f"# docx_metadata\nfilename: {path.name}\nsize_bytes: {size_bytes}\n"
            return ParseResult(
                content=content,
                content_hash=content_hash,
                size_bytes=size_bytes,
                mime_type="application/vnd.openxmlformats-officedocument.wordprocessingml.document",
                encoding="binary",
                line_count=content.count("\n") + 1,
                source_format="docx",
                extraction_quality=ExtractionQuality.metadata_only(
                    warnings=("python_docx_unavailable",)
                ),
            )

        result = await asyncio.to_thread(
            self._extract_docx, path, raw_bytes, content_hash, size_bytes
        )
        return result

    @staticmethod
    def _extract_docx(
        path: Path,
        raw_bytes: bytes,
        content_hash: str,
        size_bytes: int,
    ) -> ParseResult:
        """Synchronous extraction — runs in executor thread."""
        import io
        import docx
        from docx.oxml.ns import qn  # type: ignore[import-untyped]

        warnings: list[str] = []
        parts: list[str] = []

        try:
            doc = docx.Document(io.BytesIO(raw_bytes))

            # ── Paragraphs ────────────────────────────────────────────────────
            for para in doc.paragraphs:
                text = para.text.strip()
                if not text:
                    continue

                style_name = para.style.name if para.style else ""
                if style_name.startswith("Heading"):
                    try:
                        level = int(style_name.split()[-1])
                    except (ValueError, IndexError):
                        level = 2
                    prefix = "#" * min(level + 1, 6)
                    parts.append(f"{prefix} {text}")
                else:
                    parts.append(text)

            # ── Tables ────────────────────────────────────────────────────────
            for table_idx, table in enumerate(doc.tables):
                rows_text: list[str] = []
                for row in table.rows:
                    row_cells = [cell.text.strip() for cell in row.cells]
                    rows_text.append(" | ".join(row_cells))
                if rows_text:
                    parts.append(f"\n# table_{table_idx + 1}\n" + "\n".join(rows_text))

            # ── Metadata footer ───────────────────────────────────────────────
            core = doc.core_properties
            meta_lines = ["# docx_metadata", f"filename: {path.name}"]
            title = getattr(core, "title", None)
            author = getattr(core, "author", None)
            created = getattr(core, "created", None)
            description = getattr(core, "description", None)
            if title:
                meta_lines.append(f"title: {title}")
            if author:
                meta_lines.append(f"author: {author}")
            if created:
                meta_lines.append(f"created: {created.isoformat()}")
            if description:
                meta_lines.append(f"description: {description}")

            body = "\n\n".join(parts)
            metadata_str = "\n".join(meta_lines)
            full_content = normalize_text(f"{body}\n\n{metadata_str}")
            char_count = len(body)

        except Exception as exc:
            logger.error("docx_parser.extraction_failed", path=str(path), error=str(exc))
            full_content = f"# docx_metadata\nfilename: {path.name}\nextraction_error: {exc}\n"
            return ParseResult(
                content=full_content,
                content_hash=content_hash,
                size_bytes=size_bytes,
                mime_type="application/vnd.openxmlformats-officedocument.wordprocessingml.document",
                encoding="utf-8",
                line_count=full_content.count("\n") + 1,
                source_format="docx",
                extraction_quality=ExtractionQuality.fallback(
                    warnings=(f"extraction_error:{exc}",)
                ),
            )

        return ParseResult(
            content=full_content,
            content_hash=content_hash,
            size_bytes=size_bytes,
            mime_type="application/vnd.openxmlformats-officedocument.wordprocessingml.document",
            encoding="utf-8",
            line_count=full_content.count("\n") + (1 if full_content else 0),
            source_format="docx",
            extraction_quality=ExtractionQuality.text_layer(
                char_count=char_count,
                warnings=tuple(warnings),
            ),
        )

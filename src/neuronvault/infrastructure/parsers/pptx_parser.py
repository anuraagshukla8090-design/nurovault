"""
NeuronVault — PPTX Parser
===========================
Extracts text from Microsoft PowerPoint presentations (.pptx).

Strategy:
- Uses python-pptx for structured extraction.
- Each slide is a numbered section with title + body text.
- Speaker notes are extracted as searchable content.
- Metadata footer includes slide count, presentation title, author.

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

_SUPPORTED: frozenset[str] = frozenset({".pptx", ".ppt"})


def _is_pptx_available() -> bool:
    try:
        import pptx  # noqa: F401
        return True
    except ImportError:
        return False


class PptxParser:
    """Parser for Microsoft PowerPoint presentations.

    Stateless — safe to share a single instance across concurrent calls.
    Falls back to metadata-only if python-pptx is not installed.
    """

    @staticmethod
    def is_available() -> bool:
        """Return True if python-pptx is installed."""
        return _is_pptx_available()

    @property
    def name(self) -> str:
        return "pptx"

    @property
    def supported_extensions(self) -> frozenset[str]:
        return _SUPPORTED

    def supports(self, path: Path) -> bool:
        return path.suffix.lower() in _SUPPORTED

    async def parse(self, path: Path) -> ParseResult:
        """Extract text from a PowerPoint presentation."""
        raw_bytes = await asyncio.to_thread(path.read_bytes)
        content_hash = hashlib.sha256(raw_bytes).hexdigest()
        size_bytes = len(raw_bytes)

        if not _is_pptx_available():
            logger.warning("pptx_parser.python_pptx_unavailable", path=str(path))
            content = f"# pptx_metadata\nfilename: {path.name}\nsize_bytes: {size_bytes}\n"
            return ParseResult(
                content=content,
                content_hash=content_hash,
                size_bytes=size_bytes,
                mime_type="application/vnd.openxmlformats-officedocument.presentationml.presentation",
                encoding="binary",
                line_count=content.count("\n") + 1,
                source_format="pptx",
                extraction_quality=ExtractionQuality.metadata_only(
                    warnings=("python_pptx_unavailable",)
                ),
            )

        result = await asyncio.to_thread(
            self._extract_pptx, path, raw_bytes, content_hash, size_bytes
        )
        return result

    @staticmethod
    def _extract_pptx(
        path: Path,
        raw_bytes: bytes,
        content_hash: str,
        size_bytes: int,
    ) -> ParseResult:
        """Synchronous extraction — runs in executor thread."""
        import io
        from pptx import Presentation  # type: ignore[import-untyped]
        from pptx.util import Pt  # noqa: F401

        warnings: list[str] = []
        parts: list[str] = []

        try:
            prs = Presentation(io.BytesIO(raw_bytes))
            slide_count = len(prs.slides)

            for slide_idx, slide in enumerate(prs.slides):
                slide_parts: list[str] = []
                slide_num = slide_idx + 1

                # Extract text from all shapes
                for shape in slide.shapes:
                    if not shape.has_text_frame:
                        continue
                    for para in shape.text_frame.paragraphs:
                        text = "".join(run.text for run in para.runs).strip()
                        if text:
                            slide_parts.append(text)

                # Extract speaker notes
                if slide.has_notes_slide:
                    notes_frame = slide.notes_slide.notes_text_frame
                    notes_text = notes_frame.text.strip()
                    if notes_text:
                        slide_parts.append(f"[Notes: {notes_text}]")

                if slide_parts:
                    parts.append(f"=== Slide {slide_num} ===\n" + "\n".join(slide_parts))
                else:
                    warnings.append(f"empty_slide:{slide_num}")

            # Core properties
            core = prs.core_properties
            meta_lines = [
                "# pptx_metadata",
                f"filename: {path.name}",
                f"slides: {slide_count}",
            ]
            if core.title:
                meta_lines.append(f"title: {core.title}")
            if core.author:
                meta_lines.append(f"author: {core.author}")

        except Exception as exc:
            logger.error("pptx_parser.extraction_failed", path=str(path), error=str(exc))
            content = f"# pptx_metadata\nfilename: {path.name}\nextraction_error: {exc}\n"
            return ParseResult(
                content=content,
                content_hash=content_hash,
                size_bytes=size_bytes,
                mime_type="application/vnd.openxmlformats-officedocument.presentationml.presentation",
                encoding="utf-8",
                line_count=content.count("\n") + 1,
                source_format="pptx",
                extraction_quality=ExtractionQuality.fallback(
                    warnings=(f"extraction_error:{exc}",)
                ),
            )

        body = "\n\n".join(parts)
        metadata_str = "\n".join(meta_lines)
        full_content = normalize_text(f"{body}\n\n{metadata_str}")

        return ParseResult(
            content=full_content,
            content_hash=content_hash,
            size_bytes=size_bytes,
            mime_type="application/vnd.openxmlformats-officedocument.presentationml.presentation",
            encoding="utf-8",
            line_count=full_content.count("\n") + (1 if full_content else 0),
            source_format="pptx",
            extraction_quality=ExtractionQuality.text_layer(
                char_count=len(body),
                page_count=slide_count,
                warnings=tuple(warnings),
            ),
        )

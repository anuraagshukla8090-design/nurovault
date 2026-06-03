"""
NeuronVault — ODT Parser
==========================
Extracts text from OpenDocument Text files (.odt).

Strategy:
  Primary:  odfpy library for structured XML extraction.
  Fallback: .odt is a ZIP archive containing content.xml — direct XML parsing
            if odfpy is not installed (stdlib only).

Install:
    pip install -e ".[ingestion]"    # includes odfpy
"""

from __future__ import annotations

import asyncio
import hashlib
import re
from pathlib import Path

from neuronvault.core.logging import get_logger
from neuronvault.infrastructure.parsers.base import (
    ExtractionQuality,
    ParseResult,
    normalize_text,
)

logger = get_logger(__name__)

_SUPPORTED: frozenset[str] = frozenset({".odt", ".ods", ".odp"})
_XML_TAG_RE = re.compile(r"<[^>]+>")
_MULTI_NL_RE = re.compile(r"\n{3,}")


def _is_odfpy_available() -> bool:
    try:
        import odf  # noqa: F401
        return True
    except ImportError:
        return False


class OdtParser:
    """Parser for OpenDocument Text files (.odt).

    Stateless — safe to share a single instance across concurrent calls.
    Uses odfpy if available; falls back to ZIP+XML extraction.
    """

    @staticmethod
    def is_available() -> bool:
        """Always available — has a stdlib ZIP+XML fallback."""
        return True

    @property
    def name(self) -> str:
        return "odt"

    @property
    def supported_extensions(self) -> frozenset[str]:
        return _SUPPORTED

    def supports(self, path: Path) -> bool:
        return path.suffix.lower() in _SUPPORTED

    async def parse(self, path: Path) -> ParseResult:
        """Extract text from an ODT file."""
        raw_bytes = await asyncio.to_thread(path.read_bytes)
        content_hash = hashlib.sha256(raw_bytes).hexdigest()
        size_bytes = len(raw_bytes)

        if _is_odfpy_available():
            result = await asyncio.to_thread(
                self._extract_odfpy, path, raw_bytes, content_hash, size_bytes
            )
        else:
            logger.debug("odt_parser.using_zip_fallback", path=str(path))
            result = await asyncio.to_thread(
                self._extract_zip, path, raw_bytes, content_hash, size_bytes
            )
        return result

    @staticmethod
    def _extract_odfpy(
        path: Path,
        raw_bytes: bytes,
        content_hash: str,
        size_bytes: int,
    ) -> ParseResult:
        """Structured extraction using odfpy."""
        import io
        from odf.opendocument import load as odf_load  # type: ignore[import-untyped]
        from odf.text import P  # type: ignore[import-untyped]

        warnings: list[str] = []

        try:
            doc = odf_load(io.BytesIO(raw_bytes))
            paragraphs: list[str] = []

            for element in doc.text.childNodes:  # type: ignore[attr-defined]
                if element.__class__.__name__ in ("P", "H"):
                    text = element.plaintext().strip()
                    if text:
                        paragraphs.append(text)

            meta = doc.meta  # type: ignore[attr-defined]
            meta_lines = ["# odt_metadata", f"filename: {path.name}"]
            try:
                title_node = meta.firstChild  # type: ignore[attr-defined]
                if title_node and hasattr(title_node, "plaintext"):
                    title = title_node.plaintext().strip()
                    if title:
                        meta_lines.append(f"title: {title}")
            except Exception:
                pass

            body = "\n\n".join(paragraphs)
            full_content = normalize_text(body + "\n\n" + "\n".join(meta_lines))

            return ParseResult(
                content=full_content,
                content_hash=content_hash,
                size_bytes=size_bytes,
                mime_type="application/vnd.oasis.opendocument.text",
                encoding="utf-8",
                line_count=full_content.count("\n") + 1,
                source_format="odt",
                extraction_quality=ExtractionQuality.text_layer(
                    char_count=len(body),
                    warnings=tuple(warnings),
                ),
            )
        except Exception as exc:
            logger.warning("odt_parser.odfpy_failed", path=str(path), error=str(exc))
            warnings.append(f"odfpy_error:{exc}")
            return OdtParser._extract_zip(path, raw_bytes, content_hash, size_bytes)

    @staticmethod
    def _extract_zip(
        path: Path,
        raw_bytes: bytes,
        content_hash: str,
        size_bytes: int,
    ) -> ParseResult:
        """ZIP+XML stdlib fallback — works without odfpy."""
        import io
        import zipfile

        warnings: list[str] = ["used_zip_fallback"]

        try:
            with zipfile.ZipFile(io.BytesIO(raw_bytes)) as zf:
                with zf.open("content.xml") as cf:
                    xml_bytes = cf.read()

            xml_text = xml_bytes.decode("utf-8", errors="replace")
            # Strip XML tags — rough but effective for basic text extraction
            text = _XML_TAG_RE.sub(" ", xml_text)
            # Collapse whitespace artifacts
            text = _MULTI_NL_RE.sub("\n\n", text)
            body = normalize_text(text)

            meta_lines = [
                "# odt_metadata",
                f"filename: {path.name}",
                "(extracted via zip fallback — install odfpy for better quality)",
            ]
            full_content = body + "\n\n" + "\n".join(meta_lines)

            return ParseResult(
                content=normalize_text(full_content),
                content_hash=content_hash,
                size_bytes=size_bytes,
                mime_type="application/vnd.oasis.opendocument.text",
                encoding="utf-8",
                line_count=full_content.count("\n") + 1,
                source_format="odt",
                extraction_quality=ExtractionQuality(
                    method="fallback",
                    confidence=0.65,
                    char_count=len(body),
                    warnings=tuple(warnings),
                ),
            )
        except Exception as exc:
            logger.error("odt_parser.zip_fallback_failed", path=str(path), error=str(exc))
            content = f"# odt_metadata\nfilename: {path.name}\nextraction_error: {exc}\n"
            return ParseResult(
                content=content,
                content_hash=content_hash,
                size_bytes=size_bytes,
                mime_type="application/vnd.oasis.opendocument.text",
                encoding="utf-8",
                line_count=content.count("\n") + 1,
                source_format="odt",
                extraction_quality=ExtractionQuality.fallback(
                    warnings=(f"all_methods_failed:{exc}",)
                ),
            )

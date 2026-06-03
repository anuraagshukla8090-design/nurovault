"""
NeuronVault — PDF Parser
==========================
Two-tier PDF extraction pipeline:
  1. Primary: PyMuPDF (``fitz``) native text layer — fast, high quality.
  2. OCR fallback: pytesseract for image-only pages (optional install).
  3. Graceful degradation: if PyMuPDF not installed → metadata-only ParseResult.

Design:
- Completely stateless — safe to share across concurrent coroutines.
- All blocking I/O via asyncio.to_thread (PyMuPDF is synchronous).
- Per-page text extraction preserves logical page boundaries as section markers.
- OCR is page-granular — only image-only pages are OCR'd; text pages are not.
- ``ExtractionQuality`` reflects the actual method used.

Install:
  pip install -e ".[ingestion]"           # for PyMuPDF
  pip install -e ".[ingestion,ocr]"       # for PyMuPDF + OCR
  winget install UB-Mannheim.TesseractOCR # Tesseract binary for OCR
"""

from __future__ import annotations

import asyncio
import hashlib
from pathlib import Path

from neuronvault.core.logging import get_logger
from neuronvault.infrastructure.parsers.base import (
    MAX_DOCUMENT_BYTES,
    ExtractionQuality,
    ParseResult,
    normalize_text,
)

logger = get_logger(__name__)

_SUPPORTED: frozenset[str] = frozenset({".pdf"})
_MIN_TEXT_CHARS_PER_PAGE = 10  # Pages below this threshold are considered image-only


def _is_pymupdf_available() -> bool:
    try:
        import fitz  # noqa: F401
        return True
    except ImportError:
        return False


def _is_ocr_available() -> bool:
    try:
        import pytesseract  # noqa: F401
        pytesseract.get_tesseract_version()  # verify binary exists
        return True
    except Exception:
        return False


class PdfParser:
    """Parser for PDF documents.

    Stateless — safe to share a single instance across concurrent calls.
    """

    @staticmethod
    def is_available() -> bool:
        """Return True if PyMuPDF is installed."""
        return _is_pymupdf_available()

    @property
    def name(self) -> str:
        return "pdf"

    @property
    def supported_extensions(self) -> frozenset[str]:
        return _SUPPORTED

    def supports(self, path: Path) -> bool:
        return path.suffix.lower() in _SUPPORTED

    async def parse(self, path: Path) -> ParseResult:
        """Extract text from a PDF file.

        Uses PyMuPDF for native text layer extraction.
        Falls back to pytesseract OCR for image-only pages if available.
        Returns metadata-only ParseResult if PyMuPDF is not installed.
        """
        raw_bytes = await asyncio.to_thread(self._read_raw, path)
        content_hash = hashlib.sha256(raw_bytes).hexdigest()
        size_bytes = len(raw_bytes)

        if not _is_pymupdf_available():
            logger.warning("pdf_parser.pymupdf_unavailable", path=str(path))
            content = f"# pdf_metadata\nfilename: {path.name}\nsize_bytes: {size_bytes}\n"
            return ParseResult(
                content=content,
                content_hash=content_hash,
                size_bytes=size_bytes,
                mime_type="application/pdf",
                encoding="binary",
                line_count=content.count("\n") + 1,
                source_format="pdf",
                extraction_quality=ExtractionQuality.metadata_only(
                    warnings=("pymupdf_unavailable",)
                ),
            )

        result = await asyncio.to_thread(self._extract_pdf, path, raw_bytes, content_hash, size_bytes)
        return result

    @staticmethod
    def _read_raw(path: Path) -> bytes:
        size = path.stat().st_size
        cap = MAX_DOCUMENT_BYTES
        with path.open("rb") as fh:
            return fh.read(cap if size > cap else size)

    @staticmethod
    def _extract_pdf(
        path: Path,
        raw_bytes: bytes,
        content_hash: str,
        size_bytes: int,
    ) -> ParseResult:
        """Synchronous extraction — runs in executor thread."""
        import fitz  # PyMuPDF

        ocr_available = _is_ocr_available()
        warnings: list[str] = []
        parts: list[str] = []
        total_pages = 0
        ocr_pages = 0
        is_ocr = False
        ocr_engine: str | None = None

        try:
            doc = fitz.open(stream=raw_bytes, filetype="pdf")
            total_pages = doc.page_count

            # Metadata footer
            meta = doc.metadata or {}
            metadata_lines = ["# pdf_metadata"]
            if meta.get("title"):
                metadata_lines.append(f"title: {meta['title']}")
            if meta.get("author"):
                metadata_lines.append(f"author: {meta['author']}")
            if meta.get("subject"):
                metadata_lines.append(f"subject: {meta['subject']}")
            metadata_lines.append(f"pages: {total_pages}")
            metadata_lines.append(f"filename: {path.name}")

            for page_num in range(total_pages):
                page = doc[page_num]
                text = page.get_text("text").strip()  # type: ignore[attr-defined]

                if len(text) >= _MIN_TEXT_CHARS_PER_PAGE:
                    # Good native text layer
                    parts.append(f"=== Page {page_num + 1} ===\n{text}")
                elif ocr_available:
                    # Image-only page — run OCR
                    try:
                        import pytesseract
                        from PIL import Image
                        import io

                        mat = fitz.Matrix(2, 2)  # 2x zoom for better OCR quality
                        pix = page.get_pixmap(matrix=mat)  # type: ignore[attr-defined]
                        img_bytes = pix.tobytes("png")
                        img = Image.open(io.BytesIO(img_bytes))
                        ocr_text = pytesseract.image_to_string(img, config="--psm 6").strip()
                        if ocr_text:
                            parts.append(f"=== Page {page_num + 1} (OCR) ===\n{ocr_text}")
                            ocr_pages += 1
                            is_ocr = True
                            ocr_engine = "tesseract"
                        else:
                            warnings.append(f"empty_ocr_page:{page_num + 1}")
                    except Exception as exc:
                        logger.warning(
                            "pdf_parser.ocr_page_failed",
                            page=page_num + 1,
                            error=str(exc),
                        )
                        warnings.append(f"ocr_failed_page:{page_num + 1}")
                else:
                    warnings.append(f"image_only_page:{page_num + 1}")

            doc.close()

        except Exception as exc:
            logger.error("pdf_parser.extraction_failed", path=str(path), error=str(exc))
            content = f"# pdf_metadata\nfilename: {path.name}\nextraction_error: {exc}\n"
            return ParseResult(
                content=content,
                content_hash=content_hash,
                size_bytes=size_bytes,
                mime_type="application/pdf",
                encoding="binary",
                line_count=content.count("\n") + 1,
                source_format="pdf",
                extraction_quality=ExtractionQuality.fallback(
                    warnings=(f"extraction_error:{exc}",)
                ),
            )

        body = "\n\n".join(parts)
        metadata_str = "\n".join(metadata_lines)
        separator = "\n\n" if body else ""
        content = normalize_text(f"{body}{separator}{metadata_str}")
        char_count = len(body)

        if is_ocr and ocr_pages == total_pages:
            quality = ExtractionQuality.ocr_result(
                engine=ocr_engine or "tesseract",
                confidence=0.75,
                char_count=char_count,
                warnings=tuple(warnings),
            )
        elif is_ocr:
            quality = ExtractionQuality.ocr_result(
                engine=ocr_engine or "tesseract",
                confidence=0.85,
                char_count=char_count,
                warnings=tuple(warnings),
            )
            quality = ExtractionQuality(
                method="text_layer",
                confidence=0.90,
                char_count=char_count,
                is_ocr=True,
                ocr_engine=ocr_engine,
                page_count=total_pages,
                warnings=tuple(warnings),
            )
        elif body:
            quality = ExtractionQuality.text_layer(
                char_count=char_count,
                page_count=total_pages,
                warnings=tuple(warnings),
            )
        else:
            quality = ExtractionQuality.metadata_only(warnings=tuple(warnings))

        return ParseResult(
            content=content,
            content_hash=content_hash,
            size_bytes=size_bytes,
            mime_type="application/pdf",
            encoding="utf-8",
            line_count=content.count("\n") + (1 if content else 0),
            source_format="pdf",
            extraction_quality=quality,
        )

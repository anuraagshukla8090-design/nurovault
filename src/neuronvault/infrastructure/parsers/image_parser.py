"""
NeuronVault — Image Parser
============================
Two-tier image content extraction:
  1. Metadata layer (always): EXIF data via Pillow — dimensions, format,
     color mode, capture date, camera info, GPS coordinates.
  2. OCR layer (optional): pytesseract for screenshots and document scans.
     OCR is only attempted on images that pass a content-type heuristic
     (high-resolution, low color variance → likely a screenshot or document).

Design:
- Pillow is required for the metadata layer; import-guarded gracefully.
- pytesseract is optional — images are still indexed via metadata if absent.
- SVG is handled separately as XML text (no Pillow needed).
- All blocking I/O runs in asyncio.to_thread.

Install:
    pip install -e ".[ingestion]"       # Pillow (metadata)
    pip install -e ".[ingestion,ocr]"   # Pillow + pytesseract (metadata + OCR)
    winget install UB-Mannheim.TesseractOCR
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
    read_file_raw,
    MAX_IMAGE_BYTES,
)

logger = get_logger(__name__)

_RASTER_EXTENSIONS: frozenset[str] = frozenset({
    ".png", ".jpg", ".jpeg", ".gif", ".bmp", ".webp", ".tiff", ".tif",
})
_SVG_EXTENSIONS: frozenset[str] = frozenset({".svg"})
_SUPPORTED: frozenset[str] = _RASTER_EXTENSIONS | _SVG_EXTENSIONS

# Heuristics for OCR candidacy
_OCR_MIN_WIDTH = 400       # px — ignore tiny thumbnails
_OCR_MIN_HEIGHT = 200      # px
_OCR_MAX_COLORS = 50_000   # distinct colors — screenshots have fewer colors than photos


def _is_pillow_available() -> bool:
    try:
        import PIL  # noqa: F401
        return True
    except ImportError:
        return False


def _is_ocr_available() -> bool:
    try:
        import pytesseract  # noqa: F401
        pytesseract.get_tesseract_version()
        return True
    except Exception:
        return False


class ImageParser:
    """Parser for raster image files.

    Stateless — safe to share a single instance across concurrent calls.
    Requires Pillow for metadata extraction. pytesseract is optional for OCR.
    SVG files are handled as XML text (no Pillow required).
    """

    @staticmethod
    def is_available() -> bool:
        """Always available — SVG handled via text; rasters need Pillow but degrade gracefully."""
        return True

    @property
    def name(self) -> str:
        return "image"

    @property
    def supported_extensions(self) -> frozenset[str]:
        return _SUPPORTED

    def supports(self, path: Path) -> bool:
        return path.suffix.lower() in _SUPPORTED

    async def parse(self, path: Path) -> ParseResult:
        """Extract metadata and optionally OCR content from an image."""
        ext = path.suffix.lower()

        if ext in _SVG_EXTENSIONS:
            return await self._parse_svg(path)

        return await self._parse_raster(path)

    async def _parse_svg(self, path: Path) -> ParseResult:
        """SVG is XML text — extract as structured text."""
        import re
        raw, is_truncated = await read_file_raw(path)
        content_hash = hashlib.sha256(raw).hexdigest()
        text = raw.decode("utf-8", errors="replace")

        # Strip XML tags for plain-text representation
        plain = re.sub(r"<[^>]+>", " ", text)
        plain = re.sub(r"\s+", " ", plain).strip()

        meta_lines = [
            "# svg_metadata",
            f"filename: {path.name}",
            f"size_bytes: {len(raw)}",
        ]
        content = normalize_text(plain + "\n\n" + "\n".join(meta_lines))
        return ParseResult(
            content=content,
            content_hash=content_hash,
            size_bytes=len(raw),
            mime_type="image/svg+xml",
            encoding="utf-8",
            line_count=content.count("\n") + 1,
            is_truncated=is_truncated,
            source_format="image",
            extraction_quality=ExtractionQuality.structured(char_count=len(plain)),
        )

    async def _parse_raster(self, path: Path) -> ParseResult:
        """Raster image: EXIF metadata + optional OCR."""
        raw, is_truncated = await read_file_raw(path, max_bytes=MAX_IMAGE_BYTES)
        content_hash = hashlib.sha256(raw).hexdigest()
        size_bytes = len(raw)
        mime = _ext_to_mime(path.suffix.lower())

        if not _is_pillow_available():
            logger.warning("image_parser.pillow_unavailable", path=str(path))
            content = f"# image_metadata\nfilename: {path.name}\nsize_bytes: {size_bytes}\n"
            return ParseResult(
                content=content,
                content_hash=content_hash,
                size_bytes=size_bytes,
                mime_type=mime,
                encoding="binary",
                line_count=content.count("\n") + 1,
                source_format="image",
                extraction_quality=ExtractionQuality.metadata_only(
                    warnings=("pillow_unavailable",)
                ),
            )

        result = await asyncio.to_thread(
            self._extract_raster, path, raw, content_hash, size_bytes, mime, is_truncated
        )
        return result

    @staticmethod
    def _extract_raster(
        path: Path,
        raw: bytes,
        content_hash: str,
        size_bytes: int,
        mime: str,
        is_truncated: bool,
    ) -> ParseResult:
        """Synchronous extraction — runs in executor thread."""
        import io
        from PIL import Image, ExifTags

        warnings: list[str] = []
        if is_truncated:
            warnings.append("image_truncated_for_processing")

        try:
            img = Image.open(io.BytesIO(raw))
            img.verify()                        # Force-decode header to catch corrupt files
            img = Image.open(io.BytesIO(raw))   # Re-open after verify (verify closes the image)
            width, height = img.size
            mode = img.mode
            fmt = img.format or path.suffix.upper().lstrip(".")
        except Exception as exc:
            logger.error("image_parser.open_failed", path=str(path), error=str(exc))
            # Re-raise so the indexing use case treats this as a parse error
            # and leaves is_indexed=False (same as an unreadable binary file).
            raise OSError(f"Cannot identify image file {path.name!r}: {exc}") from exc

        # ── EXIF metadata ──────────────────────────────────────────────────────
        meta_lines = [
            "# image_metadata",
            f"filename: {path.name}",
            f"dimensions: {width}×{height}",
            f"format: {fmt}",
            f"mode: {mode}",
            f"size_bytes: {size_bytes}",
        ]

        try:
            exif_data = img._getexif()  # type: ignore[attr-defined]
            if exif_data:
                tags = {
                    ExifTags.TAGS.get(k, k): v
                    for k, v in exif_data.items()
                    if k in ExifTags.TAGS
                }
                if "DateTime" in tags:
                    meta_lines.append(f"captured: {tags['DateTime']}")
                if "DateTimeOriginal" in tags:
                    meta_lines.append(f"captured_original: {tags['DateTimeOriginal']}")
                if "Make" in tags or "Model" in tags:
                    camera = f"{tags.get('Make', '')} {tags.get('Model', '')}".strip()
                    meta_lines.append(f"camera: {camera}")
                if "Software" in tags:
                    meta_lines.append(f"software: {tags['Software']}")
                if "GPSInfo" in tags:
                    meta_lines.append("has_gps: true")
        except Exception:
            warnings.append("exif_read_failed")

        # ── OCR decision heuristic ─────────────────────────────────────────────
        ocr_text = ""
        is_ocr = False
        if (
            width >= _OCR_MIN_WIDTH
            and height >= _OCR_MIN_HEIGHT
            and _should_attempt_ocr(img)
            and _is_ocr_available()
        ):
            try:
                import pytesseract
                img_rgb = img.convert("RGB")
                ocr_text = pytesseract.image_to_string(img_rgb, config="--psm 6").strip()
                if ocr_text:
                    is_ocr = True
                    meta_lines.append(f"ocr_chars: {len(ocr_text)}")
            except Exception as exc:
                logger.warning("image_parser.ocr_failed", path=str(path), error=str(exc))
                warnings.append(f"ocr_failed:{exc}")

        # ── Assemble content ───────────────────────────────────────────────────
        metadata_str = "\n".join(meta_lines)
        if ocr_text:
            full_content = normalize_text(
                f"# image_content (ocr)\n{ocr_text}\n\n{metadata_str}"
            )
        else:
            full_content = normalize_text(metadata_str)

        if is_ocr:
            quality = ExtractionQuality.ocr_result(
                engine="tesseract",
                confidence=0.75,
                char_count=len(ocr_text),
                warnings=tuple(warnings),
            )
        else:
            quality = ExtractionQuality.metadata_only(warnings=tuple(warnings))

        return ParseResult(
            content=full_content,
            content_hash=content_hash,
            size_bytes=size_bytes,
            mime_type=mime,
            encoding="binary",
            line_count=full_content.count("\n") + (1 if full_content else 0),
            source_format="image",
            extraction_quality=quality,
        )


def _should_attempt_ocr(img: object) -> bool:
    """Heuristic: is this image likely a screenshot or document scan?

    Checks distinct color count — documents/screenshots have far fewer colors
    than photographs. This avoids running (slow) OCR on photos.
    """
    try:
        from PIL import Image
        assert isinstance(img, Image.Image)
        # Convert to RGB for consistent getcolors behavior
        sample = img.convert("RGB")
        # Use a smaller sample for speed on large images
        sample.thumbnail((400, 400))
        colors = sample.getcolors(maxcolors=_OCR_MAX_COLORS)
        # If getcolors returns None → more colors than maxcolors → likely a photo
        return colors is not None
    except Exception:
        return False


def _ext_to_mime(ext: str) -> str:
    _MAP = {
        ".png": "image/png",
        ".jpg": "image/jpeg",
        ".jpeg": "image/jpeg",
        ".gif": "image/gif",
        ".bmp": "image/bmp",
        ".webp": "image/webp",
        ".tiff": "image/tiff",
        ".tif": "image/tiff",
        ".svg": "image/svg+xml",
    }
    return _MAP.get(ext, "image/unknown")

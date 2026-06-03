"""
NeuronVault — XLSX Parser
===========================
Extracts content from Microsoft Excel spreadsheets (.xlsx).

Strategy:
- Uses openpyxl for structured extraction.
- Each worksheet is a named section; column headers are extracted.
- Bounded by row/sheet limits to prevent oversized extraction.
- Numbers, dates, and text are normalised to strings.
- A metadata footer records sheet names, row counts, column headers.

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

_SUPPORTED: frozenset[str] = frozenset({".xlsx", ".xls", ".xlsm"})

# Limits to prevent memory issues with very large spreadsheets
_MAX_SHEETS = 10
_MAX_ROWS_PER_SHEET = 2000
_MAX_COLS_PER_SHEET = 100


def _is_openpyxl_available() -> bool:
    try:
        import openpyxl  # noqa: F401
        return True
    except ImportError:
        return False


class XlsxParser:
    """Parser for Microsoft Excel spreadsheets (.xlsx, .xlsm).

    Stateless — safe to share a single instance across concurrent calls.
    Falls back to metadata-only if openpyxl is not installed.
    """

    @staticmethod
    def is_available() -> bool:
        """Return True if openpyxl is installed."""
        return _is_openpyxl_available()

    @property
    def name(self) -> str:
        return "xlsx"

    @property
    def supported_extensions(self) -> frozenset[str]:
        return _SUPPORTED

    def supports(self, path: Path) -> bool:
        return path.suffix.lower() in _SUPPORTED

    async def parse(self, path: Path) -> ParseResult:
        """Extract content from an Excel spreadsheet."""
        raw_bytes = await asyncio.to_thread(path.read_bytes)
        content_hash = hashlib.sha256(raw_bytes).hexdigest()
        size_bytes = len(raw_bytes)

        if not _is_openpyxl_available():
            logger.warning("xlsx_parser.openpyxl_unavailable", path=str(path))
            content = f"# xlsx_metadata\nfilename: {path.name}\nsize_bytes: {size_bytes}\n"
            return ParseResult(
                content=content,
                content_hash=content_hash,
                size_bytes=size_bytes,
                mime_type="application/vnd.openxmlformats-officedocument.spreadsheetml.sheet",
                encoding="binary",
                line_count=content.count("\n") + 1,
                source_format="xlsx",
                extraction_quality=ExtractionQuality.metadata_only(
                    warnings=("openpyxl_unavailable",)
                ),
            )

        result = await asyncio.to_thread(
            self._extract_xlsx, path, raw_bytes, content_hash, size_bytes
        )
        return result

    @staticmethod
    def _extract_xlsx(
        path: Path,
        raw_bytes: bytes,
        content_hash: str,
        size_bytes: int,
    ) -> ParseResult:
        """Synchronous extraction — runs in executor thread."""
        import io
        import openpyxl
        from openpyxl.utils.exceptions import InvalidFileException

        warnings: list[str] = []
        parts: list[str] = []
        total_sheets = 0
        total_rows = 0

        try:
            wb = openpyxl.load_workbook(
                io.BytesIO(raw_bytes),
                read_only=True,
                data_only=True,
            )
            sheet_names = wb.sheetnames
            total_sheets = len(sheet_names)

            if total_sheets > _MAX_SHEETS:
                warnings.append(f"truncated_sheets:{total_sheets}_to_{_MAX_SHEETS}")

            for sheet_name in sheet_names[:_MAX_SHEETS]:
                ws = wb[sheet_name]
                sheet_parts: list[str] = []
                row_count = 0
                headers: list[str] = []

                for row_idx, row in enumerate(ws.iter_rows(values_only=True)):
                    if row_idx >= _MAX_ROWS_PER_SHEET:
                        warnings.append(
                            f"sheet_{sheet_name!r}_truncated_at_{_MAX_ROWS_PER_SHEET}_rows"
                        )
                        break

                    # Cap columns
                    row_data = row[:_MAX_COLS_PER_SHEET]
                    cells = [_cell_to_str(v) for v in row_data]

                    if row_idx == 0:
                        # First row is headers
                        headers = [c for c in cells if c]
                        if headers:
                            sheet_parts.append(" | ".join(headers))
                        continue

                    if any(c for c in cells):
                        sheet_parts.append(" | ".join(cells))
                        row_count += 1

                total_rows += row_count

                if sheet_parts:
                    header_line = f"\n=== Sheet: {sheet_name} ===\n"
                    parts.append(header_line + "\n".join(sheet_parts))
                elif headers:
                    parts.append(f"\n=== Sheet: {sheet_name} ===\n(headers: {', '.join(headers)})")

            wb.close()

        except InvalidFileException as exc:
            logger.error("xlsx_parser.invalid_file", path=str(path), error=str(exc))
            content = f"# xlsx_metadata\nfilename: {path.name}\nerror: {exc}\n"
            return ParseResult(
                content=content,
                content_hash=content_hash,
                size_bytes=size_bytes,
                mime_type="application/vnd.openxmlformats-officedocument.spreadsheetml.sheet",
                encoding="utf-8",
                line_count=content.count("\n") + 1,
                source_format="xlsx",
                extraction_quality=ExtractionQuality.fallback(
                    warnings=(f"invalid_file:{exc}",)
                ),
            )
        except Exception as exc:
            logger.error("xlsx_parser.extraction_failed", path=str(path), error=str(exc))
            content = f"# xlsx_metadata\nfilename: {path.name}\nextraction_error: {exc}\n"
            return ParseResult(
                content=content,
                content_hash=content_hash,
                size_bytes=size_bytes,
                mime_type="application/vnd.openxmlformats-officedocument.spreadsheetml.sheet",
                encoding="utf-8",
                line_count=content.count("\n") + 1,
                source_format="xlsx",
                extraction_quality=ExtractionQuality.fallback(
                    warnings=(f"extraction_error:{exc}",)
                ),
            )

        meta_lines = [
            "# xlsx_metadata",
            f"filename: {path.name}",
            f"sheets: {', '.join(sheet_names[:_MAX_SHEETS])}",
            f"total_sheets: {total_sheets}",
            f"extracted_rows: {total_rows}",
        ]

        body = "\n\n".join(parts)
        metadata_str = "\n".join(meta_lines)
        full_content = normalize_text(f"{body}\n\n{metadata_str}")
        char_count = len(body)

        return ParseResult(
            content=full_content,
            content_hash=content_hash,
            size_bytes=size_bytes,
            mime_type="application/vnd.openxmlformats-officedocument.spreadsheetml.sheet",
            encoding="utf-8",
            line_count=full_content.count("\n") + (1 if full_content else 0),
            source_format="xlsx",
            extraction_quality=ExtractionQuality.structured(
                char_count=char_count,
                warnings=tuple(warnings),
            ),
        )


def _cell_to_str(value: object) -> str:
    """Convert a cell value to a clean string."""
    if value is None:
        return ""
    if isinstance(value, bool):
        return "TRUE" if value else "FALSE"
    if isinstance(value, float):
        # Avoid trailing zeros for whole numbers
        return str(int(value)) if value == int(value) else f"{value:.6g}"
    from datetime import datetime, date
    if isinstance(value, (datetime, date)):
        return value.isoformat()
    return str(value).strip()

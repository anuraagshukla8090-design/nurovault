"""
NeuronVault — Structured Data Parser
=======================================
Enhanced extraction for JSON, CSV, and XML files beyond raw text rendering.

Replaces PlainTextParser for these formats (higher-priority registration).
Extracts structural metadata as a searchable footer so that:
  - JSON keys are searchable without semantic embedding
  - CSV column names and sample data are indexed
  - XML element taxonomy is surfaced for keyword search

All extraction uses stdlib only — zero new dependencies.

Strategy per format:
  JSON:
    - Validate and pretty-print for readability.
    - Extract top-level keys and their value types.
    - For arrays: count + element schema.
    - Mark malformed files with a warning.

  CSV:
    - Detect delimiter (comma, semicolon, tab) via csv.Sniffer.
    - Extract headers + sample rows (first 5) as preview.
    - Record total row count for metadata.

  XML:
    - Strip XML tags for body text.
    - Extract unique element tag names for taxonomy metadata.
    - Preserve structured tag/attribute summary for search.
"""

from __future__ import annotations

import csv
import io
import json
import re
from pathlib import Path

from neuronvault.core.logging import get_logger
from neuronvault.infrastructure.parsers.base import (
    ExtractionQuality,
    ParseResult,
    decode_bytes,
    normalize_text,
    read_file_raw,
)

logger = get_logger(__name__)

# Extensions this parser handles (overrides PlainTextParser for these)
_JSON_EXTENSIONS: frozenset[str] = frozenset({".json", ".jsonl", ".ndjson"})
_CSV_EXTENSIONS: frozenset[str] = frozenset({".csv", ".tsv"})
_XML_EXTENSIONS: frozenset[str] = frozenset({".xml"})

_SUPPORTED: frozenset[str] = _JSON_EXTENSIONS | _CSV_EXTENSIONS | _XML_EXTENSIONS

_XML_TAG_RE = re.compile(r"<([a-zA-Z_][a-zA-Z0-9_:-]*)[^>]*>")
_XML_STRIP_RE = re.compile(r"<[^>]+>")


class StructuredDataParser:
    """Enhanced parser for JSON, CSV, and XML files.

    Stateless — safe to share a single instance across concurrent calls.
    Uses only Python stdlib — no additional dependencies.
    Registered at higher priority than PlainTextParser for these extensions.
    """

    @staticmethod
    def is_available() -> bool:
        """Always available — uses stdlib only."""
        return True

    @property
    def name(self) -> str:
        return "structured_data"

    @property
    def supported_extensions(self) -> frozenset[str]:
        return _SUPPORTED

    def supports(self, path: Path) -> bool:
        return path.suffix.lower() in _SUPPORTED

    async def parse(self, path: Path) -> ParseResult:
        """Parse a structured data file with enriched metadata extraction."""
        raw, is_truncated = await read_file_raw(path)
        text, encoding = decode_bytes(raw)
        ext = path.suffix.lower()

        if ext in _JSON_EXTENSIONS:
            content, quality = self._parse_json(text, path, is_truncated)
            mime = "application/json"
        elif ext in _CSV_EXTENSIONS:
            content, quality = self._parse_csv(text, path, is_truncated)
            mime = "text/csv" if ext == ".csv" else "text/tab-separated-values"
        elif ext in _XML_EXTENSIONS:
            content, quality = self._parse_xml(text, path, is_truncated)
            mime = "application/xml"
        else:
            content = normalize_text(text)
            quality = ExtractionQuality.text_layer(char_count=len(text))
            mime = "text/plain"

        import hashlib
        content_hash = hashlib.sha256(raw).hexdigest()

        return ParseResult(
            content=content,
            content_hash=content_hash,
            size_bytes=len(raw),
            mime_type=mime,
            encoding=encoding,
            line_count=content.count("\n") + (1 if content else 0),
            is_truncated=is_truncated,
            source_format="structured",
            extraction_quality=quality,
        )

    # ── JSON ──────────────────────────────────────────────────────────────────

    @staticmethod
    def _parse_json(
        text: str,
        path: Path,
        is_truncated: bool,
    ) -> tuple[str, ExtractionQuality]:
        """Parse JSON with structural summary extraction."""
        warnings: list[str] = []
        if is_truncated:
            warnings.append("truncated")

        raw_text = normalize_text(text)

        try:
            data = json.loads(text)
        except json.JSONDecodeError as exc:
            warnings.append(f"malformed_json:{exc.msg}")
            content = normalize_text(
                f"{raw_text}\n\n# json_metadata\nfilename: {path.name}\nstatus: malformed\nerror: {exc.msg}"
            )
            return content, ExtractionQuality.structured(
                char_count=len(raw_text),
                warnings=tuple(warnings),
            )

        # Build structural summary
        summary_lines = [f"# json_metadata", f"filename: {path.name}"]

        if isinstance(data, dict):
            summary_lines.append(f"type: object")
            summary_lines.append(f"keys: {len(data)}")
            key_types: list[str] = []
            for k, v in list(data.items())[:30]:
                type_name = type(v).__name__
                if isinstance(v, list):
                    type_name = f"array[{len(v)}]"
                elif isinstance(v, dict):
                    type_name = f"object{{{len(v)}}}"
                key_types.append(f"{k}: {type_name}")
            summary_lines.append(f"structure: {', '.join(key_types)}")
            if len(data) > 30:
                summary_lines.append(f"more_keys: {len(data) - 30}")

        elif isinstance(data, list):
            summary_lines.append(f"type: array")
            summary_lines.append(f"length: {len(data)}")
            if data:
                first = data[0]
                if isinstance(first, dict):
                    summary_lines.append(f"element_keys: {', '.join(list(first.keys())[:20])}")
                else:
                    summary_lines.append(f"element_type: {type(first).__name__}")

        elif isinstance(data, (str, int, float, bool)):
            summary_lines.append(f"type: {type(data).__name__}")
            summary_lines.append(f"value: {str(data)[:200]}")

        metadata_str = "\n".join(summary_lines)
        content = normalize_text(f"{raw_text}\n\n{metadata_str}")
        return content, ExtractionQuality.structured(
            char_count=len(raw_text),
            warnings=tuple(warnings),
        )

    # ── CSV ───────────────────────────────────────────────────────────────────

    @staticmethod
    def _parse_csv(
        text: str,
        path: Path,
        is_truncated: bool,
    ) -> tuple[str, ExtractionQuality]:
        """Parse CSV with column headers + sample rows."""
        warnings: list[str] = []
        if is_truncated:
            warnings.append("truncated")

        try:
            dialect = csv.Sniffer().sniff(text[:4096], delimiters=",;\t|")
        except csv.Error:
            dialect = csv.excel  # default to comma

        reader = csv.reader(io.StringIO(text), dialect)
        rows: list[list[str]] = []
        headers: list[str] = []

        for row_idx, row in enumerate(reader):
            if row_idx == 0:
                headers = row
            rows.append(row)
            if row_idx >= 5:  # only sample first 5 data rows for preview
                break

        total_rows = text.count("\n")

        meta_lines = [
            "# csv_metadata",
            f"filename: {path.name}",
            f"columns: {len(headers)}",
            f"headers: {', '.join(headers[:50])}",
            f"approx_rows: {total_rows}",
            f"delimiter: {repr(getattr(dialect, 'delimiter', ','))}",
        ]

        # Include first 5 data rows as preview
        sample_rows: list[str] = []
        for row in rows[1:6]:
            sample_rows.append(" | ".join(str(v) for v in row))

        raw_text = normalize_text(text)
        sample_str = "\n".join(sample_rows)
        meta_str = "\n".join(meta_lines)

        content = normalize_text(
            f"# csv_headers\n{' | '.join(headers)}\n\n# csv_sample\n{sample_str}\n\n{raw_text}\n\n{meta_str}"
        )
        return content, ExtractionQuality.structured(
            char_count=len(raw_text),
            warnings=tuple(warnings),
        )

    # ── XML ───────────────────────────────────────────────────────────────────

    @staticmethod
    def _parse_xml(
        text: str,
        path: Path,
        is_truncated: bool,
    ) -> tuple[str, ExtractionQuality]:
        """Parse XML: strip tags for body text + extract element taxonomy."""
        warnings: list[str] = []
        if is_truncated:
            warnings.append("truncated")

        # Extract unique element tag names for taxonomy
        tag_names = sorted(set(_XML_TAG_RE.findall(text)))
        # Strip all XML tags for plain-text body
        plain_text = _XML_STRIP_RE.sub(" ", text)
        plain_text = re.sub(r"\s+", " ", plain_text).strip()

        meta_lines = [
            "# xml_metadata",
            f"filename: {path.name}",
            f"unique_elements: {len(tag_names)}",
        ]
        if tag_names:
            meta_lines.append(f"element_tags: {', '.join(tag_names[:50])}")
        if len(tag_names) > 50:
            meta_lines.append(f"more_elements: {len(tag_names) - 50}")

        body = normalize_text(plain_text)
        meta_str = "\n".join(meta_lines)
        content = normalize_text(f"{body}\n\n{meta_str}")
        return content, ExtractionQuality.structured(
            char_count=len(body),
            warnings=tuple(warnings),
        )

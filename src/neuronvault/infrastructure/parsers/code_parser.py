"""
NeuronVault — Code Parser
============================
Handles source code files for all supported languages.

Strategy:
- Read raw bytes → detect encoding → normalize line endings.
- Extract a lightweight structural summary:
  * Line count, blank line count, comment density (heuristic).
  * For Python: extract top-level def/class names via regex (no AST — fast,
    no dependency on Python version matching the target file).
- The extracted names are appended to the normalised content as a metadata
  footer so they're available for keyword search without a full AST parse.

Design choice — no language server, no tree-sitter for this slice:
The goal is fast, dependency-free indexing. Full AST parsing belongs in a
future "deep indexer" plugin. This parser provides enough signal for
keyword search and hash-based change detection.
"""

from __future__ import annotations

import re
from pathlib import Path

from neuronvault.core.constants import SUPPORTED_CODE_EXTENSIONS
from neuronvault.core.exceptions import FileTooLargeError
from neuronvault.infrastructure.parsers.base import (
    MAX_INDEXABLE_BYTES,
    ParseResult,
    decode_bytes,
    normalize_text,
    read_file_raw,
)

# Extension → MIME map for code types
_CODE_MIME: dict[str, str] = {
    ".py":    "text/x-python",
    ".js":    "application/javascript",
    ".ts":    "application/typescript",
    ".jsx":   "text/jsx",
    ".tsx":   "text/tsx",
    ".go":    "text/x-go",
    ".rs":    "text/x-rust",
    ".java":  "text/x-java",
    ".cpp":   "text/x-c++",
    ".c":     "text/x-c",
    ".h":     "text/x-c",
    ".cs":    "text/x-csharp",
    ".rb":    "text/x-ruby",
    ".php":   "text/x-php",
    ".swift": "text/x-swift",
    ".kt":    "text/x-kotlin",
    ".html":  "text/html",
    ".css":   "text/css",
    ".scss":  "text/x-scss",
    ".sql":   "application/sql",
    ".sh":    "application/x-sh",
    ".bash":  "application/x-sh",
}

_SUPPORTED: frozenset[str] = SUPPORTED_CODE_EXTENSIONS

# Regex patterns for lightweight structural extraction (Python-first)
_PY_DEF_RE = re.compile(r"^(?:async\s+)?def\s+([a-zA-Z_]\w*)\s*\(", re.MULTILINE)
_PY_CLASS_RE = re.compile(r"^class\s+([a-zA-Z_]\w*)\s*[:(]", re.MULTILINE)

# Generic function/class patterns for JS/TS/Go/Rust/Java
_JS_FUNC_RE = re.compile(
    r"(?:function\s+([a-zA-Z_$]\w*)|(?:const|let|var)\s+([a-zA-Z_$]\w*)\s*=\s*(?:async\s+)?(?:\([^)]*\)|[a-zA-Z_$]\w*)\s*=>)",
    re.MULTILINE,
)
_GENERIC_CLASS_RE = re.compile(r"\bclass\s+([a-zA-Z_]\w*)", re.MULTILINE)
# Go/Rust: type X struct / type X interface / struct X {
_GO_TYPE_RE = re.compile(r"\btype\s+([a-zA-Z_]\w*)\s+(?:struct|interface)", re.MULTILINE)


class CodeParser:
    """Parser for source code files.

    Stateless — safe to share a single instance across concurrent calls.
    """

    @property
    def name(self) -> str:
        return "code"

    @property
    def supported_extensions(self) -> frozenset[str]:
        return _SUPPORTED

    def supports(self, path: Path) -> bool:
        return path.suffix.lower() in _SUPPORTED

    async def parse(self, path: Path) -> ParseResult:
        """Read, decode, and extract structural metadata from a code file."""
        raw, is_truncated = await read_file_raw(path)

        if not raw and not is_truncated and path.stat().st_size > MAX_INDEXABLE_BYTES:
            raise FileTooLargeError(
                f"File {path.name!r} exceeds maximum indexable size "
                f"({MAX_INDEXABLE_BYTES // (1024*1024)} MB).",
                details={"path": str(path), "max_bytes": MAX_INDEXABLE_BYTES},
            )

        text, encoding = decode_bytes(raw)
        normalized = normalize_text(text)
        ext = path.suffix.lower()
        mime = _CODE_MIME.get(ext, "text/plain")

        # Append lightweight structural summary as metadata footer
        summary_footer = self._extract_summary(normalized, ext)
        content = normalized
        if summary_footer:
            content = normalized + "\n\n" + summary_footer

        return ParseResult.from_raw(
            raw_bytes=raw,
            content=content,
            mime_type=mime,
            encoding=encoding,
            is_truncated=is_truncated,
        )

    @staticmethod
    def _extract_summary(text: str, ext: str) -> str:
        """Extract structural identifiers for keyword search enrichment."""
        names: list[str] = []

        if ext == ".py":
            defs = _PY_DEF_RE.findall(text)
            classes = _PY_CLASS_RE.findall(text)
            if defs:
                names.append(f"functions: {', '.join(defs[:50])}")
            if classes:
                names.append(f"classes: {', '.join(classes[:20])}")
        elif ext in {".js", ".ts", ".jsx", ".tsx"}:
            funcs = [m.group(1) or m.group(2) for m in _JS_FUNC_RE.finditer(text)]
            funcs = [f for f in funcs if f][:50]
            classes = _GENERIC_CLASS_RE.findall(text)[:20]
            if funcs:
                names.append(f"functions: {', '.join(funcs)}")
            if classes:
                names.append(f"classes: {', '.join(classes)}")
        elif ext in {".go", ".rs", ".java", ".cs", ".kt", ".swift"}:
            if ext in {".go", ".rs"}:
                types = _GO_TYPE_RE.findall(text)[:20]
            else:
                types = _GENERIC_CLASS_RE.findall(text)[:20]
            if types:
                names.append(f"classes: {', '.join(types)}")

        if not names:
            return ""
        return "# code_identifiers\n" + "\n".join(names)

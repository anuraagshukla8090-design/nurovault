"""
NeuronVault — Parser Registry
================================
Central registry for all file parsers.

Design:
- Singleton (constructed once by IndexingWorker/Container).
- Maps file extension → IParser instance.
- Resolution order: exact extension match → fallback text parser (for any
  unknown but readable extension) → ParserNotFoundError.
- All parser instances are stateless — shared safely across concurrent calls.
- ``register()`` allows runtime extension for future plugin parsers.
"""

from __future__ import annotations

from pathlib import Path

from neuronvault.core.exceptions import ParserNotFoundError
from neuronvault.core.logging import get_logger
from neuronvault.infrastructure.parsers.base import IParser, ParseResult
from neuronvault.infrastructure.parsers.code_parser import CodeParser
from neuronvault.infrastructure.parsers.text_parser import PlainTextParser

logger = get_logger(__name__)

# Extensions the registry will NEVER attempt to parse (binary formats
# without text extraction support in this slice).
_BINARY_SKIP_EXTENSIONS: frozenset[str] = frozenset({
    ".pdf", ".docx", ".doc", ".odt", ".pptx", ".xlsx",  # documents
    ".png", ".jpg", ".jpeg", ".gif", ".bmp", ".webp", ".svg", ".ico",  # images
    ".mp3", ".wav", ".flac", ".ogg", ".m4a", ".aac",  # audio
    ".mp4", ".avi", ".mkv", ".mov", ".webm", ".flv",  # video
    ".zip", ".tar", ".gz", ".bz2", ".7z", ".rar", ".xz",  # archives
    ".pyc", ".pyo", ".pyd",  # compiled python
    ".exe", ".dll", ".so", ".dylib",  # native binaries
    ".db", ".sqlite", ".sqlite3",  # databases
    ".bin", ".dat",  # raw binary
})


class ParserRegistry:
    """Registry that maps file paths to the appropriate IParser instance.

    Usage:
        registry = ParserRegistry.build_default()
        parser = registry.get_parser(path)
        result = await parser.parse(path)
    """

    def __init__(self) -> None:
        self._parsers: list[IParser] = []
        self._fallback: IParser | None = None

    def register(self, parser: IParser) -> None:
        """Register a parser.  Higher-priority parsers should be registered first."""
        self._parsers.append(parser)
        logger.debug(
            "parser_registry.registered",
            parser=parser.name,
            extensions=sorted(parser.supported_extensions),
        )

    def set_fallback(self, parser: IParser) -> None:
        """Set a fallback parser used when no registered parser claims the file."""
        self._fallback = parser

    def get_parser(self, path: Path) -> IParser:
        """Return the best parser for ``path``.

        Resolution:
        1. Skip-list check (binary formats) → ParserNotFoundError immediately.
        2. First registered parser whose ``supports(path)`` returns True.
        3. Fallback parser (PlainTextParser) for unknown readable extensions.
        4. ParserNotFoundError if none found and no fallback.
        """
        ext = path.suffix.lower()

        if ext in _BINARY_SKIP_EXTENSIONS:
            raise ParserNotFoundError(
                f"No parser available for binary format {ext!r}.",
                details={"path": str(path), "extension": ext},
            )

        for parser in self._parsers:
            if parser.supports(path):
                return parser

        if self._fallback is not None:
            logger.debug(
                "parser_registry.fallback_used",
                path=str(path),
                extension=ext,
                fallback=self._fallback.name,
            )
            return self._fallback

        raise ParserNotFoundError(
            f"No parser found for extension {ext!r}.",
            details={"path": str(path), "extension": ext},
        )

    def can_parse(self, path: Path) -> bool:
        """Return True if any parser (including fallback) can handle ``path``."""
        ext = path.suffix.lower()
        if ext in _BINARY_SKIP_EXTENSIONS:
            return False
        for parser in self._parsers:
            if parser.supports(path):
                return True
        return self._fallback is not None

    @property
    def parser_names(self) -> list[str]:
        """Names of all registered parsers (for diagnostics)."""
        return [p.name for p in self._parsers]

    @classmethod
    def build_default(cls) -> "ParserRegistry":
        """Build the standard registry with all built-in parsers.

        Registration order determines priority for overlapping extensions.
        CodeParser is registered first; PlainTextParser is the fallback.
        """
        registry = cls()
        registry.register(CodeParser())
        registry.register(PlainTextParser())
        registry.set_fallback(PlainTextParser())
        return registry

"""
NeuronVault — Parser Registry
================================
Central registry for all file parsers.

Design:
- Singleton (constructed once by IndexingWorker/Container).
- Maps file extension → IParser instance.
- Resolution order: exact extension match (registered order) → fallback
  text parser → ParserNotFoundError.
- All parser instances are stateless — shared safely across concurrent calls.
- ``register()`` allows runtime extension for future plugin parsers.
- New parsers use ``is_available()`` guards — only registered when their
  optional library dependency is installed. Graceful degradation is handled
  within each parser for formats that can be partially extracted.

Binary-skip list (permanently skipped — no extraction possible):
  Audio, video, compiled binaries, archives, raw binary blobs.
  Document formats (PDF, DOCX, etc.) and image formats are NO LONGER in this
  list — they are handled by the new multimodal parsers.
"""

from __future__ import annotations

from pathlib import Path

from neuronvault.core.exceptions import ParserNotFoundError
from neuronvault.core.logging import get_logger
from neuronvault.infrastructure.parsers.base import IParser, ParseResult
from neuronvault.infrastructure.parsers.code_parser import CodeParser
from neuronvault.infrastructure.parsers.text_parser import PlainTextParser

logger = get_logger(__name__)

# Extensions the registry will NEVER attempt to parse.
# NOTE: Document (.pdf, .docx, etc.) and image (.png, .jpg, etc.) extensions
# have been removed from this list — they are now handled by dedicated parsers.
_BINARY_SKIP_EXTENSIONS: frozenset[str] = frozenset({
    ".mp3", ".wav", ".flac", ".ogg", ".m4a", ".aac",                 # audio
    ".mp4", ".avi", ".mkv", ".mov", ".webm", ".flv",                  # video
    ".zip", ".tar", ".gz", ".bz2", ".7z", ".rar", ".xz",             # archives
    ".pyc", ".pyo", ".pyd",                                           # compiled python
    ".exe", ".dll", ".so", ".dylib",                                  # native binaries
    ".db", ".sqlite", ".sqlite3",                                     # databases
    ".bin", ".dat",                                                   # raw binary
    ".ico",                                                           # icon (tiny, no content)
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
        1. Skip-list check (audio/video/binary) → ParserNotFoundError immediately.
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
        """Build the standard registry with all available parsers.

        Registration order determines priority for overlapping extensions:
        1. StructuredDataParser (JSON/CSV/XML — enriched over PlainText)
        2. PdfParser  (if pymupdf installed)
        3. DocxParser (if python-docx installed)
        4. XlsxParser (if openpyxl installed)
        5. PptxParser (if python-pptx installed)
        6. OdtParser  (always — has ZIP fallback)
        7. ImageParser (always — has metadata-only mode)
        8. CodeParser
        9. PlainTextParser
        Fallback: PlainTextParser
        """
        registry = cls()

        # ── Structured data (higher priority than PlainText for JSON/CSV/XML)
        from neuronvault.infrastructure.parsers.structured_parser import StructuredDataParser
        registry.register(StructuredDataParser())

        # ── Document parsers (availability-gated)
        try:
            from neuronvault.infrastructure.parsers.pdf_parser import PdfParser
            if PdfParser.is_available():
                registry.register(PdfParser())
                logger.debug("parser_registry.pdf_parser_registered")
            else:
                logger.info(
                    "parser_registry.pdf_parser_unavailable",
                    hint="pip install -e '.[ingestion]' to enable PDF parsing",
                )
        except ImportError:
            pass

        try:
            from neuronvault.infrastructure.parsers.docx_parser import DocxParser
            if DocxParser.is_available():
                registry.register(DocxParser())
                logger.debug("parser_registry.docx_parser_registered")
            else:
                logger.info(
                    "parser_registry.docx_parser_unavailable",
                    hint="pip install -e '.[ingestion]' to enable DOCX parsing",
                )
        except ImportError:
            pass

        try:
            from neuronvault.infrastructure.parsers.xlsx_parser import XlsxParser
            if XlsxParser.is_available():
                registry.register(XlsxParser())
                logger.debug("parser_registry.xlsx_parser_registered")
            else:
                logger.info(
                    "parser_registry.xlsx_parser_unavailable",
                    hint="pip install -e '.[ingestion]' to enable XLSX parsing",
                )
        except ImportError:
            pass

        try:
            from neuronvault.infrastructure.parsers.pptx_parser import PptxParser
            if PptxParser.is_available():
                registry.register(PptxParser())
                logger.debug("parser_registry.pptx_parser_registered")
            else:
                logger.info(
                    "parser_registry.pptx_parser_unavailable",
                    hint="pip install -e '.[ingestion]' to enable PPTX parsing",
                )
        except ImportError:
            pass

        try:
            from neuronvault.infrastructure.parsers.odt_parser import OdtParser
            registry.register(OdtParser())  # always — has ZIP fallback
            logger.debug("parser_registry.odt_parser_registered")
        except ImportError:
            pass

        # ── Image parser (always registered — has metadata-only mode)
        try:
            from neuronvault.infrastructure.parsers.image_parser import ImageParser
            registry.register(ImageParser())
            logger.debug("parser_registry.image_parser_registered")
        except ImportError:
            pass

        # ── Text/code parsers
        registry.register(CodeParser())
        registry.register(PlainTextParser())
        registry.set_fallback(PlainTextParser())

        logger.info(
            "parser_registry.built",
            parsers=registry.parser_names,
        )
        return registry

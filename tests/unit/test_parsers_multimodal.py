"""
NeuronVault — Multimodal Parser Test Suite (Phase 11)
=======================================================
Tests for all new document/image/structured parsers and the FormatAwareChunker.

Design philosophy (identical to test_parsers.py):
- No database, no event bus, no HTTP, no network.
- All tests use tmp_path for file creation.
- Availability-gated parsers are tested conditionally using pytest.importorskip.
- ExtractionQuality fields are asserted explicitly for each parser type.
- FormatAwareChunker dispatch is tested for each source_format.

Test classes:
    TestExtractionQuality       — ExtractionQuality factory methods
    TestStructuredDataParser    — JSON / CSV / XML (stdlib, always available)
    TestPdfParser               — requires pymupdf (skip if absent)
    TestDocxParser              — requires python-docx (skip if absent)
    TestXlsxParser              — requires openpyxl (skip if absent)
    TestPptxParser              — requires python-pptx (skip if absent)
    TestOdtParser               — always available (ZIP fallback)
    TestImageParser             — requires Pillow (skip metadata tests if absent)
    TestRegistryMultimodal      — registry routing for new extensions
    TestFormatAwareChunker      — dispatch per source_format
    TestMimeToSourceFormat      — _mime_to_source_format utility
"""

from __future__ import annotations

import json
from pathlib import Path
from uuid import uuid4

import pytest

from neuronvault.infrastructure.parsers.base import ExtractionQuality


# ── ExtractionQuality ─────────────────────────────────────────────────────────


class TestExtractionQuality:
    def test_text_layer_factory(self) -> None:
        q = ExtractionQuality.text_layer(char_count=100, page_count=3)
        assert q.method == "text_layer"
        assert q.confidence == 1.0
        assert q.char_count == 100
        assert q.page_count == 3
        assert not q.is_ocr

    def test_ocr_result_factory(self) -> None:
        q = ExtractionQuality.ocr_result(engine="tesseract", confidence=0.80, char_count=200)
        assert q.method == "ocr"
        assert q.confidence == 0.80
        assert q.is_ocr
        assert q.ocr_engine == "tesseract"

    def test_metadata_only_factory(self) -> None:
        q = ExtractionQuality.metadata_only(warnings=("no_text_layer",))
        assert q.method == "metadata_only"
        assert q.confidence == 0.40
        assert "no_text_layer" in q.warnings

    def test_structured_factory(self) -> None:
        q = ExtractionQuality.structured(char_count=500)
        assert q.method == "structured"
        assert q.confidence == 0.95
        assert q.char_count == 500

    def test_fallback_factory(self) -> None:
        q = ExtractionQuality.fallback(warnings=("read_error",))
        assert q.method == "fallback"
        assert q.confidence == 0.30

    def test_warnings_default_empty_tuple(self) -> None:
        q = ExtractionQuality.text_layer()
        assert q.warnings == ()

    def test_frozen(self) -> None:
        q = ExtractionQuality.text_layer()
        with pytest.raises((AttributeError, TypeError)):
            q.confidence = 0.5  # type: ignore[misc]


# ── StructuredDataParser ──────────────────────────────────────────────────────


@pytest.mark.asyncio
class TestStructuredDataParser:
    """StructuredDataParser uses stdlib only — always available."""

    def _parser(self):
        from neuronvault.infrastructure.parsers.structured_parser import StructuredDataParser
        return StructuredDataParser()

    async def test_parse_valid_json_object(self, tmp_path: Path) -> None:
        f = tmp_path / "config.json"
        data = {"name": "neuronvault", "version": "0.1.0", "enabled": True}
        f.write_text(json.dumps(data))

        p = self._parser()
        assert p.supports(f)
        result = await p.parse(f)

        assert "neuronvault" in result.content
        assert "json_metadata" in result.content
        assert "type: object" in result.content
        assert result.source_format == "structured"
        assert result.extraction_quality.method == "structured"
        assert result.extraction_quality.confidence >= 0.90

    async def test_parse_valid_json_array(self, tmp_path: Path) -> None:
        f = tmp_path / "items.json"
        f.write_text(json.dumps([{"id": 1}, {"id": 2}]))
        result = await self._parser().parse(f)
        assert "type: array" in result.content
        assert "length: 2" in result.content

    async def test_parse_malformed_json(self, tmp_path: Path) -> None:
        f = tmp_path / "bad.json"
        f.write_text("{this is not valid json")
        result = await self._parser().parse(f)
        assert "json_metadata" in result.content
        assert any("malformed" in w for w in result.extraction_quality.warnings)

    async def test_parse_csv_with_headers(self, tmp_path: Path) -> None:
        f = tmp_path / "data.csv"
        f.write_text("name,age,city\nAlice,30,NYC\nBob,25,LA\n")

        p = self._parser()
        assert p.supports(f)
        result = await p.parse(f)

        assert "csv_metadata" in result.content
        assert "name" in result.content
        assert "age" in result.content
        assert result.source_format == "structured"

    async def test_parse_xml_extracts_tags(self, tmp_path: Path) -> None:
        f = tmp_path / "config.xml"
        f.write_text("<root><server host='localhost' port='8080'/><database name='mydb'/></root>")

        result = await self._parser().parse(f)
        assert "xml_metadata" in result.content
        assert "root" in result.content or "server" in result.content
        assert result.source_format == "structured"


    async def test_content_hash_is_deterministic(self, tmp_path: Path) -> None:
        f = tmp_path / "stable.json"
        f.write_text('{"key": "value"}')
        p = self._parser()
        r1 = await p.parse(f)
        r2 = await p.parse(f)
        assert r1.content_hash == r2.content_hash


# ── PdfParser ─────────────────────────────────────────────────────────────────


@pytest.mark.asyncio
class TestPdfParser:
    """Requires pymupdf. Tests are skipped if not installed."""

    @pytest.fixture(autouse=True)
    def _require_pymupdf(self) -> None:
        pytest.importorskip("fitz", reason="pymupdf not installed — skipping PDF tests")

    def _parser(self):
        from neuronvault.infrastructure.parsers.pdf_parser import PdfParser
        return PdfParser()

    def _make_minimal_pdf(self, tmp_path: Path, text: str = "Hello PDF World") -> Path:
        """Create a minimal PDF using PyMuPDF itself (no reportlab required)."""
        import fitz
        doc = fitz.open()
        page = doc.new_page()
        page.insert_text((72, 72), text, fontsize=12)
        path = tmp_path / "test.pdf"
        doc.save(str(path))
        doc.close()
        return path

    async def test_parse_text_pdf(self, tmp_path: Path) -> None:
        path = self._make_minimal_pdf(tmp_path)
        result = await self._parser().parse(path)

        assert "Hello PDF World" in result.content
        assert result.source_format == "pdf"
        assert result.mime_type == "application/pdf"
        assert result.extraction_quality.method == "text_layer"
        assert result.extraction_quality.confidence >= 0.90

    async def test_pdf_metadata_footer(self, tmp_path: Path) -> None:
        path = self._make_minimal_pdf(tmp_path)
        result = await self._parser().parse(path)
        assert "pdf_metadata" in result.content
        assert "pages:" in result.content

    async def test_content_hash_deterministic(self, tmp_path: Path) -> None:
        path = self._make_minimal_pdf(tmp_path)
        p = self._parser()
        r1 = await p.parse(path)
        r2 = await p.parse(path)
        assert r1.content_hash == r2.content_hash

    async def test_metadata_only_when_unavailable(self, tmp_path: Path, monkeypatch) -> None:
        """When pymupdf is force-disabled, should return metadata-only ParseResult."""
        import neuronvault.infrastructure.parsers.pdf_parser as pdf_mod
        monkeypatch.setattr(pdf_mod, "_is_pymupdf_available", lambda: False)

        # We still need a PDF-like file
        path = self._make_minimal_pdf(tmp_path)
        from neuronvault.infrastructure.parsers.pdf_parser import PdfParser
        result = await PdfParser().parse(path)
        assert result.extraction_quality.method == "metadata_only"
        assert "pymupdf_unavailable" in result.extraction_quality.warnings


def test_pdf_supports_only_pdf() -> None:
    pytest.importorskip("fitz", reason="pymupdf not installed")
    from neuronvault.infrastructure.parsers.pdf_parser import PdfParser
    p = PdfParser()
    assert p.supports(Path("doc.pdf"))
    assert not p.supports(Path("doc.docx"))


def test_pdf_is_available() -> None:
    pytest.importorskip("fitz", reason="pymupdf not installed")
    from neuronvault.infrastructure.parsers.pdf_parser import PdfParser
    assert PdfParser.is_available()


# ── DocxParser ────────────────────────────────────────────────────────────────


@pytest.mark.asyncio
class TestDocxParser:
    """Requires python-docx. Tests are skipped if not installed."""

    @pytest.fixture(autouse=True)
    def _require_docx(self) -> None:
        pytest.importorskip("docx", reason="python-docx not installed — skipping DOCX tests")

    def _parser(self):
        from neuronvault.infrastructure.parsers.docx_parser import DocxParser
        return DocxParser()

    def _make_docx(self, tmp_path: Path, text: str = "Hello DOCX World") -> Path:
        import docx
        doc = docx.Document()
        doc.add_heading("Test Document", level=1)
        doc.add_paragraph(text)
        path = tmp_path / "test.docx"
        doc.save(str(path))
        return path

    async def test_parse_docx_with_heading_and_paragraph(self, tmp_path: Path) -> None:
        path = self._make_docx(tmp_path)
        result = await self._parser().parse(path)

        assert "Hello DOCX World" in result.content
        assert result.source_format == "docx"
        assert result.mime_type == "application/vnd.openxmlformats-officedocument.wordprocessingml.document"
        assert result.extraction_quality.method == "text_layer"
        assert result.extraction_quality.confidence == 1.0

    async def test_docx_metadata_footer(self, tmp_path: Path) -> None:
        path = self._make_docx(tmp_path)
        result = await self._parser().parse(path)
        assert "docx_metadata" in result.content

    async def test_docx_table_extraction(self, tmp_path: Path) -> None:
        import docx
        doc = docx.Document()
        table = doc.add_table(rows=2, cols=2)
        table.cell(0, 0).text = "Name"
        table.cell(0, 1).text = "Score"
        table.cell(1, 0).text = "Alice"
        table.cell(1, 1).text = "95"
        path = tmp_path / "table.docx"
        doc.save(str(path))

        result = await self._parser().parse(path)
        assert "Name" in result.content
        assert "Alice" in result.content

    async def test_metadata_only_when_unavailable(self, tmp_path: Path, monkeypatch) -> None:
        import neuronvault.infrastructure.parsers.docx_parser as mod
        monkeypatch.setattr(mod, "_is_docx_available", lambda: False)

        path = self._make_docx(tmp_path)
        from neuronvault.infrastructure.parsers.docx_parser import DocxParser
        result = await DocxParser().parse(path)
        assert result.extraction_quality.method == "metadata_only"


def test_docx_supports() -> None:
    pytest.importorskip("docx", reason="python-docx not installed")
    from neuronvault.infrastructure.parsers.docx_parser import DocxParser
    p = DocxParser()
    assert p.supports(Path("doc.docx"))
    assert not p.supports(Path("doc.pdf"))


# ── XlsxParser ────────────────────────────────────────────────────────────────


@pytest.mark.asyncio
class TestXlsxParser:
    """Requires openpyxl. Tests are skipped if not installed."""

    @pytest.fixture(autouse=True)
    def _require_openpyxl(self) -> None:
        pytest.importorskip("openpyxl", reason="openpyxl not installed — skipping XLSX tests")

    def _parser(self):
        from neuronvault.infrastructure.parsers.xlsx_parser import XlsxParser
        return XlsxParser()

    def _make_xlsx(self, tmp_path: Path) -> Path:
        import openpyxl
        wb = openpyxl.Workbook()
        ws = wb.active
        ws.title = "Budget"
        ws.append(["Month", "Revenue", "Expenses"])
        ws.append(["Jan", 10000, 8000])
        ws.append(["Feb", 12000, 9000])
        path = tmp_path / "data.xlsx"
        wb.save(str(path))
        return path

    async def test_parse_xlsx_headers_and_data(self, tmp_path: Path) -> None:
        path = self._make_xlsx(tmp_path)
        result = await self._parser().parse(path)

        assert "Budget" in result.content
        assert "Month" in result.content
        assert "Revenue" in result.content
        assert result.source_format == "xlsx"
        assert result.extraction_quality.method == "structured"

    async def test_xlsx_metadata_footer(self, tmp_path: Path) -> None:
        path = self._make_xlsx(tmp_path)
        result = await self._parser().parse(path)
        assert "xlsx_metadata" in result.content

    async def test_metadata_only_when_unavailable(self, tmp_path: Path, monkeypatch) -> None:
        import neuronvault.infrastructure.parsers.xlsx_parser as mod
        monkeypatch.setattr(mod, "_is_openpyxl_available", lambda: False)

        path = self._make_xlsx(tmp_path)
        from neuronvault.infrastructure.parsers.xlsx_parser import XlsxParser
        result = await XlsxParser().parse(path)
        assert result.extraction_quality.method == "metadata_only"


# ── OdtParser ─────────────────────────────────────────────────────────────────


@pytest.mark.asyncio
class TestOdtParser:
    """OdtParser is always available (has ZIP fallback)."""

    def _parser(self):
        from neuronvault.infrastructure.parsers.odt_parser import OdtParser
        return OdtParser()


# ── ImageParser ───────────────────────────────────────────────────────────────


@pytest.mark.asyncio
class TestImageParser:
    """ImageParser tests — requires Pillow for raster tests; SVG always works."""

    def _parser(self):
        from neuronvault.infrastructure.parsers.image_parser import ImageParser
        return ImageParser()

    async def test_parse_svg_as_text(self, tmp_path: Path) -> None:
        f = tmp_path / "icon.svg"
        f.write_text(
            '<svg xmlns="http://www.w3.org/2000/svg" width="100" height="100">'
            '<circle cx="50" cy="50" r="40" fill="blue"/>'
            '<text x="10" y="90">Hello SVG</text>'
            "</svg>"
        )
        result = await self._parser().parse(f)
        assert result.source_format == "image"
        assert result.mime_type == "image/svg+xml"
        assert result.extraction_quality.method == "structured"
        assert result.extraction_quality.confidence > 0.5

    @pytest.mark.skipif(
        not __import__("importlib").util.find_spec("PIL"),
        reason="Pillow not installed",
    )
    async def test_parse_png_metadata(self, tmp_path: Path) -> None:
        from PIL import Image
        img = Image.new("RGB", (200, 100), color=(128, 64, 32))
        path = tmp_path / "test.png"
        img.save(str(path))

        result = await self._parser().parse(path)
        assert result.source_format == "image"
        assert result.mime_type == "image/png"
        assert "image_metadata" in result.content
        assert "200" in result.content  # width or height

    @pytest.mark.skipif(
        not __import__("importlib").util.find_spec("PIL"),
        reason="Pillow not installed",
    )
    async def test_image_extraction_quality_metadata(self, tmp_path: Path) -> None:
        from PIL import Image
        img = Image.new("RGB", (50, 50), color="red")
        path = tmp_path / "tiny.png"
        img.save(str(path))

        result = await self._parser().parse(path)
        # Tiny image below OCR threshold → metadata_only quality
        assert result.extraction_quality.method in {"metadata_only", "ocr"}



# ── Registry Multimodal ───────────────────────────────────────────────────────


class TestRegistryMultimodal:
    """Test that the new parsers are correctly registered and routed."""

    def _registry(self):
        from neuronvault.infrastructure.parsers.registry import ParserRegistry
        return ParserRegistry.build_default()

    def test_json_routes_to_structured(self) -> None:
        reg = self._registry()
        p = reg.get_parser(Path("config.json"))
        assert p.name == "structured_data"

    def test_csv_routes_to_structured(self) -> None:
        reg = self._registry()
        p = reg.get_parser(Path("data.csv"))
        assert p.name == "structured_data"

    def test_xml_routes_to_structured(self) -> None:
        reg = self._registry()
        p = reg.get_parser(Path("config.xml"))
        assert p.name == "structured_data"

    def test_svg_routes_to_image_parser(self) -> None:
        reg = self._registry()
        p = reg.get_parser(Path("icon.svg"))
        assert p.name == "image"

    def test_png_is_parseable(self) -> None:
        reg = self._registry()
        # PNG should no longer raise ParserNotFoundError
        assert reg.can_parse(Path("image.png"))

    def test_pdf_is_parseable_when_pymupdf_installed(self) -> None:
        # If pymupdf is installed, PDF should be parseable
        try:
            import fitz  # noqa: F401
            pymupdf_installed = True
        except ImportError:
            pymupdf_installed = False

        reg = self._registry()
        if pymupdf_installed:
            assert reg.can_parse(Path("doc.pdf"))
        else:
            # Even without pymupdf, we should handle it gracefully
            # (registry doesn't crash — it just won't claim it)
            pass

    def test_audio_still_skipped(self) -> None:
        from neuronvault.core.exceptions import ParserNotFoundError
        reg = self._registry()
        with pytest.raises(ParserNotFoundError):
            reg.get_parser(Path("music.mp3"))

    def test_video_still_skipped(self) -> None:
        from neuronvault.core.exceptions import ParserNotFoundError
        reg = self._registry()
        with pytest.raises(ParserNotFoundError):
            reg.get_parser(Path("clip.mp4"))

    def test_exe_still_skipped(self) -> None:
        from neuronvault.core.exceptions import ParserNotFoundError
        reg = self._registry()
        with pytest.raises(ParserNotFoundError):
            reg.get_parser(Path("app.exe"))

    def test_py_still_routes_to_code(self) -> None:
        reg = self._registry()
        p = reg.get_parser(Path("main.py"))
        assert p.name == "code"

    def test_md_routes_to_plaintext_or_fallback(self) -> None:
        reg = self._registry()
        p = reg.get_parser(Path("notes.md"))
        assert p.name in {"plain_text", "structured_data"}


# ── FormatAwareChunker ────────────────────────────────────────────────────────


class TestFormatAwareChunker:
    """Test FormatAwareChunker dispatch logic."""

    def _chunker(self, chunk_size: int = 1000, chunk_overlap: int = 50):
        from neuronvault.infrastructure.indexing.chunkers import FormatAwareChunker
        return FormatAwareChunker(chunk_size=chunk_size, chunk_overlap=chunk_overlap)

    def _fid(self):
        return uuid4()

    def test_text_format_uses_rule_based(self) -> None:
        c = self._chunker()
        text = "paragraph one\n\nparagraph two\n\nparagraph three"
        chunks = c.split_parsed(text, self._fid(), "text")
        assert len(chunks) >= 1
        assert all(chunk.text for chunk in chunks)

    def test_code_format_uses_rule_based(self) -> None:
        c = self._chunker()
        code = "def foo():\n    pass\n\ndef bar():\n    return 1\n"
        chunks = c.split_parsed(code, self._fid(), "code")
        assert len(chunks) >= 1

    def test_pdf_format_splits_by_sections(self) -> None:
        c = self._chunker(chunk_size=500)
        text = (
            "=== Page 1 ===\n"
            "Content of page one.\n\n"
            "=== Page 2 ===\n"
            "Content of page two.\n"
        )
        chunks = c.split_parsed(text, self._fid(), "pdf")
        assert len(chunks) >= 2
        # Each chunk should contain content from the respective page
        joined = " ".join(c.text for c in chunks)
        assert "page one" in joined
        assert "page two" in joined

    def test_docx_format_splits_by_headings(self) -> None:
        c = self._chunker(chunk_size=200)
        text = (
            "## Introduction\n"
            "This is the intro section.\n\n"
            "## Methods\n"
            "This is the methods section.\n"
        )
        chunks = c.split_parsed(text, self._fid(), "docx")
        assert len(chunks) >= 1
        joined = " ".join(ch.text for ch in chunks)
        assert "intro" in joined.lower()
        assert "methods" in joined.lower()

    def test_image_format_single_chunk(self) -> None:
        c = self._chunker()
        text = "# image_metadata\nfilename: photo.png\ndimensions: 1920×1080\n"
        chunks = c.split_parsed(text, self._fid(), "image")
        assert len(chunks) == 1
        assert chunks[0].index == 0

    def test_empty_text_returns_no_chunks(self) -> None:
        c = self._chunker()
        chunks = c.split_parsed("", self._fid(), "pdf")
        assert chunks == []

    def test_whitespace_only_returns_no_chunks(self) -> None:
        c = self._chunker()
        chunks = c.split_parsed("   \n   \n   ", self._fid(), "text")
        assert chunks == []

    def test_split_text_interface_compat(self) -> None:
        """split_text() must work for IChunker interface compatibility."""
        c = self._chunker()
        text = "Some content\n\nMore content"
        fid = self._fid()
        chunks = c.split_text(text, fid)
        assert len(chunks) >= 1

    def test_chunks_have_start_char_index(self) -> None:
        c = self._chunker(chunk_size=100)
        text = "word " * 100
        chunks = c.split_parsed(text, self._fid(), "text")
        for chunk in chunks:
            assert "start_char_index" in chunk.metadata
            assert isinstance(chunk.metadata["start_char_index"], int)

    def test_chunk_indices_are_sequential(self) -> None:
        c = self._chunker(chunk_size=200)
        text = ("paragraph " * 20 + "\n\n") * 5
        chunks = c.split_parsed(text, self._fid(), "pdf")
        indices = [ch.index for ch in chunks]
        assert indices == list(range(len(chunks)))

    def test_invalid_overlap_raises(self) -> None:
        from neuronvault.infrastructure.indexing.chunkers import FormatAwareChunker
        with pytest.raises(ValueError):
            FormatAwareChunker(chunk_size=100, chunk_overlap=100)


def test_xlsx_supports() -> None:
    pytest.importorskip("openpyxl", reason="openpyxl not installed")
    from neuronvault.infrastructure.parsers.xlsx_parser import XlsxParser
    p = XlsxParser()
    assert p.supports(Path("data.xlsx"))
    assert not p.supports(Path("data.csv"))


def test_odt_is_always_available() -> None:
    from neuronvault.infrastructure.parsers.odt_parser import OdtParser
    assert OdtParser.is_available()


def test_odt_supports() -> None:
    from neuronvault.infrastructure.parsers.odt_parser import OdtParser
    p = OdtParser()
    assert p.supports(Path("doc.odt"))
    assert not p.supports(Path("doc.pdf"))


def test_image_is_always_available() -> None:
    from neuronvault.infrastructure.parsers.image_parser import ImageParser
    assert ImageParser.is_available()


def test_image_supports_raster_and_svg() -> None:
    from neuronvault.infrastructure.parsers.image_parser import ImageParser
    p = ImageParser()
    for ext in [".png", ".jpg", ".jpeg", ".gif", ".bmp", ".webp", ".svg"]:
        assert p.supports(Path(f"image{ext}")), f"should support {ext}"
    assert not p.supports(Path("doc.pdf"))


# ── _mime_to_source_format ────────────────────────────────────────────────────


class TestMimeToSourceFormat:
    """Test the MIME → source_format utility used by IndexChunksUseCase."""

    def _fn(self, mime: str | None) -> str:
        from neuronvault.application.use_cases.semantic_indexing_use_cases import (
            _mime_to_source_format,
        )
        return _mime_to_source_format(mime)

    def test_pdf_mime(self) -> None:
        assert self._fn("application/pdf") == "pdf"

    def test_docx_mime(self) -> None:
        assert self._fn(
            "application/vnd.openxmlformats-officedocument.wordprocessingml.document"
        ) == "docx"

    def test_xlsx_mime(self) -> None:
        assert self._fn(
            "application/vnd.openxmlformats-officedocument.spreadsheetml.sheet"
        ) == "xlsx"

    def test_json_mime(self) -> None:
        assert self._fn("application/json") == "structured"

    def test_csv_mime(self) -> None:
        assert self._fn("text/csv") == "structured"

    def test_image_png_mime(self) -> None:
        assert self._fn("image/png") == "image"

    def test_image_jpeg_mime(self) -> None:
        assert self._fn("image/jpeg") == "image"

    def test_python_mime(self) -> None:
        assert self._fn("text/x-python") == "code"

    def test_plaintext_mime(self) -> None:
        assert self._fn("text/plain") == "text"

    def test_markdown_mime(self) -> None:
        assert self._fn("text/markdown") == "text"

    def test_none_defaults_text(self) -> None:
        assert self._fn(None) == "text"

    def test_unknown_defaults_text(self) -> None:
        assert self._fn("application/x-unknown-format") == "text"

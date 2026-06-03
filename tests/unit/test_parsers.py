"""
NeuronVault — Parser Layer Unit Tests
=======================================
Tests for ParseResult, content normalization helpers,
PlainTextParser, CodeParser, and ParserRegistry.

No database, no event bus, no HTTP — pure filesystem + logic tests.
Uses tmp_path fixture for file creation.
"""

from __future__ import annotations

from pathlib import Path

import pytest

from neuronvault.infrastructure.parsers.base import (
    decode_bytes,
    normalize_text,
    ParseResult,
)
from neuronvault.infrastructure.parsers.code_parser import CodeParser
from neuronvault.infrastructure.parsers.registry import ParserRegistry
from neuronvault.infrastructure.parsers.text_parser import PlainTextParser


# ── normalize_text ─────────────────────────────────────────────────────────────


class TestNormalizeText:
    def test_strips_null_bytes(self):
        result = normalize_text("hello\x00world")
        assert "\x00" not in result
        assert "helloworld" in result

    def test_normalises_crlf(self):
        result = normalize_text("line1\r\nline2\r\nline3")
        assert "\r" not in result
        assert "line1\nline2\nline3" in result

    def test_normalises_cr_only(self):
        result = normalize_text("line1\rline2")
        assert "\r" not in result
        assert "line1\nline2" in result

    def test_strips_trailing_whitespace_per_line(self):
        result = normalize_text("hello   \nworld   ")
        assert "hello   " not in result
        assert "world   " not in result

    def test_drops_trailing_blank_lines(self):
        result = normalize_text("content\n\n\n\n")
        assert result == "content\n"

    def test_preserves_internal_blank_lines(self):
        result = normalize_text("a\n\nb")
        assert "a\n\nb" in result

    def test_empty_string(self):
        assert normalize_text("") == ""

    def test_only_whitespace(self):
        assert normalize_text("   \n   \n") == ""

    def test_ensures_trailing_newline(self):
        result = normalize_text("content")
        assert result.endswith("\n")


# ── decode_bytes ───────────────────────────────────────────────────────────────


class TestDecodeBytes:
    def test_utf8_detection(self):
        text, enc = decode_bytes("Hello".encode("utf-8"))
        assert "Hello" in text
        assert enc in {"utf-8", "utf-8-sig"}

    def test_latin1_fallback(self):
        raw = bytes([0x80, 0x81, 0x82])  # Invalid UTF-8, valid latin-1
        text, enc = decode_bytes(raw)
        assert isinstance(text, str)
        assert enc in {"latin-1", "cp1252"}

    def test_hint_encoding_used_first(self):
        raw = "Héllo".encode("latin-1")
        text, enc = decode_bytes(raw, hint_encoding="latin-1")
        assert "H" in text
        assert enc == "latin-1"

    def test_empty_bytes(self):
        text, enc = decode_bytes(b"")
        assert text == ""


# ── ParseResult ────────────────────────────────────────────────────────────────


class TestParseResult:
    def test_from_raw_computes_hash(self):
        raw = b"hello"
        result = ParseResult.from_raw(
            raw_bytes=raw,
            content="hello\n",
            mime_type="text/plain",
            encoding="utf-8",
        )
        import hashlib
        expected = hashlib.sha256(raw).hexdigest()
        assert result.content_hash == expected

    def test_from_raw_counts_lines(self):
        result = ParseResult.from_raw(
            raw_bytes=b"a\nb\nc",
            content="a\nb\nc\n",
            mime_type="text/plain",
            encoding="utf-8",
        )
        assert result.line_count == 4  # "a\nb\nc\n" → 4 lines

    def test_size_bytes_is_raw_length(self):
        raw = b"x" * 100
        result = ParseResult.from_raw(
            raw_bytes=raw,
            content="x" * 100 + "\n",
            mime_type="text/plain",
            encoding="utf-8",
        )
        assert result.size_bytes == 100


# ── PlainTextParser ────────────────────────────────────────────────────────────


@pytest.mark.asyncio
class TestPlainTextParser:
    async def test_parse_txt_file(self, tmp_path):
        f = tmp_path / "readme.txt"
        f.write_text("Hello, world!\nLine 2.", encoding="utf-8")

        parser = PlainTextParser()
        assert parser.supports(f)

        result = await parser.parse(f)
        assert "Hello, world!" in result.content
        assert result.mime_type == "text/plain"
        assert result.encoding in {"utf-8", "utf-8-sig"}
        assert result.size_bytes > 0

    async def test_parse_markdown_file(self, tmp_path):
        f = tmp_path / "notes.md"
        f.write_text("# Title\n\nSome content.", encoding="utf-8")

        parser = PlainTextParser()
        result = await parser.parse(f)
        assert result.mime_type == "text/markdown"
        assert "# Title" in result.content

    async def test_parse_json_file(self, tmp_path):
        f = tmp_path / "data.json"
        f.write_text('{"key": "value"}', encoding="utf-8")

        parser = PlainTextParser()
        result = await parser.parse(f)
        assert result.mime_type == "application/json"

    async def test_does_not_support_py(self):
        parser = PlainTextParser()
        # .py is a code extension, PlainTextParser should not claim it
        # (CodeParser takes priority in registry; PlainText is a fallback)
        assert not parser.supports(Path("main.py"))

    async def test_parse_empty_file(self, tmp_path):
        f = tmp_path / "empty.txt"
        f.write_text("", encoding="utf-8")
        parser = PlainTextParser()
        result = await parser.parse(f)
        assert result.content == ""
        assert result.size_bytes == 0


# ── CodeParser ─────────────────────────────────────────────────────────────────


@pytest.mark.asyncio
class TestCodeParser:
    async def test_parse_python_file(self, tmp_path):
        f = tmp_path / "module.py"
        f.write_text(
            "class Foo:\n    pass\n\ndef bar():\n    return 42\n",
            encoding="utf-8",
        )
        parser = CodeParser()
        assert parser.supports(f)
        result = await parser.parse(f)
        assert result.mime_type == "text/x-python"
        assert "class Foo" in result.content
        assert "classes: Foo" in result.content
        assert "functions: bar" in result.content

    async def test_parse_js_file(self, tmp_path):
        f = tmp_path / "app.js"
        f.write_text(
            "function hello() { return 'hi'; }\nconst greet = () => {};",
            encoding="utf-8",
        )
        parser = CodeParser()
        result = await parser.parse(f)
        assert result.mime_type == "application/javascript"

    async def test_parse_go_file(self, tmp_path):
        f = tmp_path / "main.go"
        f.write_text(
            "package main\n\ntype Server struct{}\n\nfunc main() {}",
            encoding="utf-8",
        )
        parser = CodeParser()
        result = await parser.parse(f)
        assert result.mime_type == "text/x-go"
        assert "classes: Server" in result.content

    async def test_content_hash_deterministic(self, tmp_path):
        content = "print('hello')\n"
        f = tmp_path / "stable.py"
        f.write_text(content, encoding="utf-8")
        parser = CodeParser()
        r1 = await parser.parse(f)
        r2 = await parser.parse(f)
        assert r1.content_hash == r2.content_hash

    async def test_no_summary_for_empty_file(self, tmp_path):
        f = tmp_path / "empty.py"
        f.write_text("", encoding="utf-8")
        parser = CodeParser()
        result = await parser.parse(f)
        assert "# code_identifiers" not in result.content

    async def test_truncation_not_default_for_small_file(self, tmp_path):
        f = tmp_path / "small.py"
        f.write_text("x = 1\n", encoding="utf-8")
        parser = CodeParser()
        result = await parser.parse(f)
        assert not result.is_truncated


# ── ParserRegistry ─────────────────────────────────────────────────────────────


class TestParserRegistry:
    def _default(self) -> ParserRegistry:
        return ParserRegistry.build_default()

    def test_get_parser_for_py(self):
        reg = self._default()
        p = reg.get_parser(Path("foo.py"))
        assert p.name == "code"

    def test_get_parser_for_md(self):
        reg = self._default()
        p = reg.get_parser(Path("notes.md"))
        assert p.name == "plain_text"

    def test_get_parser_for_js(self):
        reg = self._default()
        p = reg.get_parser(Path("app.js"))
        assert p.name == "code"

    def test_binary_raises_parser_not_found_for_audio(self):
        """Audio formats remain in binary skip list."""
        from neuronvault.core.exceptions import ParserNotFoundError
        reg = self._default()
        with pytest.raises(ParserNotFoundError):
            reg.get_parser(Path("audio.mp3"))

    def test_binary_raises_parser_not_found_for_video(self):
        """Video formats remain in binary skip list."""
        from neuronvault.core.exceptions import ParserNotFoundError
        reg = self._default()
        with pytest.raises(ParserNotFoundError):
            reg.get_parser(Path("clip.mp4"))

    def test_binary_raises_parser_not_found_for_exe(self):
        """Native binaries remain in binary skip list."""
        from neuronvault.core.exceptions import ParserNotFoundError
        reg = self._default()
        with pytest.raises(ParserNotFoundError):
            reg.get_parser(Path("app.exe"))

    def test_can_parse_py(self):
        assert self._default().can_parse(Path("main.py"))

    def test_can_parse_png(self):
        """PNG is now parseable via ImageParser (metadata + optional OCR)."""
        assert self._default().can_parse(Path("image.png"))

    def test_can_parse_svg(self):
        """SVG is now parseable via ImageParser as structured text."""
        assert self._default().can_parse(Path("icon.svg"))

    def test_cannot_parse_mp3(self):
        """Audio remains in binary skip list."""
        assert not self._default().can_parse(Path("music.mp3"))

    def test_cannot_parse_exe(self):
        """Native binaries remain in binary skip list."""
        assert not self._default().can_parse(Path("app.exe"))

    def test_json_routes_to_structured_parser(self):
        """JSON is now handled by StructuredDataParser (higher priority than PlainText)."""
        reg = self._default()
        p = reg.get_parser(Path("config.json"))
        assert p.name == "structured_data"
        reg = self._default()
        # .properties files are not explicitly registered
        p = reg.get_parser(Path("config.properties"))
        assert p.name == "plain_text"

    def test_parser_names_not_empty(self):
        reg = self._default()
        assert len(reg.parser_names) >= 2

    def test_register_custom_parser(self):
        """Demonstrate plugin-extensibility of the registry."""
        from unittest.mock import MagicMock
        reg = ParserRegistry()
        mock = MagicMock()
        mock.name = "custom"
        mock.supported_extensions = frozenset({".custom"})
        mock.supports = lambda p: p.suffix == ".custom"
        reg.register(mock)
        assert reg.can_parse(Path("file.custom"))

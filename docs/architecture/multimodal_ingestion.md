# Phase 11: Universal Workspace Readability — Multimodal Ingestion Layer

## Overview

Phase 11 extends NeuronVault's indexing pipeline to support **heterogeneous file
types** — PDFs, Word documents, Excel spreadsheets, PowerPoint presentations,
images, and structured data formats — making the entire workspace semantically
searchable through the conversational retrieval system.

Prior to this phase, only `.txt`, `.md`, code files, and basic text formats were
indexed. All document and image formats were in a binary skip list and silently
ignored.

---

## Architecture

### Pluggable Parser Subsystem

All parsers conform to the existing `IParser` protocol (structural subtyping — no
base class inheritance required). Each parser is stateless and async-safe.

```
ParserRegistry.build_default()
│
├── StructuredDataParser     (.json, .csv, .xml)       [stdlib only]
├── PdfParser                (.pdf)                    [requires: pymupdf]
├── DocxParser               (.docx, .doc)              [requires: python-docx]
├── XlsxParser               (.xlsx, .xls, .xlsm)      [requires: openpyxl]
├── PptxParser               (.pptx, .ppt)              [requires: python-pptx]
├── OdtParser                (.odt, .ods, .odp)         [always — has ZIP fallback]
├── ImageParser              (.png, .jpg, .svg, etc.)   [requires: Pillow; OCR: pytesseract]
├── CodeParser               (.py, .js, .ts, ...)       [always]
└── PlainTextParser          (.txt, .md, ...)           [always — fallback]
```

### Extraction Quality

Every `ParseResult` now carries an `ExtractionQuality` dataclass:

| Method | Confidence | When |
|--------|-----------|------|
| `text_layer` | 1.0 | Native text extracted from PDF/DOCX |
| `ocr` | 0.70–0.85 | pytesseract on image-only pages |
| `metadata_only` | 0.40 | File readable but no body text (e.g. photos) |
| `structured` | 0.95 | JSON/CSV/XML structural extraction |
| `fallback` | 0.30 | Error recovery or partial extraction |

### Binary Skip List (Updated)

The following formats **remain** in the binary skip list (no text extraction possible):

- Audio: `.mp3`, `.wav`, `.flac`, `.ogg`, `.m4a`, `.aac`
- Video: `.mp4`, `.avi`, `.mkv`, `.mov`, `.webm`, `.flv`
- Archives: `.zip`, `.tar`, `.gz`, `.bz2`, `.7z`, `.rar`, `.xz`
- Compiled: `.pyc`, `.pyo`, `.pyd`, `.exe`, `.dll`, `.so`, `.dylib`
- Databases: `.db`, `.sqlite`, `.sqlite3`, `.bin`, `.dat`, `.ico`

**Removed from skip list** (now actively parsed):
- Documents: `.pdf`, `.docx`, `.doc`, `.odt`, `.pptx`, `.xlsx`
- Images: `.png`, `.jpg`, `.jpeg`, `.gif`, `.bmp`, `.webp`, `.svg`, `.tiff`

---

## Parser Details

### PdfParser

**File:** `infrastructure/parsers/pdf_parser.py`  
**Library:** PyMuPDF (`fitz`)  
**Strategy:**
1. Extract native text layer per page (fast, high quality).
2. For image-only pages (< 10 chars), run pytesseract OCR if available.
3. Append document metadata (title, author, page count) as searchable footer.

```python
# Example ParseResult for a 10-page PDF with 2 image-only pages:
result.source_format          # "pdf"
result.extraction_quality.method     # "text_layer"
result.extraction_quality.is_ocr     # True (for the 2 OCR'd pages)
result.extraction_quality.page_count # 10
```

### DocxParser

**File:** `infrastructure/parsers/docx_parser.py`  
**Library:** python-docx  
**Strategy:**
- Paragraphs extracted with heading-level markers (`## Heading 1`, etc.)
- Tables extracted as pipe-delimited rows
- Core document properties appended as footer

### XlsxParser

**File:** `infrastructure/parsers/xlsx_parser.py`  
**Library:** openpyxl  
**Strategy:**
- Each worksheet is a named section (`=== Sheet: Budget ===`)
- First row extracted as column headers
- Data rows as pipe-delimited text
- Bounded: max 10 sheets × 2000 rows to prevent memory issues

### PptxParser

**File:** `infrastructure/parsers/pptx_parser.py`  
**Library:** python-pptx  
**Strategy:**
- Each slide is a numbered section (`=== Slide 1 ===`)
- All text shapes extracted
- Speaker notes included as `[Notes: ...]` annotations

### OdtParser

**File:** `infrastructure/parsers/odt_parser.py`  
**Library:** odfpy (optional) + stdlib ZIP fallback  
**Strategy:**
- Primary: odfpy for structured paragraph extraction
- Fallback: `.odt` is a ZIP archive containing `content.xml` — stripped via regex
- Always available regardless of odfpy installation status

### ImageParser

**File:** `infrastructure/parsers/image_parser.py`  
**Library:** Pillow (metadata) + pytesseract (OCR, optional)  
**Strategy:**
- EXIF metadata always extracted (dimensions, format, capture date, camera, GPS flag)
- OCR attempted only on images that pass a heuristic: 
  - Width ≥ 400px AND Height ≥ 200px
  - Distinct color count ≤ 50,000 (identifies screenshots/scans vs photos)
- SVG handled as structured XML text (no Pillow required)

### StructuredDataParser

**File:** `infrastructure/parsers/structured_parser.py`  
**Library:** stdlib only (always available)  
**Strategy:**
- JSON: validates, pretty-prints, extracts top-level key types as footer
- CSV: sniffs delimiter, extracts headers + 5-row sample preview
- XML: strips tags for body text, extracts unique element tag taxonomy

---

## Format-Aware Chunking

**File:** `infrastructure/indexing/chunkers.py`  
**Class:** `FormatAwareChunker` (replaces `RuleBasedChunker` in container)

Dispatches to format-specific chunking strategies:

| `source_format` | Strategy |
|-----------------|---------|
| `text`, `code` | Paragraph-based (RuleBasedChunker) |
| `pdf`, `pptx`, `odt` | Section-boundary split (`=== Page N ===`) then paragraph within |
| `docx` | Heading-boundary split (`## Heading`) then paragraph within |
| `xlsx`, `structured` | Section-boundary split (`=== Sheet: ===`) |
| `image` | Single chunk (metadata is small) |

`FormatAwareChunker` is a drop-in replacement — it implements `IChunker.split_text()`
for backward compatibility while adding `split_parsed(text, fid, source_format)`.

---

## Installation

### Base install (text/code — default)
```bash
pip install -e "."
```

### Document parsing (PDF, DOCX, XLSX, PPTX, ODT, images)
```bash
pip install -e ".[ingestion]"
```

### OCR for image-only PDFs and screenshots
```bash
# 1. Install Tesseract binary
winget install UB-Mannheim.TesseractOCR

# 2. Install Python bindings
pip install -e ".[ingestion,ocr]"
```

---

## Indexing Pipeline (Updated End-to-End)

```
FileDiscovered / FileModified event
    ↓ IndexingWorker (unchanged)
    ↓ ParserRegistry.get_parser(path)
        → Now routes PDFs, DOCX, XLSX, PPTX, images to dedicated parsers
        → ParseResult carries source_format + ExtractionQuality
    ↓ FileNode.mark_indexed(content_hash, size_bytes, mime_type)
    ↓ emit FileIndexed

FileIndexed event
    ↓ SemanticWorker
    ↓ IndexChunksUseCase.execute(file_id)
        → _get_content(path, mime_type)
            • text/code: fast UTF-8 read
            • documents/images: re-parse via ParserRegistry
        → _mime_to_source_format(mime_type) → source_format
        → FormatAwareChunker.split_parsed(content, fid, source_format)
            • Format-appropriate chunking strategy
        → embed_documents() → vector_store.upsert()
    ↓ emit FileEmbedded
```

---

## Observability

### Structured Log Events

| Event | When |
|-------|------|
| `parser_registry.pdf_parser_registered` | pymupdf detected at startup |
| `parser_registry.pdf_parser_unavailable` | pymupdf not installed (hint in log) |
| `pdf_parser.ocr_page_failed` | OCR failed for a specific page |
| `image_parser.ocr_failed` | OCR failed for an image file |
| `semantic_indexing.reparse_failed` | Parser error during chunking re-parse |
| `container.chunker_ready type=format_aware` | FormatAwareChunker wired |

### Extraction Quality in Logs

```python
logger.info(
    "semantic_indexing.completed",
    num_chunks=42,
    source_format="pdf",
    # ExtractionQuality available on ParseResult
)
```

---

## Testing

```bash
# Run Phase 11 test suite
pytest tests/unit/test_parsers_multimodal.py -v

# Run all parser tests
pytest tests/unit/test_parsers.py tests/unit/test_parsers_multimodal.py -v

# Tests that require optional libraries are skipped automatically:
# SKIPPED [pytest.importorskip]: pymupdf not installed — skipping PDF tests
```

Test coverage:
- `TestExtractionQuality` — all factory methods + immutability
- `TestStructuredDataParser` — JSON/CSV/XML (always runs)
- `TestPdfParser` — requires pymupdf (auto-skipped if absent)
- `TestDocxParser` — requires python-docx (auto-skipped if absent)
- `TestXlsxParser` — requires openpyxl (auto-skipped if absent)
- `TestOdtParser` — always runs (uses ZIP fallback)
- `TestImageParser` — SVG always; raster requires Pillow
- `TestRegistryMultimodal` — routing correctness for all new extensions
- `TestFormatAwareChunker` — dispatch + index ordering + interface compatibility
- `TestMimeToSourceFormat` — MIME type to source_format mapping

---

## Graceful Degradation Summary

All parsers are designed to be **install-optional**. The application always starts
successfully regardless of which optional libraries are installed:

| Library missing | Behaviour |
|----------------|-----------|
| pymupdf | PdfParser not registered; PDF files skip parsing |
| python-docx | DocxParser not registered; DOCX files skip parsing |
| openpyxl | XlsxParser not registered; XLSX files skip parsing |
| python-pptx | PptxParser not registered; PPTX files skip parsing |
| odfpy | OdtParser falls back to ZIP+XML extraction |
| Pillow | ImageParser still works for SVG; raster images get metadata-only |
| pytesseract | Image OCR disabled; text PDF extraction still works |
| Tesseract binary | pytesseract import succeeds but version check fails → OCR disabled |

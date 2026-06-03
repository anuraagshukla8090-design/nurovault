"""
NeuronVault — Intent Parser
============================
Fully local, deterministic rule-based intent classifier.

No LLM. No network. No external dependencies.
Uses regex patterns + keyword extraction to categorize user messages.

Intent types:
    SEARCH      — "find X", "search for X", "show me X", "where is X"
    DUPLICATES  — "show duplicates", "find duplicate X", "which files are duplicated"
    ORGANIZE    — "organize X", "group X", "move X to Y", "clean up X"
    RENAME      — "rename X", "fix naming", "rename all Y"
    GROUPS      — "show groups", "what groups", "semantic clusters"
    CONVENTIONS — "what naming convention", "naming style", "check naming"
    GENERAL     — everything else
"""

from __future__ import annotations

import re
from dataclasses import dataclass, field
from enum import StrEnum
from typing import Any


class IntentType(StrEnum):
    SEARCH = "search"
    DUPLICATES = "duplicates"
    ORGANIZE = "organize"
    RENAME = "rename"
    GROUPS = "groups"
    CONVENTIONS = "conventions"
    GENERAL = "general"


@dataclass
class ParsedIntent:
    """Result of intent parsing."""
    intent_type: IntentType
    query: str  # Cleaned search query (entity the user wants)
    raw_message: str  # Original user message
    confidence: float  # 0.0–1.0
    filters: dict[str, Any] = field(default_factory=dict)  # e.g. {"extension": ".pdf"}
    target_path: str | None = None  # Extracted path for organize/move intents


# ── Pattern tables ────────────────────────────────────────────────────────────

_SEARCH_PATTERNS = [
    r"(?:find|search(?:\s+for)?|look(?:\s+for)?|locate|show(?:\s+me)?|get|fetch|retrieve|where(?:\s+is|are))\s+(.+)",
    r"(?:what|which)\s+files?\s+(?:are\s+)?(?:related\s+to|about|contain(?:ing)?|deal\s+with)\s+(.+)",
    r"(?:files?|docs?|documents?|code|scripts?)\s+(?:related\s+to|about|for|with)\s+(.+)",
    r"(?:architecture|structure|implementation)\s+of\s+(.+)",
    r"how\s+is\s+(.+?)\s+(?:structured|implemented|organized|built)",
]

_DUPLICATE_PATTERNS = [
    r"(?:show|find|list|detect|identify)\s+(?:all\s+)?duplicates?",
    r"duplicate\s+(.+)",
    r"(.+)\s+(?:that\s+are\s+)?(?:duplicated|duplicates?)",
    r"(?:which|what)\s+files?\s+(?:are\s+)?duplicated",
    r"same\s+(?:files?|content)",
]

_ORGANIZE_PATTERNS = [
    r"organize\s+(.+)",
    r"clean(?:\s+up)?\s+(.+)",
    r"(?:sort|arrange|structure)\s+(.+)",
    r"move\s+(.+?)\s+(?:to|into|under)\s+(.+)",
    r"put\s+(.+?)\s+(?:in(?:to)?|under)\s+(?:a\s+new\s+)?(?:folder|directory)",
    r"group\s+(.+?)\s+(?:into|by|under)\s+(.+)",
]

_RENAME_PATTERNS = [
    r"rename\s+(.+)",
    r"fix\s+(?:the\s+)?naming\s+(?:of\s+|for\s+)?(.+)",
    r"(?:bad|inconsistent|messy)\s+(?:file\s+)?names?",
    r"naming\s+(?:issues?|problems?)",
    r"fix\s+file\s+names?",
    r"standardize\s+names?",
]

_GROUPS_PATTERNS = [
    r"(?:show|list|get|view)\s+(?:semantic\s+)?groups?",
    r"(?:what|which)\s+groups?",
    r"(?:semantic\s+)?clusters?",
    r"(?:how\s+are\s+)?files?\s+grouped",
]

_CONVENTION_PATTERNS = [
    r"(?:what(?:'s| is)?)\s+(?:the\s+)?naming\s+convention",
    r"naming\s+(?:style|pattern|convention)",
    r"(?:check|analyze|analyse)\s+naming",
    r"file\s+naming\s+(?:issues?|analysis)",
]

# Extension filter patterns — extract ".pdf", "PDFs", etc.
_EXTENSION_PATTERNS = [
    (r"\.([a-zA-Z0-9]{1,8})\b", None),  # e.g. ".pdf" → "pdf"
    (r"\b([a-zA-Z]{2,6})\s+files?\b", "filter_word"),  # e.g. "PDF files"
]

_COMMON_EXTENSION_WORDS = {
    "pdf", "txt", "csv", "json", "yaml", "py", "js", "ts", "jsx", "tsx",
    "md", "png", "jpg", "jpeg", "gif", "mp4", "mp3", "zip", "tar", "docx",
    "xls", "xlsx", "pptx", "html", "css", "go", "rs", "java", "cpp", "c",
    "screenshot", "screenshots", "image", "images", "video", "audio",
    "document", "documents", "spreadsheet", "presentation",
}


class IntentParser:
    """Local, deterministic natural-language intent classifier.

    Stateless — one instance can be shared safely across async tasks.

    Usage::
        parser = IntentParser()
        intent = parser.parse("find auth-related files")
        # intent.intent_type == IntentType.SEARCH
        # intent.query == "auth-related files"
    """

    def parse(self, message: str) -> ParsedIntent:
        """Parse a raw user message into a structured ParsedIntent.

        Matching order:
            1. DUPLICATES (most specific — avoid misclassifying as SEARCH)
            2. ORGANIZE
            3. RENAME
            4. GROUPS
            5. CONVENTIONS
            6. SEARCH (broadest catch-all for information requests)
            7. GENERAL (fallback)
        """
        raw = message.strip()
        normalised = raw.lower()

        # 1. Duplicates
        for pattern in _DUPLICATE_PATTERNS:
            m = re.search(pattern, normalised)
            if m:
                entity = m.group(1).strip() if m.lastindex and m.lastindex >= 1 else ""
                filters = self._extract_filters(normalised)
                return ParsedIntent(
                    intent_type=IntentType.DUPLICATES,
                    query=entity or "duplicates",
                    raw_message=raw,
                    confidence=0.90,
                    filters=filters,
                )

        # 2. Organize / Move
        for pattern in _ORGANIZE_PATTERNS:
            m = re.search(pattern, normalised)
            if m:
                entity = m.group(1).strip() if m.lastindex and m.lastindex >= 1 else ""
                target = m.group(2).strip() if m.lastindex and m.lastindex >= 2 else None
                filters = self._extract_filters(normalised)
                return ParsedIntent(
                    intent_type=IntentType.ORGANIZE,
                    query=entity,
                    raw_message=raw,
                    confidence=0.85,
                    filters=filters,
                    target_path=target,
                )

        # 3. Rename
        for pattern in _RENAME_PATTERNS:
            m = re.search(pattern, normalised)
            if m:
                entity = m.group(1).strip() if m.lastindex and m.lastindex >= 1 else ""
                filters = self._extract_filters(normalised)
                return ParsedIntent(
                    intent_type=IntentType.RENAME,
                    query=entity or "files",
                    raw_message=raw,
                    confidence=0.85,
                    filters=filters,
                )

        # 4. Groups
        for pattern in _GROUPS_PATTERNS:
            m = re.search(pattern, normalised)
            if m:
                return ParsedIntent(
                    intent_type=IntentType.GROUPS,
                    query="semantic groups",
                    raw_message=raw,
                    confidence=0.88,
                )

        # 5. Naming conventions
        for pattern in _CONVENTION_PATTERNS:
            m = re.search(pattern, normalised)
            if m:
                return ParsedIntent(
                    intent_type=IntentType.CONVENTIONS,
                    query="naming conventions",
                    raw_message=raw,
                    confidence=0.88,
                )

        # 6. Search (broad)
        for pattern in _SEARCH_PATTERNS:
            m = re.search(pattern, normalised)
            if m:
                entity = m.group(1).strip() if m.lastindex and m.lastindex >= 1 else normalised
                filters = self._extract_filters(entity)
                return ParsedIntent(
                    intent_type=IntentType.SEARCH,
                    query=entity,
                    raw_message=raw,
                    confidence=0.80,
                    filters=filters,
                )

        # 7. General fallback — treat the raw message as a search query
        filters = self._extract_filters(normalised)
        return ParsedIntent(
            intent_type=IntentType.GENERAL,
            query=normalised,
            raw_message=raw,
            confidence=0.55,
            filters=filters,
        )

    def _extract_filters(self, text: str) -> dict:
        """Extract file type / category filters from the text.

        Returns dict with keys:
            extension: str | None  — e.g. "pdf"
        """
        filters: dict = {}

        # Look for explicit extensions like ".pdf"
        ext_match = re.search(r"\.([a-zA-Z0-9]{1,8})\b", text)
        if ext_match:
            filters["extension"] = ext_match.group(1).lower()
            return filters

        # Look for common type words like "pdf files", "screenshots"
        word_match = re.search(
            r"\b(" + "|".join(sorted(_COMMON_EXTENSION_WORDS, key=len, reverse=True)) + r")s?\b",
            text,
        )
        if word_match:
            word = word_match.group(1).lower().rstrip("s")
            # Map common words to extensions
            word_to_ext = {
                "screenshot": "png", "image": "png", "photo": "jpg",
                "document": "docx", "spreadsheet": "xlsx", "presentation": "pptx",
                "video": "mp4", "audio": "mp3", "archive": "zip",
            }
            if word in word_to_ext:
                filters["extension"] = word_to_ext[word]
            elif word in _COMMON_EXTENSION_WORDS:
                filters["extension"] = word

        return filters

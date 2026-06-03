"""
NeuronVault — GoalParser
==========================
Fully local, deterministic natural-language goal classifier.

No LLM. No network. No external dependencies.
Uses regex patterns + keyword extraction to classify user goals.

Goal types:
    ORGANIZE_FOLDER     "clean X", "organize X", "tidy up X"
    ARCHIVE_OLD         "archive old X", "move old X to archive"
    GROUP_BY_TOPIC      "group X by Y", "sort invoices by year"
    REMOVE_DUPLICATES   "remove/delete duplicates", "find duplicate X"
    PREPARE_FOR_SHARING "prepare for sharing", "clean up before sharing"
    RENAME_BATCH        "rename all X", "standardize names", "fix naming"
    GENERAL_CLEANUP     "clean this workspace", "organize everything"
    UNKNOWN             fallback

Scope extraction:
    Identifies what the user is targeting (e.g., "downloads", "screenshots",
    "invoices", "PDFs", "photos"). Returns None if not determinable.

Constraint extraction:
    - Temporal: "old", "last year", "before 2024", "older than 3 months"
    - Type: "screenshots", "PDFs", "images", "videos", "documents"
    - Destination: "archive", "backup", "trash"
"""

from __future__ import annotations

import re
from dataclasses import dataclass, field
from typing import Any

from neuronvault.domain.models.agent import GoalType, ParsedGoal


# ── Pattern tables ────────────────────────────────────────────────────────────


_ORGANIZE_PATTERNS = [
    r"(?:clean(?:\s+up)?|tidy(?:\s+up)?|organize|sort(?:\s+out)?|declutter)\s+(?:my\s+|the\s+|this\s+)?(.+)",
    r"(?:put|arrange)\s+(?:my\s+|the\s+)?(.+?)\s+(?:in(?:to)?\s+order|organized)",
    r"(?:make(?:\s+my)?|get(?:\s+my)?)\s+(.+?)\s+(?:tidy|organized|clean)",
]

_ARCHIVE_OLD_PATTERNS = [
    r"archive\s+(?:old\s+|outdated\s+)?(.+)",
    r"move\s+(?:old|outdated|stale)\s+(.+?)\s+(?:to\s+)?(?:archive|backup|storage)",
    r"(?:archive|backup|store)\s+(.+?)\s+(?:from\s+)?(?:last\s+year|before\s+\d{4}|older\s+than)",
    r"(?:old|stale|outdated)\s+(.+?)\s+(?:should\s+be\s+archived|archive)",
]

_GROUP_BY_TOPIC_PATTERNS = [
    r"group\s+(.+?)\s+by\s+(.+)",
    r"sort\s+(.+?)\s+by\s+(.+)",
    r"categorize\s+(.+?)\s+(?:by|into)\s+(.+)",
    r"organize\s+(.+?)\s+by\s+(.+)",
    r"cluster\s+(.+?)\s+(?:by|into)\s+(.+)",
    r"split\s+(.+?)\s+(?:by|into)\s+(.+)",
]

_REMOVE_DUPLICATES_PATTERNS = [
    r"(?:remove|delete|clean(?:\s+up)?|find|detect)\s+(?:all\s+)?duplicates?",
    r"duplicate\s+(.+)",
    r"(.+)\s+(?:that\s+are\s+)?(?:duplicated|duplicates?)",
    r"(?:same|identical)\s+(?:files?|photos?|images?|documents?)",
    r"(?:deduplicate|dedup)\s*(.+)?",
]

_PREPARE_SHARING_PATTERNS = [
    r"prepare\s+(?:this\s+|my\s+)?(?:workspace|folder|project|files?)?\s+(?:for\s+)?sharing",
    r"(?:share|publish|export)\s+(?:this\s+|the\s+)?(?:workspace|project|folder)",
    r"clean\s+up\s+(?:before\s+)?(?:sharing|sending|publishing)",
    r"make\s+(?:this\s+|it\s+)?(?:shareable|ready\s+to\s+share)",
    r"(?:prepare|ready)\s+(?:for\s+)?(?:client|review|demo|presentation)",
]

_RENAME_BATCH_PATTERNS = [
    r"rename\s+(?:all\s+)?(.+)",
    r"standardize\s+(?:file\s+)?names?",
    r"fix\s+(?:file\s+|the\s+)?(?:naming|names?)",
    r"(?:inconsistent|messy|bad)\s+(?:file\s+)?names?",
    r"naming\s+(?:convention|consistency|issues?|problems?)",
    r"(?:normalize|clean(?:\s+up)?)\s+(?:file\s+)?names?",
]

_GENERAL_CLEANUP_PATTERNS = [
    r"(?:organize|clean(?:\s+up)?|declutter)\s+(?:everything|all(?:\s+files?)?|this\s+(?:workspace|project|folder))",
    r"(?:general|full|complete)\s+(?:cleanup|organization|organization)",
    r"(?:workspace|project)\s+(?:cleanup|organization|cleaning)",
    r"clean\s+(?:this\s+whole\s+|the\s+entire\s+)?(?:workspace|project)",
    r"(?:help\s+me\s+)?(?:get\s+)?(?:this|my)\s+(?:workspace|project)\s+(?:organized|sorted|clean|tidy)",
    r"prepare\s+(?:this\s+)?(?:workspace|project)\s+for\s+sharing",
]

# Words/phrases indicating temporal constraint
_TEMPORAL_PATTERNS = [
    (r"(?:older|more)\s+than\s+(\d+)\s+(days?|weeks?|months?|years?)", "older_than"),
    (r"last\s+(\d+)\s+(days?|weeks?|months?|years?)", "recent"),
    (r"before\s+(\d{4})", "before_year"),
    (r"from\s+(\d{4})", "from_year"),
    (r"\b(?:old|stale|outdated|ancient)\b", "old"),
    (r"\b(?:recent|new|latest|newest)\b", "recent"),
]

# Common scope words that identify target content
_SCOPE_WORDS: set[str] = {
    "downloads", "download", "screenshots", "screenshot", "photos", "photo",
    "images", "image", "videos", "video", "documents", "document", "docs",
    "invoices", "invoice", "receipts", "receipt", "pdfs", "pdf",
    "backups", "backup", "logs", "log", "temp", "tmp", "cache",
    "desktop", "workspace", "project", "folder", "files", "notes",
    "spreadsheets", "spreadsheet", "presentations", "presentation",
    "audio", "music", "movies", "archives", "archive",
}


class GoalParser:
    """Local, deterministic natural-language goal classifier.

    Stateless — one instance shared across all requests.
    """

    def parse(self, raw_goal: str) -> ParsedGoal:
        """Parse a raw user goal string into a ParsedGoal.

        Always returns a ParsedGoal — UNKNOWN type if no pattern matches.
        """
        text = raw_goal.strip().lower()

        # Try each goal type in specificity order
        # (more specific patterns before general cleanup)
        goal_type, confidence = self._classify(text)
        scope = self._extract_scope(text)
        constraints = self._extract_constraints(text)

        return ParsedGoal(
            goal_type=goal_type,
            raw_goal=raw_goal,
            scope=scope,
            constraints=constraints,
            confidence=confidence,
        )

    # ── Classification ────────────────────────────────────────────────────────

    def _classify(self, text: str) -> tuple[GoalType, float]:
        """Return (goal_type, confidence) for the input text."""

        # ORDER MATTERS: check more specific before more general
        checks: list[tuple[GoalType, list[str], float]] = [
            (GoalType.PREPARE_FOR_SHARING, _PREPARE_SHARING_PATTERNS, 0.90),
            (GoalType.REMOVE_DUPLICATES, _REMOVE_DUPLICATES_PATTERNS, 0.90),
            (GoalType.ARCHIVE_OLD, _ARCHIVE_OLD_PATTERNS, 0.85),
            (GoalType.GROUP_BY_TOPIC, _GROUP_BY_TOPIC_PATTERNS, 0.85),
            (GoalType.RENAME_BATCH, _RENAME_BATCH_PATTERNS, 0.85),
            (GoalType.GENERAL_CLEANUP, _GENERAL_CLEANUP_PATTERNS, 0.75),
            (GoalType.ORGANIZE_FOLDER, _ORGANIZE_PATTERNS, 0.80),
        ]

        for goal_type, patterns, base_confidence in checks:
            for pattern in patterns:
                if re.search(pattern, text, re.IGNORECASE):
                    # Adjust confidence slightly based on match specificity
                    confidence = min(base_confidence + 0.05, 1.0) if self._is_specific(text) else base_confidence
                    return goal_type, confidence

        return GoalType.UNKNOWN, 0.20

    def _is_specific(self, text: str) -> bool:
        """Return True if the text contains a specific scope word."""
        return any(word in text.split() for word in _SCOPE_WORDS)

    # ── Scope extraction ──────────────────────────────────────────────────────

    def _extract_scope(self, text: str) -> str | None:
        """Extract the target entity/folder from the goal text.

        Prioritises content nouns (screenshots, invoices, photos) over
        structural/destination words (archive, backup, folder).
        """
        # Words that are structural/destination, not content targets
        _structural: set[str] = {
            "archive", "archives", "backup", "backups", "trash", "storage",
            "folder", "directory", "files", "workspace", "project", "desktop",
        }

        words = text.lower().split()
        # Two-pass: first look for content scope words, then accept structural
        content_candidate: str | None = None
        structural_candidate: str | None = None

        for word in words:
            clean = word.strip(".,;:!?\"'()")
            if clean in _SCOPE_WORDS:
                if clean in _structural:
                    if structural_candidate is None:
                        structural_candidate = clean
                else:
                    if content_candidate is None:
                        content_candidate = clean

        if content_candidate:
            return content_candidate
        if structural_candidate:
            return structural_candidate

        # Fallback: extract from action verb patterns
        for pattern in [
            r"(?:clean(?:\s+up)?|organize|archive|group|sort)\s+(?:my\s+|the\s+|this\s+)?([a-z_-]+)",
            r"(?:my|the|this)\s+([a-z_-]+)\s+(?:folder|files?|directory)",
        ]:
            m = re.search(pattern, text, re.IGNORECASE)
            if m:
                candidate = m.group(1).lower().strip()
                if len(candidate) > 2 and candidate not in {"all", "my", "the", "this", "any", "some"}:
                    return candidate

        return None

    # ── Constraint extraction ─────────────────────────────────────────────────

    def _extract_constraints(self, text: str) -> dict[str, Any]:
        """Extract temporal, type, and destination constraints from the text."""
        constraints: dict[str, Any] = {}

        for pattern, key in _TEMPORAL_PATTERNS:
            m = re.search(pattern, text, re.IGNORECASE)
            if m:
                if key == "older_than":
                    amount = int(m.group(1))
                    unit = m.group(2).rstrip("s")
                    days = {"day": 1, "week": 7, "month": 30, "year": 365}.get(unit, 1)
                    constraints["older_than_days"] = amount * days
                elif key == "recent":
                    if m.lastindex and m.lastindex >= 2:
                        amount = int(m.group(1))
                        unit = m.group(2).rstrip("s")
                        days = {"day": 1, "week": 7, "month": 30, "year": 365}.get(unit, 1)
                        constraints["newer_than_days"] = amount * days
                elif key == "before_year":
                    constraints["before_year"] = int(m.group(1))
                elif key == "from_year":
                    constraints["from_year"] = int(m.group(1))
                elif key == "old":
                    constraints.setdefault("older_than_days", 90)
                elif key == "recent":
                    constraints.setdefault("newer_than_days", 30)

        # Extension/type constraints
        ext_pattern = r"\b(pdf|png|jpg|jpeg|mp4|mp3|docx?|xlsx?|csv|zip|txt)\b"
        exts = re.findall(ext_pattern, text, re.IGNORECASE)
        if exts:
            constraints["extensions"] = [f".{e.lower()}" for e in exts]

        # Grouping dimension (for GROUP_BY_TOPIC)
        by_pattern = r"\bby\s+(year|month|quarter|date|type|category|topic|size|name)\b"
        m = re.search(by_pattern, text, re.IGNORECASE)
        if m:
            constraints["group_by"] = m.group(1).lower()

        # Destination
        dest_pattern = r"\b(?:to|into)\s+(archive|backup|trash|storage|organized)\b"
        m = re.search(dest_pattern, text, re.IGNORECASE)
        if m:
            constraints["destination"] = m.group(1).lower()

        return constraints

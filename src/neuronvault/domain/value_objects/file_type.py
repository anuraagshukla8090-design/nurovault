"""
NeuronVault — File Type Value Objects
========================================
Immutable, validated types for file categorisation.

FileCategory is the domain concept; MimeType and FileExtension are the
infrastructure signals that get mapped to it.  Business logic depends on
FileCategory, never on raw MIME strings.
"""

from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum
from pathlib import Path

from neuronvault.core.constants import (
    SUPPORTED_ARCHIVE_EXTENSIONS,
    SUPPORTED_AUDIO_EXTENSIONS,
    SUPPORTED_CODE_EXTENSIONS,
    SUPPORTED_DOC_EXTENSIONS,
    SUPPORTED_IMAGE_EXTENSIONS,
    SUPPORTED_TEXT_EXTENSIONS,
    SUPPORTED_VIDEO_EXTENSIONS,
)


class FileCategory(StrEnum):
    """High-level semantic category for a file."""

    TEXT = "text"
    CODE = "code"
    DOCUMENT = "document"   # PDFs, Office docs
    IMAGE = "image"
    AUDIO = "audio"
    VIDEO = "video"
    ARCHIVE = "archive"
    DIRECTORY = "directory"
    UNKNOWN = "unknown"


@dataclass(frozen=True)
class FileExtension:
    """Normalised (lowercase, dot-prefixed) file extension value object."""

    value: str  # e.g. ".py", ".pdf"

    def __post_init__(self) -> None:
        normalised = self.value.lower()
        if normalised and not normalised.startswith("."):
            object.__setattr__(self, "value", f".{normalised}")
        else:
            object.__setattr__(self, "value", normalised)

    @classmethod
    def from_path(cls, path: Path | str) -> "FileExtension":
        return cls(value=Path(path).suffix.lower())

    @property
    def category(self) -> FileCategory:
        """Map extension → semantic category."""
        ext = self.value
        if ext in SUPPORTED_TEXT_EXTENSIONS:
            return FileCategory.TEXT
        if ext in SUPPORTED_CODE_EXTENSIONS:
            return FileCategory.CODE
        if ext in SUPPORTED_DOC_EXTENSIONS:
            return FileCategory.DOCUMENT
        if ext in SUPPORTED_IMAGE_EXTENSIONS:
            return FileCategory.IMAGE
        if ext in SUPPORTED_AUDIO_EXTENSIONS:
            return FileCategory.AUDIO
        if ext in SUPPORTED_VIDEO_EXTENSIONS:
            return FileCategory.VIDEO
        if ext in SUPPORTED_ARCHIVE_EXTENSIONS:
            return FileCategory.ARCHIVE
        return FileCategory.UNKNOWN

    def __str__(self) -> str:
        return self.value


@dataclass(frozen=True)
class MimeType:
    """Validated MIME type value object."""

    value: str  # e.g. "text/plain", "application/pdf"

    def __post_init__(self) -> None:
        if "/" not in self.value:
            raise ValueError(f"Invalid MIME type: {self.value!r}")

    @property
    def main_type(self) -> str:
        return self.value.split("/")[0]

    @property
    def sub_type(self) -> str:
        return self.value.split("/")[1]

    def __str__(self) -> str:
        return self.value

    # Common MIME types as class constants for convenience
    TEXT_PLAIN: str = "text/plain"
    TEXT_HTML: str = "text/html"
    APPLICATION_PDF: str = "application/pdf"
    APPLICATION_JSON: str = "application/json"
    IMAGE_PNG: str = "image/png"
    IMAGE_JPEG: str = "image/jpeg"

"""
NeuronVault — Document Domain Models
=======================================
Represents granular units of text (chunks) derived from FileNodes.
These are the primary entities returned by search operations.
"""

from __future__ import annotations

import dataclasses
import uuid
from typing import Any
from uuid import UUID


@dataclasses.dataclass(frozen=True)
class DocumentChunk:
    """A semantic chunk of text extracted from a FileNode.
    
    This is the fundamental unit of indexing and retrieval.
    """
    file_id: UUID
    text: str
    index: int  # Sequential order within the file
    
    # Optional metadata (e.g., line numbers, headings, etc.)
    metadata: dict[str, Any] = dataclasses.field(default_factory=dict)
    
    id: UUID = dataclasses.field(default_factory=uuid.uuid4)

    @property
    def token_estimate(self) -> int:
        """Rough approximation of token count (chars / 4)."""
        return len(self.text) // 4


@dataclasses.dataclass(frozen=True)
class SearchHit:
    """A scored retrieval result encapsulating a chunk and basic file context."""
    chunk: DocumentChunk
    score: float
    file_name: str
    file_path: str


"""
NeuronVault — Typed Domain Identifiers (Value Objects)
=======================================================
Strongly-typed IDs prevent accidental cross-domain ID confusion —
passing a WorkspaceId where a FileId is expected is a type error, not
a runtime mystery.

Each ID wraps uuid.UUID and is:
- Immutable (frozen dataclass)
- Hashable (usable as dict keys and set members)
- Comparable (sortable for deterministic ordering)
- String-serialisable (for logging, DB storage, API responses)
"""

from __future__ import annotations

import uuid
from dataclasses import dataclass


# ── Generic base ──────────────────────────────────────────────────────────────


@dataclass(frozen=True, order=True)
class _TypedId:
    """Base for all typed UUID identifiers."""

    value: uuid.UUID

    @classmethod
    def generate(cls) -> "_TypedId":
        return cls(value=uuid.uuid4())

    @classmethod
    def from_str(cls, raw: str) -> "_TypedId":
        return cls(value=uuid.UUID(raw))

    def __str__(self) -> str:
        return str(self.value)

    def __repr__(self) -> str:
        return f"{self.__class__.__name__}({self.value})"


# ── Domain-specific IDs ───────────────────────────────────────────────────────


@dataclass(frozen=True, order=True)
class FileId(_TypedId):
    """Unique identifier for a FileNode."""

    @classmethod
    def generate(cls) -> "FileId":
        return cls(value=uuid.uuid4())

    @classmethod
    def from_str(cls, raw: str) -> "FileId":
        return cls(value=uuid.UUID(raw))


@dataclass(frozen=True, order=True)
class WorkspaceId(_TypedId):
    """Unique identifier for a Workspace."""

    @classmethod
    def generate(cls) -> "WorkspaceId":
        return cls(value=uuid.uuid4())

    @classmethod
    def from_str(cls, raw: str) -> "WorkspaceId":
        return cls(value=uuid.UUID(raw))


@dataclass(frozen=True, order=True)
class TaskId(_TypedId):
    """Unique identifier for a background Task."""

    @classmethod
    def generate(cls) -> "TaskId":
        return cls(value=uuid.uuid4())

    @classmethod
    def from_str(cls, raw: str) -> "TaskId":
        return cls(value=uuid.UUID(raw))


@dataclass(frozen=True, order=True)
class EmbeddingId(_TypedId):
    """Unique identifier for an embedding record."""

    @classmethod
    def generate(cls) -> "EmbeddingId":
        return cls(value=uuid.uuid4())

    @classmethod
    def from_str(cls, raw: str) -> "EmbeddingId":
        return cls(value=uuid.UUID(raw))


@dataclass(frozen=True, order=True)
class AuditId(_TypedId):
    """Unique identifier for an audit log entry."""

    @classmethod
    def generate(cls) -> "AuditId":
        return cls(value=uuid.uuid4())

    @classmethod
    def from_str(cls, raw: str) -> "AuditId":
        return cls(value=uuid.UUID(raw))


@dataclass(frozen=True, order=True)
class AgentSessionId(_TypedId):
    """Unique identifier for an agent execution session."""

    @classmethod
    def generate(cls) -> "AgentSessionId":
        return cls(value=uuid.uuid4())

    @classmethod
    def from_str(cls, raw: str) -> "AgentSessionId":
        return cls(value=uuid.UUID(raw))

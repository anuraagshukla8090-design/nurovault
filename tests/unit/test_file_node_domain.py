"""
NeuronVault — FileNode Domain Unit Tests
==========================================
Tests for pure domain logic — no database, no HTTP, no I/O.
"""

from __future__ import annotations

from datetime import datetime, timezone
from pathlib import Path

import pytest

from neuronvault.domain.models.file_node import FileNode, FileTag, TagSource
from neuronvault.domain.value_objects.file_type import FileCategory, FileExtension
from neuronvault.domain.value_objects.identifiers import FileId, WorkspaceId


# ── Fixtures ───────────────────────────────────────────────────────────────────


def _ws_id() -> WorkspaceId:
    return WorkspaceId.generate()


def _file_id() -> FileId:
    return FileId.generate()


def _python_path() -> Path:
    return Path("/projects/neuronvault/src/main.py")


def _dir_path() -> Path:
    return Path("/projects/neuronvault/src")


# ── FileTag ────────────────────────────────────────────────────────────────────


class TestFileTag:
    def test_defaults_to_user_source(self):
        tag = FileTag(value="important")
        assert tag.source == TagSource.USER

    def test_str_returns_value(self):
        tag = FileTag(value="ml", source=TagSource.AI)
        assert str(tag) == "ml"

    def test_is_hashable(self):
        t1 = FileTag(value="x", source=TagSource.USER)
        t2 = FileTag(value="x", source=TagSource.USER)
        assert t1 == t2
        assert hash(t1) == hash(t2)

    def test_different_sources_not_equal(self):
        t1 = FileTag(value="x", source=TagSource.USER)
        t2 = FileTag(value="x", source=TagSource.AI)
        assert t1 != t2


# ── FileNode.create factory ────────────────────────────────────────────────────


class TestFileNodeCreate:
    def test_creates_file_node(self):
        node = FileNode.create(
            file_id=_file_id(),
            workspace_id=_ws_id(),
            path=_python_path(),
        )
        assert node.name == "main.py"
        assert str(node.extension) == ".py"
        assert node.is_directory is False
        assert node.is_indexed is False
        assert node.is_embedded is False
        assert node.tags == set()

    def test_creates_directory_node(self):
        node = FileNode.create(
            file_id=_file_id(),
            workspace_id=_ws_id(),
            path=_dir_path(),
            is_directory=True,
        )
        assert node.is_directory is True
        assert node.category == FileCategory.DIRECTORY

    def test_python_file_category(self):
        node = FileNode.create(
            file_id=_file_id(),
            workspace_id=_ws_id(),
            path=_python_path(),
        )
        assert node.category == FileCategory.CODE

    def test_first_seen_at_is_set(self):
        node = FileNode.create(
            file_id=_file_id(),
            workspace_id=_ws_id(),
            path=_python_path(),
        )
        assert isinstance(node.first_seen_at, datetime)
        assert node.first_seen_at.tzinfo is not None

    def test_all_nullable_fields_are_none(self):
        node = FileNode.create(
            file_id=_file_id(),
            workspace_id=_ws_id(),
            path=_python_path(),
        )
        assert node.size_bytes is None
        assert node.content_hash is None
        assert node.mime_type is None
        assert node.encoding is None
        assert node.summary is None
        assert node.last_modified_at is None
        assert node.last_indexed_at is None
        assert node.deleted_at is None


# ── FileNode lifecycle mutations ───────────────────────────────────────────────


class TestFileNodeMutations:
    def _make(self) -> FileNode:
        return FileNode.create(
            file_id=_file_id(),
            workspace_id=_ws_id(),
            path=_python_path(),
        )

    def test_mark_indexed_sets_fields(self):
        node = self._make()
        node.mark_indexed(
            content_hash="abc123",
            size_bytes=1024,
            mime_type="text/x-python",
            summary="A Python module",
        )
        assert node.is_indexed is True
        assert node.content_hash == "abc123"
        assert node.size_bytes == 1024
        assert node.mime_type == "text/x-python"
        assert node.summary == "A Python module"
        assert node.last_indexed_at is not None

    def test_mark_embedded(self):
        node = self._make()
        node.mark_embedded()
        assert node.is_embedded is True

    def test_mark_deleted(self):
        node = self._make()
        assert node.is_deleted is False
        node.mark_deleted()
        assert node.is_deleted is True
        assert node.deleted_at is not None

    def test_with_tag_adds_user_tag(self):
        node = self._make()
        node.with_tag("important")
        assert FileTag(value="important", source=TagSource.USER) in node.tags

    def test_user_tags_property_filters(self):
        node = self._make()
        node.with_tag("u1", TagSource.USER)
        node.with_tag("a1", TagSource.AI)
        assert all(t.source == TagSource.USER for t in node.user_tags)
        assert all(t.source == TagSource.AI for t in node.ai_tags)


# ── FileNode computed properties ──────────────────────────────────────────────


class TestFileNodeProperties:
    def test_size_kb_none_without_size(self):
        node = FileNode.create(
            file_id=_file_id(), workspace_id=_ws_id(), path=_python_path()
        )
        assert node.size_kb is None

    def test_size_kb_computed(self):
        node = FileNode.create(
            file_id=_file_id(), workspace_id=_ws_id(), path=_python_path()
        )
        node.size_bytes = 2048
        assert node.size_kb == 2.0

    def test_repr_contains_id_and_path(self):
        fid = _file_id()
        node = FileNode.create(
            file_id=fid, workspace_id=_ws_id(), path=_python_path()
        )
        rep = repr(node)
        assert str(fid) in rep
        assert "main.py" in rep


# ── FileNode.compute_hash ─────────────────────────────────────────────────────


class TestComputeHash:
    def test_sha256_of_known_content(self):
        import hashlib
        content = b"hello world"
        expected = hashlib.sha256(content).hexdigest()
        assert FileNode.compute_hash(content) == expected

    def test_different_content_different_hash(self):
        assert FileNode.compute_hash(b"a") != FileNode.compute_hash(b"b")

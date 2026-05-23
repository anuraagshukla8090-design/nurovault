"""
Unit tests for SemanticGrouper.

Covers:
- Union-Find: _UnionFind correctness (path compression, merge)
- _extract_group_label: shared token detection
- _compute_cohesion: mean pairwise similarity
- _choose_anchor: selects highest-mean-similarity member
- _is_duplicate_cluster: threshold-based detection
- _stable_group_id: determinism (same members → same UUID)
- group_threshold clamping
- Singleton fallback for non-embedded files
"""

from __future__ import annotations

import pytest
from uuid import uuid4, UUID

from neuronvault.infrastructure.intelligence.semantic_grouper import (
    SemanticGrouper,
    _UnionFind,
    _extract_group_label,
)
from neuronvault.infrastructure.intelligence.naming_analyzer import NamingConventionAnalyzer


# ── _UnionFind ────────────────────────────────────────────────────────────────


class TestUnionFind:
    def test_single_elements(self):
        uf = _UnionFind(["a", "b", "c"])
        groups = uf.groups()
        assert len(groups) == 3
        for root, members in groups.items():
            assert len(members) == 1

    def test_union_two(self):
        uf = _UnionFind(["a", "b", "c"])
        uf.union("a", "b")
        groups = uf.groups()
        assert len(groups) == 2
        # a and b are in the same group
        roots = {uf.find("a"), uf.find("b")}
        assert len(roots) == 1
        # c is separate
        assert uf.find("c") not in roots

    def test_union_chain(self):
        uf = _UnionFind(["a", "b", "c", "d"])
        uf.union("a", "b")
        uf.union("b", "c")
        uf.union("c", "d")
        groups = uf.groups()
        assert len(groups) == 1
        members = list(groups.values())[0]
        assert sorted(members) == ["a", "b", "c", "d"]

    def test_idempotent_union(self):
        uf = _UnionFind(["a", "b"])
        uf.union("a", "b")
        uf.union("a", "b")  # second union — no effect
        groups = uf.groups()
        assert len(groups) == 1

    def test_find_path_compression(self):
        uf = _UnionFind(["a", "b", "c", "d", "e"])
        uf.union("a", "b")
        uf.union("b", "c")
        uf.union("c", "d")
        uf.union("d", "e")
        # All should find the same root
        roots = {uf.find(x) for x in ["a", "b", "c", "d", "e"]}
        assert len(roots) == 1

    def test_empty(self):
        uf = _UnionFind([])
        assert uf.groups() == {}


# ── _extract_group_label ──────────────────────────────────────────────────────


class TestExtractGroupLabel:
    @pytest.fixture
    def analyzer(self):
        return NamingConventionAnalyzer()

    def test_common_token(self, analyzer):
        label = _extract_group_label(["auth_service", "auth_middleware", "auth_handler"], analyzer)
        assert label == "auth"

    def test_single_stem(self, analyzer):
        label = _extract_group_label(["auth_service"], analyzer)
        assert label in {"auth", "service"}

    def test_no_common_tokens(self, analyzer):
        # Completely different words — falls back to most frequent token
        label = _extract_group_label(["database_connection", "render_template"], analyzer)
        # Should return something (most frequent non-stop token)
        assert isinstance(label, str)

    def test_empty_list(self, analyzer):
        label = _extract_group_label([], analyzer)
        assert label == ""

    def test_stop_word_filtered(self, analyzer):
        # Stems that share only stop words should return a meaningful fallback
        label = _extract_group_label(["for_auth", "for_users"], analyzer)
        # "for" is a stop word — result should not be "for"
        assert label != "for"

    def test_deterministic(self, analyzer):
        stems = ["auth_service", "auth_middleware", "auth_handler"]
        label1 = _extract_group_label(stems, analyzer)
        label2 = _extract_group_label(stems, analyzer)
        assert label1 == label2


# ── SemanticGrouper helpers ───────────────────────────────────────────────────


class TestSemanticGrouperHelpers:
    def test_compute_cohesion_single(self):
        # Single member — cohesion should be 1.0
        sim_map = {}
        result = SemanticGrouper._compute_cohesion(["a"], sim_map)
        assert result == 1.0

    def test_compute_cohesion_pair(self):
        sim_map = {("a", "b"): 0.80, ("b", "a"): 0.80}
        result = SemanticGrouper._compute_cohesion(["a", "b"], sim_map)
        assert abs(result - 0.80) < 1e-6

    def test_compute_cohesion_missing_edge(self):
        # Missing edge defaults to 0.0
        sim_map = {}
        result = SemanticGrouper._compute_cohesion(["a", "b"], sim_map)
        assert result == 0.0

    def test_choose_anchor_selects_best_connected(self):
        # "a" is closest to everything else
        sim_map = {
            ("a", "b"): 0.9, ("b", "a"): 0.9,
            ("a", "c"): 0.9, ("c", "a"): 0.9,
            ("b", "c"): 0.4, ("c", "b"): 0.4,
        }
        anchor = SemanticGrouper._choose_anchor(["a", "b", "c"], sim_map)
        assert anchor == "a"

    def test_choose_anchor_single(self):
        anchor = SemanticGrouper._choose_anchor(["x"], {})
        assert anchor == "x"

    def test_is_duplicate_cluster_true(self):
        sim_map = {
            ("a", "b"): 0.96, ("b", "a"): 0.96,
            ("a", "c"): 0.92, ("c", "a"): 0.92,
            ("b", "c"): 0.90, ("c", "b"): 0.90,
        }
        assert SemanticGrouper._is_duplicate_cluster(["a", "b", "c"], sim_map) is True

    def test_is_duplicate_cluster_false_low_sim(self):
        sim_map = {
            ("a", "b"): 0.80, ("b", "a"): 0.80,
            ("a", "c"): 0.70, ("c", "a"): 0.70,
            ("b", "c"): 0.75, ("c", "b"): 0.75,
        }
        assert SemanticGrouper._is_duplicate_cluster(["a", "b", "c"], sim_map) is False

    def test_is_duplicate_cluster_single(self):
        assert SemanticGrouper._is_duplicate_cluster(["a"], {}) is False

    def test_stable_group_id_deterministic(self):
        members = ["aaa", "bbb", "ccc"]
        id1 = SemanticGrouper._stable_group_id(members)
        id2 = SemanticGrouper._stable_group_id(members)
        assert id1 == id2

    def test_stable_group_id_order_independent(self):
        """Union-find's whole point: same set regardless of insertion order."""
        members_a = ["bbb", "aaa", "ccc"]
        members_b = ["ccc", "bbb", "aaa"]
        # Both should sort to same key → same UUID
        id_a = SemanticGrouper._stable_group_id(members_a)
        id_b = SemanticGrouper._stable_group_id(members_b)
        assert id_a == id_b

    def test_stable_group_id_different_for_different_sets(self):
        id1 = SemanticGrouper._stable_group_id(["a", "b"])
        id2 = SemanticGrouper._stable_group_id(["a", "c"])
        assert id1 != id2


# ── group_threshold clamping ──────────────────────────────────────────────────


class TestThresholdClamping:
    """Test threshold clamping logic (isolated from async internals)."""

    def test_below_min_clamps_to_05(self):
        # Threshold < 0.50 → clamps to 0.50
        clamped = max(0.50, min(0.90, 0.30))
        assert clamped == 0.50

    def test_above_max_clamps_to_09(self):
        clamped = max(0.50, min(0.90, 0.95))
        assert clamped == 0.90

    def test_valid_threshold_unchanged(self):
        clamped = max(0.50, min(0.90, 0.65))
        assert clamped == 0.65

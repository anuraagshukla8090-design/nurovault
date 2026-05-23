"""
Unit tests for organization domain models.

Covers:
- WorkspaceHealthScore.__post_init__ (overall_score calculation)
- WorkspaceHealthScore.health_tier classification
- SemanticGroup.is_singleton property
- SemanticGroup.create_singleton class method
- WorkspaceOrganizationReport properties
- OrganizationRecommendation.create
- CleanupAction.create_rename
- Model immutability (frozen dataclass enforcement)
"""

from __future__ import annotations

import pytest
from uuid import UUID, uuid4

from neuronvault.domain.models.organization import (
    CleanupAction,
    DuplicateCluster,
    DirectoryCoherence,
    OrganizationRecommendation,
    RecommendationPriority,
    RecommendationType,
    SemanticGroup,
    OrganizationSignalSource,
    WorkspaceFileInfo,
    WorkspaceHealthScore,
    WorkspaceOrganizationReport,
)

WS_ID = uuid4()
FILE_ID_1 = uuid4()
FILE_ID_2 = uuid4()
FILE_ID_3 = uuid4()


# ── WorkspaceHealthScore ──────────────────────────────────────────────────────


class TestWorkspaceHealthScore:
    def _make(self, naming=0.8, directory=0.7, duplicate=0.1, coverage=0.9):
        return WorkspaceHealthScore(
            workspace_id=WS_ID,
            naming_consistency_score=naming,
            directory_coherence_score=directory,
            duplicate_density_score=duplicate,
            semantic_coverage_score=coverage,
        )

    def test_overall_score_formula(self):
        hs = self._make(naming=1.0, directory=1.0, duplicate=0.0, coverage=1.0)
        # 0.30*1 + 0.25*1 + 0.25*1 + 0.20*1 = 1.0
        assert hs.overall_score == 1.0

    def test_overall_score_zero(self):
        hs = self._make(naming=0.0, directory=0.0, duplicate=0.0, coverage=0.0)
        # 0.30*0 + 0.25*0 + 0.25*(1-0) + 0.20*0 = 0.25
        assert abs(hs.overall_score - 0.25) < 1e-6

    def test_overall_score_typical(self):
        hs = self._make(naming=0.8, directory=0.7, duplicate=0.1, coverage=0.9)
        expected = round(0.30 * 0.8 + 0.25 * 0.7 + 0.25 * (1 - 0.1) + 0.20 * 0.9, 4)
        assert hs.overall_score == expected

    def test_overall_score_capped_at_1(self):
        hs = self._make(naming=1.0, directory=1.0, duplicate=0.0, coverage=1.0)
        assert hs.overall_score <= 1.0

    def test_health_tier_excellent(self):
        hs = self._make(naming=1.0, directory=1.0, duplicate=0.0, coverage=1.0)
        assert hs.health_tier == "excellent"

    def test_health_tier_good(self):
        hs = WorkspaceHealthScore(
            workspace_id=WS_ID,
            naming_consistency_score=0.75,
            directory_coherence_score=0.75,
            duplicate_density_score=0.0,
            semantic_coverage_score=0.75,
        )
        # overall ≈ 0.30*0.75 + 0.25*0.75 + 0.25*1 + 0.20*0.75
        #         = 0.225 + 0.1875 + 0.25 + 0.15 = 0.8125
        assert hs.health_tier in {"excellent", "good"}

    def test_health_tier_poor(self):
        hs = self._make(naming=0.2, directory=0.2, duplicate=0.8, coverage=0.1)
        assert hs.health_tier == "poor"

    def test_health_tier_fair(self):
        hs = WorkspaceHealthScore(
            workspace_id=WS_ID,
            naming_consistency_score=0.5,
            directory_coherence_score=0.5,
            duplicate_density_score=0.3,
            semantic_coverage_score=0.5,
        )
        # overall ≈ 0.30*0.5 + 0.25*0.5 + 0.25*0.7 + 0.20*0.5
        #         = 0.15 + 0.125 + 0.175 + 0.10 = 0.55
        assert hs.health_tier in {"fair", "good"}

    def test_immutable(self):
        hs = self._make()
        with pytest.raises((TypeError, AttributeError)):
            hs.overall_score = 0.99  # type: ignore


# ── SemanticGroup ─────────────────────────────────────────────────────────────


class TestSemanticGroup:
    def _make_group(self, size: int = 3):
        ids = [uuid4() for _ in range(size)]
        names = [f"file_{i}.py" for i in range(size)]
        return SemanticGroup(
            group_id=uuid4(),
            label="auth",
            semantic_anchor=ids[0],
            member_file_ids=ids,
            member_file_names=names,
            cohesion_score=0.75,
            size=size,
            group_threshold=0.65,
            is_duplicate_cluster=False,
            signal_sources=[OrganizationSignalSource.SEMANTIC_GROUPER],
        )

    def test_is_singleton_false_for_multi(self):
        g = self._make_group(3)
        assert not g.is_singleton

    def test_is_singleton_true_for_single(self):
        g = self._make_group(1)
        assert g.is_singleton

    def test_create_singleton(self):
        fid = uuid4()
        g = SemanticGroup.create_singleton(fid, "orphan.py", 0.65)
        assert g.is_singleton
        assert g.size == 1
        assert g.cohesion_score == 1.0
        assert g.member_file_ids == [fid]
        assert g.group_threshold == 0.65
        assert not g.is_duplicate_cluster

    def test_immutable(self):
        g = self._make_group()
        with pytest.raises((TypeError, AttributeError)):
            g.label = "changed"  # type: ignore


# ── OrganizationRecommendation ────────────────────────────────────────────────


class TestOrganizationRecommendation:
    def test_create_rename(self):
        rec = OrganizationRecommendation.create(
            recommendation_type=RecommendationType.RENAME_FOR_CONSISTENCY,
            priority=RecommendationPriority.HIGH,
            title="Rename 3 files to snake_case",
            reasoning="Dominant style is snake_case (80% confidence).",
            affected_file_ids=[FILE_ID_1, FILE_ID_2],
            affected_file_names=["MyFile.py", "AnotherFile.py"],
            estimated_impact=0.15,
            action_type="rename_session",
            can_auto_apply=True,
            signal_sources=[OrganizationSignalSource.NAMING_ANALYZER],
        )
        assert rec.recommendation_type == RecommendationType.RENAME_FOR_CONSISTENCY
        assert rec.priority == RecommendationPriority.HIGH
        assert rec.can_auto_apply is True
        assert rec.estimated_impact == 0.15
        assert rec.recommendation_id is not None
        assert rec.group_id is None

    def test_create_duplicate(self):
        rec = OrganizationRecommendation.create(
            recommendation_type=RecommendationType.REVIEW_DUPLICATE,
            priority=RecommendationPriority.CRITICAL,
            title="Review 2 duplicate files",
            reasoning="Similarity: 0.97",
            affected_file_ids=[FILE_ID_1, FILE_ID_2],
            affected_file_names=["a.py", "b.py"],
            estimated_impact=0.20,
            action_type="manual_review",
            can_auto_apply=False,
            signal_sources=[OrganizationSignalSource.DUPLICATE_DETECTOR],
            group_id=uuid4(),
        )
        assert rec.recommendation_type == RecommendationType.REVIEW_DUPLICATE
        assert rec.can_auto_apply is False
        assert rec.group_id is not None

    def test_estimated_impact_rounded(self):
        rec = OrganizationRecommendation.create(
            recommendation_type=RecommendationType.REVIEW_ISOLATED_FILE,
            priority=RecommendationPriority.LOW,
            title="Isolated files",
            reasoning="3 files are isolated.",
            affected_file_ids=[FILE_ID_1],
            affected_file_names=["orphan.txt"],
            estimated_impact=0.123456789,
            action_type="manual_review",
            can_auto_apply=False,
            signal_sources=[OrganizationSignalSource.ISOLATION_DETECTOR],
        )
        # Should be rounded to 4 decimal places
        assert rec.estimated_impact == 0.1235

    def test_immutable(self):
        rec = OrganizationRecommendation.create(
            recommendation_type=RecommendationType.REVIEW_ISOLATED_FILE,
            priority=RecommendationPriority.LOW,
            title="T",
            reasoning="R",
            affected_file_ids=[],
            affected_file_names=[],
            estimated_impact=0.0,
            action_type="manual_review",
            can_auto_apply=False,
            signal_sources=[],
        )
        with pytest.raises((TypeError, AttributeError)):
            rec.priority = RecommendationPriority.HIGH  # type: ignore


# ── CleanupAction ─────────────────────────────────────────────────────────────


class TestCleanupAction:
    def test_create_rename(self):
        rec_id = uuid4()
        session_id = uuid4()
        action = CleanupAction.create_rename(
            recommendation_id=rec_id,
            workspace_id=WS_ID,
            session_id=session_id,
        )
        assert action.workflow_type == "rename_session"
        assert action.workflow_id == session_id
        assert action.recommendation_id == rec_id
        assert action.action_id is not None


# ── WorkspaceOrganizationReport ───────────────────────────────────────────────


class TestWorkspaceOrganizationReport:
    def _make_report(self):
        grp1 = SemanticGroup(
            group_id=uuid4(), label="auth", semantic_anchor=FILE_ID_1,
            member_file_ids=[FILE_ID_1, FILE_ID_2],
            member_file_names=["auth.py", "auth_service.py"],
            cohesion_score=0.8, size=2, group_threshold=0.65,
            is_duplicate_cluster=False,
            signal_sources=[OrganizationSignalSource.SEMANTIC_GROUPER],
        )
        grp2 = SemanticGroup.create_singleton(FILE_ID_3, "orphan.txt", 0.65)
        hs = WorkspaceHealthScore(
            workspace_id=WS_ID,
            naming_consistency_score=0.8,
            directory_coherence_score=0.7,
            duplicate_density_score=0.0,
            semantic_coverage_score=0.8,
        )
        return WorkspaceOrganizationReport.create(
            workspace_id=WS_ID,
            group_threshold=0.65,
            semantic_groups=[grp1, grp2],
            duplicate_clusters=[],
            directory_coherences=[],
            health_score=hs,
            recommendations=[],
            total_files_analysed=3,
            embedded_file_count=3,
            analysis_time_ms=42.0,
        )

    def test_non_singleton_groups(self):
        r = self._make_report()
        non_singletons = r.non_singleton_groups
        assert len(non_singletons) == 1
        assert non_singletons[0].size == 2

    def test_singleton_count(self):
        r = self._make_report()
        assert r.singleton_count == 1

    def test_high_priority_recommendations_empty(self):
        r = self._make_report()
        assert r.high_priority_recommendations == []

    def test_is_not_cached_by_default(self):
        r = self._make_report()
        assert r.is_cached is False

    def test_report_id_generated(self):
        r = self._make_report()
        assert r.report_id is not None


# ── WorkspaceFileInfo ─────────────────────────────────────────────────────────


class TestWorkspaceFileInfo:
    def test_construction(self):
        f = WorkspaceFileInfo(
            file_id=FILE_ID_1,
            file_path="/workspace/auth_service.py",
            file_name="auth_service.py",
            name_stem="auth_service",
            name_extension=".py",
            category="code",
            dir_path="/workspace",
            is_embedded=True,
            is_indexed=True,
        )
        assert f.is_embedded
        assert f.name_stem == "auth_service"
        assert f.dir_path == "/workspace"

    def test_immutable(self):
        f = WorkspaceFileInfo(
            file_id=FILE_ID_1,
            file_path="/ws/file.py",
            file_name="file.py",
            name_stem="file",
            name_extension=".py",
            category="code",
            dir_path="/ws",
            is_embedded=True,
            is_indexed=True,
        )
        with pytest.raises((TypeError, AttributeError)):
            f.is_embedded = False  # type: ignore

"""
Unit tests for WorkspaceOrganizationScorer.

Covers:
- Naming consistency sub-score computation
- Directory coherence sub-score (weighted mean)
- Duplicate density sub-score
- Semantic coverage sub-score
- Overall score formula
- Empty workspace edge case
- analyze_directory_coherences integration
- Offender list population
"""

from __future__ import annotations

import pytest
from uuid import uuid4

from neuronvault.domain.models.intelligence import NamingConvention, NamingStyle
from neuronvault.domain.models.organization import (
    DirectoryCoherence,
    OrganizationSignalSource,
    SemanticGroup,
    WorkspaceFileInfo,
)
from neuronvault.infrastructure.intelligence.naming_analyzer import NamingConventionAnalyzer
from neuronvault.infrastructure.intelligence.organization_scorer import WorkspaceOrganizationScorer

WS_ID = uuid4()


def _make_file(
    name_stem: str,
    dir_path: str = "/ws",
    is_embedded: bool = True,
    category: str = "code",
) -> WorkspaceFileInfo:
    fid = uuid4()
    return WorkspaceFileInfo(
        file_id=fid,
        file_path=f"{dir_path}/{name_stem}.py",
        file_name=f"{name_stem}.py",
        name_stem=name_stem,
        name_extension=".py",
        category=category,
        dir_path=dir_path,
        is_embedded=is_embedded,
        is_indexed=True,
    )


def _make_group(
    files: list[WorkspaceFileInfo],
    cohesion: float = 0.75,
    is_dup: bool = False,
) -> SemanticGroup:
    ids = [f.file_id for f in files]
    names = [f.file_name for f in files]
    return SemanticGroup(
        group_id=uuid4(),
        label="test",
        semantic_anchor=ids[0],
        member_file_ids=ids,
        member_file_names=names,
        cohesion_score=cohesion,
        size=len(ids),
        group_threshold=0.65,
        is_duplicate_cluster=is_dup,
        signal_sources=[OrganizationSignalSource.SEMANTIC_GROUPER],
    )


def _make_convention(style: str, confidence: float, sample: int = 10) -> NamingConvention:
    return NamingConvention(
        style=style,
        confidence=confidence,
        examples=[],
        sample_size=sample,
        category_scope="workspace",
    )


def _make_dir_coherence(
    dir_path: str,
    file_count: int,
    score: float,
    is_incoherent: bool = False,
) -> DirectoryCoherence:
    return DirectoryCoherence(
        dir_path=dir_path,
        file_count=file_count,
        coherence_score=score,
        is_coherent=score >= 0.55,
        is_incoherent=is_incoherent,
        dominant_group_id=None,
        isolated_file_ids=[],
        naming_style_count=1,
        reasoning="test",
    )


@pytest.fixture
def scorer():
    return WorkspaceOrganizationScorer(NamingConventionAnalyzer())


class TestNamingConsistency:
    def test_all_consistent(self, scorer):
        files = [
            _make_file("auth_service"),
            _make_file("user_model"),
            _make_file("data_loader"),
        ]
        conventions = [_make_convention(NamingStyle.SNAKE_CASE, 0.9, 3)]
        groups = [_make_group(files)]
        coherences = [_make_dir_coherence("/ws", 3, 0.75)]
        hs = scorer.score(
            workspace_id=WS_ID,
            files=files,
            semantic_groups=groups,
            directory_coherences=coherences,
            naming_conventions=conventions,
        )
        assert hs.naming_consistency_score >= 0.9
        assert hs.naming_offenders == []

    def test_all_inconsistent(self, scorer):
        files = [
            _make_file("AuthService"),   # PascalCase
            _make_file("userModel"),     # camelCase
            _make_file("DATA_LOADER"),   # screaming snake
        ]
        conventions = [_make_convention(NamingStyle.SNAKE_CASE, 0.9, 10)]
        groups = [_make_group(files)]
        coherences = [_make_dir_coherence("/ws", 3, 0.3)]
        hs = scorer.score(
            workspace_id=WS_ID,
            files=files,
            semantic_groups=groups,
            directory_coherences=coherences,
            naming_conventions=conventions,
        )
        assert hs.naming_consistency_score <= 0.1
        assert len(hs.naming_offenders) == 3

    def test_no_conventions(self, scorer):
        files = [_make_file("auth_service")]
        hs = scorer.score(
            workspace_id=WS_ID,
            files=files,
            semantic_groups=[_make_group(files)],
            directory_coherences=[_make_dir_coherence("/ws", 1, 1.0)],
            naming_conventions=[],
        )
        # No conventions → neutral 0.5
        assert hs.naming_consistency_score == 0.5

    def test_unknown_dominant_style(self, scorer):
        files = [_make_file("auth_service")]
        conventions = [_make_convention(NamingStyle.UNKNOWN, 0.5, 1)]
        hs = scorer.score(
            workspace_id=WS_ID,
            files=files,
            semantic_groups=[_make_group(files)],
            directory_coherences=[],
            naming_conventions=conventions,
        )
        assert hs.naming_consistency_score == 0.5


class TestDirectoryCoherence:
    def test_coherent_directories(self, scorer):
        files = [
            _make_file("auth_service", "/auth"),
            _make_file("auth_middleware", "/auth"),
        ]
        groups = [_make_group(files)]
        coherences = [_make_dir_coherence("/auth", 2, 0.85)]
        hs = scorer.score(
            workspace_id=WS_ID,
            files=files,
            semantic_groups=groups,
            directory_coherences=coherences,
            naming_conventions=[],
        )
        assert hs.directory_coherence_score >= 0.80
        assert hs.incoherent_directories == []

    def test_incoherent_directory_flagged(self, scorer):
        files = [_make_file(f"file_{i}", "/mixed") for i in range(6)]
        groups = [SemanticGroup.create_singleton(f.file_id, f.file_name, 0.65) for f in files]
        coherences = [_make_dir_coherence("/mixed", 6, 0.20, is_incoherent=True)]
        hs = scorer.score(
            workspace_id=WS_ID,
            files=files,
            semantic_groups=groups,
            directory_coherences=coherences,
            naming_conventions=[],
        )
        assert "/mixed" in hs.incoherent_directories

    def test_weighted_mean_by_file_count(self, scorer):
        files = [_make_file(f"a_{i}", "/big") for i in range(8)] + \
                [_make_file("small", "/small")]
        groups = [_make_group(files[:8]), _make_group([files[-1]])]
        coherences = [
            _make_dir_coherence("/big", 8, 0.80),
            _make_dir_coherence("/small", 1, 0.20),
        ]
        hs = scorer.score(
            workspace_id=WS_ID,
            files=files,
            semantic_groups=groups,
            directory_coherences=coherences,
            naming_conventions=[],
        )
        # Weighted: (8*0.80 + 1*0.20) / 9 ≈ 0.733
        expected = (8 * 0.80 + 1 * 0.20) / 9
        assert abs(hs.directory_coherence_score - expected) < 0.01


class TestDuplicateDensity:
    def test_no_duplicates(self, scorer):
        files = [_make_file(f"file_{i}") for i in range(5)]
        groups = [_make_group(files)]
        hs = scorer.score(
            workspace_id=WS_ID,
            files=files,
            semantic_groups=groups,
            directory_coherences=[],
            naming_conventions=[],
        )
        assert hs.duplicate_density_score == 0.0
        assert hs.duplicate_file_names == []

    def test_one_duplicate_pair(self, scorer):
        files = [
            _make_file("auth_service"),
            _make_file("auth_service_copy"),
            _make_file("utils"),
        ]
        dup_group = _make_group(files[:2], cohesion=0.97, is_dup=True)
        utils_group = SemanticGroup.create_singleton(files[2].file_id, files[2].file_name, 0.65)
        hs = scorer.score(
            workspace_id=WS_ID,
            files=files,
            semantic_groups=[dup_group, utils_group],
            directory_coherences=[],
            naming_conventions=[],
        )
        # 1 excess file (anchor kept) / 3 total = 0.333
        assert abs(hs.duplicate_density_score - 1 / 3) < 0.01
        assert len(hs.duplicate_file_names) == 1


class TestSemanticCoverage:
    def test_all_grouped(self, scorer):
        files = [_make_file(f"auth_{i}") for i in range(4)]
        groups = [_make_group(files)]
        hs = scorer.score(
            workspace_id=WS_ID,
            files=files,
            semantic_groups=groups,
            directory_coherences=[],
            naming_conventions=[],
        )
        assert hs.semantic_coverage_score == 1.0
        assert hs.isolated_file_names == []

    def test_all_isolated(self, scorer):
        files = [_make_file(f"file_{i}") for i in range(3)]
        groups = [SemanticGroup.create_singleton(f.file_id, f.file_name, 0.65) for f in files]
        hs = scorer.score(
            workspace_id=WS_ID,
            files=files,
            semantic_groups=groups,
            directory_coherences=[],
            naming_conventions=[],
        )
        assert hs.semantic_coverage_score == 0.0
        assert len(hs.isolated_file_names) == 3

    def test_partial_coverage(self, scorer):
        files = [_make_file(f"file_{i}") for i in range(4)]
        cluster = _make_group(files[:2])
        singletons = [SemanticGroup.create_singleton(f.file_id, f.file_name, 0.65)
                      for f in files[2:]]
        hs = scorer.score(
            workspace_id=WS_ID,
            files=files,
            semantic_groups=[cluster] + singletons,
            directory_coherences=[],
            naming_conventions=[],
        )
        assert hs.semantic_coverage_score == 0.5


class TestEmptyWorkspace:
    def test_empty_returns_zero_score(self, scorer):
        hs = scorer.score(
            workspace_id=WS_ID,
            files=[],
            semantic_groups=[],
            directory_coherences=[],
            naming_conventions=[],
        )
        # Empty workspace returns _empty_score: all sub-scores = 0
        # overall = 0.30*0 + 0.25*0 + 0.25*1 + 0.20*0 = 0.25
        # (duplicate_density=0 → (1-0)*0.25=0.25 always contributes)
        assert hs.overall_score == 0.25
        assert hs.total_files_analysed == 0


class TestOverallScoreIntegration:
    def test_well_organized_workspace(self, scorer):
        """A well-organized workspace should score 'good' or 'excellent'."""
        files = [_make_file(f"auth_{i}") for i in range(5)]
        conventions = [_make_convention(NamingStyle.SNAKE_CASE, 0.95, 5)]
        groups = [_make_group(files)]
        coherences = [_make_dir_coherence("/ws", 5, 0.85)]
        hs = scorer.score(
            workspace_id=WS_ID,
            files=files,
            semantic_groups=groups,
            directory_coherences=coherences,
            naming_conventions=conventions,
        )
        assert hs.health_tier in {"excellent", "good"}
        assert hs.overall_score >= 0.70

    def test_disorganized_workspace(self, scorer):
        """A disorganized workspace should score 'poor' or 'fair'."""
        files = [
            _make_file("AuthService", is_embedded=False),
            _make_file("user_model", is_embedded=False),
            _make_file("DATA_LOADER", is_embedded=False),
            _make_file("authDuplicate", is_embedded=False),
            _make_file("AuthServiceCopy", is_embedded=False),
        ]
        conventions = [_make_convention(NamingStyle.SNAKE_CASE, 0.9, 5)]
        # 2 duplicates, all isolated
        dup_group = _make_group(files[:2], cohesion=0.96, is_dup=True)
        singletons = [SemanticGroup.create_singleton(f.file_id, f.file_name, 0.65)
                      for f in files[2:]]
        coherences = [_make_dir_coherence("/ws", 5, 0.20, is_incoherent=True)]
        hs = scorer.score(
            workspace_id=WS_ID,
            files=files,
            semantic_groups=[dup_group] + singletons,
            directory_coherences=coherences,
            naming_conventions=conventions,
        )
        assert hs.health_tier in {"poor", "fair"}

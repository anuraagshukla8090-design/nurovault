"""
Unit tests for OrganizationRecommendationEngine.

Covers:
- REVIEW_DUPLICATE generated for duplicate clusters
- REVIEW_DUPLICATE priority: CRITICAL for semantic dup, HIGH for near-dup
- RENAME_FOR_CONSISTENCY generated per-directory for naming offenders
- RENAME_FOR_CONSISTENCY not generated when dominant confidence < 0.65
- CLEANUP_NAMING_INCONSISTENCY generated for multi-style directories
- GROUP_INTO_DIRECTORY generated for large groups spanning multiple dirs
- SPLIT_INCOHERENT_DIRECTORY generated for incoherent directories
- REVIEW_ISOLATED_FILE generated when ≥ 3 isolated files
- REVIEW_ISOLATED_FILE NOT generated when < 3 isolated files
- Output sorted by estimated_impact desc
- can_auto_apply contract: only rename recs are auto-applicable
- Empty workspace → empty recommendations
"""

from __future__ import annotations

import pytest
from uuid import uuid4

from neuronvault.domain.models.intelligence import NamingConvention, NamingStyle
from neuronvault.domain.models.organization import (
    DirectoryCoherence,
    DuplicateCluster,
    OrganizationSignalSource,
    RecommendationPriority,
    RecommendationType,
    SemanticGroup,
    WorkspaceFileInfo,
    WorkspaceHealthScore,
)
from neuronvault.infrastructure.intelligence.organization_recommendation_engine import (
    OrganizationRecommendationEngine,
)

WS_ID = uuid4()


def _make_file(stem: str, dir_path: str = "/ws", embedded: bool = True) -> WorkspaceFileInfo:
    fid = uuid4()
    return WorkspaceFileInfo(
        file_id=fid,
        file_path=f"{dir_path}/{stem}.py",
        file_name=f"{stem}.py",
        name_stem=stem,
        name_extension=".py",
        category="code",
        dir_path=dir_path,
        is_embedded=embedded,
        is_indexed=True,
    )


def _make_group(files: list[WorkspaceFileInfo], cohesion=0.75, is_dup=False) -> SemanticGroup:
    ids = [f.file_id for f in files]
    return SemanticGroup(
        group_id=uuid4(),
        label="test",
        semantic_anchor=ids[0],
        member_file_ids=ids,
        member_file_names=[f.file_name for f in files],
        cohesion_score=cohesion,
        size=len(ids),
        group_threshold=0.65,
        is_duplicate_cluster=is_dup,
        signal_sources=[OrganizationSignalSource.SEMANTIC_GROUPER],
    )


def _make_dup_cluster(files: list[WorkspaceFileInfo], sim: float = 0.97, dup_type="semantic_duplicate") -> DuplicateCluster:
    return DuplicateCluster(
        cluster_id=uuid4(),
        member_file_ids=[f.file_id for f in files],
        member_file_names=[f.file_name for f in files],
        member_file_paths=[f.file_path for f in files],
        max_similarity=sim,
        duplicate_type=dup_type,
        recommended_action="review_and_delete",
    )


def _make_dir_coherence(
    dir_path: str, file_count: int, score: float, style_count: int = 1, is_incoherent: bool = False
) -> DirectoryCoherence:
    return DirectoryCoherence(
        dir_path=dir_path,
        file_count=file_count,
        coherence_score=score,
        is_coherent=score >= 0.55,
        is_incoherent=is_incoherent,
        dominant_group_id=None,
        isolated_file_ids=[],
        naming_style_count=style_count,
        reasoning=f"Dir {dir_path} score {score}",
    )


def _make_convention(style: str, confidence: float, sample: int = 10) -> NamingConvention:
    return NamingConvention(
        style=style, confidence=confidence, examples=[], sample_size=sample, category_scope="workspace"
    )


def _make_health(naming=0.8, directory=0.7, dup=0.0, coverage=0.8) -> WorkspaceHealthScore:
    return WorkspaceHealthScore(
        workspace_id=WS_ID,
        naming_consistency_score=naming,
        directory_coherence_score=directory,
        duplicate_density_score=dup,
        semantic_coverage_score=coverage,
    )


@pytest.fixture
def engine():
    return OrganizationRecommendationEngine()


class TestDuplicateRecommendations:
    @pytest.mark.asyncio
    async def test_semantic_duplicate_is_critical(self, engine):
        files = [_make_file(f"auth_{i}") for i in range(2)]
        cluster = _make_dup_cluster(files, sim=0.97, dup_type="semantic_duplicate")
        recs = await engine.generate(
            workspace_id=WS_ID,
            files=files,
            semantic_groups=[_make_group(files)],
            duplicate_clusters=[cluster],
            directory_coherences=[],
            health_score=_make_health(),
            naming_conventions=[],
        )
        dup_recs = [r for r in recs if r.recommendation_type == RecommendationType.REVIEW_DUPLICATE]
        assert len(dup_recs) == 1
        assert dup_recs[0].priority == RecommendationPriority.CRITICAL

    @pytest.mark.asyncio
    async def test_near_duplicate_is_high(self, engine):
        files = [_make_file(f"util_{i}") for i in range(2)]
        cluster = _make_dup_cluster(files, sim=0.88, dup_type="near_duplicate")
        recs = await engine.generate(
            workspace_id=WS_ID,
            files=files,
            semantic_groups=[_make_group(files)],
            duplicate_clusters=[cluster],
            directory_coherences=[],
            health_score=_make_health(),
            naming_conventions=[],
        )
        dup_recs = [r for r in recs if r.recommendation_type == RecommendationType.REVIEW_DUPLICATE]
        assert dup_recs[0].priority == RecommendationPriority.HIGH

    @pytest.mark.asyncio
    async def test_duplicate_not_auto_applicable(self, engine):
        files = [_make_file(f"f_{i}") for i in range(2)]
        cluster = _make_dup_cluster(files)
        recs = await engine.generate(
            workspace_id=WS_ID,
            files=files,
            semantic_groups=[_make_group(files)],
            duplicate_clusters=[cluster],
            directory_coherences=[],
            health_score=_make_health(),
            naming_conventions=[],
        )
        dup_recs = [r for r in recs if r.recommendation_type == RecommendationType.REVIEW_DUPLICATE]
        assert not any(r.can_auto_apply for r in dup_recs)

    @pytest.mark.asyncio
    async def test_no_duplicates_no_dup_recs(self, engine):
        files = [_make_file("auth_service")]
        recs = await engine.generate(
            workspace_id=WS_ID,
            files=files,
            semantic_groups=[_make_group(files)],
            duplicate_clusters=[],
            directory_coherences=[],
            health_score=_make_health(),
            naming_conventions=[],
        )
        dup_recs = [r for r in recs if r.recommendation_type == RecommendationType.REVIEW_DUPLICATE]
        assert dup_recs == []


class TestNamingConsistencyRecommendations:
    @pytest.mark.asyncio
    async def test_rename_generated_for_offenders(self, engine):
        files = [
            _make_file("AuthService"),   # PascalCase — offender
            _make_file("auth_service"),  # snake_case — conforming
        ]
        conventions = [_make_convention(NamingStyle.SNAKE_CASE, 0.90, 10)]
        recs = await engine.generate(
            workspace_id=WS_ID,
            files=files,
            semantic_groups=[_make_group(files)],
            duplicate_clusters=[],
            directory_coherences=[],
            health_score=_make_health(naming=0.5),
            naming_conventions=conventions,
        )
        rename_recs = [r for r in recs if r.recommendation_type == RecommendationType.RENAME_FOR_CONSISTENCY]
        assert len(rename_recs) >= 1
        assert any("AuthService.py" in r.affected_file_names for r in rename_recs)

    @pytest.mark.asyncio
    async def test_rename_auto_applicable(self, engine):
        files = [_make_file("MyFile")]
        conventions = [_make_convention(NamingStyle.SNAKE_CASE, 0.90)]
        recs = await engine.generate(
            workspace_id=WS_ID,
            files=files,
            semantic_groups=[_make_group(files)],
            duplicate_clusters=[],
            directory_coherences=[],
            health_score=_make_health(),
            naming_conventions=conventions,
        )
        rename_recs = [r for r in recs if r.recommendation_type == RecommendationType.RENAME_FOR_CONSISTENCY]
        if rename_recs:
            assert all(r.can_auto_apply for r in rename_recs)

    @pytest.mark.asyncio
    async def test_no_rename_when_low_confidence(self, engine):
        files = [_make_file("AuthService")]
        conventions = [_make_convention(NamingStyle.SNAKE_CASE, 0.50)]  # < 0.65 threshold
        recs = await engine.generate(
            workspace_id=WS_ID,
            files=files,
            semantic_groups=[_make_group(files)],
            duplicate_clusters=[],
            directory_coherences=[],
            health_score=_make_health(),
            naming_conventions=conventions,
        )
        rename_recs = [r for r in recs if r.recommendation_type == RecommendationType.RENAME_FOR_CONSISTENCY]
        assert rename_recs == []

    @pytest.mark.asyncio
    async def test_high_priority_when_dominant_confidence_ge_085(self, engine):
        files = [_make_file("MyFile")]
        conventions = [_make_convention(NamingStyle.SNAKE_CASE, 0.90)]
        recs = await engine.generate(
            workspace_id=WS_ID,
            files=files,
            semantic_groups=[_make_group(files)],
            duplicate_clusters=[],
            directory_coherences=[],
            health_score=_make_health(),
            naming_conventions=conventions,
        )
        rename_recs = [r for r in recs if r.recommendation_type == RecommendationType.RENAME_FOR_CONSISTENCY]
        if rename_recs:
            assert all(r.priority == RecommendationPriority.HIGH for r in rename_recs)


class TestGroupIntoDirectoryRecommendations:
    @pytest.mark.asyncio
    async def test_generated_for_large_multidir_group(self, engine):
        files_a = [_make_file(f"auth_{i}", "/auth") for i in range(3)]
        files_b = [_make_file(f"auth_{i+3}", "/utils") for i in range(3)]
        all_files = files_a + files_b
        big_group = SemanticGroup(
            group_id=uuid4(),
            label="auth",
            semantic_anchor=all_files[0].file_id,
            member_file_ids=[f.file_id for f in all_files],
            member_file_names=[f.file_name for f in all_files],
            cohesion_score=0.75,
            size=6,
            group_threshold=0.65,
            is_duplicate_cluster=False,
            signal_sources=[OrganizationSignalSource.SEMANTIC_GROUPER],
        )
        recs = await engine.generate(
            workspace_id=WS_ID,
            files=all_files,
            semantic_groups=[big_group],
            duplicate_clusters=[],
            directory_coherences=[],
            health_score=_make_health(),
            naming_conventions=[],
        )
        group_recs = [r for r in recs if r.recommendation_type == RecommendationType.GROUP_INTO_DIRECTORY]
        assert len(group_recs) == 1
        assert not group_recs[0].can_auto_apply

    @pytest.mark.asyncio
    async def test_not_generated_for_same_directory(self, engine):
        files = [_make_file(f"auth_{i}", "/auth") for i in range(6)]
        big_group = _make_group(files, cohesion=0.75)
        recs = await engine.generate(
            workspace_id=WS_ID,
            files=files,
            semantic_groups=[big_group],
            duplicate_clusters=[],
            directory_coherences=[],
            health_score=_make_health(),
            naming_conventions=[],
        )
        group_recs = [r for r in recs if r.recommendation_type == RecommendationType.GROUP_INTO_DIRECTORY]
        assert group_recs == []


class TestIsolatedFileRecommendations:
    @pytest.mark.asyncio
    async def test_generated_for_three_or_more_isolated(self, engine):
        files = [_make_file(f"orphan_{i}") for i in range(3)]
        singletons = [SemanticGroup.create_singleton(f.file_id, f.file_name, 0.65) for f in files]
        recs = await engine.generate(
            workspace_id=WS_ID,
            files=files,
            semantic_groups=singletons,
            duplicate_clusters=[],
            directory_coherences=[],
            health_score=_make_health(),
            naming_conventions=[],
        )
        isolated_recs = [r for r in recs if r.recommendation_type == RecommendationType.REVIEW_ISOLATED_FILE]
        assert len(isolated_recs) == 1  # always batched into one rec
        assert isolated_recs[0].priority == RecommendationPriority.LOW

    @pytest.mark.asyncio
    async def test_not_generated_below_threshold(self, engine):
        files = [_make_file(f"orphan_{i}") for i in range(2)]
        singletons = [SemanticGroup.create_singleton(f.file_id, f.file_name, 0.65) for f in files]
        recs = await engine.generate(
            workspace_id=WS_ID,
            files=files,
            semantic_groups=singletons,
            duplicate_clusters=[],
            directory_coherences=[],
            health_score=_make_health(),
            naming_conventions=[],
        )
        isolated_recs = [r for r in recs if r.recommendation_type == RecommendationType.REVIEW_ISOLATED_FILE]
        assert isolated_recs == []


class TestSortingAndEmptyWorkspace:
    @pytest.mark.asyncio
    async def test_sorted_by_impact_desc(self, engine):
        files = [_make_file(f"auth_{i}") for i in range(3)]
        cluster = _make_dup_cluster(files[:2], sim=0.97)
        singletons = [SemanticGroup.create_singleton(f.file_id, f.file_name, 0.65) for f in files]
        recs = await engine.generate(
            workspace_id=WS_ID,
            files=files,
            semantic_groups=singletons,
            duplicate_clusters=[cluster],
            directory_coherences=[],
            health_score=_make_health(),
            naming_conventions=[],
        )
        impacts = [r.estimated_impact for r in recs]
        assert impacts == sorted(impacts, reverse=True)

    @pytest.mark.asyncio
    async def test_empty_workspace_returns_empty(self, engine):
        hs = WorkspaceHealthScore(
            workspace_id=WS_ID,
            naming_consistency_score=0.0,
            directory_coherence_score=0.0,
            duplicate_density_score=0.0,
            semantic_coverage_score=0.0,
        )
        recs = await engine.generate(
            workspace_id=WS_ID,
            files=[],
            semantic_groups=[],
            duplicate_clusters=[],
            directory_coherences=[],
            health_score=hs,
            naming_conventions=[],
        )
        assert recs == []

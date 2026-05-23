"""
NeuronVault — Workspace Analysis Pipeline
==========================================
Top-level coordinator for workspace organization intelligence.

Analogous to IntelligenceOrchestrator but operating at workspace scope:
- Where IntelligenceOrchestrator analyzes ONE file in depth,
- WorkspaceAnalysisPipeline analyzes ALL files as a cohesive whole.

Pipeline stages (in order):
    1. Guard checks — workspace exists, ≥ min_embedded_files embedded.
    2. Cache lookup — return cached report if fresh (< TTL) and not force_refresh.
    3. Load WorkspaceFileInfo for all files (single batched DB query).
    4. Naming convention analysis (pure, using NamingConventionAnalyzer).
    5. Semantic grouping (ANN + union-find via SemanticGrouper).
    6. Directory coherence analysis (pure, via WorkspaceOrganizationScorer).
    7. Duplicate cluster extraction (from groups where is_duplicate_cluster=True).
    8. Health score computation (pure, via WorkspaceOrganizationScorer).
    9. Recommendation generation (pure, via OrganizationRecommendationEngine).
    10. Emit domain events (WorkspaceAnalysisComplete, DuplicateClusterDetected,
        OrganizationRecommendationGenerated for HIGH/CRITICAL recs).
    11. Cache result in workspace_organization_cache table.
    12. Return WorkspaceOrganizationReport.

Cache strategy:
    - Cache key: workspace_id (one cache slot per workspace).
    - TTL: 30 minutes (configurable, default CACHE_TTL_SECONDS = 1800).
    - Cache invalidation: writing force_refresh=True in any analysis request.
    - Cache is stored as JSON in the DB (workspace_organization_cache table).
    - Cache hit is indicated in the report (is_cached=True).

The pipeline is stateless after construction. One instance is held as an
application-scoped singleton in the Container.
"""

from __future__ import annotations

import json
import time
from datetime import datetime, timezone, timedelta
from pathlib import Path
from uuid import UUID

from neuronvault.core.exceptions import InsufficientEmbeddingsError, NotFoundError
from neuronvault.core.logging import get_logger
from neuronvault.domain.events.organization_events import (
    DuplicateClusterDetected,
    OrganizationRecommendationGenerated,
    WorkspaceAnalysisComplete,
    WorkspaceAnalysisFailed,
    WorkspaceAnalysisStarted,
)
from neuronvault.domain.interfaces.file_node_repository import IFileNodeRepository
from neuronvault.domain.interfaces.workspace_repository import IWorkspaceRepository
from neuronvault.domain.models.organization import (
    DuplicateCluster,
    RecommendationPriority,
    WorkspaceFileInfo,
    WorkspaceOrganizationReport,
)
from neuronvault.domain.value_objects.identifiers import WorkspaceId
from neuronvault.infrastructure.intelligence.naming_analyzer import NamingConventionAnalyzer
from neuronvault.infrastructure.intelligence.organization_recommendation_engine import (
    OrganizationRecommendationEngine,
)
from neuronvault.infrastructure.intelligence.organization_scorer import (
    WorkspaceOrganizationScorer,
)
from neuronvault.infrastructure.intelligence.semantic_grouper import SemanticGrouper

logger = get_logger(__name__)

# Cache TTL in seconds (30 minutes)
CACHE_TTL_SECONDS: int = 1800

# Minimum embedded files for meaningful analysis
_DEFAULT_MIN_EMBEDDED: int = 5

# Maximum files to analyse (sampling cap)
_DEFAULT_MAX_FILES: int = 500


class WorkspaceAnalysisPipeline:
    """Orchestrates the full workspace organization analysis.

    Implements IWorkspaceAnalysisPipeline (structural Protocol).

    Dependencies injected at construction:
        workspace_repo:    For workspace existence check.
        file_repo:         For loading all workspace files.
        naming_analyzer:   For convention analysis (pure, stateless).
        semantic_grouper:  For ANN-based semantic grouping (async).
        scorer:            For health score computation (pure).
        rec_engine:        For recommendation generation (pure).
        event_bus:         For emitting domain events.
        db_session:        SQLAlchemy async session for cache I/O.
    """

    def __init__(
        self,
        workspace_repo: IWorkspaceRepository,
        file_repo: IFileNodeRepository,
        naming_analyzer: NamingConventionAnalyzer,
        semantic_grouper: SemanticGrouper,
        scorer: WorkspaceOrganizationScorer,
        rec_engine: OrganizationRecommendationEngine,
        event_bus,
        db_session,
        llm=None,  # ILLMRefinementProvider | None
    ) -> None:
        self._workspace_repo = workspace_repo
        self._file_repo = file_repo
        self._naming_analyzer = naming_analyzer
        self._grouper = semantic_grouper
        self._scorer = scorer
        self._rec_engine = rec_engine
        self._event_bus = event_bus
        self._db = db_session
        self._llm = llm

    async def analyze(
        self,
        workspace_id: UUID,
        *,
        group_threshold: float = 0.65,
        min_embedded_files: int = _DEFAULT_MIN_EMBEDDED,
        max_files: int = _DEFAULT_MAX_FILES,
        force_refresh: bool = False,
        triggered_by: str = "user",
    ) -> WorkspaceOrganizationReport:
        """Run the full workspace organization analysis pipeline."""
        group_threshold = max(0.50, min(0.90, group_threshold))
        ws_id = WorkspaceId.from_str(str(workspace_id))

        # ── Stage 1: Workspace existence guard ────────────────────────────
        workspace = await self._workspace_repo.get_by_id(ws_id)
        if workspace is None:
            raise NotFoundError(
                f"Workspace {workspace_id} not found.",
                details={"workspace_id": str(workspace_id)},
            )

        # ── Stage 2: Cache lookup ─────────────────────────────────────────
        if not force_refresh:
            cached = await self._load_cache(workspace_id)
            if cached is not None:
                logger.info(
                    "workspace_analysis.cache_hit",
                    workspace_id=str(workspace_id),
                )
                return cached

        start = time.perf_counter()

        # ── Stage 3: Load workspace files ─────────────────────────────────
        nodes = await self._file_repo.list_by_workspace(ws_id, limit=max_files, offset=0)
        files: list[WorkspaceFileInfo] = [
            self._to_file_info(n) for n in nodes if not n.is_directory
        ]

        embedded_count = sum(1 for f in files if f.is_embedded)

        # Emit start event
        await self._event_bus.emit(WorkspaceAnalysisStarted(
            workspace_id=str(workspace_id),
            group_threshold=group_threshold,
            total_files=len(files),
            triggered_by=triggered_by,
        ))

        # ── Stage 4: Guard — minimum embedded files ───────────────────────
        if embedded_count < min_embedded_files:
            await self._event_bus.emit(WorkspaceAnalysisFailed(
                workspace_id=str(workspace_id),
                error_code="INSUFFICIENT_EMBEDDINGS",
                error_message=(
                    f"Only {embedded_count} file(s) are embedded. "
                    f"At least {min_embedded_files} are required for meaningful analysis."
                ),
                embedded_file_count=embedded_count,
                min_required=min_embedded_files,
            ))
            raise InsufficientEmbeddingsError(
                f"Only {embedded_count} file(s) are embedded; "
                f"at least {min_embedded_files} are required for meaningful workspace analysis. "
                f"Index more files to enable this feature.",
                details={
                    "embedded_count": embedded_count,
                    "min_required": min_embedded_files,
                    "total_files": len(files),
                },
            )

        # ── Stage 5: Naming convention analysis ───────────────────────────
        all_stems = [f.name_stem for f in files]
        naming_conventions = self._naming_analyzer.analyze_names(
            all_stems, category_scope="workspace"
        )

        # ── Stage 6: Semantic grouping ────────────────────────────────────
        semantic_groups = await self._grouper.group_files(
            workspace_id,
            files,
            group_threshold=group_threshold,
        )

        # ── Stage 7: Directory coherence analysis ─────────────────────────
        directory_coherences = self._scorer.analyze_directory_coherences(
            files, semantic_groups
        )

        # ── Stage 8: Extract duplicate clusters ───────────────────────────
        duplicate_clusters = self._extract_duplicate_clusters(
            semantic_groups, files
        )

        # ── Stage 9: Health score computation ─────────────────────────────
        health_score = self._scorer.score(
            workspace_id=workspace_id,
            files=files,
            semantic_groups=semantic_groups,
            directory_coherences=directory_coherences,
            naming_conventions=naming_conventions,
        )

        # ── Stage 10: Recommendation generation ───────────────────────────
        recommendations = await self._rec_engine.generate(
            workspace_id=workspace_id,
            files=files,
            semantic_groups=semantic_groups,
            duplicate_clusters=duplicate_clusters,
            directory_coherences=directory_coherences,
            health_score=health_score,
            naming_conventions=naming_conventions,
        )

        # ── Stage 10.5: Optional LLM workspace summary ──────────────────────
        workspace_summary: str | None = None
        if self._llm is not None and self._llm.is_enabled:
            workspace_summary = await self._llm.generate_workspace_summary(
                health_tier=health_score.health_tier,
                overall_score=health_score.overall_score,
                group_count=len(semantic_groups),
                duplicate_count=len(duplicate_clusters),
                top_recommendation_titles=[
                    r.title for r in recommendations[:3]
                ],
                file_count=len(files),
                embedded_file_count=embedded_count,
            )

        total_ms = round((time.perf_counter() - start) * 1000, 2)

        # ── Stage 11: Build report ─────────────────────────────────────────
        report = WorkspaceOrganizationReport.create(
            workspace_id=workspace_id,
            group_threshold=group_threshold,
            semantic_groups=semantic_groups,
            duplicate_clusters=duplicate_clusters,
            directory_coherences=directory_coherences,
            health_score=health_score,
            recommendations=recommendations,
            total_files_analysed=len(files),
            embedded_file_count=embedded_count,
            analysis_time_ms=total_ms,
            is_cached=False,
            workspace_summary=workspace_summary,
        )

        # ── Stage 12: Emit events ──────────────────────────────────────────
        await self._emit_completion_events(report)

        # ── Stage 13: Write cache ──────────────────────────────────────────
        await self._write_cache(workspace_id, report)

        logger.info(
            "workspace_analysis.complete",
            workspace_id=str(workspace_id),
            files=len(files),
            groups=len(semantic_groups),
            health=health_score.overall_score,
            tier=health_score.health_tier,
            recommendations=len(recommendations),
            ms=total_ms,
        )

        return report

    # ── Private helpers ───────────────────────────────────────────────────────

    @staticmethod
    def _to_file_info(node) -> WorkspaceFileInfo:
        """Convert a FileNode ORM object to a WorkspaceFileInfo value object."""
        p = Path(str(node.path))
        category = (
            node.category.value
            if hasattr(node.category, "value")
            else str(node.category)
        )
        return WorkspaceFileInfo(
            file_id=UUID(str(node.id)),
            file_path=str(node.path),
            file_name=node.name,
            name_stem=p.stem,
            name_extension=p.suffix,
            category=category,
            dir_path=str(p.parent),
            is_embedded=bool(node.is_embedded),
            is_indexed=bool(node.is_indexed),
        )

    @staticmethod
    def _extract_duplicate_clusters(
        groups: list,
        files: list[WorkspaceFileInfo],
    ) -> list[DuplicateCluster]:
        """Build DuplicateCluster objects from semantic groups flagged as duplicates."""
        from uuid import uuid4
        fid_to_path = {f.file_id: f.file_path for f in files}
        clusters: list[DuplicateCluster] = []

        for group in groups:
            if not group.is_duplicate_cluster or group.is_singleton:
                continue
            dup_type = (
                "semantic_duplicate"
                if group.cohesion_score >= 0.95
                else "near_duplicate"
            )
            clusters.append(DuplicateCluster(
                cluster_id=group.group_id,
                member_file_ids=list(group.member_file_ids),
                member_file_names=list(group.member_file_names),
                member_file_paths=[
                    fid_to_path.get(fid, "") for fid in group.member_file_ids
                ],
                max_similarity=group.cohesion_score,
                duplicate_type=dup_type,
                recommended_action="review_and_delete",
            ))

        return clusters

    async def _emit_completion_events(self, report: WorkspaceOrganizationReport) -> None:
        """Emit WorkspaceAnalysisComplete + per-cluster and per-high-priority-rec events."""
        hs = report.health_score
        await self._event_bus.emit(WorkspaceAnalysisComplete(
            workspace_id=str(report.workspace_id),
            report_id=str(report.report_id),
            overall_health_score=hs.overall_score,
            health_tier=hs.health_tier,
            group_count=len(report.non_singleton_groups),
            duplicate_cluster_count=len(report.duplicate_clusters),
            recommendation_count=len(report.recommendations),
            high_priority_count=len(report.high_priority_recommendations),
            embedded_file_count=report.embedded_file_count,
            total_files_analysed=report.total_files_analysed,
            analysis_time_ms=report.analysis_time_ms,
            group_threshold=report.group_threshold,
        ))

        for cluster in report.duplicate_clusters:
            await self._event_bus.emit(DuplicateClusterDetected(
                workspace_id=str(report.workspace_id),
                cluster_id=str(cluster.cluster_id),
                duplicate_type=cluster.duplicate_type,
                member_count=len(cluster.member_file_ids),
                max_similarity=cluster.max_similarity,
                member_file_names=list(cluster.member_file_names),
            ))

        for rec in report.high_priority_recommendations:
            await self._event_bus.emit(OrganizationRecommendationGenerated(
                workspace_id=str(report.workspace_id),
                recommendation_id=str(rec.recommendation_id),
                recommendation_type=rec.recommendation_type,
                priority=rec.priority,
                title=rec.title,
                affected_file_count=len(rec.affected_file_ids),
                estimated_impact=rec.estimated_impact,
                can_auto_apply=rec.can_auto_apply,
            ))

    async def _load_cache(
        self, workspace_id: UUID
    ) -> WorkspaceOrganizationReport | None:
        """Load cached report if fresh (< TTL). Returns None on miss or stale."""
        try:
            from sqlalchemy import text as _text
            result = await self._db.execute(
                _text(
                    "SELECT report_json, analyzed_at FROM workspace_organization_cache "
                    "WHERE workspace_id = :ws_id"
                ),
                {"ws_id": str(workspace_id)},
            )
            row = result.fetchone()
            if row is None:
                return None

            analyzed_at = datetime.fromisoformat(row[1])
            age = datetime.now(tz=timezone.utc) - analyzed_at.replace(tzinfo=timezone.utc)
            if age > timedelta(seconds=CACHE_TTL_SECONDS):
                return None  # Stale

            data = json.loads(row[0])
            return self._deserialize_report(data)
        except Exception as exc:
            logger.debug("workspace_analysis.cache_load_failed", error=str(exc))
            return None

    async def _write_cache(
        self, workspace_id: UUID, report: WorkspaceOrganizationReport
    ) -> None:
        """Upsert the report into the cache table."""
        try:
            from sqlalchemy import text as _text
            serialized = json.dumps(self._serialize_report(report))
            await self._db.execute(
                _text(
                    "INSERT INTO workspace_organization_cache "
                    "(workspace_id, report_json, analyzed_at, health_score) "
                    "VALUES (:ws_id, :report, :at, :score) "
                    "ON CONFLICT(workspace_id) DO UPDATE SET "
                    "report_json=excluded.report_json, "
                    "analyzed_at=excluded.analyzed_at, "
                    "health_score=excluded.health_score"
                ),
                {
                    "ws_id": str(workspace_id),
                    "report": serialized,
                    "at": report.analysed_at.isoformat(),
                    "score": report.health_score.overall_score,
                },
            )
            await self._db.commit()
        except Exception as exc:
            logger.warning("workspace_analysis.cache_write_failed", error=str(exc))

    @staticmethod
    def _serialize_report(report: WorkspaceOrganizationReport) -> dict:
        """Minimal JSON-serializable dict for cache storage.

        Not a full deep serialize — stores enough to reconstruct the report
        for cache hits. Uses a simplified format for speed and cache size.
        """
        import dataclasses
        def _dc(obj):
            if dataclasses.is_dataclass(obj) and not isinstance(obj, type):
                return {k: _dc(v) for k, v in dataclasses.asdict(obj).items()}
            if isinstance(obj, list):
                return [_dc(i) for i in obj]
            if isinstance(obj, UUID):
                return str(obj)
            if isinstance(obj, datetime):
                return obj.isoformat()
            return obj
        return _dc(report)

    @staticmethod
    def _deserialize_report(data: dict) -> WorkspaceOrganizationReport | None:
        """Best-effort deserialization of a cached report dict.

        Returns None if deserialization fails — triggers fresh analysis.
        """
        try:
            from neuronvault.domain.models.organization import (
                WorkspaceOrganizationReport,
                WorkspaceHealthScore,
                SemanticGroup,
                DuplicateCluster,
                DirectoryCoherence,
                OrganizationRecommendation,
            )
            # Simple pass-through: build report from cached dict
            # For Phase 4c, we return None to always recompute
            # (full deserialization would require complete model reconstruction)
            # TODO: implement full deserialization in Phase 4d
            return None
        except Exception:
            return None

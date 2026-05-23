"""
NeuronVault — Intelligence Orchestrator
=========================================
Top-level coordinator for the contextual file intelligence pipeline.

Responsibilities:
    1. Accept a file_id + workspace_id.
    2. Delegate context assembly to IContextAssembler.
    3. Run the IRenameEngine to generate suggestions.
    4. Apply optional signal providers (IIntelligenceSignalProvider list).
    5. Return a complete FileIntelligenceResult with timing metadata.

    Separately:
    6. Accept a workspace_id for workspace-level convention analysis.
    7. Load all workspace file names and delegate to NamingConventionAnalyzer.
    8. Return WorkspaceConventionSummary.

Design notes:
    - The orchestrator holds no mutable state after construction.
    - Signal providers are injected as a list and called in order.
    - Adding a new signal provider (e.g. LLM tagger in Phase 4b) requires
      only appending to the list — no orchestrator code changes.
    - All operations are async-first.
"""

from __future__ import annotations

import time
from uuid import UUID

from neuronvault.core.logging import get_logger
from neuronvault.domain.interfaces.file_node_repository import IFileNodeRepository
from neuronvault.domain.models.intelligence import (
    FileIntelligenceResult,
    NamingStyle,
    WorkspaceConventionSummary,
)
from neuronvault.domain.value_objects.identifiers import WorkspaceId
from neuronvault.infrastructure.intelligence.context_assembler import ContextAssembler
from neuronvault.infrastructure.intelligence.naming_analyzer import NamingConventionAnalyzer
from neuronvault.infrastructure.intelligence.rename_engine import RenameSuggestionEngine

logger = get_logger(__name__)


class IntelligenceOrchestrator:
    """Coordinates context assembly, signal enrichment, and rename generation.

    One instance is constructed per request by the Container.
    """

    def __init__(
        self,
        context_assembler: ContextAssembler,
        rename_engine: RenameSuggestionEngine,
        naming_analyzer: NamingConventionAnalyzer,
        file_repo: IFileNodeRepository,
        *,
        signal_providers: list | None = None,
    ) -> None:
        self._assembler = context_assembler
        self._rename_engine = rename_engine
        self._naming_analyzer = naming_analyzer
        self._file_repo = file_repo
        self._signal_providers = signal_providers or []

    async def analyze(
        self,
        file_id: UUID,
        workspace_id: UUID,
        *,
        neighbor_limit: int = 10,
        chunk_limit: int = 3,
        max_suggestions: int = 5,
        min_confidence: float = 0.30,
    ) -> FileIntelligenceResult:
        """Run the full intelligence pipeline for a single file.

        Args:
            file_id:          Target file.
            workspace_id:     Workspace scope.
            neighbor_limit:   Max semantic neighbors in context.
            chunk_limit:      Max representative chunks in context.
            max_suggestions:  Max rename suggestions to return.
            min_confidence:   Filter threshold for suggestions.

        Returns:
            FileIntelligenceResult with context + ranked rename suggestions.

        Raises:
            NotFoundError: If the file does not exist.
        """
        start = time.perf_counter()

        # 1. Assemble context
        context = await self._assembler.assemble(
            file_id,
            workspace_id,
            neighbor_limit=neighbor_limit,
            chunk_limit=chunk_limit,
        )

        # 2. Run optional signal providers (extensibility hook for Phase 4b)
        for provider in self._signal_providers:
            try:
                await provider.analyze(context)
            except Exception as exc:
                logger.warning(
                    "intelligence.orchestrator.signal_provider_failed",
                    provider=provider.signal_type,
                    error=str(exc),
                )

        # 3. Generate rename suggestions
        suggestions = await self._rename_engine.suggest(
            context,
            max_suggestions=max_suggestions,
            min_confidence=min_confidence,
        )

        total_ms = round((time.perf_counter() - start) * 1000, 2)

        logger.info(
            "intelligence.orchestrator.complete",
            file_id=str(file_id),
            workspace_id=str(workspace_id),
            quality=context.context_quality_score,
            suggestions=len(suggestions),
            latency_ms=total_ms,
        )

        return FileIntelligenceResult(
            context=context,
            rename_suggestions=suggestions,
            analysis_time_ms=total_ms,
        )

    async def get_workspace_conventions(
        self,
        workspace_id: UUID,
    ) -> WorkspaceConventionSummary:
        """Analyse naming conventions across the full workspace.

        Loads up to 500 files and analyses their naming patterns.
        """
        start = time.perf_counter()
        ws_id = WorkspaceId.from_str(str(workspace_id))

        nodes = await self._file_repo.list_by_workspace(ws_id, limit=500, offset=0)

        from pathlib import Path as _Path
        stems = [_Path(n.path).stem for n in nodes if not n.is_directory]

        conventions = self._naming_analyzer.analyze_names(stems, category_scope="workspace")

        # Build style breakdown map
        style_breakdown: dict[str, float] = {}
        for conv in conventions:
            style_breakdown[conv.style] = conv.confidence

        dominant = conventions[0] if conventions else None
        dominant_style = dominant.style if dominant else NamingStyle.UNKNOWN
        dominant_confidence = dominant.confidence if dominant else 0.0

        # Find files that don't conform to the dominant style
        inconsistent: list[str] = []
        if dominant and dominant_style not in {NamingStyle.UNKNOWN, NamingStyle.MIXED}:
            from neuronvault.infrastructure.intelligence.naming_analyzer import _detect_style
            for node in nodes:
                if node.is_directory:
                    continue
                stem = _Path(node.path).stem
                if _detect_style(stem) != dominant_style:
                    inconsistent.append(node.name)

        total_ms = round((time.perf_counter() - start) * 1000, 2)

        return WorkspaceConventionSummary(
            workspace_id=workspace_id,
            total_files_sampled=len(stems),
            dominant_style=dominant_style,
            dominant_confidence=dominant_confidence,
            style_breakdown=style_breakdown,
            inconsistent_files=inconsistent[:50],  # cap for API response
            analysis_time_ms=total_ms,
        )

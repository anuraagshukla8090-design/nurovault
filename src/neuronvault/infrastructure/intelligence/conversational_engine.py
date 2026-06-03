"""
NeuronVault — Conversational Retrieval Engine
==============================================
Orchestrates existing retrieval and workflow infrastructure in response
to a parsed user intent. This is the core of the chat layer.

Design principles:
- NEVER executes filesystem mutations. Only assembles results + action previews.
- Routes to existing infrastructure (WorkspaceSearchUseCase, WorkspaceAnalysisPipeline, etc.)
- Returns a structured ChatEngineResult for the use case layer to wrap into a ChatResponse.
- All action previews carry a WorkflowHint so the frontend can call the right existing API.
"""

from __future__ import annotations

import time
from dataclasses import dataclass, field
from typing import Any

from neuronvault.core.logging import get_logger
from neuronvault.infrastructure.intelligence.intent_parser import IntentParser, IntentType, ParsedIntent

logger = get_logger(__name__)


@dataclass
class EngineFileResult:
    """A file result from any retrieval source."""
    file_id: str
    file_name: str
    file_path: str
    snippet: str
    score: float
    retrieval_source: str  # "keyword" | "semantic" | "hybrid" | "metadata"


@dataclass
class EngineActionPreview:
    """An action preview — never executed by this engine."""
    action_type: str
    title: str
    description: str
    affected_file_ids: list[str]
    affected_file_names: list[str]
    workflow_hint: dict[str, Any]
    confidence: float = 0.80
    reversible: bool = True


@dataclass
class ChatEngineResult:
    """Full structured result from the conversational engine."""
    message: str
    result_type: str  # "search_results" | "action_preview" | "info" | "error"
    files: list[EngineFileResult] = field(default_factory=list)
    action_preview: EngineActionPreview | None = None
    confidence: float = 0.80
    retrieval_time_ms: float = 0.0
    semantic_available: bool = False
    effective_mode: str = "keyword"
    llm_enhanced: bool = False


class ConversationalRetrievalEngine:
    """Routes parsed intents to existing infrastructure and assembles responses.

    Dependencies injected at construction:
        retrieval_orchestrator: For SEARCH intent — hybrid retrieval
        analysis_pipeline:      For DUPLICATES, GROUPS, ORGANIZE intents
        intelligence_orchestrator: For RENAME and CONVENTIONS intents
        naming_analyzer:        For CONVENTIONS intent
        llm:                    Optional LLM for enriching message text only
        workspace_repo:         For workspace existence check
        file_repo:              For metadata lookups
    """

    def __init__(
        self,
        retrieval_orchestrator,
        analysis_pipeline,
        intelligence_orchestrator,
        naming_analyzer,
        workspace_repo,
        file_repo,
        llm=None,
    ) -> None:
        self._retrieval = retrieval_orchestrator
        self._analysis = analysis_pipeline
        self._intelligence = intelligence_orchestrator
        self._naming = naming_analyzer
        self._workspace_repo = workspace_repo
        self._file_repo = file_repo
        self._llm = llm
        self._intent_parser = IntentParser()

    async def process(
        self,
        workspace_id: str,
        message: str,
        context: dict | None = None,
    ) -> ChatEngineResult:
        """Process a user message and return a structured ChatEngineResult.

        Routing:
            SEARCH      → hybrid retrieval
            DUPLICATES  → analysis pipeline duplicate clusters
            ORGANIZE    → analysis pipeline recommendations
            RENAME      → intelligence orchestrator grouped suggestions
            GROUPS      → analysis pipeline semantic groups
            CONVENTIONS → naming analyzer
            GENERAL     → fall through to search
        """
        start = time.perf_counter()
        intent = self._intent_parser.parse(message)

        logger.info(
            "conversational_engine.routing",
            workspace_id=workspace_id,
            intent=intent.intent_type,
            query=intent.query,
            confidence=intent.confidence,
        )

        try:
            if intent.intent_type == IntentType.SEARCH:
                result = await self._handle_search(workspace_id, intent)
            elif intent.intent_type == IntentType.DUPLICATES:
                result = await self._handle_duplicates(workspace_id, intent)
            elif intent.intent_type == IntentType.ORGANIZE:
                result = await self._handle_organize(workspace_id, intent)
            elif intent.intent_type == IntentType.RENAME:
                result = await self._handle_rename(workspace_id, intent)
            elif intent.intent_type == IntentType.GROUPS:
                result = await self._handle_groups(workspace_id, intent)
            elif intent.intent_type == IntentType.CONVENTIONS:
                result = await self._handle_conventions(workspace_id, intent)
            else:  # GENERAL — fall through to search
                result = await self._handle_search(workspace_id, intent)
        except Exception as exc:
            logger.warning(
                "conversational_engine.handler_error",
                intent=intent.intent_type,
                error=str(exc),
                exc_info=True,
            )
            result = ChatEngineResult(
                message=f"I encountered an issue processing your request. {str(exc)}",
                result_type="error",
                confidence=0.0,
            )

        result.retrieval_time_ms = round((time.perf_counter() - start) * 1000, 2)

        # Optional LLM enrichment — only refines the message text
        if self._llm is not None and getattr(self._llm, "is_enabled", False) and result.result_type != "error":
            try:
                result.message = await self._enrich_message(intent, result) or result.message
                result.llm_enhanced = True
            except Exception:
                pass  # LLM enrichment is optional — never fail the response

        return result

    # ── Intent handlers ───────────────────────────────────────────────────────

    async def _handle_search(self, workspace_id: str, intent: ParsedIntent) -> ChatEngineResult:
        """Hybrid retrieval search."""
        from uuid import UUID
        from neuronvault.domain.models.retrieval import RetrievalMode, RetrievalQuery

        try:
            ws_uuid = UUID(workspace_id)
            query = RetrievalQuery(
                text=intent.query,
                workspace_id=ws_uuid,
                mode=RetrievalMode.AUTO,
                limit=10,
                offset=0,
            )
            retrieval_result = await self._retrieval.retrieve(query)
        except Exception as exc:
            return ChatEngineResult(
                message=f"Search failed: {str(exc)}",
                result_type="error",
                confidence=0.0,
            )

        files = [
            EngineFileResult(
                file_id=hit.chunk.file_id,
                file_name=hit.file_name,
                file_path=hit.file_path,
                snippet=hit.chunk.text[:300] if hit.chunk.text else "",
                score=hit.score,
                retrieval_source=hit.retrieval_source,
            )
            for hit in (retrieval_result.hits or [])
        ]

        n = len(files)
        diag = retrieval_result.diagnostics
        semantic = getattr(diag, "semantic_available", False)
        mode = getattr(diag, "effective_mode", RetrievalMode.KEYWORD)
        mode_str = mode.value if hasattr(mode, 'value') else str(mode)

        if n == 0:
            message = f"No files found matching '{intent.query}'. Try indexing more files or broadening your search."
        elif n == 1:
            message = f"Found 1 file matching '{intent.query}'."
        else:
            message = f"Found {n} files matching '{intent.query}' using {mode_str} search."

        return ChatEngineResult(
            message=message,
            result_type="search_results",
            files=files,
            confidence=intent.confidence,
            semantic_available=semantic,
            effective_mode=mode_str,
        )

    async def _handle_duplicates(self, workspace_id: str, intent: ParsedIntent) -> ChatEngineResult:
        """Surface duplicate clusters from the analysis pipeline."""
        from uuid import UUID
        try:
            report = await self._analysis.analyze(
                UUID(workspace_id),
                min_embedded_files=1,
                force_refresh=False,
                triggered_by="chat",
            )
        except Exception as exc:
            err = str(exc)
            if "INSUFFICIENT_EMBEDDINGS" in err or "embedded" in err.lower():
                return ChatEngineResult(
                    message="Your workspace doesn't have enough indexed files yet to detect duplicates. Scan and index at least 5 readable files first.",
                    result_type="info",
                    confidence=0.90,
                )
            return ChatEngineResult(
                message=f"Could not run duplicate detection: {err}",
                result_type="error",
                confidence=0.0,
            )

        clusters = report.duplicate_clusters or []
        files = []
        for cluster in clusters:
            for fid, fname, fpath in zip(
                cluster.member_file_ids,
                cluster.member_file_names,
                cluster.member_file_paths,
            ):
                files.append(EngineFileResult(
                    file_id=str(fid),
                    file_name=fname,
                    file_path=fpath,
                    snippet=f"Duplicate cluster: {cluster.duplicate_type} (similarity {cluster.max_similarity:.0%})",
                    score=cluster.max_similarity,
                    retrieval_source="metadata",
                ))

        n = len(clusters)
        if n == 0:
            message = "No duplicates detected in this workspace. All files appear unique."
        else:
            message = f"Found {n} duplicate cluster{'s' if n > 1 else ''} across {len(files)} files."

        preview = None
        if n > 0:
            preview = EngineActionPreview(
                action_type="find_duplicates",
                title=f"Review {n} duplicate cluster{'s' if n > 1 else ''}",
                description="Review the detected duplicates and decide which to keep or remove. No files will be changed without your confirmation.",
                affected_file_ids=[str(fid) for c in clusters for fid in c.member_file_ids],
                affected_file_names=[fname for c in clusters for fname in c.member_file_names],
                workflow_hint={
                    "api": "organization",
                    "action": "duplicates",
                    "params": {"workspace_id": workspace_id},
                    "description": "View full duplicate cluster report",
                },
                confidence=0.95,
            )

        return ChatEngineResult(
            message=message,
            result_type="action_preview" if preview else "info",
            files=files[:20],
            action_preview=preview,
            confidence=intent.confidence,
        )

    async def _handle_organize(self, workspace_id: str, intent: ParsedIntent) -> ChatEngineResult:
        """Search for files matching the organize target, then preview a recommendation."""
        from uuid import UUID
        from neuronvault.domain.models.retrieval import RetrievalMode, RetrievalQuery

        # Find relevant files via retrieval
        try:
            ws_uuid = UUID(workspace_id)
            query = RetrievalQuery(
                text=intent.query,
                workspace_id=ws_uuid,
                mode=RetrievalMode.AUTO,
                limit=20,
                offset=0,
            )
            retrieval_result = await self._retrieval.retrieve(query)
        except Exception as exc:
            return ChatEngineResult(
                message=f"Could not search for organize targets: {str(exc)}",
                result_type="error",
                confidence=0.0,
            )

        files = [
            EngineFileResult(
                file_id=hit.chunk.file_id,
                file_name=hit.file_name,
                file_path=hit.file_path,
                snippet=hit.chunk.text[:200] if hit.chunk.text else "",
                score=hit.score,
                retrieval_source=hit.retrieval_source,
            )
            for hit in (retrieval_result.hits or [])
        ]

        n = len(files)
        target_desc = f" into '{intent.target_path}'" if intent.target_path else ""
        message = (
            f"Found {n} files related to '{intent.query}'{target_desc}. "
            "Review them below — confirm to open the organization workflow."
        ) if n > 0 else f"No files found matching '{intent.query}' to organize."

        preview = None
        if n > 0:
            preview = EngineActionPreview(
                action_type="organize_folder",
                title=f"Organize {n} files matching '{intent.query}'",
                description=(
                    f"This will analyze '{intent.query}' files and generate organization recommendations. "
                    "No files will be moved without your explicit confirmation."
                ),
                affected_file_ids=[f.file_id for f in files],
                affected_file_names=[f.file_name for f in files],
                workflow_hint={
                    "api": "organization",
                    "action": "analyze",
                    "params": {"workspace_id": workspace_id, "force_refresh": False},
                    "description": "Run organization analysis to generate folder recommendations",
                },
                confidence=0.80,
            )

        return ChatEngineResult(
            message=message,
            result_type="action_preview" if preview else "info",
            files=files,
            action_preview=preview,
            confidence=intent.confidence,
        )

    async def _handle_rename(self, workspace_id: str, intent: ParsedIntent) -> ChatEngineResult:
        """Surface rename suggestions for matched files."""
        from uuid import UUID
        from neuronvault.domain.models.retrieval import RetrievalMode, RetrievalQuery

        # Find relevant files via keyword retrieval
        try:
            ws_uuid = UUID(workspace_id)
            query = RetrievalQuery(
                text=intent.query if intent.query else "files",
                workspace_id=ws_uuid,
                mode=RetrievalMode.KEYWORD,
                limit=15,
                offset=0,
            )
            retrieval_result = await self._retrieval.retrieve(query)
        except Exception as exc:
            return ChatEngineResult(
                message=f"Could not find files for rename: {str(exc)}",
                result_type="error",
                confidence=0.0,
            )

        # Deduplicate by file_id
        seen: set[str] = set()
        unique_hits = []
        for hit in (retrieval_result.hits or []):
            if hit.chunk.file_id not in seen:
                seen.add(hit.chunk.file_id)
                unique_hits.append(hit)

        files = [
            EngineFileResult(
                file_id=hit.chunk.file_id,
                file_name=hit.file_name,
                file_path=hit.file_path,
                snippet=hit.chunk.text[:200] if hit.chunk.text else "",
                score=hit.score,
                retrieval_source=hit.retrieval_source,
            )
            for hit in unique_hits
        ]

        n = len(files)
        message = (
            f"Found {n} files that could be renamed. "
            "Confirm below to open the rename workflow with AI-generated suggestions."
        ) if n > 0 else f"No indexed files found matching '{intent.query}' for renaming."

        preview = None
        if n > 0:
            preview = EngineActionPreview(
                action_type="rename_files",
                title=f"Rename {n} file{'s' if n > 1 else ''} matching '{intent.query}'",
                description=(
                    "AI will analyze file content and workspace context to suggest better names. "
                    "You can review, accept, or reject each suggestion before any file is changed."
                ),
                affected_file_ids=[f.file_id for f in files],
                affected_file_names=[f.file_name for f in files],
                workflow_hint={
                    "api": "rename",
                    "action": "createSession",
                    "params": {
                        "workspace_id": workspace_id,
                        "file_ids": [f.file_id for f in files],
                        "min_confidence": 0.50,
                    },
                    "description": "Create a rename session for review and selective commit",
                },
                confidence=0.85,
            )

        return ChatEngineResult(
            message=message,
            result_type="action_preview" if preview else "info",
            files=files,
            action_preview=preview,
            confidence=intent.confidence,
        )

    async def _handle_groups(self, workspace_id: str, intent: ParsedIntent) -> ChatEngineResult:
        """Surface semantic groups from the analysis pipeline."""
        from uuid import UUID
        try:
            report = await self._analysis.analyze(
                UUID(workspace_id),
                min_embedded_files=1,
                force_refresh=False,
                triggered_by="chat",
            )
        except Exception as exc:
            err = str(exc)
            if "INSUFFICIENT_EMBEDDINGS" in err or "embedded" in err.lower():
                return ChatEngineResult(
                    message="Not enough indexed files to form semantic groups yet. Index at least 5 readable files first.",
                    result_type="info",
                    confidence=0.90,
                )
            return ChatEngineResult(
                message=f"Could not retrieve groups: {err}",
                result_type="error",
                confidence=0.0,
            )

        non_singletons = [g for g in (report.semantic_groups or []) if not g.is_singleton]
        n = len(non_singletons)

        # Build file results from groups
        files = []
        for group in non_singletons[:5]:  # Show top 5 groups
            for fid, fname in zip(group.member_file_ids[:3], group.member_file_names[:3]):
                files.append(EngineFileResult(
                    file_id=str(fid),
                    file_name=fname,
                    file_path="",
                    snippet=f"Group: {group.label} (cohesion {group.cohesion_score:.0%})",
                    score=group.cohesion_score,
                    retrieval_source="metadata",
                ))

        message = (
            f"Found {n} semantic group{'s' if n != 1 else ''} in your workspace. "
            "Files in each group share related content or purpose."
        ) if n > 0 else "No semantic groups detected yet. Index more files to enable grouping."

        return ChatEngineResult(
            message=message,
            result_type="search_results" if n > 0 else "info",
            files=files,
            confidence=intent.confidence,
        )

    async def _handle_conventions(self, workspace_id: str, intent: ParsedIntent) -> ChatEngineResult:
        """Surface naming convention analysis."""
        from neuronvault.infrastructure.database.repositories.file_node import FileNodeRepository
        from neuronvault.domain.value_objects.identifiers import WorkspaceId

        try:
            ws_id = WorkspaceId.from_str(workspace_id)
            nodes = await self._file_repo.list_by_workspace(ws_id, limit=200, offset=0)
            stems = [n.name.rsplit(".", 1)[0] for n in nodes if not n.is_directory]
            if not stems:
                return ChatEngineResult(
                    message="No files found in this workspace to analyze naming conventions.",
                    result_type="info",
                    confidence=0.80,
                )
            conventions = self._naming.analyze_names(stems, category_scope="workspace")
            dominant = conventions[0] if conventions else None
            if dominant:
                message = (
                    f"Dominant naming convention: **{dominant.style}** "
                    f"({dominant.confidence:.0%} confidence, {dominant.sample_count} files). "
                    f"Files not following this convention: {dominant.offender_count}."
                )
            else:
                message = "Could not determine a dominant naming convention — your files may use mixed styles."
        except Exception as exc:
            message = f"Naming analysis failed: {str(exc)}"

        return ChatEngineResult(
            message=message,
            result_type="info",
            confidence=0.85,
        )

    async def _enrich_message(self, intent: ParsedIntent, result: ChatEngineResult) -> str | None:
        """Optional LLM enrichment — only refines the message wording.

        Never used for decision-making or action generation.
        """
        # Placeholder for LLM enrichment — returns None to use deterministic message
        return None

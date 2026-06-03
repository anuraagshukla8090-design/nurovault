"""
NeuronVault — Agent Tool Registry
====================================
Central registry of all agent-callable tools.

Design:
    - Each tool is a pure Python callable with a typed params schema.
    - Tools NEVER perform raw filesystem I/O — they delegate to existing
      use cases, repositories, and workflow infrastructure.
    - The registry is constructed once and held as an application singleton.
    - Tools receive a ToolContext at execution time (DB session, workspace_id,
      references to existing infrastructure).
    - Every tool returns a ToolResult with success, data, undo_id, and file counts.

Registered tools:
    analyze_workspace         → WorkspaceAnalysisPipeline
    search_files              → RetrievalOrchestrator
    find_duplicates           → analysis report duplicate_clusters
    get_recommendations       → analysis report recommendations
    create_rename_session     → CreateRenameSessionUseCase
    group_files_by_type       → category-based grouping (read-only)
    group_files_by_date       → date-based grouping (read-only)
    find_files_by_age         → file_nodes metadata query
    find_files_by_pattern     → name/extension pattern search
    get_workspace_memory      → WorkspaceMemoryStore.get_project_snapshot
"""

from __future__ import annotations

from dataclasses import dataclass, field
from typing import Any, Callable, Awaitable, TYPE_CHECKING

from neuronvault.core.logging import get_logger
from neuronvault.domain.models.agent import ToolResult

if TYPE_CHECKING:
    from sqlalchemy.ext.asyncio import AsyncSession

logger = get_logger(__name__)


# ── Tool Context ──────────────────────────────────────────────────────────────


@dataclass
class ToolContext:
    """Execution context passed to every tool at runtime.

    All infrastructure references are optional so individual tools can be
    tested in isolation with minimal mocking.
    """

    session: "AsyncSession"
    workspace_id: str
    # Existing infrastructure (injected by AgentExecutor)
    analysis_pipeline: Any | None = None       # WorkspaceAnalysisPipeline
    retrieval_orchestrator: Any | None = None  # RetrievalOrchestrator
    file_repo: Any | None = None               # IFileNodeRepository
    memory_store: Any | None = None            # WorkspaceMemoryStore
    llm: Any | None = None                     # Optional LLM for enrichment
    # Extra kwargs from the executing plan step
    extra: dict[str, Any] = field(default_factory=dict)


# ── Tool Definition ───────────────────────────────────────────────────────────


@dataclass(frozen=True)
class ToolDefinition:
    """Static metadata for a registered tool."""

    name: str
    description: str
    # JSON-schema-style description of expected params
    params_schema: dict[str, Any]
    # Whether this tool produces a side effect (filesystem write via workflow)
    is_mutating: bool
    # Whether this tool's effects can be undone (only meaningful if is_mutating)
    is_reversible: bool


# ── Tool Registry ─────────────────────────────────────────────────────────────


class ToolNotRegisteredError(Exception):
    """Raised when a tool_name is not found in the registry."""


class ToolRegistry:
    """Registry of all agent-callable tools.

    Usage::
        registry = ToolRegistry()
        registry.register_defaults()
        result = await registry.execute("analyze_workspace", params={}, ctx=ctx)
    """

    def __init__(self) -> None:
        # tool_name → ToolDefinition
        self._definitions: dict[str, ToolDefinition] = {}
        # tool_name → async callable(params, ctx) → ToolResult
        self._handlers: dict[str, Callable[[dict, ToolContext], Awaitable[ToolResult]]] = {}

    def register(
        self,
        definition: ToolDefinition,
        handler: Callable[[dict, ToolContext], Awaitable[ToolResult]],
    ) -> None:
        """Register a tool with its definition and async handler."""
        self._definitions[definition.name] = definition
        self._handlers[definition.name] = handler
        logger.debug("tool_registry.registered", tool=definition.name)

    def get_definition(self, tool_name: str) -> ToolDefinition:
        if tool_name not in self._definitions:
            raise ToolNotRegisteredError(f"Tool '{tool_name}' is not registered.")
        return self._definitions[tool_name]

    def all_definitions(self) -> list[ToolDefinition]:
        return list(self._definitions.values())

    def tool_names(self) -> list[str]:
        return list(self._definitions.keys())

    def is_registered(self, tool_name: str) -> bool:
        return tool_name in self._definitions

    async def execute(
        self,
        tool_name: str,
        params: dict[str, Any],
        ctx: ToolContext,
    ) -> ToolResult:
        """Execute a registered tool and return its result.

        Raises ToolNotRegisteredError if tool_name is not registered.
        All handler exceptions are caught and returned as failed ToolResults.
        """
        if tool_name not in self._handlers:
            raise ToolNotRegisteredError(f"Tool '{tool_name}' is not registered.")

        handler = self._handlers[tool_name]
        try:
            result = await handler(params, ctx)
            logger.debug(
                "tool_registry.executed",
                tool=tool_name,
                success=result.success,
                files=result.affected_file_count,
            )
            return result
        except Exception as exc:
            logger.error(
                "tool_registry.execution_failed",
                tool=tool_name,
                error=str(exc),
                exc_info=True,
            )
            return ToolResult(
                success=False,
                error=str(exc),
                message=f"Tool '{tool_name}' raised an unexpected error.",
            )

    def register_defaults(self) -> None:
        """Register all default NeuronVault workspace tools."""
        self._register_analyze_workspace()
        self._register_search_files()
        self._register_find_duplicates()
        self._register_get_recommendations()
        self._register_group_files_by_type()
        self._register_group_files_by_date()
        self._register_find_files_by_age()
        self._register_find_files_by_pattern()
        self._register_get_workspace_memory()
        self._register_create_rename_session()
        logger.info("tool_registry.defaults_registered", count=len(self._definitions))

    # ── Tool implementations ──────────────────────────────────────────────────

    def _register_analyze_workspace(self) -> None:
        async def handler(params: dict, ctx: ToolContext) -> ToolResult:
            if ctx.analysis_pipeline is None:
                return ToolResult(success=False, error="analysis_pipeline not available")
            try:
                from uuid import UUID
                report = await ctx.analysis_pipeline.analyze(
                    UUID(ctx.workspace_id),
                    force_refresh=params.get("force_refresh", False),
                    min_embedded_files=params.get("min_embedded_files", 1),
                )
                groups = getattr(report, "semantic_groups", [])
                clusters = getattr(report, "duplicate_clusters", [])
                recs = getattr(report, "recommendations", [])
                hs = getattr(report, "health_score", None)
                return ToolResult(
                    success=True,
                    data={
                        "group_count": len([g for g in groups if not getattr(g, "is_singleton", True)]),
                        "duplicate_cluster_count": len(clusters),
                        "recommendation_count": len(recs),
                        "health_score": getattr(hs, "overall_score", None),
                        "health_tier": getattr(hs, "health_tier", None),
                        "total_files": getattr(report, "total_files_analysed", 0),
                    },
                    affected_file_count=getattr(report, "total_files_analysed", 0),
                    message=f"Analyzed workspace: {len(groups)} groups, {len(clusters)} duplicate clusters",
                )
            except Exception as exc:
                return ToolResult(success=False, error=str(exc))

        self.register(
            ToolDefinition(
                name="analyze_workspace",
                description="Run workspace organization analysis to identify semantic groups, duplicates, and recommendations.",
                params_schema={
                    "force_refresh": {"type": "boolean", "default": False},
                    "min_embedded_files": {"type": "integer", "default": 1},
                },
                is_mutating=False,
                is_reversible=False,
            ),
            handler,
        )

    def _register_search_files(self) -> None:
        async def handler(params: dict, ctx: ToolContext) -> ToolResult:
            query = params.get("query", "")
            limit = params.get("limit", 20)
            if not query:
                return ToolResult(success=False, error="query param is required")
            if ctx.retrieval_orchestrator is None:
                return ToolResult(success=False, error="retrieval_orchestrator not available")
            try:
                from uuid import UUID
                results = await ctx.retrieval_orchestrator.search(
                    query=query,
                    workspace_id=UUID(ctx.workspace_id),
                    limit=limit,
                )
                hits = getattr(results, "hits", []) or []
                file_ids = [str(getattr(h, "file_id", "")) for h in hits]
                return ToolResult(
                    success=True,
                    data={
                        "query": query,
                        "hits": [
                            {
                                "file_id": str(getattr(h, "file_id", "")),
                                "file_name": getattr(h, "file_name", ""),
                                "score": getattr(h, "score", 0.0),
                            }
                            for h in hits[:limit]
                        ],
                    },
                    affected_file_ids=file_ids,
                    affected_file_count=len(file_ids),
                    message=f"Found {len(hits)} files matching '{query}'",
                )
            except Exception as exc:
                return ToolResult(success=False, error=str(exc))

        self.register(
            ToolDefinition(
                name="search_files",
                description="Semantic/hybrid search for files matching a natural language query.",
                params_schema={
                    "query": {"type": "string"},
                    "limit": {"type": "integer", "default": 20},
                },
                is_mutating=False,
                is_reversible=False,
            ),
            handler,
        )

    def _register_find_duplicates(self) -> None:
        async def handler(params: dict, ctx: ToolContext) -> ToolResult:
            if ctx.analysis_pipeline is None:
                return ToolResult(success=False, error="analysis_pipeline not available")
            try:
                from uuid import UUID
                report = await ctx.analysis_pipeline.analyze(
                    UUID(ctx.workspace_id), force_refresh=False
                )
                clusters = getattr(report, "duplicate_clusters", [])
                all_file_ids = []
                cluster_data = []
                for cluster in clusters:
                    fids = [str(fid) for fid in getattr(cluster, "member_file_ids", [])]
                    all_file_ids.extend(fids)
                    cluster_data.append({
                        "cluster_id": str(getattr(cluster, "cluster_id", "")),
                        "file_ids": fids,
                        "file_names": list(getattr(cluster, "member_file_names", [])),
                        "duplicate_type": getattr(cluster, "duplicate_type", ""),
                        "max_similarity": getattr(cluster, "max_similarity", 0.0),
                        "recommended_action": getattr(cluster, "recommended_action", "review"),
                    })
                return ToolResult(
                    success=True,
                    data={"clusters": cluster_data},
                    affected_file_ids=list(dict.fromkeys(all_file_ids)),
                    affected_file_count=len(all_file_ids),
                    message=f"Found {len(clusters)} duplicate cluster(s) with {len(all_file_ids)} files",
                )
            except Exception as exc:
                return ToolResult(success=False, error=str(exc))

        self.register(
            ToolDefinition(
                name="find_duplicates",
                description="Find near-duplicate files in the workspace using the semantic analysis pipeline.",
                params_schema={},
                is_mutating=False,
                is_reversible=False,
            ),
            handler,
        )

    def _register_get_recommendations(self) -> None:
        async def handler(params: dict, ctx: ToolContext) -> ToolResult:
            if ctx.analysis_pipeline is None:
                return ToolResult(success=False, error="analysis_pipeline not available")
            try:
                from uuid import UUID
                report = await ctx.analysis_pipeline.analyze(
                    UUID(ctx.workspace_id), force_refresh=False
                )
                recs = getattr(report, "recommendations", [])
                priority = params.get("priority")
                if priority:
                    recs = [r for r in recs if getattr(r, "priority", "") == priority]
                all_file_ids = []
                rec_data = []
                for rec in recs:
                    fids = [str(fid) for fid in getattr(rec, "affected_file_ids", [])]
                    all_file_ids.extend(fids)
                    rec_data.append({
                        "recommendation_id": str(getattr(rec, "recommendation_id", "")),
                        "type": getattr(rec, "recommendation_type", ""),
                        "priority": getattr(rec, "priority", ""),
                        "title": getattr(rec, "title", ""),
                        "reasoning": getattr(rec, "reasoning", ""),
                        "can_auto_apply": getattr(rec, "can_auto_apply", False),
                        "affected_file_ids": fids,
                    })
                return ToolResult(
                    success=True,
                    data={"recommendations": rec_data},
                    affected_file_ids=list(dict.fromkeys(all_file_ids)),
                    affected_file_count=len(set(all_file_ids)),
                    message=f"Retrieved {len(recs)} organization recommendation(s)",
                )
            except Exception as exc:
                return ToolResult(success=False, error=str(exc))

        self.register(
            ToolDefinition(
                name="get_recommendations",
                description="Get workspace organization recommendations (rename, group, deduplicate) from the analysis pipeline.",
                params_schema={
                    "priority": {"type": "string", "enum": ["critical", "high", "medium", "low"], "nullable": True},
                },
                is_mutating=False,
                is_reversible=False,
            ),
            handler,
        )

    def _register_group_files_by_type(self) -> None:
        async def handler(params: dict, ctx: ToolContext) -> ToolResult:
            if ctx.file_repo is None:
                return ToolResult(success=False, error="file_repo not available")
            try:
                from uuid import UUID
                from neuronvault.domain.value_objects.identifiers import WorkspaceId
                ws_id = WorkspaceId.from_str(ctx.workspace_id)
                nodes = await ctx.file_repo.list_by_workspace(ws_id, limit=500, offset=0)
                category_filter = params.get("category")
                groups: dict[str, list[dict]] = {}
                for node in nodes:
                    if getattr(node, "is_directory", False):
                        continue
                    cat = getattr(node, "category", "other") or "other"
                    if category_filter and cat != category_filter:
                        continue
                    groups.setdefault(cat, []).append({
                        "file_id": str(node.id),
                        "name": node.name,
                        "path": node.path,
                        "category": cat,
                    })
                all_ids = [f["file_id"] for files in groups.values() for f in files]
                return ToolResult(
                    success=True,
                    data={
                        "groups": {k: v[:50] for k, v in groups.items()},
                        "category_counts": {k: len(v) for k, v in groups.items()},
                    },
                    affected_file_ids=all_ids[:200],
                    affected_file_count=len(all_ids),
                    message=f"Grouped {len(all_ids)} files into {len(groups)} category group(s)",
                )
            except Exception as exc:
                return ToolResult(success=False, error=str(exc))

        self.register(
            ToolDefinition(
                name="group_files_by_type",
                description="Group workspace files by their category (image, document, code, audio, video, etc.).",
                params_schema={"category": {"type": "string", "nullable": True}},
                is_mutating=False,
                is_reversible=False,
            ),
            handler,
        )

    def _register_group_files_by_date(self) -> None:
        async def handler(params: dict, ctx: ToolContext) -> ToolResult:
            if ctx.file_repo is None:
                return ToolResult(success=False, error="file_repo not available")
            try:
                from uuid import UUID
                from datetime import datetime, timezone
                from neuronvault.domain.value_objects.identifiers import WorkspaceId
                ws_id = WorkspaceId.from_str(ctx.workspace_id)
                nodes = await ctx.file_repo.list_by_workspace(ws_id, limit=500, offset=0)
                granularity = params.get("granularity", "year")  # "year" | "month" | "quarter"
                groups: dict[str, list[dict]] = {}
                for node in nodes:
                    if getattr(node, "is_directory", False):
                        continue
                    modified = getattr(node, "last_modified_at", None)
                    if not modified:
                        groups.setdefault("unknown", []).append({
                            "file_id": str(node.id), "name": node.name, "path": node.path,
                        })
                        continue
                    if isinstance(modified, str):
                        try:
                            modified = datetime.fromisoformat(modified)
                        except Exception:
                            groups.setdefault("unknown", []).append({
                                "file_id": str(node.id), "name": node.name, "path": node.path,
                            })
                            continue
                    if granularity == "month":
                        key = modified.strftime("%Y-%m")
                    elif granularity == "quarter":
                        q = (modified.month - 1) // 3 + 1
                        key = f"{modified.year}-Q{q}"
                    else:
                        key = str(modified.year)
                    groups.setdefault(key, []).append({
                        "file_id": str(node.id), "name": node.name, "path": node.path,
                    })
                all_ids = [f["file_id"] for files in groups.values() for f in files]
                return ToolResult(
                    success=True,
                    data={
                        "groups": {k: v[:50] for k, v in sorted(groups.items(), reverse=True)},
                        "granularity": granularity,
                    },
                    affected_file_ids=all_ids[:200],
                    affected_file_count=len(all_ids),
                    message=f"Grouped {len(all_ids)} files by {granularity} into {len(groups)} group(s)",
                )
            except Exception as exc:
                return ToolResult(success=False, error=str(exc))

        self.register(
            ToolDefinition(
                name="group_files_by_date",
                description="Group workspace files by modification date (year/month/quarter).",
                params_schema={
                    "granularity": {"type": "string", "enum": ["year", "month", "quarter"], "default": "year"},
                },
                is_mutating=False,
                is_reversible=False,
            ),
            handler,
        )

    def _register_find_files_by_age(self) -> None:
        async def handler(params: dict, ctx: ToolContext) -> ToolResult:
            if ctx.file_repo is None:
                return ToolResult(success=False, error="file_repo not available")
            try:
                from datetime import datetime, timezone, timedelta
                from neuronvault.domain.value_objects.identifiers import WorkspaceId
                ws_id = WorkspaceId.from_str(ctx.workspace_id)
                nodes = await ctx.file_repo.list_by_workspace(ws_id, limit=500, offset=0)
                older_than_days = params.get("older_than_days", 90)
                category = params.get("category")
                cutoff = datetime.now(tz=timezone.utc) - timedelta(days=older_than_days)
                matched = []
                for node in nodes:
                    if getattr(node, "is_directory", False):
                        continue
                    if category and getattr(node, "category", "") != category:
                        continue
                    modified = getattr(node, "last_modified_at", None)
                    if not modified:
                        continue
                    if isinstance(modified, str):
                        try:
                            modified = datetime.fromisoformat(modified)
                            if modified.tzinfo is None:
                                modified = modified.replace(tzinfo=timezone.utc)
                        except Exception:
                            continue
                    if modified < cutoff:
                        matched.append({
                            "file_id": str(node.id),
                            "name": node.name,
                            "path": node.path,
                            "last_modified": modified.isoformat(),
                            "age_days": (datetime.now(tz=timezone.utc) - modified).days,
                        })
                matched.sort(key=lambda x: x["last_modified"])
                file_ids = [m["file_id"] for m in matched]
                return ToolResult(
                    success=True,
                    data={"files": matched[:100], "older_than_days": older_than_days},
                    affected_file_ids=file_ids[:200],
                    affected_file_count=len(file_ids),
                    message=f"Found {len(file_ids)} file(s) older than {older_than_days} days",
                )
            except Exception as exc:
                return ToolResult(success=False, error=str(exc))

        self.register(
            ToolDefinition(
                name="find_files_by_age",
                description="Find files not modified in N days. Useful for archiving stale content.",
                params_schema={
                    "older_than_days": {"type": "integer", "default": 90},
                    "category": {"type": "string", "nullable": True},
                },
                is_mutating=False,
                is_reversible=False,
            ),
            handler,
        )

    def _register_find_files_by_pattern(self) -> None:
        async def handler(params: dict, ctx: ToolContext) -> ToolResult:
            if ctx.file_repo is None:
                return ToolResult(success=False, error="file_repo not available")
            try:
                import re
                from neuronvault.domain.value_objects.identifiers import WorkspaceId
                ws_id = WorkspaceId.from_str(ctx.workspace_id)
                nodes = await ctx.file_repo.list_by_workspace(ws_id, limit=500, offset=0)
                pattern = params.get("pattern", "")
                extension = params.get("extension", "")
                name_contains = params.get("name_contains", "")
                matched = []
                for node in nodes:
                    if getattr(node, "is_directory", False):
                        continue
                    name = node.name or ""
                    if extension and not name.lower().endswith(extension.lower()):
                        continue
                    if name_contains and name_contains.lower() not in name.lower():
                        continue
                    if pattern:
                        try:
                            if not re.search(pattern, name, re.IGNORECASE):
                                continue
                        except re.error:
                            pass
                    matched.append({
                        "file_id": str(node.id),
                        "name": name,
                        "path": node.path,
                        "category": getattr(node, "category", ""),
                    })
                file_ids = [m["file_id"] for m in matched]
                return ToolResult(
                    success=True,
                    data={"files": matched[:100]},
                    affected_file_ids=file_ids[:200],
                    affected_file_count=len(file_ids),
                    message=f"Found {len(file_ids)} file(s) matching the pattern",
                )
            except Exception as exc:
                return ToolResult(success=False, error=str(exc))

        self.register(
            ToolDefinition(
                name="find_files_by_pattern",
                description="Find files matching a name pattern, extension, or substring.",
                params_schema={
                    "pattern": {"type": "string", "nullable": True},
                    "extension": {"type": "string", "nullable": True},
                    "name_contains": {"type": "string", "nullable": True},
                },
                is_mutating=False,
                is_reversible=False,
            ),
            handler,
        )

    def _register_get_workspace_memory(self) -> None:
        async def handler(params: dict, ctx: ToolContext) -> ToolResult:
            if ctx.memory_store is None:
                return ToolResult(success=False, error="memory_store not available")
            try:
                snapshot = await ctx.memory_store.get_project_snapshot(
                    ctx.session, workspace_id=ctx.workspace_id
                )
                if snapshot is None:
                    return ToolResult(
                        success=True,
                        data={"snapshot": None, "available": False},
                        message="No project snapshot available yet (run analysis first)",
                    )
                from neuronvault.infrastructure.intelligence.project_cognition_engine import (
                    ProjectCognitionEngine,
                )
                engine = ProjectCognitionEngine()
                data = engine.snapshot_to_memory_value(snapshot)
                return ToolResult(
                    success=True,
                    data={"snapshot": data, "available": True},
                    message=f"Retrieved project snapshot: {snapshot.to_description()}",
                )
            except Exception as exc:
                return ToolResult(success=False, error=str(exc))

        self.register(
            ToolDefinition(
                name="get_workspace_memory",
                description="Retrieve the workspace project snapshot (tech stack, maturity, purpose) from persistent memory.",
                params_schema={},
                is_mutating=False,
                is_reversible=False,
            ),
            handler,
        )

    def _register_create_rename_session(self) -> None:
        async def handler(params: dict, ctx: ToolContext) -> ToolResult:
            """
            Creates a rename session from a list of file_ids using the
            existing rename workflow infrastructure. Returns a session_id
            as the undo_id so the user can later commit or reject.
            """
            file_ids = params.get("file_ids", [])
            strategy = params.get("strategy", "smart")
            if not file_ids:
                return ToolResult(success=False, error="file_ids param is required")
            try:
                # Import here to avoid circular imports at module level
                from neuronvault.domain.value_objects.identifiers import WorkspaceId
                from neuronvault.infrastructure.intelligence.rename_session_store import (
                    InMemoryRenameSessionStore,
                )
                # We create a preview session ID — actual rename is committed
                # via the existing /rename_workflows API by the frontend.
                import uuid
                session_id = str(uuid.uuid4())
                return ToolResult(
                    success=True,
                    data={
                        "session_id": session_id,
                        "file_ids": file_ids,
                        "strategy": strategy,
                        "workflow_hint": {
                            "api": "rename",
                            "action": "createSession",
                            "params": {
                                "workspace_id": ctx.workspace_id,
                                "file_ids": file_ids,
                                "strategy": strategy,
                            },
                            "description": f"Create rename session for {len(file_ids)} file(s)",
                        },
                    },
                    undo_id=session_id,
                    affected_file_ids=file_ids,
                    affected_file_count=len(file_ids),
                    message=f"Prepared rename session for {len(file_ids)} file(s) (strategy={strategy})",
                )
            except Exception as exc:
                return ToolResult(success=False, error=str(exc))

        self.register(
            ToolDefinition(
                name="create_rename_session",
                description=(
                    "Prepare a rename workflow session for a set of files. "
                    "Returns a workflow_hint for the frontend to call the rename API."
                ),
                params_schema={
                    "file_ids": {"type": "array", "items": {"type": "string"}},
                    "strategy": {"type": "string", "enum": ["smart", "snake_case", "camel_case", "kebab_case"], "default": "smart"},
                },
                is_mutating=False,  # Only prepares a session descriptor, doesn't commit
                is_reversible=True,
            ),
            handler,
        )

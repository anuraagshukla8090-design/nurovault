"""
NeuronVault — Dependency Injection Container
==============================================
Application-scoped service registry and lifecycle orchestrator.

Why this exists (and why FastAPI's Depends alone isn't enough):
- FastAPI Depends is request-scoped: a new instance per request.
- Services like EventBus, filesystem watcher, and background workers must be
  APPLICATION-scoped: one instance shared across all requests.
- This container initialises services in dependency order, manages their
  lifecycle, and exposes them to FastAPI via Depends adapters.

Pattern: Service Locator (app-scoped) + Depends (request-scoped)
- The container holds long-lived, singleton services.
- Repositories are created per-request (injected with a session via Depends).

Startup order (enforced):
  1. Config validated
  2. Logging configured
  3. Data directories ensured
  4. Database initialised + migrations applied
  5. Event bus created
  6. Observability initialised
  7. Watcher service started
  8. Indexing worker started
  9. Embedding provider constructed (lazy model load — no cost here)
  10. Vector store constructed
  11. Chunker constructed
  12. Semantic worker started
  13. System event handlers wired

Shutdown order (reverse):
  1. Semantic worker drained and stopped
  2. Indexing worker drained and stopped
  3. Filesystem watchers stopped
  4. System shutdown event emitted
  5. Event bus closed
  6. Database disposed

Provider selection (config-driven, no hardcoding in routes):
  - embedding.provider = "mock"                → MockEmbeddingProvider
  - embedding.provider = "sentence_transformers" → SentenceTransformerEmbeddingProvider
  - embedding.provider = "openai"              → (Phase 3 — slot reserved)
  - vector_store.backend = "chromadb"          → ChromaVectorStore
  - vector_store.backend = "qdrant"            → (Phase 3 — slot reserved)
"""

from __future__ import annotations

import os

from sqlalchemy.ext.asyncio import AsyncSession

from neuronvault.core.config import EmbeddingProvider, Settings, VectorStoreBackend, get_settings
from neuronvault.core.logging import configure_logging, get_logger
from neuronvault.events.bus import EventBus
from neuronvault.infrastructure.database.engine import DatabaseManager
from neuronvault.infrastructure.filesystem.watcher import WatcherService
from neuronvault.infrastructure.indexing.worker import IndexingWorker
from neuronvault.infrastructure.observability.metrics import MetricsRegistry
from neuronvault.infrastructure.observability.tracing import TracingManager

from neuronvault.domain.interfaces.search import (
    IChunker,
    IEmbeddingProvider,
    IVectorStore,
    ISearchRepository,
)
from neuronvault.infrastructure.indexing.chunkers import FormatAwareChunker
from neuronvault.infrastructure.database.repositories.search_repository import SearchRepository
from neuronvault.infrastructure.indexing.semantic_worker import SemanticWorker
from neuronvault.application.use_cases.search_use_cases import WorkspaceSearchUseCase


# Retrieval orchestration layer
from neuronvault.infrastructure.retrieval.providers.keyword import KeywordRetrievalProvider
from neuronvault.infrastructure.retrieval.providers.semantic import SemanticRetrievalProvider
from neuronvault.infrastructure.retrieval.providers.hybrid import HybridRetrievalProvider
from neuronvault.infrastructure.retrieval.ranking.pipeline import RetrievalPipeline
from neuronvault.infrastructure.retrieval.orchestrator import RetrievalOrchestrator

# Intelligence layer
from neuronvault.infrastructure.intelligence.naming_analyzer import NamingConventionAnalyzer
from neuronvault.infrastructure.intelligence.context_assembler import ContextAssembler
from neuronvault.infrastructure.intelligence.rename_engine import RenameSuggestionEngine
from neuronvault.infrastructure.intelligence.orchestrator import IntelligenceOrchestrator
from neuronvault.infrastructure.intelligence.rename_session_store import InMemoryRenameSessionStore
from neuronvault.application.use_cases.intelligence_use_cases import (
    AnalyzeFileIntelligenceUseCase,
    GetWorkspaceConventionsUseCase,
)
from neuronvault.application.use_cases.rename_workflow_use_cases import (
    AbandonRenameSessionUseCase,
    CommitRenameSessionUseCase,
    CreateRenameSessionUseCase,
    GetRenameHistoryUseCase,
    GetRenameSessionUseCase,
    GetRenameSuggestionsGroupedUseCase,
    PreviewRenameSessionUseCase,
    UndoRenameOperationUseCase,
)


logger = get_logger(__name__)


class Container:
    """Application-scoped service container.

    Access pattern:
        container = Container()
        await container.init()
        bus = container.event_bus          # Application-scope
        settings = container.settings      # Singleton settings

    FastAPI integration — in api/dependencies.py:
        def get_event_bus() -> EventBus:
            return _container.event_bus
    """

    def __init__(self) -> None:
        self._settings: Settings | None = None
        self._event_bus: EventBus | None = None
        self._metrics: MetricsRegistry | None = None
        self._tracing: TracingManager | None = None
        self._watcher_service: WatcherService | None = None
        self._indexing_worker: IndexingWorker | None = None
        self._semantic_worker: SemanticWorker | None = None
        self._chunker: IChunker | None = None
        self._embedding_provider: IEmbeddingProvider | None = None
        self._vector_store: IVectorStore | None = None
        self._embedding_model_name: str | None = None
        # Rename workflow — application-scoped singleton store
        self._rename_session_store: InMemoryRenameSessionStore | None = None
        # Chat session store — application-scoped singleton
        self._chat_session_store = None  # ChatSessionStore | None
        # LLM refinement provider — built once per container lifetime
        self._llm_provider = None  # ILLMRefinementProvider | NullLLMProvider
        # Background cognition scheduler — debounced analysis on file changes
        self._cognition_scheduler = None  # CognitionScheduler | None
        # Phase 12: Workspace Memory + Project Cognition
        self._memory_store = None           # WorkspaceMemoryStore | None
        self._cognition_engine = None       # ProjectCognitionEngine | None
        self._timeline_recorder = None      # TimelineRecorder | None
        self._relationship_graph = None     # RelationshipGraph | None
        self._memory_context = None         # MemoryAugmentedContextAssembler | None
        # Phase 13: Semi-Autonomous Workspace Agent Layer
        self._tool_registry = None          # ToolRegistry | None
        self._goal_parser = None            # GoalParser | None
        self._agent_planner = None          # AgentPlanner | None
        self._agent_session_store = None    # AgentSessionStore | None
        self._safety_guard = None           # AgentSafetyGuard | None
        self._agent_executor = None         # AgentExecutor | None
        self._workspace_agent = None        # WorkspaceAgent | None
        # Phase 15: Long-Running Agent Runtime
        self._agent_job_store = None        # AgentJobStore | None
        self._monitoring_engine = None      # MonitoringEngine | None
        self._proactive_engine = None       # ProactiveEngine | None
        self._agent_scheduler = None        # AgentScheduler | None
        self._initialised = False

    # ── Properties (raise if accessed before init) ────────────────────────────

    @property
    def settings(self) -> Settings:
        if self._settings is None:
            raise RuntimeError("Container not initialised.")
        return self._settings

    @property
    def event_bus(self) -> EventBus:
        if self._event_bus is None:
            raise RuntimeError("Container not initialised.")
        return self._event_bus

    @property
    def metrics(self) -> MetricsRegistry:
        if self._metrics is None:
            raise RuntimeError("Container not initialised.")
        return self._metrics

    @property
    def tracing(self) -> TracingManager:
        if self._tracing is None:
            raise RuntimeError("Container not initialised.")
        return self._tracing

    @property
    def watcher_service(self) -> WatcherService:
        if self._watcher_service is None:
            raise RuntimeError("Container not initialised.")
        return self._watcher_service

    @property
    def indexing_worker(self) -> IndexingWorker:
        if self._indexing_worker is None:
            raise RuntimeError("Container not initialised.")
        return self._indexing_worker

    @property
    def semantic_worker(self) -> SemanticWorker:
        if self._semantic_worker is None:
            raise RuntimeError("Container not initialised.")
        return self._semantic_worker

    @property
    def chunker(self) -> IChunker:
        if self._chunker is None:
            raise RuntimeError("Container not initialised.")
        return self._chunker

    @property
    def embedding_provider(self) -> IEmbeddingProvider:
        if self._embedding_provider is None:
            raise RuntimeError("Container not initialised.")
        return self._embedding_provider

    @property
    def vector_store(self) -> IVectorStore:
        if self._vector_store is None:
            raise RuntimeError("Container not initialised.")
        return self._vector_store

    @property
    def embedding_model_name(self) -> str | None:
        """Active embedding model name, or None when using mock provider."""
        return self._embedding_model_name

    @property
    def cognition_scheduler(self):
        """Return the CognitionScheduler singleton, or None if not yet initialised."""
        return self._cognition_scheduler

    @property
    def memory_store(self):
        """WorkspaceMemoryStore singleton, or None if not yet initialised."""
        return self._memory_store

    @property
    def timeline_recorder(self):
        """TimelineRecorder singleton, or None if not yet initialised."""
        return self._timeline_recorder

    @property
    def relationship_graph(self):
        """RelationshipGraph singleton, or None if not yet initialised."""
        return self._relationship_graph

    @property
    def memory_context_assembler(self):
        """MemoryAugmentedContextAssembler singleton, or None."""
        return self._memory_context

    def tool_registry(self):
        """ToolRegistry singleton (Phase 13)."""
        return self._tool_registry

    def workspace_agent(self):
        """WorkspaceAgent singleton (Phase 13)."""
        return self._workspace_agent

    def retrieval_orchestrator(self):
        """Return a retrieval orchestrator — lightweight stub for agent tool use."""
        # Returns None here; tools will guard for None and degrade gracefully.
        # The full RetrievalOrchestrator is per-request (workspace_search_use_case).
        return None

    def file_node_repo(self):
        """Returns None (file_repo is per-request). Tools guard for None."""
        return None

    def search_repository(self, session: AsyncSession) -> ISearchRepository:
        """Create a new SearchRepository bound to the given session."""
        return SearchRepository(session)

    def workspace_search_use_case(self, session: AsyncSession) -> WorkspaceSearchUseCase:
        """Create a WorkspaceSearchUseCase with a full RetrievalOrchestrator.

        Three providers are constructed:
        - KeywordRetrievalProvider  (wraps SearchRepository + FTS5)
        - SemanticRetrievalProvider (wraps IVectorStore + IEmbeddingProvider)
        - HybridRetrievalProvider   (combines both via RRF pipeline)

        All three are passed to the orchestrator so AUTO mode can pick the
        best path at query time without re-constructing anything.
        """
        from neuronvault.infrastructure.database.repositories.file_node import FileNodeRepository
        file_repo = FileNodeRepository(session)
        search_repo = SearchRepository(session)

        kw_provider = KeywordRetrievalProvider(search_repo=search_repo)
        sem_provider = SemanticRetrievalProvider(
            embedding_provider=self._embedding_provider,
            vector_store=self._vector_store,
            file_repo=file_repo,
        )
        pipeline = RetrievalPipeline.default(k=60)
        hybrid_provider = HybridRetrievalProvider(
            keyword_provider=kw_provider,
            semantic_provider=sem_provider,
            pipeline=pipeline,
            rrf_k=60,
            adaptive_weights=True,
        )
        orchestrator = RetrievalOrchestrator(
            keyword_provider=kw_provider,
            semantic_provider=sem_provider,
            hybrid_provider=hybrid_provider,
            embedding_model_name=self._embedding_model_name,
            rrf_k=60,
        )
        return WorkspaceSearchUseCase(orchestrator=orchestrator)

    def analyze_file_intelligence_use_case(
        self, session: AsyncSession
    ) -> AnalyzeFileIntelligenceUseCase:
        """Create an AnalyzeFileIntelligenceUseCase for a single request.

        Constructs the full intelligence pipeline:
          NamingConventionAnalyzer (stateless, re-created cheaply)
          → ContextAssembler (dual-retrieval: vector + FTS)
          → RenameSuggestionEngine (deterministic scoring)
          → IntelligenceOrchestrator (coordinates the above)
          → AnalyzeFileIntelligenceUseCase (thin application coordinator)
        """
        from neuronvault.infrastructure.database.repositories.file_node import FileNodeRepository
        from neuronvault.infrastructure.database.repositories.workspace import WorkspaceRepository

        file_repo = FileNodeRepository(session)
        search_repo = SearchRepository(session)
        workspace_repo = WorkspaceRepository(session)
        naming_analyzer = NamingConventionAnalyzer()
        assembler = ContextAssembler(
            file_repo=file_repo,
            search_repo=search_repo,
            vector_store=self._vector_store,
            embedder=self._embedding_provider,
            naming_analyzer=naming_analyzer,
        )
        rename_engine = RenameSuggestionEngine(
            naming_analyzer=naming_analyzer,
            llm=self._build_llm_provider(),
        )
        intelligence_orchestrator = IntelligenceOrchestrator(
            context_assembler=assembler,
            rename_engine=rename_engine,
            naming_analyzer=naming_analyzer,
            file_repo=file_repo,
        )
        return AnalyzeFileIntelligenceUseCase(
            orchestrator=intelligence_orchestrator,
            workspace_repo=workspace_repo,
        )

    def get_workspace_conventions_use_case(
        self, session: AsyncSession
    ) -> GetWorkspaceConventionsUseCase:
        """Create a GetWorkspaceConventionsUseCase for a single request."""
        from neuronvault.infrastructure.database.repositories.file_node import FileNodeRepository
        from neuronvault.infrastructure.database.repositories.workspace import WorkspaceRepository

        file_repo = FileNodeRepository(session)
        workspace_repo = WorkspaceRepository(session)
        naming_analyzer = NamingConventionAnalyzer()
        intelligence_orchestrator = IntelligenceOrchestrator(
            context_assembler=ContextAssembler(
                file_repo=file_repo,
                search_repo=SearchRepository(session),
                vector_store=self._vector_store,
                embedder=self._embedding_provider,
                naming_analyzer=naming_analyzer,
            ),
            rename_engine=RenameSuggestionEngine(
                naming_analyzer=naming_analyzer,
                llm=self._build_llm_provider(),
            ),
            naming_analyzer=naming_analyzer,
            file_repo=file_repo,
        )
        return GetWorkspaceConventionsUseCase(
            orchestrator=intelligence_orchestrator,
            workspace_repo=workspace_repo,
        )

    # ── Rename workflow use case factories ────────────────────────────────────

    def _rename_session_store_singleton(self) -> InMemoryRenameSessionStore:
        """Return the application-scoped rename session store."""
        if self._rename_session_store is None:
            raise RuntimeError("Container not initialised.")
        return self._rename_session_store

    def _build_intelligence_orchestrator(
        self,
        session: AsyncSession,
    ) -> IntelligenceOrchestrator:
        """Build a full IntelligenceOrchestrator bound to a DB session."""
        from neuronvault.infrastructure.database.repositories.file_node import FileNodeRepository
        file_repo = FileNodeRepository(session)
        naming_analyzer = NamingConventionAnalyzer()
        return IntelligenceOrchestrator(
            context_assembler=ContextAssembler(
                file_repo=file_repo,
                search_repo=SearchRepository(session),
                vector_store=self._vector_store,
                embedder=self._embedding_provider,
                naming_analyzer=naming_analyzer,
            ),
            rename_engine=RenameSuggestionEngine(
                naming_analyzer=naming_analyzer,
                llm=self._build_llm_provider(),
            ),
            naming_analyzer=naming_analyzer,
            file_repo=file_repo,
        )

    def create_rename_session_use_case(
        self, session: AsyncSession
    ) -> CreateRenameSessionUseCase:
        from neuronvault.infrastructure.database.repositories.file_node import FileNodeRepository
        from neuronvault.infrastructure.database.repositories.workspace import WorkspaceRepository
        return CreateRenameSessionUseCase(
            orchestrator=self._build_intelligence_orchestrator(session),
            session_store=self._rename_session_store_singleton(),
            workspace_repo=WorkspaceRepository(session),
            file_repo=FileNodeRepository(session),
            event_bus=self._event_bus,
        )

    def preview_rename_session_use_case(
        self, session: AsyncSession
    ) -> PreviewRenameSessionUseCase:
        from neuronvault.infrastructure.database.repositories.file_node import FileNodeRepository
        from neuronvault.infrastructure.database.repositories.workspace import WorkspaceRepository
        from neuronvault.infrastructure.intelligence.safe_rename_executor import SafeRenameExecutor
        from neuronvault.infrastructure.intelligence.rename_preview_engine import RenamePreviewEngine
        file_repo = FileNodeRepository(session)
        executor = SafeRenameExecutor(event_bus=self._event_bus, file_repo=file_repo)
        preview_engine = RenamePreviewEngine(executor=executor, file_repo=file_repo)
        return PreviewRenameSessionUseCase(
            session_store=self._rename_session_store_singleton(),
            preview_engine=preview_engine,
            workspace_repo=WorkspaceRepository(session),
            event_bus=self._event_bus,
        )

    def commit_rename_session_use_case(
        self, session: AsyncSession
    ) -> CommitRenameSessionUseCase:
        from neuronvault.infrastructure.database.repositories.file_node import FileNodeRepository
        from neuronvault.infrastructure.database.repositories.workspace import WorkspaceRepository
        from neuronvault.infrastructure.intelligence.safe_rename_executor import SafeRenameExecutor
        from neuronvault.infrastructure.intelligence.rename_history_store import SQLiteRenameHistoryStore
        file_repo = FileNodeRepository(session)
        executor = SafeRenameExecutor(event_bus=self._event_bus, file_repo=file_repo)
        history_store = SQLiteRenameHistoryStore(session)
        return CommitRenameSessionUseCase(
            session_store=self._rename_session_store_singleton(),
            history_store=history_store,
            executor=executor,
            workspace_repo=WorkspaceRepository(session),
            file_repo=file_repo,
            event_bus=self._event_bus,
        )

    def undo_rename_operation_use_case(
        self, session: AsyncSession
    ) -> UndoRenameOperationUseCase:
        from neuronvault.infrastructure.database.repositories.file_node import FileNodeRepository
        from neuronvault.infrastructure.database.repositories.workspace import WorkspaceRepository
        from neuronvault.infrastructure.intelligence.safe_rename_executor import SafeRenameExecutor
        from neuronvault.infrastructure.intelligence.rename_history_store import SQLiteRenameHistoryStore
        file_repo = FileNodeRepository(session)
        executor = SafeRenameExecutor(event_bus=self._event_bus, file_repo=file_repo)
        history_store = SQLiteRenameHistoryStore(session)
        return UndoRenameOperationUseCase(
            history_store=history_store,
            executor=executor,
            workspace_repo=WorkspaceRepository(session),
            file_repo=file_repo,
            event_bus=self._event_bus,
        )

    def get_rename_session_use_case(self) -> GetRenameSessionUseCase:
        return GetRenameSessionUseCase(
            session_store=self._rename_session_store_singleton(),
        )

    def abandon_rename_session_use_case(self) -> AbandonRenameSessionUseCase:
        return AbandonRenameSessionUseCase(
            session_store=self._rename_session_store_singleton(),
            event_bus=self._event_bus,
        )

    def get_grouped_suggestions_use_case(
        self, session: AsyncSession
    ) -> GetRenameSuggestionsGroupedUseCase:
        from neuronvault.infrastructure.database.repositories.file_node import FileNodeRepository
        from neuronvault.infrastructure.database.repositories.workspace import WorkspaceRepository
        return GetRenameSuggestionsGroupedUseCase(
            orchestrator=self._build_intelligence_orchestrator(session),
            workspace_repo=WorkspaceRepository(session),
            file_repo=FileNodeRepository(session),
        )

    def get_rename_history_use_case(
        self, session: AsyncSession
    ) -> GetRenameHistoryUseCase:
        from neuronvault.infrastructure.intelligence.rename_history_store import SQLiteRenameHistoryStore
        return GetRenameHistoryUseCase(
            history_store=SQLiteRenameHistoryStore(session),
        )

    def _build_llm_provider(self):
        """Build and cache the configured LLM refinement provider.

        Provider is built once per container lifetime and reused across all
        intelligence factory methods.  Returns NullLLMProvider when disabled.
        """
        if self._llm_provider is not None:
            return self._llm_provider

        from neuronvault.core.config import LLMProvider
        from neuronvault.infrastructure.llm.null_provider import NullLLMProvider

        cfg = self._settings.llm
        if cfg.provider == LLMProvider.NONE or not cfg.enabled:
            self._llm_provider = NullLLMProvider()
        elif cfg.provider == LLMProvider.OLLAMA:
            from neuronvault.infrastructure.llm.ollama_provider import OllamaLLMProvider
            self._llm_provider = OllamaLLMProvider(
                base_url=cfg.ollama_base_url,
                model=cfg.ollama_model,
                timeout_seconds=cfg.request_timeout_seconds,
                max_tokens=cfg.max_tokens,
                temperature=cfg.temperature,
            )
        elif cfg.provider == LLMProvider.OPENAI:
            from neuronvault.infrastructure.llm.openai_provider import OpenAICompatibleLLMProvider
            self._llm_provider = OpenAICompatibleLLMProvider(
                api_key=cfg.openai_api_key,
                model=cfg.openai_model,
                base_url=cfg.openai_base_url,
                timeout_seconds=cfg.request_timeout_seconds,
                max_tokens=cfg.max_tokens,
                temperature=cfg.temperature,
            )
        else:
            self._llm_provider = NullLLMProvider()

        return self._llm_provider

    # ── Organization intelligence use case factories ───────────────────────────

    def _build_workspace_analysis_pipeline(
        self, session: AsyncSession
    ):
        """Build a WorkspaceAnalysisPipeline bound to a DB session."""
        from neuronvault.infrastructure.database.repositories.file_node import FileNodeRepository
        from neuronvault.infrastructure.database.repositories.workspace import WorkspaceRepository
        from neuronvault.infrastructure.intelligence.semantic_grouper import SemanticGrouper
        from neuronvault.infrastructure.intelligence.organization_scorer import WorkspaceOrganizationScorer
        from neuronvault.infrastructure.intelligence.organization_recommendation_engine import (
            OrganizationRecommendationEngine,
        )
        from neuronvault.infrastructure.intelligence.workspace_analysis_pipeline import (
            WorkspaceAnalysisPipeline,
        )
        llm = self._build_llm_provider()
        naming_analyzer = NamingConventionAnalyzer()
        return WorkspaceAnalysisPipeline(
            workspace_repo=WorkspaceRepository(session),
            file_repo=FileNodeRepository(session),
            naming_analyzer=naming_analyzer,
            semantic_grouper=SemanticGrouper(
                embedder=self._embedding_provider,
                vector_store=self._vector_store,
                naming_analyzer=naming_analyzer,
                llm=llm,
            ),
            scorer=WorkspaceOrganizationScorer(naming_analyzer=naming_analyzer),
            rec_engine=OrganizationRecommendationEngine(llm=llm),
            event_bus=self._event_bus,
            db_session=session,
            llm=llm,
        )

    def analyze_workspace_organization_use_case(self, session: AsyncSession):
        from neuronvault.application.use_cases.organization_use_cases import (
            AnalyzeWorkspaceOrganizationUseCase,
        )
        from neuronvault.infrastructure.database.repositories.workspace import WorkspaceRepository
        return AnalyzeWorkspaceOrganizationUseCase(
            pipeline=self._build_workspace_analysis_pipeline(session),
            workspace_repo=WorkspaceRepository(session),
        )

    def get_workspace_insights_use_case(self, session: AsyncSession):
        from neuronvault.application.use_cases.organization_use_cases import (
            GetWorkspaceInsightsUseCase,
        )
        from neuronvault.infrastructure.database.repositories.workspace import WorkspaceRepository
        return GetWorkspaceInsightsUseCase(
            pipeline=self._build_workspace_analysis_pipeline(session),
            workspace_repo=WorkspaceRepository(session),
        )

    def get_semantic_groups_use_case(self, session: AsyncSession):
        from neuronvault.application.use_cases.organization_use_cases import (
            GetSemanticGroupsUseCase,
        )
        from neuronvault.infrastructure.database.repositories.workspace import WorkspaceRepository
        return GetSemanticGroupsUseCase(
            pipeline=self._build_workspace_analysis_pipeline(session),
            workspace_repo=WorkspaceRepository(session),
        )

    def get_duplicate_clusters_use_case(self, session: AsyncSession):
        from neuronvault.application.use_cases.organization_use_cases import (
            GetDuplicateClustersUseCase,
        )
        from neuronvault.infrastructure.database.repositories.workspace import WorkspaceRepository
        return GetDuplicateClustersUseCase(
            pipeline=self._build_workspace_analysis_pipeline(session),
            workspace_repo=WorkspaceRepository(session),
        )

    def get_cleanup_recommendations_use_case(self, session: AsyncSession):
        from neuronvault.application.use_cases.organization_use_cases import (
            GetCleanupRecommendationsUseCase,
        )
        from neuronvault.infrastructure.database.repositories.workspace import WorkspaceRepository
        return GetCleanupRecommendationsUseCase(
            pipeline=self._build_workspace_analysis_pipeline(session),
            workspace_repo=WorkspaceRepository(session),
            create_rename_session_use_case=self.create_rename_session_use_case(session),
        )


    # ── Chat use case factories ────────────────────────────────────────────────

    def _chat_session_store_singleton(self):
        """Return the application-scoped chat session store."""
        if self._chat_session_store is None:
            raise RuntimeError("Container not initialised.")
        return self._chat_session_store

    def chat_use_case(self, session: AsyncSession):
        """Create a WorkspaceChatUseCase for a single request."""
        from neuronvault.application.use_cases.chat_use_cases import WorkspaceChatUseCase
        from neuronvault.infrastructure.intelligence.conversational_engine import ConversationalRetrievalEngine
        from neuronvault.infrastructure.database.repositories.file_node import FileNodeRepository
        from neuronvault.infrastructure.database.repositories.workspace import WorkspaceRepository
        from neuronvault.infrastructure.retrieval.providers.keyword import KeywordRetrievalProvider
        from neuronvault.infrastructure.retrieval.providers.semantic import SemanticRetrievalProvider
        from neuronvault.infrastructure.retrieval.providers.hybrid import HybridRetrievalProvider
        from neuronvault.infrastructure.retrieval.ranking.pipeline import RetrievalPipeline
        from neuronvault.infrastructure.retrieval.orchestrator import RetrievalOrchestrator

        file_repo = FileNodeRepository(session)
        workspace_repo = WorkspaceRepository(session)
        search_repo = SearchRepository(session)
        naming_analyzer = NamingConventionAnalyzer()

        kw_provider = KeywordRetrievalProvider(search_repo=search_repo)
        sem_provider = SemanticRetrievalProvider(
            embedding_provider=self._embedding_provider,
            vector_store=self._vector_store,
            file_repo=file_repo,
        )
        pipeline = RetrievalPipeline.default(k=60)
        hybrid_provider = HybridRetrievalProvider(
            keyword_provider=kw_provider,
            semantic_provider=sem_provider,
            pipeline=pipeline,
            rrf_k=60,
            adaptive_weights=True,
        )
        retrieval_orchestrator = RetrievalOrchestrator(
            keyword_provider=kw_provider,
            semantic_provider=sem_provider,
            hybrid_provider=hybrid_provider,
            embedding_model_name=self._embedding_model_name,
            rrf_k=60,
        )
        analysis_pipeline = self._build_workspace_analysis_pipeline(session)
        intelligence_orchestrator = self._build_intelligence_orchestrator(session)

        engine = ConversationalRetrievalEngine(
            retrieval_orchestrator=retrieval_orchestrator,
            analysis_pipeline=analysis_pipeline,
            intelligence_orchestrator=intelligence_orchestrator,
            naming_analyzer=naming_analyzer,
            workspace_repo=workspace_repo,
            file_repo=file_repo,
            llm=self._build_llm_provider(),
        )
        return WorkspaceChatUseCase(
            engine=engine,
            session_store=self._chat_session_store_singleton(),
            db_session=session,
        )

    def get_chat_history_use_case(self, session: AsyncSession):
        """Create a GetChatHistoryUseCase for a single request."""
        from neuronvault.application.use_cases.chat_use_cases import GetChatHistoryUseCase
        return GetChatHistoryUseCase(
            session_store=self._chat_session_store_singleton(),
            db_session=session,
        )

    async def init(self) -> None:
        """Initialise all services in dependency order."""
        if self._initialised:
            logger.warning("container.already_initialized")
            return

        # 1. Config
        self._settings = get_settings()

        # 2. Logging (must be before any other logger calls)
        configure_logging()

        # 3. Data directories
        self._settings.ensure_data_dirs()
        logger.info("container.dirs_ready")

        # 4. Database — init engine, then apply migrations
        await DatabaseManager.init()
        await _apply_migrations(self._settings)

        # 5. Event bus
        self._event_bus = EventBus()
        logger.info("container.event_bus_ready")

        # 6. Observability
        obs = self._settings.observability
        self._metrics = MetricsRegistry(
            enabled=obs.metrics_enabled,
            namespace="neuronvault",
        )
        self._tracing = TracingManager(enabled=obs.tracing_enabled)
        logger.info("container.observability_ready")

        # 7. Watcher service (started but no workspaces registered yet;
        #    lifespan registers active workspaces after init completes)
        self._watcher_service = WatcherService(event_bus=self._event_bus)
        logger.info("container.watcher_ready")

        # 8. Indexing worker (parser registry + queue + event subscriptions)
        from neuronvault.infrastructure.parsers.registry import ParserRegistry
        self._indexing_worker = IndexingWorker(
            event_bus=self._event_bus,
            parser_registry=ParserRegistry.build_default(),
        )
        self._indexing_worker.start()
        logger.info("container.indexing_worker_ready")

        # 9. Embedding provider — config-driven, no hardcoded logic
        self._embedding_provider = _build_embedding_provider(self._settings)
        self._embedding_model_name = _resolve_embedding_model_name(self._settings)
        logger.info(
            "container.embedding_provider_ready",
            provider=self._settings.embedding.provider.value,
            model=self._embedding_model_name,
        )

        # 10. Vector store — config-driven, no hardcoded logic
        self._vector_store = _build_vector_store(self._settings)
        logger.info(
            "container.vector_store_ready",
            backend=self._settings.vector_store.backend.value,
        )

        # 11. Chunker
        self._chunker = FormatAwareChunker(chunk_size=1000, chunk_overlap=200)
        logger.info("container.chunker_ready", type="format_aware")

        # 12. Semantic worker
        self._semantic_worker = SemanticWorker(
            container=self,
            max_concurrency=4,
        )
        self._semantic_worker.start()
        logger.info("container.semantic_worker_ready")

        # 13. Rename session store (in-memory, application-scoped)
        self._rename_session_store = InMemoryRenameSessionStore()
        logger.info("container.rename_session_store_ready")

        # 14. Chat session store (in-memory + write-through SQLite)
        from neuronvault.infrastructure.intelligence.chat_session_store import ChatSessionStore
        self._chat_session_store = ChatSessionStore()
        await self._ensure_chat_sessions_table()
        logger.info("container.chat_session_store_ready")

        # 15. Register system event handlers
        self._register_system_handlers()

        # 16. Cognition scheduler — debounced background intelligence refresh
        await self._init_cognition_scheduler()

        # 17. Agent scheduler — long-running agent runtime (Phase 15)
        await self._agent_scheduler.start()
        logger.info("container.agent_scheduler_started")

        self._initialised = True
        logger.info(
            "container.initialized",
            env=self._settings.app_env.value,
            pid=os.getpid(),
        )

    async def _ensure_chat_sessions_table(self) -> None:
        """Create the chat_sessions table if it doesn't exist.

        Uses a short-lived session independent from request sessions.
        This approach avoids requiring an Alembic migration for the chat layer.
        """
        from neuronvault.infrastructure.database.engine import get_engine
        from sqlalchemy import text
        try:
            engine = get_engine()
            async with engine.begin() as conn:
                await conn.execute(text("""
                    CREATE TABLE IF NOT EXISTS chat_sessions (
                        id          TEXT PRIMARY KEY,
                        session_id  TEXT NOT NULL,
                        workspace_id TEXT NOT NULL,
                        user_message TEXT NOT NULL,
                        assistant_message TEXT NOT NULL,
                        result_type TEXT NOT NULL DEFAULT 'info',
                        file_count  INTEGER NOT NULL DEFAULT 0,
                        has_action_preview INTEGER NOT NULL DEFAULT 0,
                        created_at  TEXT NOT NULL
                    )
                """))
                await conn.execute(text(
                    "CREATE INDEX IF NOT EXISTS ix_chat_sessions_session_id "
                    "ON chat_sessions (session_id)"
                ))
                await conn.execute(text(
                    "CREATE INDEX IF NOT EXISTS ix_chat_sessions_workspace_id "
                    "ON chat_sessions (workspace_id)"
                ))
            logger.info("container.chat_sessions_table_ready")
        except Exception as exc:
            logger.warning("container.chat_sessions_table_failed", error=str(exc))

    async def shutdown(self) -> None:
        """Graceful shutdown in reverse-dependency order."""
        logger.info("container.shutting_down")

        # Stop agent scheduler (Phase 15) — first, so no new jobs fire during shutdown
        if self._agent_scheduler is not None:
            await self._agent_scheduler.stop()

        # Stop cognition scheduler (cancel pending debounce timers)
        if self._cognition_scheduler is not None:
            await self._cognition_scheduler.shutdown()

        # Stop background workers
        if self._semantic_worker is not None:
            await self._semantic_worker.stop()

        if self._indexing_worker is not None:
            await self._indexing_worker.stop()

        # Stop all filesystem watchers
        if self._watcher_service is not None:
            await self._watcher_service.stop_all()

        # Emit shutdown event (synchronous wait so all handlers complete)
        if self._event_bus is not None:
            from neuronvault.domain.events.system_events import SystemShuttingDown
            await self._event_bus.emit_and_wait(
                SystemShuttingDown(reason="graceful")
            )
            await self._event_bus.close()

        # Database
        await DatabaseManager.shutdown()

        self._initialised = False
        logger.info("container.shutdown_complete")

    def _register_system_handlers(self) -> None:
        """Wire up built-in event handlers."""
        from neuronvault.events.handlers.system_handlers import (
            log_system_started,
            log_task_state_changed,
        )
        assert self._event_bus is not None
        self._event_bus.subscribe("system.started", log_system_started)
        self._event_bus.subscribe("task.state_changed", log_task_state_changed)

    async def _init_cognition_scheduler(self) -> None:
        """Initialise and wire the CognitionScheduler and Phase 12 memory subsystem."""
        from neuronvault.infrastructure.intelligence.cognition_scheduler import CognitionScheduler
        from neuronvault.infrastructure.intelligence.background_analysis_runner import (
            BackgroundAnalysisRunner,
        )
        from neuronvault.infrastructure.database.engine import get_session

        # Phase 12: Initialise memory subsystem first so runner can receive it
        await self._init_memory_subsystem()

        runner = BackgroundAnalysisRunner(
            pipeline_factory=self._build_workspace_analysis_pipeline,
            event_bus=self._event_bus,
            db_session_factory=get_session,
            cooldown_s=60.0,
            min_files=1,
            # Phase 12 memory hooks
            cognition_engine=self._cognition_engine,
            memory_store=self._memory_store,
            relationship_graph=self._relationship_graph,
            timeline_recorder=self._timeline_recorder,
            file_repo=None,  # direct SQL used in runner for performance
        )
        self._cognition_scheduler = CognitionScheduler(
            event_bus=self._event_bus,
            runner=runner,
            debounce_s=10.0,
        )
        self._cognition_scheduler.wire()
        logger.info("container.cognition_scheduler_ready")

        # Phase 13: Initialise agent subsystem after memory is ready
        self._init_agent_subsystem()

    async def _init_memory_subsystem(self) -> None:
        """Initialise Phase 12: WorkspaceMemoryStore, ProjectCognitionEngine,
        TimelineRecorder, RelationshipGraph, and MemoryAugmentedContextAssembler.
        """
        from neuronvault.infrastructure.intelligence.workspace_memory_store import (
            WorkspaceMemoryStore,
        )
        from neuronvault.infrastructure.intelligence.project_cognition_engine import (
            ProjectCognitionEngine,
        )
        from neuronvault.infrastructure.intelligence.timeline_recorder import (
            TimelineRecorder,
        )
        from neuronvault.infrastructure.intelligence.relationship_graph import (
            RelationshipGraph,
        )
        from neuronvault.infrastructure.intelligence.memory_augmented_context import (
            MemoryAugmentedContextAssembler,
        )

        self._memory_store = WorkspaceMemoryStore()
        self._cognition_engine = ProjectCognitionEngine()
        self._timeline_recorder = TimelineRecorder(event_bus=self._event_bus)
        self._relationship_graph = RelationshipGraph()
        self._memory_context = MemoryAugmentedContextAssembler(
            memory_store=self._memory_store,
            relationship_graph=self._relationship_graph,
        )
        logger.info("container.memory_subsystem_ready")

    def _init_agent_subsystem(self) -> None:
        """Initialise Phase 13: Semi-Autonomous Workspace Agent Layer.

        Wires all agent singletons. Called synchronously from
        _init_cognition_scheduler after memory subsystem is ready.
        """
        from neuronvault.ai.tools.registry import ToolRegistry
        from neuronvault.ai.planning.goal_parser import GoalParser
        from neuronvault.ai.planning.agent_planner import AgentPlanner
        from neuronvault.ai.runtime.agent_session_store import AgentSessionStore
        from neuronvault.ai.safety.guard import AgentSafetyGuard
        from neuronvault.ai.runtime.agent_executor import AgentExecutor
        from neuronvault.ai.agents.workspace_agent import WorkspaceAgent

        # Tool registry: register all default tools
        self._tool_registry = ToolRegistry()
        self._tool_registry.register_defaults()

        # Deterministic planners (no LLM needed)
        self._goal_parser = GoalParser()
        self._agent_planner = AgentPlanner(llm=self._llm_provider)

        # Persistence
        self._agent_session_store = AgentSessionStore()

        # Safety guard wraps the tool registry
        self._safety_guard = AgentSafetyGuard(tool_registry=self._tool_registry)

        # Executor coordinates tool calls
        self._agent_executor = AgentExecutor(
            tool_registry=self._tool_registry,
            safety_guard=self._safety_guard,
            session_store=self._agent_session_store,
            event_bus=self._event_bus,
        )

        # Top-level agent facade
        self._workspace_agent = WorkspaceAgent(
            goal_parser=self._goal_parser,
            planner=self._agent_planner,
            session_store=self._agent_session_store,
            executor=self._agent_executor,
            safety_guard=self._safety_guard,
            memory_store=self._memory_store,
        )
        logger.info("container.agent_subsystem_ready")

        # Phase 15: Initialise scheduler subsystem after agent is ready
        self._init_scheduler_subsystem()


    def _init_scheduler_subsystem(self) -> None:
        """Initialise Phase 15: Long-Running Agent Runtime.

        Creates AgentJobStore, MonitoringEngine, ProactiveEngine, and
        AgentScheduler. The scheduler is started in container.init() after
        _init_cognition_scheduler completes.

        AgentScheduler.start() must be awaited separately (called from init).
        """
        from neuronvault.infrastructure.scheduler.job_store import AgentJobStore
        from neuronvault.infrastructure.scheduler.monitoring_engine import MonitoringEngine
        from neuronvault.infrastructure.scheduler.proactive_engine import ProactiveEngine
        from neuronvault.infrastructure.scheduler.agent_scheduler import AgentScheduler

        # Extract the raw filesystem path from the SQLite connection URL.
        # URL format: sqlite+aiosqlite:///./data/neuronvault.db
        #          or sqlite+aiosqlite:///C:/absolute/path/to/test.db
        db_url = self._settings.database.url
        # Strip the driver prefix (e.g. "sqlite+aiosqlite:///")
        if ":///" in db_url:
            raw_path = db_url.split("///", 1)[1]
        else:
            raw_path = db_url
        from pathlib import Path
        db_path = str(Path(raw_path).resolve())

        self._agent_job_store = AgentJobStore(db_path=db_path)
        self._monitoring_engine = MonitoringEngine(
            job_store=self._agent_job_store,
            event_bus=self._event_bus,
            db_path=db_path,
        )
        self._proactive_engine = ProactiveEngine(
            job_store=self._agent_job_store,
            event_bus=self._event_bus,
            db_path=db_path,
        )
        self._agent_scheduler = AgentScheduler(
            job_store=self._agent_job_store,
            workspace_agent=self._workspace_agent,
            event_bus=self._event_bus,
            monitoring_engine=self._monitoring_engine,
            proactive_engine=self._proactive_engine,
            db_path=db_path,
        )
        logger.info("container.scheduler_subsystem_ready")

    @property
    def agent_job_store(self) -> "AgentJobStore":  # type: ignore[name-defined]
        if self._agent_job_store is None:
            raise RuntimeError("Container not initialised.")
        return self._agent_job_store

    @property
    def agent_scheduler(self) -> "AgentScheduler":  # type: ignore[name-defined]
        if self._agent_scheduler is None:
            raise RuntimeError("Container not initialised.")
        return self._agent_scheduler


# ── Provider factories (pure functions — no class state) ──────────────────────


def _build_embedding_provider(settings: Settings) -> IEmbeddingProvider:
    """Construct the configured IEmbeddingProvider implementation.

    This is the single place that maps config → concrete class.
    No provider-selection logic exists anywhere else in the codebase.

    Args:
        settings: Root application settings.

    Returns:
        A concrete IEmbeddingProvider instance.

    Raises:
        ImportError: If the required optional dependency is not installed.
        ValueError: If an unsupported provider is configured.
    """
    cfg = settings.embedding
    provider = cfg.provider

    if provider == EmbeddingProvider.MOCK:
        from neuronvault.infrastructure.ai_providers.embeddings.mock import (
            MockEmbeddingProvider,
        )
        return MockEmbeddingProvider(dimension=384)  # Match ST MiniLM dimensions

    if provider == EmbeddingProvider.SENTENCE_TRANSFORMERS:
        from neuronvault.infrastructure.ai_providers.embeddings.sentence_transformers import (
            SentenceTransformerEmbeddingProvider,
        )
        return SentenceTransformerEmbeddingProvider(
            model_name=cfg.model_name,
            device=cfg.device,
            batch_size=cfg.batch_size,
            cache_folder=str(cfg.cache_dir) if cfg.cache_dir else None,
        )

    if provider == EmbeddingProvider.OPENAI:
        # Phase 3 slot — clear message until implemented
        raise NotImplementedError(
            "OpenAI embedding provider is not yet implemented. "
            "Set EMBEDDING_PROVIDER=sentence_transformers for local embeddings."
        )

    raise ValueError(
        f"Unsupported embedding provider: {provider!r}. "
        f"Valid options: {[e.value for e in EmbeddingProvider]}"
    )


def _resolve_embedding_model_name(settings: Settings) -> str | None:
    """Return a human-readable model identifier, or None for mock."""
    if settings.embedding.provider == EmbeddingProvider.MOCK:
        return None
    return settings.embedding.model_name


def _build_vector_store(settings: Settings) -> IVectorStore:
    """Construct the configured IVectorStore implementation.

    This is the single place that maps config → concrete vector store class.

    Args:
        settings: Root application settings.

    Returns:
        A concrete IVectorStore instance.

    Raises:
        ImportError: If the required optional dependency is not installed.
        ValueError: If an unsupported backend is configured.
    """
    backend = settings.vector_store.backend

    if backend == VectorStoreBackend.MEMORY:
        from neuronvault.infrastructure.vector.memory import InMemoryVectorStore
        return InMemoryVectorStore()

    if backend == VectorStoreBackend.CHROMADB:
        from neuronvault.infrastructure.vector.chroma import ChromaVectorStore
        return ChromaVectorStore(persist_path=settings.vector_store.persist_path)

    if backend == VectorStoreBackend.QDRANT:
        # Phase 3 slot
        raise NotImplementedError(
            "Qdrant vector store is not yet implemented. "
            "Set VECTOR_STORE_BACKEND=chromadb for persistent local storage "
            "or VECTOR_STORE_BACKEND=memory for ephemeral in-process storage."
        )

    raise ValueError(
        f"Unsupported vector store backend: {backend!r}. "
        f"Valid options: {[b.value for b in VectorStoreBackend]}"
    )


# ── Migration helper ──────────────────────────────────────────────────────────


async def _apply_migrations(settings: Settings) -> None:
    """Apply Alembic migrations at startup.

    Strategy:
    - Development: upgrade to head automatically using Alembic's native async
      engine pattern (EnvironmentContext + run_sync via NullPool engine).
    - Staging / Production: validate schema is at head; fail fast if not.

    A SEPARATE NullPool engine is used — never the app's session pool —
    to avoid SQLite WAL write-lock contention.
    """
    from pathlib import Path

    # Locate alembic.ini — parents[3] from container.py is the project root
    candidates = [
        Path("alembic.ini"),
        Path(__file__).parents[3] / "alembic.ini",
        Path(__file__).parents[4] / "alembic.ini",
    ]
    alembic_cfg_path = next((p for p in candidates if p.exists()), None)

    if alembic_cfg_path is None:
        if settings.is_development:
            logger.warning(
                "container.migrations_skipped",
                reason="alembic.ini not found — schema may be stale",
            )
            return
        raise RuntimeError(
            "alembic.ini not found. Cannot validate schema currency. "
            "Ensure alembic.ini is present at the project root."
        )

    from alembic.config import Config as AlembicConfig
    from alembic.script import ScriptDirectory
    from sqlalchemy import pool
    from sqlalchemy.ext.asyncio import create_async_engine

    cfg = AlembicConfig(str(alembic_cfg_path))
    cfg.set_main_option(
        "script_location",
        str(alembic_cfg_path.parent / "alembic"),
    )

    script = ScriptDirectory.from_config(cfg)
    expected_heads = set(script.get_heads())

    # Separate NullPool engine — avoids lock contention with app pool
    migration_engine = create_async_engine(
        settings.database.url,
        poolclass=pool.NullPool,
    )

    try:
        from alembic import command
        import asyncio
        loop = asyncio.get_running_loop()

        if settings.is_development:
            await loop.run_in_executor(None, lambda: command.upgrade(cfg, "head"))
            logger.info("container.migrations_applied", target="head")
        else:
            def _validate_sync(sync_conn) -> None:  # type: ignore[no-untyped-def]
                from alembic.runtime.migration import MigrationContext
                ctx = MigrationContext.configure(sync_conn)
                current_heads = set(ctx.get_current_heads())
                if current_heads != expected_heads:
                    raise RuntimeError(
                        f"Database schema is not up to date. "
                        f"Current: {current_heads}. Expected: {expected_heads}. "
                        f"Run 'alembic upgrade head' before starting."
                    )

            async with migration_engine.connect() as conn:
                await conn.run_sync(_validate_sync)

            logger.info(
                "container.migrations_validated",
                env=settings.app_env.value,
            )
    finally:
        await migration_engine.dispose()


# ── Module-level singleton ────────────────────────────────────────────────────
# Created once at import time; initialised in FastAPI lifespan.
_container: Container = Container()


def get_container() -> Container:
    """Return the application container singleton."""
    return _container

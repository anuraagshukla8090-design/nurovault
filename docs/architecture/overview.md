# NeuronVault — Architecture Overview

> Last updated: 2026-05-26 | Phase 10 complete

---

## 1. Design Philosophy

NeuronVault is built on three principles:

1. **Domain isolation** — the core business logic (models, rules, events) has zero dependency on any infrastructure concern (database, HTTP, ML libraries).
2. **Provider-pluggability** — every external capability (database, embedding model, vector store) is accessed through a domain Protocol and selected at runtime via configuration. Swapping ChromaDB for Qdrant requires a one-line config change.
3. **Async-first** — the entire stack is non-blocking. Every I/O path — database, file I/O, ML inference — uses async primitives or `run_in_executor` for blocking calls.

---

## 2. Layer Architecture

```
┌──────────────────────────────────────────────────────────┐
│                   Interface Layer                         │
│  FastAPI v0.115 · WebSocket · Pydantic v2 schemas        │
│  /api/v1/* routes · /ws/events                           │
│  Chat: POST /chat · GET /chat/history                    │
├──────────────────────────────────────────────────────────┤
│                  Application Layer                        │
│  Use Cases (thin orchestrators) · DTOs                   │
│  WorkspaceSearchUseCase → RetrievalOrchestrator          │
│  AnalyzeFileIntelligenceUseCase → IntelligenceOrchestrator│
│  WorkspaceChatUseCase → ConversationalRetrievalEngine    │
├──────────────────────────────────────────────────────────┤
│                    Domain Layer                           │
│  Models · Value Objects · Events · Interfaces            │
│  Zero import of any infrastructure library               │
├──────────────────────────────────────────────────────────┤
│                 Infrastructure Layer                      │
│  SQLAlchemy 2.0 · aiosqlite · FTS5                       │
│  SentenceTransformers · ChromaDB                         │
│  Retrieval Providers · RRF Scorer · QueryAnalyzer        │
│  Intelligence: ContextAssembler · NamingAnalyzer         │
│                RenameSuggestionEngine · Orchestrator     │
│  Chat: IntentParser · ConversationalRetrievalEngine      │
│         ChatSessionStore (SQLite write-through)          │
│  IndexingWorker · SemanticWorker · EventBus              │
└──────────────────────────────────────────────────────────┘
```

---

## 3. Domain Layer

### Models
- `Workspace` — root aggregate, owns files, watch config, index stats
- `FileNode` — represents a file/directory, tracks indexing + embedding lifecycle
- `DocumentChunk` — a chunk of file text with metadata (index, start_char_index)
- `SearchHit` — a raw retrieval result from a single source
- `RankedHit` — a fused, ranked result with per-source score/rank metadata
- `RetrievalQuery` — a fully-specified retrieval request (mode, workspace, pagination)
- `RetrievalResult` — result with hits, diagnostics, has_more
- `Task` — background task with state machine (pending → running → complete/failed)
- `SemanticNeighbor` — a file in the vector neighborhood with similarity + retrieval source ← **new**
- `NamingConvention` — detected naming style, confidence, examples, scope ← **new**
- `DuplicateSignal` — near/exact duplicate detected via cosine threshold ← **new**
- `FileIntelligenceContext` — assembled workspace context for one file ← **new**
- `RenameScoreBreakdown` — explainable confidence decomposition ← **new**
- `RenameSuggestion` — ranked rename candidate with full breakdown ← **new**
- `FileIntelligenceResult` — context + suggestions + timing ← **new**
- `WorkspaceConventionSummary` — workspace-level naming summary ← **new**

### Interfaces (Protocols)
All defined as `typing.Protocol` — no coupling to concrete implementations:

- `IFileNodeRepository` — CRUD + `get_file_info_batch`
- `IWorkspaceRepository` — CRUD + aggregate queries
- `ISearchRepository` — `save_chunks`, `delete_chunks_for_file`, `search_keyword`, `get_chunks_for_file`
- `IEmbeddingProvider` — `embed_documents`, `embed_query`
- `IVectorStore` — `upsert`, `search_semantic`, `delete_for_file`, `chunk_count`
- `IChunker` — `split_text`
- `ISearchScorer` — `fuse`
- `IRetrievalProvider` — `retrieve`, `is_available`
- `IQueryAnalyzer` — `analyze`
- `IRankingStage` — `rank`
- `IContextAssembler` — `assemble` ← **new**
- `IIntelligenceSignalProvider` — `signal_type`, `analyze` ← **new** (Phase 4b LLM hook)
- `IRenameEngine` — `suggest` ← **new**
- `INamingAnalyzer` — `detect_style`, `analyze_names`, `apply_style` ← **new**

---

## 4. Retrieval Architecture (Phase 3b)

```
API Route
   └─ WorkspaceSearchUseCase          (thin: build query, map DTO)
        └─ RetrievalOrchestrator
             │
             ├─ QueryAnalyzer          → QueryCharacteristics
             │    - token_count
             │    - is_question
             │    - is_phrase_query
             │    - has_boolean_ops
             │    - suggested_mode (KEYWORD | HYBRID)
             │
             ├─ Mode Resolution:
             │    AUTO → use suggested_mode + is_available()
             │    SEMANTIC/HYBRID → fallback to KEYWORD if not embedded
             │
             └─ Dispatch:
                  KEYWORD  → KeywordRetrievalProvider
                             └─ ISearchRepository.search_keyword()
                  SEMANTIC → SemanticRetrievalProvider
                             ├─ IEmbeddingProvider.embed_query()
                             ├─ IVectorStore.search_semantic()
                             └─ IFileNodeRepository.get_file_info_batch()
                  HYBRID   → HybridRetrievalProvider
                             ├─ asyncio.gather(keyword, semantic)
                             └─ RetrievalPipeline
                                  └─ RRFScorer(k=60, adaptive weights)
```

### Adaptive Weight Strategy

| Query Characteristic | Keyword Weight | Semantic Weight |
|---|---|---|
| Short (<3 tokens) or phrase or boolean | 0.7 | 0.3 |
| Question (starts with who/what/how…) | 0.3 | 0.7 |
| Long (≥5 tokens) | 0.4 | 0.6 |
| Default | 0.5 | 0.5 |

---

## 5. Intelligence Architecture (Phase 4a)

```
API Route
   └─ AnalyzeFileIntelligenceUseCase   (validate workspace + file, map DTO)
        └─ IntelligenceOrchestrator
             │
             ├─ ContextAssembler        → FileIntelligenceContext
             │    │
             │    ├─ embed(name_stem)   → IVectorStore.search_semantic()
             │    │                       (file name as semantic anchor)
             │    ├─ ISearchRepository.search_keyword(name_stem)
             │    │                       (lexical neighbors via FTS5)
             │    ├─ asyncio.gather(semantic_task, fts_task,
             │    │                 chunks_task, workspace_names_task)
             │    ├─ IFileNodeRepository.get_file_info_batch()
             │    │                       (enrich neighbors)
             │    └─ NamingConventionAnalyzer
             │         └─ analyze_workspace_conventions()
             │
             ├─ IIntelligenceSignalProvider list   (Phase 4b LLM hook)
             │    └─ (empty in Phase 4a)
             │
             └─ RenameSuggestionEngine  → list[RenameSuggestion]
                  ├─ Convention candidates:
                  │    apply dominant_style to current stem
                  ├─ Neighbor candidates:
                  │    common token patterns across semantic neighbors
                  └─ Content candidates:
                       noun phrases from representative file chunks
                  
                  confidence = 0.30×convention + 0.40×neighbor + 0.30×content
```

### Context Quality Score

| State | Score |
|---|---|
| Embedded + 5+ strong neighbors (cosine > 0.7) | ~1.0 |
| Embedded + some neighbors | ~0.8 |
| Indexed (FTS only) + lexical neighbors | ~0.6 |
| Registered, not yet indexed | ~0.3 |

### Naming Style Detection

| Style | Example | Regex |
|---|---|---|
| `snake_case` | `auth_service` | `^[a-z][a-z0-9]*(_[a-z0-9]+)+$` |
| `camelCase` | `authService` | `^[a-z][a-z0-9]*([A-Z][a-z0-9]*)+$` |
| `PascalCase` | `AuthService` | `^[A-Z][a-z0-9]*([A-Z][a-z0-9]*)+$` |
| `kebab-case` | `auth-service` | `^[a-z][a-z0-9]*(-[a-z0-9]+)+$` |
| `SCREAMING_SNAKE` | `AUTH_SERVICE` | `^[A-Z][A-Z0-9]*(_[A-Z0-9]+)+$` |
| `dot.notation` | `auth.service` | `^[a-z][a-z0-9]*(\.[a-z0-9]+)+$` |

---

## 6. Event System

```
EventBus (in-process pub/sub, asyncio)
│
├─ file.discovered  → IndexingWorker.handle
├─ file.indexed     → SemanticWorker.handle
├─ file.embedded    → (Phase 4b: summarization, LLM tagging agents)
├─ workspace.*      → WebSocket broadcast
└─ task.*           → WebSocket broadcast
```

The `EventBus` is a singleton held by the `Container`. Handlers register via `bus.subscribe(event_type, handler)`. All handlers are async coroutines.

---

## 7. Data Flow — Search Request (hybrid mode)

```
1. GET /api/v1/workspaces/{id}/search?q=how+does+it+work&mode=auto
2. FastAPI route → WorkspaceSearchUseCase.execute()
3. Build RetrievalQuery(mode=AUTO, text="how does it work")
4. RetrievalOrchestrator.retrieve(query)
5. QueryAnalyzer.analyze("how does it work")
   → is_question=True, token_count=4, suggested_mode=HYBRID
6. sem_available = SemanticProvider.is_available(ws_id)  [counts embedded files]
7. AUTO + HYBRID suggested + sem_available=True → effective_mode=HYBRID
8. HybridRetrievalProvider.retrieve(query)
   ├─ asyncio.gather(
   │    KeywordProvider.retrieve()  → search_keyword("how does it work")
   │    SemanticProvider.retrieve() → embed → ANN search → enrich
   │  )
   └─ RRFScorer(k=60, kw=0.3, sem=0.7).rank(kw_hits, sem_hits, limit=21)
9. Trim to limit=20, detect has_more, assign offset-aware ranks
10. Build RetrievalDiagnostics
11. WorkspaceSearchUseCase maps → SearchResultDTO
12. Route maps → SearchResponseSchema
13. JSON response with items + diagnostics
```

---

## 8. Data Flow — Intelligence Request

```
1. POST /api/v1/workspaces/{id}/intelligence/analyze
   Body: {"file_id": "<uuid>", "max_suggestions": 5}
2. FastAPI route → AnalyzeFileIntelligenceUseCase.execute()
3. Validate workspace + file_id
4. IntelligenceOrchestrator.analyze(file_id, workspace_id)
5. ContextAssembler.assemble(file_id, workspace_id)
   a. Load FileNode metadata
   b. asyncio.gather(
        embed(name_stem) → ANN search → raw semantic neighbors,
        search_keyword(name_stem) → FTS neighbors (score=0.5 normalised),
        get_chunks_for_file(file_id) → representative content,
        list_by_workspace(ws_id) → all file name stems
      )
   c. get_file_info_batch(all_neighbor_ids)
   d. Build SemanticNeighbor list (cosine scores clamped to [0,1])
   e. Classify DuplicateSignals (cosine ≥ 0.95 or ≥ 0.85)
   f. analyze_workspace_conventions(all_stems, category_stems)
   g. Compute context_quality_score
6. RenameSuggestionEngine.suggest(context)
   → convention + neighbor + content candidates
   → deduplicate, filter by min_confidence, sort desc
7. Map domain → DTO → Pydantic schema
8. JSON response: {context, rename_suggestions, analysis_time_ms}
```

---

## 9. Data Flow — Chat Request

```
1. POST /api/v1/workspaces/{id}/chat
   Body: {"message": "find auth related files", "session_id": "<opt>"}
2. FastAPI route → WorkspaceChatUseCase.execute()
3. ChatSessionStore.get_or_create_session(session_id, workspace_id)
4. IntentParser.parse("find auth related files")
   → ParsedIntent(intent_type=SEARCH, query="auth related files", confidence=0.80)
5. ConversationalRetrievalEngine.process(intent, workspace_id)
   └─ SEARCH path:
      a. Build RetrievalQuery(text="auth related files", mode=AUTO, workspace_id=...)
      b. RetrievalOrchestrator.retrieve(query)
      c. Map RankedHit list → list[ChatFileResult]
      d. Build response message: "Found N files matching ..."
6. Persist turn to ChatSessionStore (SQLite write-through + LRU cache)
7. Build ChatResponse:
   {session_id, turn_id, message, result_type="search_results",
    files=[...], action_preview=null, intent={...}, retrieval_diagnostics={...}}
8. JSON response

--- Action preview path (e.g. "show duplicates") ---

5b. DUPLICATES path:
    a. Call organization duplicate detection pipeline
    b. Map results → ChatActionPreview
    c. Build WorkflowHint{api="organization", action="analyze", ...}
    d. Engine does NOT modify any file
7b. ChatResponse{result_type="action_preview", action_preview={...}, files=[]}
8b. Frontend shows ActionPreviewCard
    → [Confirm] → frontend calls POST /workspaces/{id}/organization/analyze
    → [Dismiss] → no side effects
```

---

## 10. Dependency Rules


| From \ To | Domain | Application | Infrastructure | Interface |
|---|---|---|---|---|
| **Domain** | ✅ | ❌ | ❌ | ❌ |
| **Application** | ✅ | ✅ | ❌ | ❌ |
| **Infrastructure** | ✅ | ✅ | ✅ | ❌ |
| **Interface** | ✅ | ✅ | ✅ (via DI) | ✅ |

Infrastructure imports domain Protocols but never domain Use Cases.  
Interface (routes) import only Application Use Cases and Pydantic schemas.

---

## 11. Container Wiring

```python
# Application-scoped singletons (created once at startup)
container.event_bus
container.indexing_worker
container.semantic_worker
container.embedding_provider    # mock | sentence_transformers
container.vector_store          # memory | chromadb
container.chunker
container.chat_session_store    # ChatSessionStore (SQLite write-through + LRU)

# Request-scoped (per HTTP request, bound to a DB session)
container.workspace_search_use_case(session)
  → FileNodeRepository(session)
  → SearchRepository(session)
  → KeywordRetrievalProvider(search_repo)
  → SemanticRetrievalProvider(embedder, vector_store, file_repo)
  → HybridRetrievalProvider(kw, sem, pipeline)
  → RetrievalOrchestrator(kw, sem, hybrid, embedding_model_name)
  → WorkspaceSearchUseCase(orchestrator)

container.analyze_file_intelligence_use_case(session)
  → FileNodeRepository(session)
  → SearchRepository(session)
  → WorkspaceRepository(session)
  → NamingConventionAnalyzer()           # stateless, pure
  → ContextAssembler(file_repo, search_repo, vector_store, embedder, analyzer)
  → RenameSuggestionEngine(analyzer)
  → IntelligenceOrchestrator(assembler, engine, analyzer, file_repo)
  → AnalyzeFileIntelligenceUseCase(orchestrator, workspace_repo)

container.chat_use_case(session)         # ← Phase 10
  → RetrievalOrchestrator(...)           # full retrieval stack
  → AnalysisPipeline(...)               # organization pipeline
  → IntelligenceOrchestrator(...)
  → NamingAnalyzer()
  → WorkspaceRepository(session)
  → FileRepository(session)
  → ConversationalRetrievalEngine(orchestrator, pipeline, intelligence, naming, ws_repo, file_repo)
  → WorkspaceChatUseCase(engine, chat_session_store)

container.get_chat_history_use_case(session)  # ← Phase 10
  → GetChatHistoryUseCase(chat_session_store)
```

Provider selection is the **only** place in the codebase where concrete implementations are referenced — everything else uses interfaces.


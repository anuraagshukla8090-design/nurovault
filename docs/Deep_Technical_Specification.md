# NeuronVault — Deep Technical Specification

> **Document ID:** NV-TECH-SPEC-2026-05-24  
> **Status:** Living document — reflects codebase as of May 2026  
> **Test suite:** 506 passed, 0 failed  
> **Architecture stage:** Phase 4a complete — Contextual File Intelligence

---

## 1. Executive Summary

NeuronVault is a production-grade, AI-native workspace intelligence platform. It provides deep insights into large-scale file systems through real-time indexing, full-text search, semantic vector retrieval, and hybrid (RRF-fused) retrieval — all over a clean async REST/WebSocket API.

The system is built on **Clean Architecture** (Domain-Driven Design) principles with strict dependency rules: domain logic has zero knowledge of infrastructure. Every major capability is provider-pluggable via dependency injection — switching from mock embeddings to SentenceTransformers, or from an in-memory vector store to ChromaDB, requires only an environment variable change.

---

## 2. System Architecture

### 2.1 Layer Model

```
┌─────────────────────────────────────────────────────────────┐
│                     Interface Layer                          │
│   FastAPI routes · WebSocket · Pydantic schemas             │
├─────────────────────────────────────────────────────────────┤
│                    Application Layer                         │
│   Use cases · DTOs · orchestration logic                    │
├─────────────────────────────────────────────────────────────┤
│                      Domain Layer                           │
│   Models · Value Objects · Interfaces (Protocols/ABCs)      │
├─────────────────────────────────────────────────────────────┤
│                   Infrastructure Layer                       │
│   SQLAlchemy · FTS5 · Retrieval Providers · Vector Stores   │
│   AI Providers · File System Watcher · Background Workers   │
└─────────────────────────────────────────────────────────────┘
```

**Strict dependency rule:** each layer may only import from layers below it. Infrastructure never imports from Application. Domain never imports from Infrastructure. Violations are prevented by `dependency_rules.md` and enforced during code review.

### 2.2 Module Map

```
src/neuronvault/
├── core/
│   ├── config.py           # Pydantic-settings with EmbeddingSettings, VectorStoreSettings
│   ├── container.py        # DI Container — app-scoped singleton service registry
│   ├── constants.py
│   ├── exceptions.py       # Typed domain exceptions (NotFoundError, ConflictError…)
│   └── logging.py          # Structlog JSON logging
│
├── domain/
│   ├── models/
│   │   ├── file_node.py    # FileNode, FileTag, TagSource
│   │   ├── workspace.py    # Workspace, WorkspaceStatus
│   │   ├── document.py     # DocumentChunk, SearchHit
│   │   ├── retrieval.py    # RetrievalMode, RetrievalQuery, RankedHit,
│   │   │                   # RetrievalResult, RetrievalDiagnostics
│   │   ├── intelligence.py # NamingStyle, NamingConvention, SemanticNeighbor, FileIntelligenceContext, RenameSuggestion, FileIntelligenceResult  ← NEW (Phase 4a)
│   │   └── task.py         # Task, TaskState, TaskKind, TaskPriority
│   ├── interfaces/
│   │   ├── file_node_repository.py  # IFileNodeRepository (+ get_file_info_batch)
│   │   ├── workspace_repository.py  # IWorkspaceRepository
│   │   ├── search.py                # IChunker, IEmbeddingProvider,
│   │   │                            # ISearchRepository, IVectorStore, ISearchScorer
│   │   └── retrieval.py             # IRetrievalProvider, IQueryAnalyzer,
│   │                                # IRankingStage  ← NEW
│   ├── events/
│   │   ├── file_events.py  # FileDiscovered, FileIndexed, FileEmbedded…
│   │   └── system_events.py
│   └── value_objects/
│       ├── identifiers.py  # FileId, WorkspaceId (typed UUID wrappers)
│       ├── file_path.py
│       └── file_type.py    # FileCategory, FileExtension
│
├── application/
│   ├── use_cases/
│   │   ├── workspace_use_cases.py
│   │   ├── file_node_use_cases.py
│   │   ├── search_use_cases.py          # WorkspaceSearchUseCase (→ orchestrator)
│   │   │                                # GetWorkspaceSearchStatusUseCase
│   │   ├── semantic_indexing_use_cases.py  # IndexChunksUseCase
│   │   └── intelligence_use_cases.py    # AnalyzeFileIntelligenceUseCase, GetWorkspaceConventionsUseCase  ← NEW (Phase 4a)
│   └── dto/
│       ├── workspace.py
│       ├── file_node.py
│       ├── search.py       # SearchResultItemDTO, RetrievalDiagnosticsDTO,
│       │                   # SearchResultDTO, WorkspaceSearchStatusDTO
│       └── intelligence.py # FileIntelligenceDTO, WorkspaceConventionsDTO  ← NEW (Phase 4a)
│
├── infrastructure/
│   ├── database/
│   │   ├── engine.py       # AsyncEngine, Base, get_db_session
│   │   ├── models.py       # ORM: WorkspaceModel, FileNodeModel, DocumentChunkModel…
│   │   └── repositories/
│   │       ├── workspace.py
│   │       ├── file_node.py      # + get_file_info_batch (batch SELECT IN)
│   │       └── search_repository.py  # FTS5 + sanitisation
│   ├── indexing/
│   │   ├── chunkers.py           # RuleBasedChunker (paragraph split + overlap)
│   │   ├── worker.py             # IndexingWorker (bounded concurrency)
│   │   └── semantic_worker.py    # SemanticWorker (embedding pipeline)
│   ├── parsers/
│   │   ├── registry.py
│   │   ├── text.py / markdown.py / pdf.py / binary.py
│   ├── filesystem/
│   │   └── watcher.py            # WatcherService (watchdog integration)
│   ├── ai_providers/
│   │   └── embeddings/
│   │       ├── mock.py                 # MockEmbeddingProvider (tests/dev)
│   │       └── sentence_transformers.py # SentenceTransformerEmbeddingProvider
│   ├── vector/
│   │   ├── memory.py             # InMemoryVectorStore (default / tests)
│   │   └── chroma.py             # ChromaVectorStore (persistent)
│   └── retrieval/                # ← NEW: entire retrieval orchestration layer
│       ├── orchestrator.py       # RetrievalOrchestrator (mode resolution + dispatch)
│       ├── query/
│       │   └── analyzer.py       # QueryAnalyzer (linguistic analysis)
│       ├── ranking/
│       │   ├── rrf.py            # RRFScorer (Reciprocal Rank Fusion)
│       │   └── pipeline.py       # RetrievalPipeline (chainable stages)
│       └── providers/
│           ├── keyword.py        # KeywordRetrievalProvider
│           ├── semantic.py       # SemanticRetrievalProvider
│           └── hybrid.py         # HybridRetrievalProvider
│
├── api/
│   ├── v1/
│   │   ├── workspaces.py
│   │   ├── file_nodes.py
│   │   ├── search.py       # GET /search?mode=auto|keyword|semantic|hybrid
│   │   │                   # GET /search/status
│   │   ├── tasks.py
│   │   └── system.py
│   ├── websocket.py        # /ws/events real-time stream
│   └── middleware.py
│
├── events/
│   └── bus.py              # EventBus (pub/sub, async handlers)
│
└── schemas/api/            # Pydantic request/response schemas
    ├── workspace.py
    ├── file_node.py
    └── search.py           # SearchResponseSchema + RetrievalDiagnosticsSchema
```

---

## 3. Data Persistence Layer

### 3.1 Primary Store: SQLite + SQLAlchemy 2.0

SQLite is used for development and single-node deployments. The async engine uses **aiosqlite** with WAL mode for concurrent reads. A **NullPool** is used for migration operations to prevent lock contention.

**ORM Models:**

| Table | Key Columns | Notes |
|---|---|---|
| `workspaces` | `id`, `name`, `root_path`, `status`, `watch_config`, `total_files` | JSON watch config |
| `file_nodes` | `id`, `workspace_id`, `path`, `content_hash`, `is_indexed`, `is_embedded` | `is_embedded` added for semantic tracking |
| `file_tags` | `file_id`, `value`, `source` | `source`: user / ai / auto |
| `document_chunks` | `id`, `file_id`, `text`, `chunk_index`, `metadata_json` | `metadata_json` carries `start_char_index` |
| `tasks` | `id`, `workspace_id`, `kind`, `state`, `payload`, `progress` | Task state machine |
| `audit_log` | `id`, `action`, `entity_id`, `undo_data` | Full undo support |

### 3.2 Full-Text Search (FTS5)

- Virtual table `document_chunks_fts` with **Porter stemmer** tokenizer
- Three sync triggers: `trg_document_chunks_ai/au/ad` keep FTS index always consistent
- BM25 ranking via `fts.rank` (negated for ascending relevance sort)
- **FTS5 query sanitisation** (`_sanitise_fts5_query`) strips `?!.,*^~()[]` to safely handle natural-language question queries without syntax errors

### 3.3 Alembic Migrations

Managed via Alembic. In `development` env, `upgrade head` is applied automatically at startup. In staging/production, schema currency is validated and the app refuses to start if migrations are behind.

---

## 4. Indexing Pipeline

### 4.1 Text Indexing (FTS5)

```
File registered (API)
  └─ file.discovered emitted
       └─ IndexingWorker (asyncio.Queue + Semaphore(4))
            └─ IndexFileUseCase:
                 1. Read file, compute SHA-256
                 2. Skip if content_hash unchanged (idempotent)
                 3. ParserRegistry → extract text + metadata
                 4. Save DocumentChunks → FTS5 triggers fire
                 5. Mark is_indexed=True, COMMIT DB
                 6. Emit file.indexed (after commit — race-free)
```

### 4.2 Semantic Indexing (Vector Embeddings)

```
file.indexed received
  └─ SemanticWorker (asyncio.Queue + Semaphore(4))
       └─ IndexChunksUseCase:
            1. Load FileNode (is_indexed=True guaranteed)
            2. Read text from disk (run_in_executor)
            3. delete_chunks_for_file() + vector_store.delete_for_file()
            4. RuleBasedChunker.split_text() → [DocumentChunk]
            5. IEmbeddingProvider.embed_documents() → [[float]]
            6. ISearchRepository.save_chunks() → FTS5
            7. IVectorStore.upsert(chunks, embeddings, workspace_id)
            8. Mark is_embedded=True, COMMIT DB
            9. Emit file.embedded
```

### 4.3 RuleBasedChunker

- Paragraph-boundary splitting via `re.split(r"\n\s*\n", text)` — **was broken with escaped regex before fix**
- Hard-split oversized paragraphs with stride `chunk_size - chunk_overlap`
- Overlap carry-forward: last `chunk_overlap` chars of previous chunk prepend to next
- `start_char_index` in every chunk's metadata for future UI highlighting
- Configurable: `chunk_size=1000`, `chunk_overlap=200` (constructor args)

---

## 5. Retrieval Architecture (Hybrid Search)

This is the most recent major addition. All retrieval logic is isolated behind the `RetrievalOrchestrator` — routes and use cases contain zero retrieval algorithm logic.

### 5.1 Provider Stack

```
WorkspaceSearchUseCase
    └─ RetrievalOrchestrator
         ├─ QueryAnalyzer          (linguistic analysis, mode suggestion)
         ├─ KeywordRetrievalProvider   (wraps FTS5 ISearchRepository)
         ├─ SemanticRetrievalProvider  (wraps IVectorStore + IEmbeddingProvider)
         └─ HybridRetrievalProvider   (asyncio.gather + RetrievalPipeline)
              └─ RRFScorer (k=60, adaptive weights)
```

### 5.2 Retrieval Modes

| Mode | Behaviour |
|---|---|
| `keyword` | FTS5 BM25 search only |
| `semantic` | Vector ANN search only (falls back to keyword if no embeddings) |
| `hybrid` | Parallel FTS + ANN, fused via RRF (falls back to keyword if no embeddings) |
| `auto` | QueryAnalyzer selects: short/phrase/boolean → keyword; question/long → hybrid |

### 5.3 Reciprocal Rank Fusion (RRF)

Standard algorithm from Cormack et al. (2009):

```
RRF_score(d) = Σ w_L / (k + rank(d, L))
```

- Default `k=60` (original paper recommendation)
- **Adaptive weights** based on query characteristics:
  - Short queries (<3 tokens): `kw=0.7, sem=0.3`
  - Questions: `kw=0.3, sem=0.7`
  - Long queries (≥5 tokens): `kw=0.4, sem=0.6`
  - Default: `kw=0.5, sem=0.5`

### 5.4 QueryAnalyzer

Stateless linguistic analysis:
- Token count
- Phrase detection (quoted strings: `"..."`)
- Boolean operator detection (`AND`, `OR`, `NOT` — case-insensitive)
- Question detection (starts with interrogative word, ≥2 tokens)
- Special character detection (`*`, `?`, `^`, `~`)
- Mode suggestion based on above characteristics

### 5.5 RetrievalDiagnostics

Every search response includes a `diagnostics` object:

```json
{
  "effective_mode": "hybrid",
  "semantic_available": true,
  "keyword_hits_fetched": 20,
  "semantic_hits_fetched": 20,
  "unique_chunks_after_fusion": 25,
  "rrf_k": 60,
  "rrf_keyword_weight": 0.5,
  "rrf_semantic_weight": 0.5,
  "embedding_model": "all-MiniLM-L6-v2",
  "query_token_count": 7,
  "query_is_question": true,
  "query_suggested_mode": "hybrid"
}
```

---

## 6. Embedding & Vector Store Providers

### 6.1 Embedding Providers

| Provider | Config | Notes |
|---|---|---|
| `mock` | `EMBEDDING_PROVIDER=mock` | Deterministic hash vectors, no ML dep. Default. |
| `sentence_transformers` | `EMBEDDING_PROVIDER=sentence_transformers` | Lazy load, `run_in_executor`, configurable model/device |
| `openai` | Phase 4 slot | Not yet implemented |

Configuration:
```
EMBEDDING_PROVIDER=mock
EMBEDDING_MODEL_NAME=all-MiniLM-L6-v2
EMBEDDING_BATCH_SIZE=32
EMBEDDING_DEVICE=cpu        # cpu | cuda | mps
EMBEDDING_CACHE_DIR=./data/model_cache
```

### 6.2 Vector Store Backends

| Backend | Config | Notes |
|---|---|---|
| `memory` | `VECTOR_STORE_BACKEND=memory` | Ephemeral, in-process. Default. |
| `chromadb` | `VECTOR_STORE_BACKEND=chromadb` | Persistent, per-workspace collections (`ws_{uuid_hex}`) |
| `qdrant` | Phase 4 slot | Not yet implemented |

Configuration:
```
VECTOR_STORE_BACKEND=memory
VECTOR_STORE_BACKEND=chromadb    # switch for production
VECTOR_STORE_PERSIST_PATH=./data/vectorstore
```

All vector I/O is async-safe via `run_in_executor` — the event loop is never blocked.

---

## 7. API Specification

### 7.1 Workspace Endpoints

| Method | Path | Description |
|---|---|---|
| `POST` | `/api/v1/workspaces` | Create workspace |
| `GET` | `/api/v1/workspaces` | List workspaces (paginated) |
| `GET` | `/api/v1/workspaces/{id}` | Get workspace by ID |
| `PATCH` | `/api/v1/workspaces/{id}` | Update workspace |
| `DELETE` | `/api/v1/workspaces/{id}` | Soft-delete workspace |

### 7.2 File Node Endpoints

| Method | Path | Description |
|---|---|---|
| `POST` | `/api/v1/workspaces/{id}/files` | Register file |
| `GET` | `/api/v1/workspaces/{id}/files` | List files (paginated) |
| `GET` | `/api/v1/workspaces/{id}/files/{file_id}` | Get file by ID |
| `PATCH` | `/api/v1/workspaces/{id}/files/{file_id}` | Update file metadata |
| `DELETE` | `/api/v1/workspaces/{id}/files/{file_id}` | Soft-delete file |

### 7.3 Search Endpoints

| Method | Path | Query Params | Description |
|---|---|---|---|
| `GET` | `/api/v1/workspaces/{id}/search` | `q`, `limit`, `offset`, `mode` | Search workspace |
| `GET` | `/api/v1/workspaces/{id}/search/status` | — | Indexing/embedding readiness |

**Search response includes:**
- `items[]` — ranked hits with `chunk_id`, `file_id`, `text`, `score`, `rank`, `retrieval_source`, `keyword_score`, `semantic_score`, `keyword_rank`, `semantic_rank`
- `diagnostics` — full retrieval execution trace
- `semantic_ready` — boolean availability flag
- `retrieval_mode` — effective mode used

### 7.4 WebSocket

`GET /ws/events` — real-time event stream. Supports topic-filtered subscriptions and unsubscriptions.

Events broadcast: `file.discovered`, `file.indexed`, `file.embedded`, `workspace.*`, `task.*`, `system.*`

### 7.5 Contextual Intelligence Endpoints

| Method | Path | Description |
|---|---|---|
| `POST` | `/api/v1/workspaces/{workspace_id}/intelligence/analyze` | Analyze file context & get rename suggestions |
| `GET` | `/api/v1/workspaces/{workspace_id}/intelligence/conventions` | Get workspace-wide naming conventions |

**Analyze response includes:**
- `context` — assembled file intelligence context containing semantic neighbors, naming conventions, and duplicate signals.
- `rename_suggestions[]` — ordered, scored rename candidates with confidence scores and detailed `score_breakdown`.
- `analysis_time_ms` — execution duration of the analysis pipeline.

---

## 8. Configuration Reference

All settings are driven by Pydantic-settings. Override via environment variables or `.env` file.

```bash
# App
APP_ENV=development          # development | staging | production
APP_LOG_LEVEL=INFO
SECRET_KEY=changeme

# Database
DATABASE_URL=sqlite+aiosqlite:///./data/neuronvault.db
DATABASE_POOL_SIZE=10
DATABASE_MAX_OVERFLOW=10

# Filesystem
FS_SAFE_MODE=true
FS_MAX_FILE_SIZE_MB=500

# Embedding Provider
EMBEDDING_PROVIDER=mock      # mock | sentence_transformers | openai (Phase 4)
EMBEDDING_MODEL_NAME=all-MiniLM-L6-v2
EMBEDDING_BATCH_SIZE=32
EMBEDDING_DEVICE=cpu

# Vector Store
VECTOR_STORE_BACKEND=memory  # memory | chromadb | qdrant (Phase 4)
VECTOR_STORE_PERSIST_PATH=./data/vectorstore

# Observability
METRICS_ENABLED=false
TRACING_ENABLED=false
```

---

## 9. Dependency Injection & Container

`Container` is a module-level singleton initialised during FastAPI's lifespan. It holds **application-scoped** (long-lived) services:

- `event_bus` — EventBus singleton
- `watcher_service` — WatcherService
- `indexing_worker` — IndexingWorker
- `semantic_worker` — SemanticWorker
- `embedding_provider` — IEmbeddingProvider (selected by config)
- `vector_store` — IVectorStore (selected by config)
- `chunker` — RuleBasedChunker

**Per-request** services are constructed in `workspace_search_use_case(session)`:
- `KeywordRetrievalProvider`
- `SemanticRetrievalProvider`
- `HybridRetrievalProvider`
- `RetrievalOrchestrator`
- `WorkspaceSearchUseCase`

Provider selection (`_build_embedding_provider`, `_build_vector_store`) is the **only place** where concrete implementations are chosen — routes and use cases only see interfaces.

---

## 10. Testing Strategy

### 10.1 Test Architecture

```
tests/
├── unit/
│   ├── test_file_node_domain.py
│   ├── test_workspace_domain.py
│   ├── test_parsers.py
│   ├── test_watcher.py
│   ├── test_rrf.py
│   ├── test_query_analyzer.py
│   ├── test_naming_analyzer.py                 ← 15 naming convention matching/applying tests
│   ├── test_rename_engine.py                    ← 12 scored rename suggestion tests
│   ├── test_rename_preview_engine.py
│   ├── test_rename_workflow_models.py
│   ├── test_safe_rename_executor.py
│   ├── test_semantic_grouper.py
│   ├── test_organization_models.py
│   ├── test_organization_recommendation_engine.py
│   ├── test_organization_scorer.py
│   ├── test_llm_providers.py
│   └── test_llm_refinement_injection.py
├── integration/
│   ├── test_workspace_api.py
│   ├── test_file_api.py
│   ├── test_search_api.py
│   ├── test_semantic_indexing.py
│   ├── test_hybrid_retrieval.py
│   ├── test_watcher_integration.py
│   ├── test_intelligence_api.py                 ← 16 context assembly and suggestions API tests
│   ├── test_rename_workflow_api.py
│   ├── test_organization_api.py
│   ├── test_cognition_scheduler.py
│   └── test_llm_fallback_integration.py
└── e2e/
    └── test_workspace_lifecycle.py             ← full workspace lifecycle verification
```

### 10.2 Test Infrastructure

- `pytest-asyncio` + `anyio` for async tests
- `httpx.AsyncClient` with `ASGITransport` — no live server
- Real SQLite with Alembic migrations applied at session start
- `conftest.py` forces `VECTOR_STORE_BACKEND=memory` + `EMBEDDING_PROVIDER=mock` — no optional ML deps needed to run tests

### 10.3 Current Counts

| Suite | Tests | Status |
|---|---|---|
| Unit | 362 | ✅ All passing |
| Integration | 133 | ✅ All passing |
| E2E | 11 | ✅ All passing |
| **Total** | **506** | ✅ **0 failed** |

---

## 11. Concurrency & Async Architecture

- **Entire stack is non-blocking** — FastAPI, SQLAlchemy 2.0 async, aiosqlite, all workers
- `IndexingWorker` and `SemanticWorker` use `asyncio.Queue` + `asyncio.Semaphore(4)` for bounded concurrency
- ML inference (SentenceTransformers) and vector store I/O (ChromaDB) are wrapped in `asyncio.to_thread` / `run_in_executor` to keep the event loop free
- Hybrid retrieval issues both FTS and ANN searches with `asyncio.gather` — wall-clock latency ≈ max(kw, sem) not sum
- Worker idle tracking (`asyncio.Event`) allows tests to drain queues deterministically

---

## 12. Error Handling

Typed domain exceptions propagate through a FastAPI exception handler (`api/middleware.py`):

| Exception | HTTP Status | Error Code |
|---|---|---|
| `NotFoundError` | 404 | `NOT_FOUND` |
| `ConflictError` | 409 | `CONFLICT` |
| `ValidationError` | 422 | `VALIDATION_ERROR` |
| `PermissionError` | 403 | `FORBIDDEN` |
| Unhandled | 500 | `INTERNAL_ERROR` |

All error responses include `correlation_id` (from `X-Correlation-ID` header or auto-generated) for distributed tracing.

---

## 13. Contextual File Intelligence Layer

Phase 4a implements the core logic to assemble intelligence contexts and generate rename suggestions.

### 13.1 Context Assembler Architecture (`ContextAssembler`)
The context assembler builds `FileIntelligenceContext` objects via parallel async query execution:
1. **Name Semantic Search:** The target file name stem is embedded and matched in the vector store to fetch semantically similar files.
2. **Name Lexical Search:** An FTS5 keyword query is executed against the name stem.
3. **Convention Inference:** All non-deleted files are sampled to calculate the dominant naming convention (`NamingStyle`) and its confidence.
4. **Duplicate / Conflict Detection:** Semantic neighbors with similarity scores >= 0.85 (near duplicates) and >= 0.95 (semantic duplicates) are catalogued.
5. **Quality Scoring:** Context richness is scored based on embedding status, neighbor count, and top similarities.

### 13.2 Rename Suggestion Engine (`RenameSuggestionEngine`)
Generates explainable rename candidates. It scores candidates using a deterministic weighted combination of:
* **Naming Convention (30% weight):** Conformity to the dominant style.
* **Neighborhood Alignment (40% weight):** Proportion of semantic neighbors sharing name tokens.
* **Content Presence (30% weight):** Token matches with noun phrases extracted from the file's own chunks.

---

*End of Technical Specification*  
*Last updated: 2026-05-24 — reflects 506-test green build*

# NeuronVault — Planning & Roadmap

> Last updated: 2026-05-23

---

## Phase History

### ✅ Phase 1 — Foundation
*Completed: May 2026*

- Clean Architecture skeleton (domain / application / infrastructure / interface layers)
- Dependency rules documented and enforced
- Core domain models: `Workspace`, `FileNode`, `DocumentChunk`, `Task`
- Value objects: `FileId`, `WorkspaceId`, `FileExtension`, `FileCategory`
- Domain events: `FileDiscovered`, `FileIndexed`
- DI Container (module-level singleton)
- Pydantic-settings configuration with environment variable overrides
- Structured logging (structlog, JSON output)
- Observability stubs (metrics, tracing)
- Alembic migrations setup

---

### ✅ Phase 2 — Core Platform
*Completed: May 2026*

- SQLite + SQLAlchemy 2.0 async repositories
- FTS5 virtual table with Porter stemmer, BM25 ranking
- Sync triggers for index consistency (INSERT/UPDATE/DELETE)
- Workspace CRUD API (FastAPI + Pydantic v2)
- File Node CRUD API
- EventBus (in-process pub/sub)
- `IndexingWorker` — bounded concurrency, `asyncio.Queue + Semaphore(4)`
- `WatcherService` — filesystem watcher for real-time discovery
- Parser registry (text, markdown, PDF, binary)
- Audit log table
- WebSocket event stream (`/ws/events`)
- `GET /api/v1/workspaces/{id}/search` — keyword search
- Correlation ID middleware
- Test suite: 138 tests passing

---

### ✅ Phase 3a — Semantic Foundation
*Completed: May 2026*

**Bug fixes:**
- `RuleBasedChunker` regex fixed (`r"\\n\\s*\\n"` → `r"\n\s*\n"`) — paragraphs now split correctly
- Added 7 chunker regression tests

**New capabilities:**
- `start_char_index` in chunk metadata
- `IEmbeddingProvider` + `IVectorStore` interfaces (domain Protocols)
- `MockEmbeddingProvider` — deterministic hash vectors, zero ML deps
- `SentenceTransformerEmbeddingProvider` — lazy load, `asyncio.to_thread`
- `InMemoryVectorStore` — ephemeral, default for dev/tests
- `ChromaVectorStore` — persistent, workspace-partitioned (`ws_{uuid_hex}`)
- `SemanticWorker` — processes `file.indexed` events, embeds chunks
- `is_embedded` field on `FileNode`
- `file.embedded` event after successful embedding
- `GET /api/v1/workspaces/{id}/search/status` — readiness endpoint
- Config-driven provider selection (`EMBEDDING_PROVIDER`, `VECTOR_STORE_BACKEND`)
- Test suite: 152 tests passing

---

### ✅ Phase 3b — Hybrid Retrieval Orchestration
*Completed: May 2026*

**New models:**
- `RetrievalMode` (keyword / semantic / hybrid / auto)
- `QueryCharacteristics`
- `RetrievalQuery`
- `RankedHit` (with per-source score/rank metadata)
- `RetrievalResult`
- `RetrievalDiagnostics`

**New interfaces:**
- `IRetrievalProvider`
- `IQueryAnalyzer`
- `IRankingStage`

**New infrastructure:**
- `QueryAnalyzer` — linguistic analysis, mode suggestion
- `RRFScorer` — Reciprocal Rank Fusion (k=60, adaptive weights)
- `RetrievalPipeline` — chainable ranking stages
- `KeywordRetrievalProvider` — FTS5 + BM25 score preservation
- `SemanticRetrievalProvider` — ANN + batch file info enrichment
- `HybridRetrievalProvider` — parallel gather + adaptive RRF
- `RetrievalOrchestrator` — mode resolution, dispatch, diagnostics

**Bug fixes:**
- `get_file_info_batch` — batch SELECT IN (avoids N+1)
- FTS5 query sanitisation (`_sanitise_fts5_query`) — strips `?!.,*^~` to handle question queries
- Pre-existing workspace list test fixed (pagination limit)

**API changes:**
- `mode=auto` accepted in search params
- Per-source `keyword_score`, `semantic_score`, `keyword_rank`, `semantic_rank` in response
- `diagnostics` object in every search response
- Test suite: **208 tests passing, 0 failed**

---

### ✅ Phase 4a — Contextual File Intelligence
*Completed: May 2026*

**New domain models:**
- `SemanticNeighbor` — a file in the vector neighborhood with similarity score and retrieval source
- `NamingConvention` — detected naming style with confidence, examples, sample size
- `DuplicateSignal` — near/exact duplicate detected via cosine threshold
- `FileIntelligenceContext` — assembled workspace-aware context for one file
- `RenameScoreBreakdown` — explainable decomposition: `0.30×convention + 0.40×neighbor + 0.30×content`
- `RenameSuggestion` — ranked candidate with full breakdown, reasoning, signal sources
- `FileIntelligenceResult` — context + suggestions + timing
- `WorkspaceConventionSummary` — workspace-level naming summary

**New domain interfaces:**
- `IContextAssembler` — gather workspace-aware context for a file
- `IIntelligenceSignalProvider` — pluggable signal source (Phase 4b LLM hook)
- `IRenameEngine` — generate ranked rename candidates
- `INamingAnalyzer` — detect and transform naming styles

**New infrastructure:**
- `NamingConventionAnalyzer` — pure, zero-I/O analyzer
  - 6 styles: `snake_case`, `camelCase`, `PascalCase`, `kebab-case`, `SCREAMING_SNAKE`, `dot.notation`
  - `detect_style`, `tokenise`, `apply_style`, `analyze_names`, `analyze_workspace_conventions`
- `ContextAssembler` — dual-retrieval (vector ANN + FTS5) via `asyncio.gather`
  - File name stem as embedding anchor
  - FTS scores normalised; cosine scores clamped to `[0, 1]`
- `RenameSuggestionEngine` — 3 deterministic candidate generators
  - Convention normalisation, neighbor pattern alignment, content noun extraction
- `IntelligenceOrchestrator` — pipeline coordinator
  - `analyze(file_id, workspace_id)` → `FileIntelligenceResult`
  - `get_workspace_conventions(workspace_id)` → `WorkspaceConventionSummary`

**Repository extension:**
- `ISearchRepository.get_chunks_for_file(file_id, limit)` — safe chunk access for context assembly

**New API endpoints:**
- `POST /api/v1/workspaces/{id}/intelligence/analyze`
- `GET /api/v1/workspaces/{id}/intelligence/conventions`

**Test suite: 289 tests passing, 0 failed**
- 41 new unit tests (NamingConventionAnalyzer)
- 16 new unit tests (RenameSuggestionEngine)
- 18 new integration tests (intelligence API)

---

### ✅ Phase 4b — Rename Workflow
*Completed: May 2026*

- Interactive rename session state machine (DRAFT → PREVIEW_READY → COMMITTED)
- `POST /rename/sessions` — create session from file list with intelligence analysis
- `POST /sessions/{id}/preview` — atomic conflict simulation
- `POST /sessions/{id}/commit` — filesystem renames + DB update + history record
- `DELETE /sessions/{id}` — abandon session
- `POST /rename/undo/{record_id}` — content-hash-guarded revert
- `GET /rename/history` — paginated audit trail per workspace/session/file
- `GET /rename/suggestions/grouped` — batch confidence-tier recommendations
- `InMemoryRenameSessionStore`, `SQLiteRenameHistoryStore`, `SafeRenameExecutor`
- **Test suite: 315 passing**

---

### ✅ Phase 4c — Organization Intelligence
*Completed: May 2026*

- `SemanticGrouper` — ANN + union-find clustering, configurable `group_threshold` (0.50–0.90)
- `WorkspaceOrganizationScorer` — `0.30×naming + 0.25×directory + 0.25×(1−duplicates) + 0.20×coverage`
- `OrganizationRecommendationEngine` — prioritized cleanup actions
- `WorkspaceAnalysisPipeline` — full pipeline with 30-min SQLite cache
- 5 REST endpoints: analyze, insights, groups, duplicates, recommendations
- Workspace health score + health tier classification
- **Test suite: 340 passing**

---

### ✅ Phase 5 — Frontend Foundation
*Completed: May 2026*

- Vite + React (JavaScript) SPA
- TanStack Query for server state management
- Dashboard: scan, analyze, health score, LLM summary
- Semantic Groups browser
- Recommendations view with "Start Rename" action
- Rename workflow UI: create → preview → commit → undo
- Live WebSocket event feed (color-coded by category)
- Dark mode only

---

### ✅ Phase 6 — LLM Refinement Layer
*Completed: May 2026*

- Provider-pluggable interface: Ollama, OpenAI-compatible, None (NullLLMProvider)
- Default model: `llama3.2:3b` via Ollama
- Optional rename suggestion refinement (top-1 only)
- Semantic group labeling
- Workspace summary generation
- Recommendation explanation enhancement
- Graceful fallback on timeout/failure — deterministic core always authoritative
- `llm_enhanced` + `workspace_summary` fields in analyze response
- **Test suite: 362 unit passing**

---

### ✅ Phase 7 — Stabilization + Product Coherence
*Completed: May 2026*

- `POST /workspaces/{id}/scan` — recursive workspace scan, auto-register files, emit events
- Integration tests: organization API (15), rename workflow (20), LLM fallback (3)
- E2E lifecycle test: Scan → Embed → Analyze → Recommend → Rename → Undo
- Production bug fixes:
  - `organization.py` session injection (`request.state.db` → `Depends(get_session_dep)`)
  - Pydantic v2 DTO serialization: `model_validate(from_attributes=True)` across 13 schemas
  - LLM provider interface: added `is_enabled` property
- Frontend wiring: scan action, undo confirmation, lazy history, pre-selection from recommendations
- **Test suite: 495 passed, 0 failed**

---

## Phase 8 — Production Hardening *(Next)*

- [ ] Scan progress events via WebSocket
- [ ] Ignore rules (`.gitignore`-style patterns) for scan
- [ ] Extension filters for scan
- [ ] Authentication (API key header)
- [ ] Docker Compose dev environment
- [ ] E2E browser tests
- [ ] PostgreSQL + pgvector backend (optional)
- [ ] OpenTelemetry tracing (slot wired, not exported)
- [ ] Rate limiting middleware

---

## Architecture Constraints (Non-Negotiable)

1. Domain layer never imports infrastructure
2. All I/O is async — no blocking calls on the event loop
3. Provider selection only in `Container` — routes and use cases see interfaces only
4. No retrieval or intelligence logic in routes or use cases
5. Test suite must pass with zero optional ML dependencies (`mock` + `memory` backend)
6. Every intelligence signal must be deterministic and explainable — no randomness in scoring

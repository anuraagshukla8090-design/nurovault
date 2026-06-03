# NeuronVault — AI Runtime Concepts

> Last updated: 2026-05-26

---

## Overview

NeuronVault's AI runtime is the collection of components responsible for turning raw file content into searchable, semantically-rich representations and workspace-aware intelligence signals. It is designed to be **provider-agnostic** and **async-safe** — switching models or backends requires only configuration changes.

---

## 1. Chunking

**Component:** `RuleBasedChunker` (`infrastructure/indexing/chunkers.py`)  
**Interface:** `IChunker`

Files are split into `DocumentChunk` objects before embedding. The chunker:
- Splits on paragraph boundaries (`\n\s*\n` — two or more newlines)
- Hard-splits oversized paragraphs at `chunk_size` characters with a stride of `chunk_size - chunk_overlap`
- Carries forward `chunk_overlap` characters from the previous chunk (context continuity)
- Records `start_char_index` in each chunk's metadata (for future UI highlighting)

**Default config:** `chunk_size=1000, chunk_overlap=200`

**Why paragraphs over fixed-size windows?** Paragraph-boundary splitting preserves semantic units. A chunk containing a complete paragraph is more coherent than an arbitrary 1000-byte window that cuts mid-sentence. This directly improves embedding quality.

---

## 2. Embedding

**Interface:** `IEmbeddingProvider`

```python
class IEmbeddingProvider(Protocol):
    async def embed_documents(self, texts: list[str]) -> list[list[float]]: ...
    async def embed_query(self, text: str) -> list[float]: ...
    @property
    def model_name(self) -> str: ...
    @property
    def embedding_dim(self) -> int: ...
```

### Providers

**MockEmbeddingProvider** (`EMBEDDING_PROVIDER=mock`)  
- Deterministic: `hash(text) % 100` pattern produces consistent vectors
- Zero dependencies — used in all tests and local development without ML packages
- Embedding dim: 384 (matches MiniLM shape)

**SentenceTransformerEmbeddingProvider** (`EMBEDDING_PROVIDER=sentence_transformers`)  
- Lazy model load on first call (avoids startup penalty)
- `asyncio.to_thread()` wrapping for all synchronous inference calls
- Configurable: model name, device (cpu/cuda/mps), batch size, cache dir
- Default model: `all-MiniLM-L6-v2` (384-dim, 80MB, excellent speed/quality ratio)

---

## 3. Vector Storage

**Interface:** `IVectorStore`

```python
class IVectorStore(Protocol):
    async def upsert(self, chunks: list[DocumentChunk], embeddings: list[list[float]], workspace_id: UUID) -> None: ...
    async def search_semantic(self, query_embedding: list[float], workspace_id: UUID, limit: int) -> list[tuple[DocumentChunk, float]]: ...
    async def delete_for_file(self, file_id: UUID, workspace_id: UUID) -> None: ...
    async def chunk_count(self, workspace_id: UUID) -> int: ...
```

### Backends

**InMemoryVectorStore** (`VECTOR_STORE_BACKEND=memory`)  
- Python `list` + cosine similarity computed on retrieval
- Ephemeral — data lost on restart
- Used in all tests, zero dependencies
- Note: cosine scores may be tiny-negative due to floating point; clamped to `[0, 1]` in consumers

**ChromaVectorStore** (`VECTOR_STORE_BACKEND=chromadb`)  
- Persistent to disk at `VECTOR_STORE_PERSIST_PATH`
- Each workspace gets its own named collection: `ws_{uuid_hex}`
- All Chroma API calls wrapped in `asyncio.to_thread()` (Chroma is synchronous)
- Distance metric: cosine similarity

---

## 4. Semantic Indexing Worker

**Component:** `SemanticWorker` (`infrastructure/indexing/semantic_worker.py`)

Listens for `file.indexed` events. For each indexed file:

1. Checks `is_indexed=True` (guaranteed by event ordering — file.indexed emits after DB commit)
2. Reads file content from disk via `asyncio.to_thread(Path.read_text)`
3. Deletes existing chunks (re-index idempotently)
4. Splits with `RuleBasedChunker`
5. Embeds all chunks in batches via `IEmbeddingProvider.embed_documents()`
6. Saves to `ISearchRepository` (FTS5) and `IVectorStore` (ANN)
7. Sets `is_embedded=True` on the FileNode
8. Emits `file.embedded`

Bounded concurrency: `asyncio.Semaphore(4)` — at most 4 files embedded simultaneously. This prevents memory pressure from loading multiple large batches of embeddings concurrently.

---

## 5. Hybrid Retrieval

See `docs/architecture/overview.md` Section 4 for the full retrieval architecture diagram.

### Why Hybrid?

Neither pure keyword search nor pure semantic search is optimal for all query types:

| Query Type | Best Approach | Reason |
|---|---|---|
| `"exact filename"` | Keyword (FTS5) | Exact string match required |
| `python AND django` | Keyword (FTS5) | Boolean semantics |
| `how does authentication work in this codebase?` | Semantic | Conceptual match needed |
| `neural network training data` | Hybrid | Both lexical + semantic signal |

The `QueryAnalyzer` detects the query type and the `RetrievalOrchestrator` routes accordingly. In hybrid mode, `RRFScorer` fuses the two ranked lists mathematically — no training data required.

### RRF Explainability

For any result, the response includes:
- `keyword_score` — raw BM25 score if the result came from FTS5
- `semantic_score` — cosine similarity if the result came from ANN search
- `keyword_rank` — rank position in the FTS5 result list
- `semantic_rank` — rank position in the ANN result list
- `score` — final RRF-fused score

This makes it trivial to audit why a result ranked where it did.

---

## 6. Contextual File Intelligence (Phase 4a)

**Components:** `ContextAssembler`, `NamingConventionAnalyzer`, `RenameSuggestionEngine`, `IntelligenceOrchestrator`

The intelligence layer turns the vector space and relational metadata into workspace-aware file understanding, without requiring an LLM.

### Context Assembly

The `ContextAssembler` gathers all available signals about a file's position in its workspace:

```
embed(file.name_stem) → IVectorStore.search_semantic()   ← semantic neighbors
search_keyword(name_stem) → ISearchRepository             ← lexical neighbors
asyncio.gather(all four above)                            ← parallel retrieval
get_file_info_batch(neighbor_ids)                         ← enrich with metadata
NamingConventionAnalyzer.analyze_workspace_conventions()  ← naming patterns
```

**Why embed the file name, not the content?**  
A name like `auth_service.py` embeds close to `authentication.py` and `user_auth.py` — exactly the neighborhood we want. Full content embedding introduces retrieval noise from unrelated code. This also works for files not yet indexed.

**FTS score normalisation:**  
FTS5 BM25 scores are negative (more negative = better). They are normalised to `0.5` (presence signal) to satisfy the `similarity_score: ge=0.0` schema constraint.

### Naming Convention Analyzer

Pure deterministic analysis — zero I/O, fully unit-testable without fixtures.

Six detected styles: `snake_case`, `camelCase`, `PascalCase`, `kebab-case`, `SCREAMING_SNAKE`, `dot.notation`.

Convention inference uses confidence voting: each style's confidence = fraction of workspace files using that style. Only styles with ≥10% presence are returned.

Style transformation (`apply_style`) works by tokenising the input stem into lowercase words and re-joining with the target style's separator/casing rules — handles all cross-style conversions correctly.

### Rename Suggestion Engine

Three deterministic candidate generators:

| Generator | Signal | Typical Confidence |
|---|---|---|
| Convention normalisation | Dominant workspace style | Medium–High |
| Neighbor pattern alignment | Common tokens in semantic neighborhood | Medium |
| Content noun extraction | Noun phrases from file's own chunks | Low–Medium (Phase 4b: LLM) |

Every suggestion carries a `RenameScoreBreakdown`:

```
confidence = 0.30 × convention_score
           + 0.40 × neighbor_score
           + 0.30 × content_score
```

The `content_score` component is intentionally the Phase 4b LLM slot — the scoring model, schema, and pipeline remain unchanged when the LLM signal is injected via `IIntelligenceSignalProvider`.

### Explainability Guarantee

Each `RenameSuggestion` in the API response contains:
- `candidate_name` — the suggested stem
- `full_name` — stem + original extension
- `confidence` — weighted total score
- `score_breakdown` — all three component scores and weights
- `reasoning` — human-readable explanation string
- `signal_sources` — which generators contributed (`naming_convention`, `semantic_neighbor`, `content_noun`)
- `influencing_neighbors` — top neighbor file names that influenced the suggestion
- `convention_matched` — the naming style the candidate was generated for

---

## 7. Conversational Retrieval Layer (Phase 10)

The chat layer adds a natural-language interface on top of the existing deterministic retrieval and workflow infrastructure. It is intentionally **not** an autonomous agent — it produces previews and lets the user confirm before anything changes.

### Architecture Principle

```
User message
   ↓
IntentParser (local, deterministic, no LLM)
   ↓
ConversationalRetrievalEngine (routes intent → existing backend)
   ↓
RetrievalOrchestrator / OrganizationPipeline / RenameInfrastructure
   ↓
ChatResponse with WorkflowHint (never a mutation)
   ↓
Frontend: show results or action preview card
   ↓
[User confirms] → Frontend calls existing workflow API endpoint
```

### Intent Parser

**Component:** `IntentParser` (`infrastructure/intelligence/intent_parser.py`)  
**Stateless, zero-dependency, shareable across async tasks.**

Classifies any natural-language message into one of 7 `IntentType` values using regex pattern matching in priority order:

| Priority | Intent | Example | Confidence |
|----------|--------|---------|------------|
| 1 | `DUPLICATES` | "show duplicate screenshots" | 0.90 |
| 2 | `ORGANIZE` | "organize bank statements" | 0.85 |
| 3 | `RENAME` | "fix inconsistent naming" | 0.85 |
| 4 | `GROUPS` | "show semantic groups" | 0.88 |
| 5 | `CONVENTIONS` | "what naming style do I use" | 0.88 |
| 6 | `SEARCH` | "find auth related files" | 0.80 |
| 7 | `GENERAL` | (fallback → treated as SEARCH) | 0.55 |

**Filter extraction:** The parser also detects file-type qualifiers (`".pdf"`, `"PDF files"`, `"screenshots"`) and populates a `filters` dict (`{"extension": "pdf"}`) on the `ParsedIntent` for downstream routing.

**Why deterministic?** Intent parsing must be auditable, predictable, and fast. A regex classifier with known confidence levels meets all three requirements, works offline, and requires zero warm-up time.

### Conversational Engine

**Component:** `ConversationalRetrievalEngine` (`infrastructure/intelligence/conversational_engine.py`)

Receives a `ParsedIntent` and routes to the appropriate backend:

| Intent | Backend Called | Returns |
|--------|---------------|----------|
| `SEARCH` | `RetrievalOrchestrator.retrieve(RetrievalQuery)` | `ChatFileResult` list |
| `DUPLICATES` | Organization pipeline duplicate detection | `ChatActionPreview` |
| `ORGANIZE` | Organization recommendation engine | `ChatActionPreview` |
| `RENAME` | Rename grouped suggestions | `ChatActionPreview` |
| `GROUPS` | Semantic grouper | `ChatFileResult` list (grouped) |
| `CONVENTIONS` | `NamingConventionAnalyzer` | Info message |
| `GENERAL` | Delegates to SEARCH | Same as SEARCH |

Every action result carries a `WorkflowHint`:
```python
WorkflowHint(
    api="rename",          # which API family
    action="createSession", # which method
    params={...},          # pre-filled params
    description="...",     # human-readable audit trail
)
```
The frontend calls the **existing** rename / organization endpoint on confirmation. The engine itself **never writes to disk**.

### Chat Session Store

**Component:** `ChatSessionStore` (`infrastructure/intelligence/chat_session_store.py`)

- **Persistence:** SQLite `chat_sessions` table (created at startup via `engine.begin()`, not Alembic)
- **Performance:** in-memory LRU cache for recently-accessed sessions; SQLite is write-through
- **Session identity:** UUID `session_id` passed as optional parameter; omit to start a new session
- **History API:** `GET /workspaces/{id}/chat/history?session_id=...&limit=50` (limit 1–200)

### API Shape

**Request:**
```json
{
  "message": "find auth related files",
  "session_id": "02bd9202-..."   // optional; omit to start new session
}
```

**Response:**
```json
{
  "session_id": "02bd9202-...",
  "turn_id": "a1b2c3d4-...",
  "message": "Found 7 files matching 'auth related files' using hybrid search.",
  "result_type": "search_results",   // or action_preview | info | error
  "files": [
    {"file_name": "auth_service.py", "score": 0.87, "retrieval_source": "hybrid", ...}
  ],
  "action_preview": null,
  "confidence": 0.80,
  "query_echo": "find auth related files",
  "intent": {"intent_type": "search", "query": "auth related files", "confidence": 0.80},
  "retrieval_diagnostics": {"effective_mode": "hybrid", "total_hits": 7, "retrieval_time_ms": 42.1},
  "llm_enhanced": false
}
```

### Safety Invariants

1. **No autonomous mutation** — the engine returns previews only
2. **Confirmation-required** — `ChatActionPreview.requires_confirmation` is always `True`
3. **Reversible** — `ChatActionPreview.reversible` is always `True` (all writes go through undo-capable workflow)
4. **Retrieval-grounded** — all file results come from the existing `RetrievalOrchestrator`, not generated by an LLM
5. **Explainable** — every response includes `intent` + `retrieval_diagnostics` fields

---

## 8. Future AI Capabilities

### LLM Content Signal for Rename
Replace the noun-phrase extraction `content_score` with an LLM abstractive content understanding signal. Inject via `IIntelligenceSignalProvider` — the scoring model is unchanged.

### Cross-Encoder Reranker
The `RetrievalPipeline` accepts multiple `IRankingStage` implementations. Adding a cross-encoder reranker (e.g., `cross-encoder/ms-marco-MiniLM-L-6-v2`) requires:
1. Implement `CrossEncoderRankingStage`
2. Add to pipeline: `RetrievalPipeline(stages=[RRFScorer(), CrossEncoderStage()])`
3. Zero changes to routes, use cases, or existing providers

### Chat Multi-Turn Memory
Currently each turn is independent (session continuity at storage level only). A future improvement adds a rolling context window: inject the last N `(user, assistant)` turns into the intent resolution step for pronoun resolution and follow-up handling (e.g., "rename those" after a search result).

### Optional LLM Chat Enrichment
`ChatResponse.llm_enhanced` is already `False` by default. When `LLM_PROVIDER` is configured and responsive, the engine can optionally pass the deterministic response text through the LLM for improved phrasing. The underlying data (files, action previews) always comes from the deterministic pipeline.

### Intelligent Tagging
After embedding, an LLM will classify file content and populate `FileTags` with `TagSource.AI` labels — enabling filtered semantic search by topic.


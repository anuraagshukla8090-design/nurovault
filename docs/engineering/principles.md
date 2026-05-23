# NeuronVault — Engineering Principles

> Last updated: 2026-05-16

---

## Core Principles

### 1. Async-First, Always
Every I/O operation — database queries, file reads, ML inference, vector store access — must be non-blocking. Use `await` for coroutines, `asyncio.to_thread` or `run_in_executor` for blocking library calls (SentenceTransformers, ChromaDB). Never call synchronous I/O directly on the event loop.

### 2. Provider-Pluggable Design
No route, use case, or domain model may reference a concrete infrastructure class. All external capabilities are accessed through domain `Protocol` interfaces. The `Container` is the single, isolated place where concrete implementations are selected based on configuration.

**Correct:**
```python
# use case receives IEmbeddingProvider
async def execute(self, embedder: IEmbeddingProvider) -> ...:
    vectors = await embedder.embed_documents(texts)
```

**Wrong:**
```python
# never import concrete in use cases / routes
from neuronvault.infrastructure.ai_providers.embeddings.sentence_transformers import ...
```

### 3. Domain Independence
Domain models and interfaces import nothing from `infrastructure`, `application`, or `api`. They may only import from:
- Python standard library
- Each other (within `domain/`)
- Dataclasses, enums, Protocol

### 4. Retrieval Logic in Retrieval Layer
No search ranking, score fusion, or mode selection in routes or use cases. The `RetrievalOrchestrator` is the single point of control for all retrieval decisions.

### 5. Immutable Value Objects
All domain models that act as value objects (`DocumentChunk`, `RankedHit`, `RetrievalQuery`, `QueryCharacteristics`) are `frozen=True` dataclasses. They are safe to pass across async boundaries without defensive copying.

### 6. FTS5 Safety
Any query sent to SQLite FTS5 must be sanitised through `_sanitise_fts5_query()`. Natural-language queries (from auto/question mode) may contain `?`, `*`, `^`, `~`, `()` which cause FTS5 syntax errors.

### 7. Batch Over N+1
When enriching a list of results with related data (e.g., file names for semantic hits), always use a single batched query. Use `get_file_info_batch(file_ids)` rather than fetching each file individually.

### 8. Tests Must Pass Without ML Dependencies
The test suite must run to completion with `EMBEDDING_PROVIDER=mock` and `VECTOR_STORE_BACKEND=memory`. Optional dependencies (`sentence-transformers`, `chromadb`) must not be required to run `pytest`. This ensures CI runs in environments without GPU/heavy ML packages.

---

## Code Conventions

### Naming
- Classes: `PascalCase`
- Functions/methods: `snake_case`
- Constants: `UPPER_SNAKE_CASE`
- Private methods/attributes: `_leading_underscore`
- Async functions always: `async def` + `await` — never `asyncio.run()` inside a handler

### Typing
- All public function signatures typed with `from __future__ import annotations`
- Use `TYPE_CHECKING` guards for circular imports
- Use `Protocol` for interfaces (not ABC) — enables structural duck-typing
- Use `StrEnum` for enumerations that appear in API responses

### Error Handling
- Raise typed domain exceptions (`NotFoundError`, `ConflictError`) not raw `Exception`
- Let the FastAPI exception handler in `middleware.py` convert to HTTP responses
- Always include `details` dict in domain exceptions for logging context

### Logging
- Use `get_logger(__name__)` from `neuronvault.core.logging`
- Log at `DEBUG` for all retrieval/indexing path steps
- Log at `INFO` for successful operation completions with key metrics
- Log at `ERROR` for recoverable failures with full context
- Never use `print()` — structlog only

---

## Architecture Decision Records (ADR)

### ADR-001: SQLite + FTS5 over PostgreSQL + pg_trgm
**Decision:** Use SQLite for development and initial production.  
**Rationale:** Zero infrastructure overhead, sub-millisecond FTS5, perfect for single-node deployments. Architecture supports PostgreSQL swap (async SQLAlchemy) without code changes in domain/application layers.

### ADR-002: Protocol over ABC for Interfaces
**Decision:** Use `typing.Protocol` for all domain interfaces.  
**Rationale:** Structural typing — concrete implementations don't need to inherit from the interface. Easier to mock, no diamond-inheritance risk.

### ADR-003: RRF over learned ranking
**Decision:** Use Reciprocal Rank Fusion (k=60) for hybrid result fusion.  
**Rationale:** Zero training data required, well-studied in IR literature, deterministic, explainable. ML-based fusion (LambdaMART etc.) can be added as a second `IRankingStage` later without architectural changes.

### ADR-004: Adaptive weights over fixed RRF weights
**Decision:** Adjust RRF keyword/semantic weights based on QueryAnalyzer output.  
**Rationale:** Question queries ("how does X work?") have much richer semantic signal than short keyword queries ("python"). Adaptive weighting improves relevance without per-user training.

### ADR-005: Executor wrapping for all sync AI I/O
**Decision:** All calls to SentenceTransformers and ChromaDB are wrapped in `asyncio.to_thread`.  
**Rationale:** These libraries use synchronous I/O internally. Calling them directly on the event loop would block all other requests. Executor wrapping maintains the async contract at zero application logic cost.

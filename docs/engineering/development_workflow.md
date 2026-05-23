# NeuronVault — Development Workflow

> Last updated: 2026-05-16

---

## Quick Start

```bash
# 1. Clone and enter
cd fileorg/nurovault

# 2. Install base dependencies
pip install -e ".[dev]"

# 3. (Optional) Install ML/vector dependencies for production providers
pip install -e ".[embeddings,vector]"

# 4. Copy and configure environment
cp .env.example .env

# 5. Start the dev server
uvicorn neuronvault.main:app --reload --host 0.0.0.0 --port 8000

# 6. Run the full test suite
python -m pytest -q
```

---

## Environment Configuration

Minimum `.env` for development (mock providers, no ML deps):
```bash
APP_ENV=development
DATABASE_URL=sqlite+aiosqlite:///./data/neuronvault.db
EMBEDDING_PROVIDER=mock
VECTOR_STORE_BACKEND=memory
```

For production-like local dev (real embeddings + ChromaDB):
```bash
APP_ENV=development
DATABASE_URL=sqlite+aiosqlite:///./data/neuronvault.db
EMBEDDING_PROVIDER=sentence_transformers
EMBEDDING_MODEL_NAME=all-MiniLM-L6-v2
VECTOR_STORE_BACKEND=chromadb
VECTOR_STORE_PERSIST_PATH=./data/vectorstore
```

---

## Test Commands

```bash
# Full suite (208 tests)
python -m pytest -q

# Unit tests only (no I/O)
python -m pytest tests/unit/ -q

# Integration tests
python -m pytest tests/integration/ -q

# Specific suite
python -m pytest tests/unit/test_rrf.py -v
python -m pytest tests/integration/test_hybrid_retrieval.py -v

# With verbose output and short traceback
python -m pytest -q --tb=short

# Stop on first failure
python -m pytest -x --tb=long
```

---

## Adding a New Retrieval Provider

1. Create a new class in `infrastructure/retrieval/providers/your_provider.py`
2. Implement `retrieve(query: RetrievalQuery) -> list[RankedHit]` and `is_available(workspace_id) -> bool`
3. No need to inherit from anything — the `IRetrievalProvider` Protocol is structural
4. Wire into `RetrievalOrchestrator` in `core/container.py`
5. Add tests in `tests/unit/` and `tests/integration/`

## Adding a New Embedding Provider

1. Create `infrastructure/ai_providers/embeddings/your_provider.py`
2. Implement `IEmbeddingProvider.embed_documents()` and `embed_query()` — both `async`
3. If the underlying library is synchronous, wrap with `asyncio.to_thread()`
4. Add `your_value` to `EmbeddingProvider` enum in `core/config.py`
5. Add a branch in `_build_embedding_provider()` in `core/container.py`
6. Set `EMBEDDING_PROVIDER=your_value` in `.env`

## Adding a New Vector Store Backend

Same pattern:
1. Implement `IVectorStore` in `infrastructure/vector/your_store.py`
2. Add to `VectorStoreBackend` enum
3. Branch in `_build_vector_store()` in container
4. Config via `VECTOR_STORE_BACKEND=your_value`

---

## Migration Workflow

```bash
# Generate a new migration
alembic revision --autogenerate -m "describe your change"

# Review the generated file in alembic/versions/
# Then apply
alembic upgrade head

# Downgrade one step
alembic downgrade -1
```

Migrations are applied automatically at startup in `development` mode. In `production`, the app validates schema currency and refuses to start if behind.

---

## API Exploration

With the dev server running:
- **Swagger UI:** http://localhost:8000/docs
- **ReDoc:** http://localhost:8000/redoc
- **OpenAPI JSON:** http://localhost:8000/openapi.json

### Example: Hybrid search
```bash
# Create a workspace
curl -X POST http://localhost:8000/api/v1/workspaces \
  -H "Content-Type: application/json" \
  -d '{"name": "My Workspace", "root_path": "/path/to/files"}'

# Register and index a file
curl -X POST http://localhost:8000/api/v1/workspaces/{id}/files \
  -H "Content-Type: application/json" \
  -d '{"path": "/path/to/files/readme.md"}'

# Search with auto mode
curl "http://localhost:8000/api/v1/workspaces/{id}/search?q=how+does+it+work&mode=auto"

# Check search readiness
curl "http://localhost:8000/api/v1/workspaces/{id}/search/status"
```

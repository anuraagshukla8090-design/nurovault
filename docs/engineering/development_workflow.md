# NeuronVault — Development Workflow

> Last updated: 2026-05-26

---

## Quick Start

```powershell
# 1. Clone and enter
cd fileorg\nurovault

# 2. Install base dependencies (no ML)
pip install -e ".[dev]"

# 3. (Optional) Install ML/vector dependencies for production providers
pip install -e ".[embeddings,vector]"

# 4. Copy and configure environment
cp .env.example .env

# 5. Start both servers (recommended)
.\start-dev.ps1
```

The `start-dev.ps1` script handles the PYTHONPATH fix automatically and opens two terminal windows (backend + frontend).

---

## PYTHONPATH — Critical Note

If you have another `neuronvault` package installed on your system Python path (e.g., from a previous project), the system `python` command will load the **wrong** version. Always set `PYTHONPATH` explicitly when running manually:

```powershell
# Set before running uvicorn
$env:PYTHONPATH = "c:\Users\Anurag shukla\fileorg\nurovault\src"

# Verify which package is loaded
python -c "import neuronvault.main; import os; print(os.path.abspath(neuronvault.main.__file__))"
# Should print: ...\fileorg\nurovault\src\neuronvault\main.py

# Start backend
python -m uvicorn neuronvault.main:app --host 127.0.0.1 --port 8000
```

---

## Manual Server Start

```powershell
# Terminal 1 — Backend
$env:PYTHONPATH = "c:\Users\Anurag shukla\fileorg\nurovault\src"
cd c:\Users\Anurag shukla\fileorg\nurovault
python -m uvicorn neuronvault.main:app --host 127.0.0.1 --port 8000

# Terminal 2 — Frontend
cd c:\Users\Anurag shukla\fileorg\nurovault\ui
npm run dev
```

Open **http://localhost:5173** in your browser.  
API docs: **http://127.0.0.1:8000/docs**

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

For LLM enrichment (rename suggestions + chat response wording):
```bash
LLM_PROVIDER=ollama
LLM_MODEL=llama3
LLM_BASE_URL=http://localhost:11434
# or
LLM_PROVIDER=openai
LLM_API_KEY=sk-...
LLM_MODEL=gpt-4o-mini
```

---

## Test Commands

```bash
# Full suite (505 tests)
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

## API Exploration

With the dev server running:
- **Swagger UI:** http://localhost:8000/docs
- **ReDoc:** http://localhost:8000/redoc
- **OpenAPI JSON:** http://localhost:8000/openapi.json

### Example: Create workspace + scan + search
```powershell
# Create a workspace
$ws = Invoke-RestMethod -Method Post -Uri "http://127.0.0.1:8000/api/v1/workspaces" `
  -Body '{"name":"My Project","root_path":"C:\\path\\to\\files"}' `
  -ContentType "application/json"
$id = $ws.id

# Scan and index
Invoke-RestMethod -Method Post -Uri "http://127.0.0.1:8000/api/v1/workspaces/$id/scan" `
  -ContentType "application/json"

# Keyword/semantic/hybrid search
Invoke-RestMethod -Method Post -Uri "http://127.0.0.1:8000/api/v1/workspaces/$id/search" `
  -Body '{"query":"how authentication works","limit":10}' `
  -ContentType "application/json"
```

### Example: Chat with your workspace
```powershell
# Send a natural-language message
$r = Invoke-RestMethod -Method Post -Uri "http://127.0.0.1:8000/api/v1/workspaces/$id/chat" `
  -Body '{"message":"find auth related files"}' `
  -ContentType "application/json"

Write-Host $r.message               # "Found 7 files matching 'auth related files' using hybrid search."
Write-Host $r.intent.intent_type    # "search"
Write-Host $r.files.Count           # 7
Write-Host $r.session_id            # "02bd9202-..."

# Continue the same session
$r2 = Invoke-RestMethod -Method Post -Uri "http://127.0.0.1:8000/api/v1/workspaces/$id/chat" `
  -Body "{`"message`":`"show duplicates`",`"session_id`":`"$($r.session_id)`"}" `
  -ContentType "application/json"

Write-Host $r2.result_type          # "action_preview" (if duplicates found)

# Retrieve chat history
Invoke-RestMethod -Uri "http://127.0.0.1:8000/api/v1/workspaces/$id/chat/history?session_id=$($r.session_id)"
```

---

## Extension Guides

### Adding a New Retrieval Provider

1. Create `infrastructure/retrieval/providers/your_provider.py`
2. Implement `retrieve(query: RetrievalQuery) -> RetrievalResult` and `is_available(workspace_id) -> bool`
3. No need to inherit — `IRetrievalProvider` is a structural Protocol
4. Wire into `RetrievalOrchestrator` in `core/container.py`
5. Add tests in `tests/unit/` and `tests/integration/`

### Adding a New Embedding Provider

1. Create `infrastructure/ai_providers/embeddings/your_provider.py`
2. Implement `IEmbeddingProvider.embed_documents()` and `embed_query()` — both `async`
3. Wrap synchronous libraries with `asyncio.to_thread()`
4. Add `your_value` to `EmbeddingProvider` enum in `core/config.py`
5. Branch in `_build_embedding_provider()` in `core/container.py`
6. Set `EMBEDDING_PROVIDER=your_value` in `.env`

### Adding a New Vector Store Backend

1. Implement `IVectorStore` in `infrastructure/vector/your_store.py`
2. Add to `VectorStoreBackend` enum in `core/config.py`
3. Branch in `_build_vector_store()` in container
4. Config via `VECTOR_STORE_BACKEND=your_value`

### Adding a New Chat Intent

1. Add intent to `IntentType` StrEnum in `infrastructure/intelligence/intent_parser.py`
2. Add regex pattern list (e.g., `_YOUR_PATTERNS`)
3. Add handler in `ConversationalRetrievalEngine._handle_your_intent()` in `conversational_engine.py`
4. Add routing branch in `ConversationalRetrievalEngine.process()`
5. All action previews must return a `WorkflowHint` — never execute mutations directly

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

> **Note:** The `chat_sessions` table is created programmatically at startup via `_ensure_chat_sessions_table()` using `engine.begin()` (not a managed Alembic migration). This is intentional — the chat layer is additive and avoids migration lock-in.

---

## Troubleshooting

| Symptom | Cause | Fix |
|---------|-------|-----|
| Server shows only 9 routes | Wrong `neuronvault` package loaded | Set `$env:PYTHONPATH` (see above) |
| `ModuleNotFoundError: neuronvault` | Not on Python path | Run from project root with `PYTHONPATH` set |
| `GET /chat` returns 404 | Old stale server still running | `Stop-Process -Id <pid> -Force` then restart |
| Chat returns "not enough indexed files" | Workspace not scanned/embedded | Run `POST /workspaces/{id}/scan` first |
| LLM enrichment not working | LLM not configured or unavailable | Check `LLM_PROVIDER` env var; chat works without it |

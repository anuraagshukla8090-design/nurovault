# NeuronVault

> AI-powered File Organization & Workspace Intelligence Platform.  
> Local-first · Semantic · Conversational · Desktop-ready

---

## What It Does

NeuronVault indexes your files, understands their content and relationships, and lets you interact with your workspace through a natural-language chat interface — all running locally, with no cloud dependency.

- **Scan & Index** — recursive workspace scan, FTS5 + semantic embeddings
- **Hybrid Search** — keyword, semantic, or auto-selected RRF fusion
- **Organization Intelligence** — semantic grouping, duplicate detection, health scoring, recommendations
- **Rename Workflow** — AI-suggested renames with preview → confirm → undo
- **Conversational Chat** — ask questions, find files, preview actions in natural language
- **Background Cognition** — workspace auto-refreshes after every file change
- **Desktop App** — Tauri v2 native shell with sidecar Python backend (Track A complete)

---

## Quick Start

> ⚠️ **Important:** If you have another `neuronvault` installation on your Python path, always set `PYTHONPATH` explicitly when starting the backend (see below).

```powershell
# 1. Install
cd fileorg\nurovault
pip install -e ".[dev]"

# 2. Configure
cp .env.example .env
# Minimum .env for dev (no ML deps):
#   APP_ENV=development
#   DATABASE_URL=sqlite+aiosqlite:///./data/neuronvault.db
#   EMBEDDING_PROVIDER=mock
#   VECTOR_STORE_BACKEND=memory

# 3. Start both servers (recommended — handles PYTHONPATH automatically)
.\start-dev.ps1

# — OR manually —

# Backend
$env:PYTHONPATH = "c:\path\to\fileorg\nurovault\src"
python -m uvicorn neuronvault.main:app --host 127.0.0.1 --port 8000

# Frontend (separate terminal)
cd ui
npm run dev
```

Open **http://localhost:5173** in your browser.

---

## API Surface

| Method | Endpoint | Description |
|--------|----------|-------------|
| `GET` | `/api/v1/system/health` | Liveness probe |
| `GET` | `/api/v1/system/ready` | Readiness probe (DB check) |
| `GET` | `/api/v1/system/info` | Runtime system info |
| `GET` | `/api/v1/system/metrics` | Application metrics |
| `POST` | `/api/v1/workspaces` | Create workspace |
| `POST` | `/api/v1/workspaces/{id}/scan` | Scan & index workspace |
| `POST` | `/api/v1/workspaces/{id}/search` | Hybrid search |
| `POST` | `/api/v1/workspaces/{id}/intelligence/analyze` | File rename suggestions |
| `GET` | `/api/v1/workspaces/{id}/intelligence/conventions` | Naming convention summary |
| `POST` | `/api/v1/workspaces/{id}/organization/analyze` | Full workspace analysis |
| `GET` | `/api/v1/workspaces/{id}/organization/groups` | Semantic file clusters |
| `GET` | `/api/v1/workspaces/{id}/organization/duplicates` | Near-duplicate detection |
| `GET` | `/api/v1/workspaces/{id}/organization/recommendations` | Prioritized actions |
| `POST` | `/api/v1/workspaces/{id}/rename/sessions` | Create rename session |
| `POST` | `/api/v1/workspaces/{id}/rename/sessions/{sid}/commit` | Commit renames |
| `POST` | `/api/v1/workspaces/{id}/rename/undo/{record_id}` | Undo rename |
| **`POST`** | **`/api/v1/workspaces/{id}/chat`** | **Conversational chat** |
| **`GET`** | **`/api/v1/workspaces/{id}/chat/history`** | **Chat session history** |
| `WS` | `/ws/events` | Real-time event stream |
| `GET` | `/docs` | Swagger UI (dev only) |

---

## Architecture Layers

```
Layer 0 — Domain        (models, events, interfaces, state machines)
Layer 1 — Application   (use cases, DTOs, coordinators)
Layer 2 — Infrastructure (database, retrieval, intelligence, filesystem, parsers)
Layer 3 — AI Runtime    (embeddings, vector store, LLM providers, chat engine)
Layer 4 — Interface     (FastAPI routers, WebSocket, workers, DI container)
```

Key invariant: **Domain never imports Infrastructure.** The `core/container.py` is the only place that wires concrete implementations.

---

## Phase Status

| Phase | Feature | Tests |
|-------|---------|-------|
| 1–3b | Foundation → Hybrid Retrieval | 208 |
| 4a–4c | Intelligence → Organization | 340 |
| 5–7 | Frontend → Stabilization | 495 |
| 8 | Background Cognition | 505 |
| 9A | Tauri Desktop Scaffold | 505 |
| **10** | **Conversational Chat Layer** | **505** |

See [`docs/project_status_report.md`](docs/project_status_report.md) for full details.

---

## Documentation Index

| Doc | Contents |
|-----|----------|
| [`docs/architecture/overview.md`](docs/architecture/overview.md) | Layer model, data flows, container wiring |
| [`docs/architecture/database_strategy.md`](docs/architecture/database_strategy.md) | SQLite schema, FTS5, migrations |
| [`docs/architecture/event_system.md`](docs/architecture/event_system.md) | EventBus, domain events, WebSocket |
| [`docs/ai_runtime/concepts.md`](docs/ai_runtime/concepts.md) | Chunking, embedding, retrieval, chat layer |
| [`docs/engineering/development_workflow.md`](docs/engineering/development_workflow.md) | Setup, test commands, extension guides |
| [`docs/engineering/principles.md`](docs/engineering/principles.md) | Code conventions, ADRs |
| [`docs/planning/roadmap.md`](docs/planning/roadmap.md) | Full phase history + next steps |
| [`docs/desktop/README.md`](docs/desktop/README.md) | Tauri native app setup & build |
| [`docs/project_status_report.md`](docs/project_status_report.md) | Current build status |

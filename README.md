# 🧠 NeuronVault

![License: MIT](https://img.shields.io/badge/License-MIT-blue.svg)
![Python 3.12](https://img.shields.io/badge/Python-3.12+-blue.svg)
![FastAPI](https://img.shields.io/badge/FastAPI-0.100+-green.svg)
![React](https://img.shields.io/badge/React-18+-blue.svg)
![Status: Active Development](https://img.shields.io/badge/Status-Active_Development-orange.svg)

> **The AI-powered File Organization & Workspace Intelligence Platform.**  
> *Local-first · Semantic · Conversational · Desktop-ready*

---

## ✨ What It Does

NeuronVault is designed to securely index your files, understand their semantic content, map relationships, and allow you to interact with your workspace via a natural-language chat interface. The best part? **It all runs locally with absolutely no cloud dependency.**

### Core Capabilities
- 🔍 **Scan & Index:** Fast, recursive workspace scanning using FTS5 and semantic embeddings.
- 🔗 **Hybrid Search:** Combines keyword precision and semantic understanding using Reciprocal Rank Fusion (RRF).
- 🧠 **Organization Intelligence:** Semantic grouping, near-duplicate detection, workspace health scoring, and actionable recommendations.
- 📝 **Rename Workflow:** AI-suggested, context-aware file renames with preview → confirm → undo workflows.
- 💬 **Conversational Chat:** Ask questions, locate files, and execute actions using natural language directly within your workspace.
- ⚙️ **Background Cognition:** The workspace intelligently auto-refreshes and re-evaluates after every file change.
- 🖥️ **Desktop Native:** Includes a Tauri v2 native desktop app with a sidecar Python backend.

---

## 🚀 Quick Start

> ⚠️ **Important:** If you have another `neuronvault` installation on your Python path, ensure you set `PYTHONPATH` explicitly when starting the backend.

### 1. Installation

Clone the repository and install the backend environment:
```bash
git clone https://github.com/anuraagshukla8090-design/nurovault.git
cd nurovault
pip install -e ".[dev]"
```

### 2. Configuration

Set up your local environment file:
```bash
cp .env.example .env
```
*Minimum `.env` configuration for development (no ML dependencies required):*
```env
APP_ENV=development
DATABASE_URL=sqlite+aiosqlite:///./data/neuronvault.db
EMBEDDING_PROVIDER=mock
VECTOR_STORE_BACKEND=memory
```

### 3. Start the Servers

The recommended way to start the system (handles `PYTHONPATH` automatically):
```powershell
.\start-dev.ps1
```

**Alternatively, to start manually:**

*Start the Backend:*
```powershell
$env:PYTHONPATH = "c:\path\to\fileorg\nurovault\src"
python -m uvicorn neuronvault.main:app --host 127.0.0.1 --port 8000
```

*Start the Frontend (in a separate terminal):*
```powershell
cd ui
npm run dev
```

Finally, open your browser and navigate to: **http://localhost:5173**

---

## 📡 API Surface

NeuronVault exposes a rich FastAPI interface. Here are the core endpoints:

| Method | Endpoint | Description |
|--------|----------|-------------|
| `GET`  | `/api/v1/system/health` | Liveness probe |
| `GET`  | `/api/v1/system/ready` | Readiness probe (DB check) |
| `GET`  | `/api/v1/system/info` | Runtime system info |
| `GET`  | `/api/v1/system/metrics` | Application metrics |
| `POST` | `/api/v1/workspaces` | Create workspace |
| `POST` | `/api/v1/workspaces/{id}/scan` | Scan & index workspace |
| `POST` | `/api/v1/workspaces/{id}/search` | Hybrid search |
| `POST` | `/api/v1/workspaces/{id}/intelligence/analyze` | File rename suggestions |
| `GET`  | `/api/v1/workspaces/{id}/intelligence/conventions` | Naming convention summary |
| `POST` | `/api/v1/workspaces/{id}/organization/analyze` | Full workspace analysis |
| `GET`  | `/api/v1/workspaces/{id}/organization/groups` | Semantic file clusters |
| `GET`  | `/api/v1/workspaces/{id}/organization/duplicates` | Near-duplicate detection |
| `GET`  | `/api/v1/workspaces/{id}/organization/recommendations` | Prioritized actions |
| `POST` | `/api/v1/workspaces/{id}/rename/sessions` | Create rename session |
| `POST` | `/api/v1/workspaces/{id}/rename/sessions/{sid}/commit` | Commit renames |
| `POST` | `/api/v1/workspaces/{id}/rename/undo/{record_id}` | Undo rename |
| **`POST`** | **`/api/v1/workspaces/{id}/chat`** | **Conversational chat interaction** |
| **`GET`**  | **`/api/v1/workspaces/{id}/chat/history`** | **Retrieve chat session history** |
| `WS`   | `/ws/events` | Real-time WebSocket event stream |
| `GET`  | `/docs` | Swagger UI (development only) |

---

## 🏗️ Architecture Layers

NeuronVault utilizes a clean, layered architectural approach:

```text
Layer 0 — Domain         (Models, events, interfaces, state machines)
Layer 1 — Application    (Use cases, DTOs, coordinators)
Layer 2 — Infrastructure (Database, retrieval, intelligence, filesystem, parsers)
Layer 3 — AI Runtime     (Embeddings, vector store, LLMs, chat engine)
Layer 4 — Interface      (FastAPI routers, WebSocket, workers, DI container)
```

> **Key Invariant:** The *Domain* layer never imports the *Infrastructure* layer. The `core/container.py` is the centralized location that wires concrete implementations via Dependency Injection.

---

## 📊 Phase Status

| Phase | Feature Focus | Test Coverage |
|-------|---------------|---------------|
| **1–3b** | Foundation → Hybrid Retrieval | `208 tests` |
| **4a–4c**| Intelligence → Organization | `340 tests` |
| **5–7**  | Frontend → Stabilization | `495 tests` |
| **8**    | Background Cognition | `505 tests` |
| **9A**   | Tauri Desktop Scaffold | `505 tests` |
| **10**   | Conversational Chat Layer | `505 tests` |

*For full progress details, refer to the [`project_status_report.md`](docs/project_status_report.md).*

---

## 📚 Documentation Index

Want to dive deeper? Check out our extensive documentation:

| Document | Contents |
|----------|----------|
| 🏗️ [`Architecture Overview`](docs/architecture/overview.md) | Layer model, data flows, container wiring |
| 🗄️ [`Database Strategy`](docs/architecture/database_strategy.md) | SQLite schema, FTS5 integrations, migrations |
| 📨 [`Event System`](docs/architecture/event_system.md) | EventBus, domain events, real-time WebSocket |
| 🧠 [`AI Runtime Concepts`](docs/ai_runtime/concepts.md) | Chunking, embedding, retrieval, chat layer details |
| 💻 [`Development Workflow`](docs/engineering/development_workflow.md) | Setup, testing commands, extension guides |
| ⚖️ [`Engineering Principles`](docs/engineering/principles.md) | Code conventions, ADRs |
| 🗺️ [`Roadmap`](docs/planning/roadmap.md) | Full phase history & upcoming next steps |
| 🖥️ [`Desktop Client`](docs/desktop/README.md) | Tauri native app setup & build instructions |
| 📈 [`Project Status`](docs/project_status_report.md) | Current build status and metric tracker |

---
*Built with ❤️ for intelligent file organization.*

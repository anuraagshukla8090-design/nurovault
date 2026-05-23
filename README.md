# NeuronVault

AI-powered File Organization & Workspace Intelligence Platform.

## Quick Start

```bash
# Install
cd neuronvault
pip install -e ".[dev]"

# Configure
cp .env.example .env

# Run
uvicorn neuronvault.main:app --reload --host 127.0.0.1 --port 8000
```

## Endpoints

| Endpoint | Description |
|----------|-------------|
| `GET /api/v1/system/health` | Liveness probe |
| `GET /api/v1/system/ready` | Readiness probe (DB check) |
| `GET /api/v1/system/info` | Runtime system info |
| `GET /api/v1/system/metrics` | Application metrics |
| `WS  /ws/events` | Real-time event stream |
| `GET /docs` | OpenAPI docs (dev only) |

## Architecture

```
Layer 0 — Domain      (models, events, interfaces, state machines)
Layer 1 — Application (commands, queries, handlers, DTOs)
Layer 2 — Infra       (database, queue, observability, filesystem)
Layer 3 — AI Runtime  (agents, tools, memory, planning, safety)
Layer 4 — Interface   (FastAPI, WebSocket, workers, plugins)
```

See `docs/architecture.md` for full design documentation.

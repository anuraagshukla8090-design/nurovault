# NeuronVault

> **AI-native workspace intelligence platform**  
> Build: ✅ 289 tests passing | Phase 4a complete

NeuronVault indexes your file workspace, embeds documents into vector space, serves **keyword**, **semantic**, and **hybrid** (RRF-fused) search, and provides a **contextual intelligence layer** that understands file relationships and generates explainable rename suggestions.

---

## What It Does

- **Indexes** any text file into SQLite FTS5 (BM25 full-text search)
- **Embeds** file chunks into a vector store (ChromaDB) using SentenceTransformers
- **Serves hybrid search** — keyword + semantic fused via Reciprocal Rank Fusion
- **Auto-selects** the best retrieval mode based on query analysis
- **Analyzes file context** — semantic neighborhood, naming conventions, duplicate signals
- **Suggests renames** — deterministic, explainable candidates with confidence scoring
- **Streams events** in real-time over WebSocket
- **Scales** from mock providers (dev/test) to production ML with a config change

---

## Quick Start

```bash
# Install
pip install -e ".[dev]"

# For production ML providers
pip install -e ".[embeddings,vector]"

# Configure (copy and edit)
cp .env.example .env

# Start
uvicorn neuronvault.main:app --reload

# Test
python -m pytest -q          # 289 tests, ~60s
```

---

## Retrieval Modes

| Mode | Description |
|---|---|
| `auto` | System selects best mode based on query analysis (recommended) |
| `keyword` | FTS5 BM25 full-text search |
| `semantic` | Vector ANN cosine similarity search |
| `hybrid` | Parallel keyword + semantic, fused via Reciprocal Rank Fusion (k=60) |

```bash
# Auto mode (recommended)
GET /api/v1/workspaces/{id}/search?q=how+does+authentication+work&mode=auto

# Intelligence — analyze a file and get rename suggestions
POST /api/v1/workspaces/{id}/intelligence/analyze
{"file_id": "<uuid>", "max_suggestions": 5, "min_confidence": 0.3}

# Workspace naming convention summary
GET /api/v1/workspaces/{id}/intelligence/conventions
```

---

## Provider Configuration

```bash
# Development (default — no ML dependencies needed)
EMBEDDING_PROVIDER=mock
VECTOR_STORE_BACKEND=memory

# Production
EMBEDDING_PROVIDER=sentence_transformers
EMBEDDING_MODEL_NAME=all-MiniLM-L6-v2
VECTOR_STORE_BACKEND=chromadb
VECTOR_STORE_PERSIST_PATH=./data/vectorstore
```

---

## Project Status

| Phase | Status |
|---|---|
| Phase 1: Foundation (Clean Arch, DI, Domain Models) | ✅ Complete |
| Phase 2: Core Platform (FTS5, Workers, API) | ✅ Complete |
| Phase 3a: Semantic Foundation (Embeddings, Vector Store) | ✅ Complete |
| Phase 3b: Hybrid Retrieval (RRF, QueryAnalyzer, Orchestrator) | ✅ Complete |
| Phase 4a: Contextual Intelligence (Rename Engine, Convention Analysis) | ✅ Complete |
| Phase 4b: LLM Refinement (Content signals, Summarization, RAG) | 🔲 Next |

---

## Documentation

| Doc | Description |
|---|---|
| [Deep Technical Specification](docs/Deep_Technical_Specification.md) | Full technical reference |
| [Project Status Report](docs/project_status_report.md) | Current state + what's working |
| [Architecture Overview](docs/architecture/overview.md) | Layer model + retrieval + intelligence data flow |
| [Database Strategy](docs/architecture/database_strategy.md) | Schema, FTS5, migrations |
| [Event System](docs/architecture/event_system.md) | EventBus, domain events, WebSocket |
| [Dependency Rules](docs/architecture/dependency_rules.md) | Layer enforcement rules |
| [Observability](docs/architecture/observability.md) | Logging, metrics, tracing |
| [AI Runtime Concepts](docs/ai_runtime/concepts.md) | Chunking, embedding, hybrid retrieval, intelligence |
| [Engineering Principles](docs/engineering/principles.md) | Code conventions + ADRs |
| [Development Workflow](docs/engineering/development_workflow.md) | Setup, test commands, guides |
| [Roadmap](docs/planning/roadmap.md) | Phase history + Phase 4b plans |

---

## Architecture at a Glance

```
GET /search?q=...&mode=auto
        │
        ▼
WorkspaceSearchUseCase → RetrievalOrchestrator
    ├── QueryAnalyzer      → detects questions, phrases, length
    ├── mode resolution    → AUTO selects KEYWORD or HYBRID
    └── dispatch:
         KEYWORD  → KeywordRetrievalProvider  (FTS5 BM25)
         SEMANTIC → SemanticRetrievalProvider (vector ANN)
         HYBRID   → HybridRetrievalProvider
                      ├── asyncio.gather(keyword, semantic)
                      └── RRFScorer(k=60, adaptive weights)

POST /intelligence/analyze
        │
        ▼
AnalyzeFileIntelligenceUseCase → IntelligenceOrchestrator
    ├── ContextAssembler         → dual-retrieval (vector ANN + FTS5)
    │    ├── embed file name stem → ANN neighbors
    │    ├── FTS keyword search   → lexical neighbors
    │    └── NamingConventionAnalyzer → workspace patterns
    └── RenameSuggestionEngine   → scored candidates with RenameScoreBreakdown
         confidence = 0.30×convention + 0.40×neighbor + 0.30×content
```

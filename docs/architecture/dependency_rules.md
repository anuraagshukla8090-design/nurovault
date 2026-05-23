# NeuronVault — Dependency Rules

> Last updated: 2026-05-16

---

## Layer Dependency Matrix

| Layer | May import from |
|---|---|
| **Domain** | Domain only (models, value objects, events, interfaces) |
| **Application** | Domain |
| **Infrastructure** | Domain, Application |
| **Interface (API)** | Domain, Application, Infrastructure (via DI only) |

**Never:**
- Domain → Application, Infrastructure, or Interface
- Application → Infrastructure or Interface
- Infrastructure → Interface (API routes)

---

## Module-Level Rules

### `domain/models/`
✅ May import: Python stdlib, dataclasses, enum, typing, uuid, pathlib  
✅ May import from: `domain/value_objects/`, `domain/events/`  
❌ Must NOT import: SQLAlchemy, FastAPI, Pydantic, aiosqlite, chromadb, sentence_transformers  
❌ Must NOT import from: `infrastructure/`, `application/`, `api/`, `schemas/`

### `domain/interfaces/`
✅ May import: `typing.Protocol`, stdlib  
✅ May import from: `domain/models/`, `domain/value_objects/`  
❌ Must NOT import concrete implementations  

### `application/use_cases/`
✅ May import from: `domain/`, `application/dto/`  
❌ Must NOT import: `sqlalchemy`, `fastapi`, infrastructure modules  
❌ Must NOT construct concrete repos/providers — receive via constructor injection  

### `infrastructure/`
✅ May import from: `domain/`, `application/`, third-party libraries  
❌ Must NOT import from: `api/`, `schemas/`  

### `api/v1/`
✅ May import from: `application/use_cases/`, `schemas/`, `core/container.py`  
❌ Must NOT contain business logic, retrieval algorithms, or ranking logic  
❌ Must NOT import infrastructure classes directly (only via DI container)  

---

## Enforcement

These rules are enforced by:
1. **Code review** — any PR that violates these rules is rejected
2. **Import audit** — run `grep -r "from neuronvault.infrastructure" src/neuronvault/domain/` to verify domain purity
3. **Test isolation** — unit tests import only from `domain/` to verify no hidden infrastructure coupling

---

## Container as the Exception

`core/container.py` is the **single authorised exception** to the infrastructure import rule. It imports concrete implementations to wire the DI graph. All other code receives interfaces — never concrete classes.

```python
# ✅ Correct — use case receives IEmbeddingProvider interface
class WorkspaceSearchUseCase:
    def __init__(self, orchestrator: RetrievalOrchestrator): ...

# ✅ Correct — Container wires concrete class
container._embedding_provider = SentenceTransformerEmbeddingProvider(...)

# ❌ Wrong — use case imports concrete class
from neuronvault.infrastructure.ai_providers.embeddings.sentence_transformers import ...
```

# NeuronVault — Database Strategy

> Last updated: 2026-05-16

---

## Primary Store: SQLite + SQLAlchemy 2.0

SQLite is used for development and initial production deployments. The async engine uses **aiosqlite** (asyncio-native SQLite driver) with **WAL (Write-Ahead Logging)** mode for concurrent reads without blocking writes.

### Engine Configuration

```python
# Development / tests
DATABASE_URL = "sqlite+aiosqlite:///./data/neuronvault.db"

# Production (future)
DATABASE_URL = "postgresql+asyncpg://user:pass@host/neuronvault"
```

A **NullPool** is used for Alembic migration operations (synchronous SQLAlchemy) to prevent connection lock contention with the async pool.

---

## Schema

### Workspaces
```sql
CREATE TABLE workspaces (
    id TEXT PRIMARY KEY,          -- UUID string
    name TEXT NOT NULL UNIQUE,
    root_path TEXT NOT NULL,
    description TEXT,
    icon TEXT,
    status TEXT DEFAULT 'active', -- active | archived | error
    watch_config TEXT,            -- JSON blob
    total_files INTEGER DEFAULT 0,
    total_size_bytes INTEGER DEFAULT 0,
    indexed_files INTEGER DEFAULT 0,
    created_at DATETIME DEFAULT CURRENT_TIMESTAMP,
    updated_at DATETIME
);
```

### File Nodes
```sql
CREATE TABLE file_nodes (
    id TEXT PRIMARY KEY,          -- UUID string
    workspace_id TEXT NOT NULL REFERENCES workspaces(id),
    path TEXT NOT NULL,
    name TEXT NOT NULL,
    parent_id TEXT REFERENCES file_nodes(id),
    is_directory BOOLEAN DEFAULT FALSE,
    size_bytes INTEGER,
    content_hash TEXT,            -- SHA-256
    mime_type TEXT,
    is_indexed BOOLEAN DEFAULT FALSE,
    is_embedded BOOLEAN DEFAULT FALSE,  -- ← semantic indexing done
    summary TEXT,                 -- AI-generated (Phase 4)
    deleted_at DATETIME           -- soft-delete
);
```

### Document Chunks
```sql
CREATE TABLE document_chunks (
    id TEXT PRIMARY KEY,          -- UUID string
    file_id TEXT NOT NULL REFERENCES file_nodes(id),
    text TEXT NOT NULL,
    chunk_index INTEGER NOT NULL,
    metadata_json TEXT            -- {"start_char_index": N}
);
```

### FTS5 Virtual Table
```sql
CREATE VIRTUAL TABLE document_chunks_fts USING fts5(
    id UNINDEXED,
    text,
    tokenize="porter unicode61"
);
```

Three triggers keep the FTS index in sync:
- `trg_document_chunks_ai` — INSERT → FTS INSERT
- `trg_document_chunks_au` — UPDATE → FTS DELETE + INSERT
- `trg_document_chunks_ad` — DELETE → FTS DELETE

---

## Query Patterns

### Keyword Search (FTS5 BM25)
```sql
SELECT c.id, c.file_id, c.text, -fts.rank as score
FROM document_chunks c
JOIN document_chunks_fts fts ON c.id = fts.id
JOIN file_nodes fn ON c.file_id = fn.id
WHERE document_chunks_fts MATCH :query
  AND fn.workspace_id = :workspace_id
  AND fn.deleted_at IS NULL
ORDER BY fts.rank
LIMIT :limit OFFSET :offset
```

Note: FTS5 queries are sanitised before execution to strip special chars (`?!.,*^~`) that cause parse errors.

### Batch File Info Lookup (avoids N+1)
```sql
SELECT id, name, path
FROM file_nodes
WHERE id IN (:id1, :id2, ...)
```
Used by `SemanticRetrievalProvider` to enrich vector search results with file names/paths.

---

## Migration Strategy

Managed by **Alembic**:
- `alembic upgrade head` — applied automatically at startup in `development`
- In `production`, app validates schema currency before accepting traffic
- All schema changes via Alembic — never manual DDL

---

## Future: PostgreSQL + pgvector

The architecture supports a PostgreSQL swap with minimal changes:
1. Change `DATABASE_URL` to `postgresql+asyncpg://...`
2. Replace `InMemoryVectorStore`/`ChromaVectorStore` with a `PgVectorStore` implementation
3. FTS5 triggers replaced by PostgreSQL `tsvector` + `GIN` index
4. All domain models, use cases, and repositories remain unchanged

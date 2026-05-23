# NeuronVault — Event System

> Last updated: 2026-05-16

---

## Overview

NeuronVault uses an **in-process, async publish/subscribe event bus** for loose coupling between system components. The event bus allows the indexing worker, semantic worker, filesystem watcher, and WebSocket broadcaster to communicate without direct dependencies.

---

## Event Bus (`events/bus.py`)

```python
bus = EventBus()

# Subscribe
bus.subscribe(FileIndexed, semantic_worker.handle)

# Publish (awaitable)
await bus.publish(FileIndexed(file_id=file_id))
```

- Handlers are async coroutines
- Multiple handlers can subscribe to the same event type
- Publishing is fire-and-forget from the publisher's perspective
- Errors in handlers are logged but do not propagate to the publisher

---

## Domain Events

### File Lifecycle Events

| Event | Emitted When | Consumed By |
|---|---|---|
| `file.discovered` | File registered via API or filesystem watcher | `IndexingWorker` |
| `file.indexed` | FTS5 indexing complete, DB committed | `SemanticWorker`, WebSocket broadcaster |
| `file.embedded` | Vector embedding complete, DB committed | WebSocket broadcaster, (Phase 4: tagging agent) |
| `file.updated` | File content changed (hash mismatch re-index) | WebSocket broadcaster |
| `file.deleted` | Soft-delete applied | WebSocket broadcaster |

### System Events

| Event | Emitted When |
|---|---|
| `workspace.created` | Workspace creation confirmed |
| `workspace.updated` | Workspace metadata changed |
| `task.created` | Background task registered |
| `task.completed` | Background task succeeded |
| `task.failed` | Background task encountered error |

---

## Worker Integration

### file.indexed timing guarantee

`file.indexed` is emitted **after** the DB transaction commits `is_indexed=True`. This is a critical correctness guarantee — it ensures `SemanticWorker` always sees `is_indexed=True` when it loads the FileNode in response to this event. Before this fix (Phase 2), there was a race condition where the semantic worker could read the FileNode before the FTS commit completed.

```python
# IndexingWorker — correct ordering
await session.commit()           # ← FTS5 chunks committed, is_indexed=True
await bus.publish(FileIndexed(file_id=file_id))  # ← THEN emit
```

---

## WebSocket Broadcasting

The WebSocket endpoint (`/ws/events`) subscribes to all domain events and broadcasts them to connected clients. Clients can subscribe to specific topics:

```json
// Subscribe to file events only
{"action": "subscribe", "topic": "file.*"}

// Unsubscribe
{"action": "unsubscribe", "topic": "file.*"}
```

---

## Future: Redis Event Queue (Phase 4)

The current in-process `EventBus` works perfectly for single-node deployments. Phase 4 will add a Redis-backed queue for:
- Multi-worker / multi-process deployments
- Durable event replay on restart
- Rate-limited processing of large workspace ingestions

The swap will be transparent to all event publishers and subscribers — only the `Container.event_bus` binding changes.

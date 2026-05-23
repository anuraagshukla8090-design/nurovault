# NeuronVault — Observability

> Last updated: 2026-05-16

---

## Current State

Observability infrastructure is in place with stubs ready for activation. The core patterns are established — enabling production-grade monitoring requires only configuration changes and activating the wired-but-disabled components.

---

## Structured Logging (Active)

All logging uses **structlog** with JSON output.

```python
from neuronvault.core.logging import get_logger
logger = get_logger(__name__)

logger.info("retrieval.orchestrator.complete",
    workspace_id=str(query.workspace_id),
    effective_mode=effective_mode.value,
    hits=len(final_hits),
    has_more=has_more,
    latency_ms=round(total_ms, 2),
)
```

### Log Events

| Logger | Key Events |
|---|---|
| `retrieval.orchestrator` | `mode_resolved`, `complete` |
| `retrieval.keyword` | `hits` (count) |
| `retrieval.semantic` | `hits`, `embed_failed`, `vector_search_failed` |
| `retrieval.hybrid` | `raw_hits`, `semantic_unavailable` |
| `indexing.worker` | `file_queued`, `file_indexed`, `file_skipped` |
| `semantic.worker` | `embedding_started`, `embedding_complete`, `embedding_failed` |

Log level controlled by `APP_LOG_LEVEL` env var (default: `INFO`).

---

## Correlation IDs (Active)

Every HTTP request is assigned a `correlation_id` (from `X-Correlation-ID` header or auto-generated UUID). This ID is:
- Returned in the response headers
- Injected into all log statements for that request's lifecycle
- Included in all error responses

---

## Metrics (Stub — Not Active)

`MetricsRegistry` exists at `infrastructure/observability/metrics.py`. Enable:
```bash
METRICS_ENABLED=true
METRICS_PORT=9090
```

Planned metrics (Phase 4):
- `neuronvault_search_latency_ms` (histogram, by mode)
- `neuronvault_index_queue_depth` (gauge)
- `neuronvault_chunks_embedded_total` (counter)
- `neuronvault_embedding_errors_total` (counter)

---

## Tracing (Stub — Not Active)

`TracingManager` exists at `infrastructure/observability/tracing.py`. Enable:
```bash
TRACING_ENABLED=true
TRACING_ENDPOINT=http://localhost:4317  # OpenTelemetry collector
```

Spans will cover:
- HTTP request lifecycle
- Database query execution
- Embedding inference
- Vector store queries
- Retrieval orchestration

---

## Search Diagnostics (Active)

Every search response includes a `diagnostics` block — a built-in observability tool for retrieval quality:

```json
{
  "effective_mode": "hybrid",
  "semantic_available": true,
  "keyword_hits_fetched": 20,
  "semantic_hits_fetched": 20,
  "unique_chunks_after_fusion": 25,
  "rrf_k": 60,
  "rrf_keyword_weight": 0.3,
  "rrf_semantic_weight": 0.7,
  "embedding_model": "all-MiniLM-L6-v2",
  "query_token_count": 7,
  "query_is_question": true,
  "query_suggested_mode": "hybrid"
}
```

This powers developer dashboards, A/B testing, and latency observability without requiring external tooling.

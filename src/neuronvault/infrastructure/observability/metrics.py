"""
NeuronVault — Metrics Registry
=================================
Lightweight in-process metrics collection (Prometheus-compatible design).

Supports: counters, gauges, histograms.
When enabled=True, metrics are accumulated in-memory and exposed via
the /api/v1/system/metrics endpoint.

Design:
- Pure Python, zero external dependencies for the registry itself.
- Compatible shape with Prometheus client — easy to swap to prometheus_client
  when you want a /metrics scrape endpoint.
- All operations are synchronous (no I/O) and thread-safe via simple
  in-memory dicts (async access doesn't need locks for simple increments
  in CPython due to GIL, but we use explicit design for clarity).
"""

from __future__ import annotations

import time
from collections import defaultdict
from dataclasses import dataclass, field
from typing import Any


@dataclass
class Counter:
    """Monotonically increasing counter."""
    name: str
    description: str
    labels: dict[str, str] = field(default_factory=dict)
    _value: float = field(default=0.0, init=False, repr=False)

    def inc(self, amount: float = 1.0) -> None:
        self._value += amount

    @property
    def value(self) -> float:
        return self._value


@dataclass
class Gauge:
    """Value that can go up or down."""
    name: str
    description: str
    labels: dict[str, str] = field(default_factory=dict)
    _value: float = field(default=0.0, init=False, repr=False)

    def set(self, value: float) -> None:
        self._value = value

    def inc(self, amount: float = 1.0) -> None:
        self._value += amount

    def dec(self, amount: float = 1.0) -> None:
        self._value -= amount

    @property
    def value(self) -> float:
        return self._value


@dataclass
class Histogram:
    """Distribution of values (for latency, sizes, etc.)."""
    name: str
    description: str
    buckets: list[float] = field(default_factory=lambda: [
        0.005, 0.01, 0.025, 0.05, 0.1, 0.25, 0.5, 1.0, 2.5, 5.0, 10.0
    ])
    _observations: list[float] = field(default_factory=list, init=False, repr=False)

    def observe(self, value: float) -> None:
        self._observations.append(value)

    @property
    def count(self) -> int:
        return len(self._observations)

    @property
    def sum(self) -> float:
        return sum(self._observations)

    @property
    def mean(self) -> float:
        if not self._observations:
            return 0.0
        return self.sum / self.count

    def percentile(self, p: float) -> float:
        if not self._observations:
            return 0.0
        sorted_obs = sorted(self._observations)
        idx = int(len(sorted_obs) * p / 100)
        return sorted_obs[min(idx, len(sorted_obs) - 1)]


class MetricsRegistry:
    """Central registry for all application metrics."""

    def __init__(self, *, enabled: bool = True, namespace: str = "neuronvault") -> None:
        self._enabled = enabled
        self._namespace = namespace
        self._counters: dict[str, Counter] = {}
        self._gauges: dict[str, Gauge] = {}
        self._histograms: dict[str, Histogram] = {}
        self._start_time = time.time()

        # Built-in metrics
        if enabled:
            self._register_builtins()

    def _register_builtins(self) -> None:
        self.counter("events_emitted_total", "Total events emitted by the event bus")
        self.counter("events_handled_total", "Total event handler invocations")
        self.counter("db_queries_total", "Total database queries executed")
        self.gauge("active_websocket_connections", "Current WebSocket connections")
        self.gauge("task_queue_depth", "Current depth of the task queue")
        self.histogram("handler_duration_seconds", "Event handler execution duration")
        self.histogram("db_query_duration_seconds", "Database query execution duration")

    def counter(self, name: str, description: str = "") -> Counter:
        key = f"{self._namespace}_{name}"
        if key not in self._counters:
            self._counters[key] = Counter(name=key, description=description)
        return self._counters[key]

    def gauge(self, name: str, description: str = "") -> Gauge:
        key = f"{self._namespace}_{name}"
        if key not in self._gauges:
            self._gauges[key] = Gauge(name=key, description=description)
        return self._gauges[key]

    def histogram(self, name: str, description: str = "") -> Histogram:
        key = f"{self._namespace}_{name}"
        if key not in self._histograms:
            self._histograms[key] = Histogram(name=key, description=description)
        return self._histograms[key]

    def snapshot(self) -> dict[str, Any]:
        """Return a snapshot of all metrics for the /metrics endpoint."""
        if not self._enabled:
            return {"enabled": False}
        return {
            "uptime_seconds": round(time.time() - self._start_time, 2),
            "counters": {k: v.value for k, v in self._counters.items()},
            "gauges": {k: v.value for k, v in self._gauges.items()},
            "histograms": {
                k: {
                    "count": v.count,
                    "sum": round(v.sum, 4),
                    "mean": round(v.mean, 4),
                    "p50": round(v.percentile(50), 4),
                    "p95": round(v.percentile(95), 4),
                    "p99": round(v.percentile(99), 4),
                }
                for k, v in self._histograms.items()
            },
        }

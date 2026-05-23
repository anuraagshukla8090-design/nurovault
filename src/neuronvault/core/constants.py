"""
NeuronVault — Application-wide Constants
=========================================
Immutable values that are not configurable via environment.

Rationale: separating constants from config avoids accidental mutation
and makes magic values discoverable rather than scattered across modules.
"""

from __future__ import annotations

# ── Application ───────────────────────────────────────────────────────────────
APP_NAME: str = "NeuronVault"
APP_VERSION: str = "0.1.0"

# ── API ───────────────────────────────────────────────────────────────────────
API_V1_PREFIX: str = "/api/v1"
HEALTH_PATH: str = "/health"
WEBSOCKET_EVENTS_PATH: str = "/ws/events"
WEBSOCKET_CHAT_PATH: str = "/ws/chat"

# ── Event bus ─────────────────────────────────────────────────────────────────
EVENT_BUS_MAX_PENDING: int = 10_000   # Max queued events before back-pressure
EVENT_BUS_HANDLER_TIMEOUT: float = 30.0  # Seconds before a handler is killed

# ── Database ──────────────────────────────────────────────────────────────────
DB_NAMING_CONVENTION: dict[str, str] = {
    "ix": "ix_%(column_0_label)s",
    "uq": "uq_%(table_name)s_%(column_0_name)s",
    "ck": "ck_%(table_name)s_%(constraint_name)s",
    "fk": "fk_%(table_name)s_%(column_0_name)s_%(referred_table_name)s",
    "pk": "pk_%(table_name)s",
}

# ── Filesystem ────────────────────────────────────────────────────────────────
SUPPORTED_TEXT_EXTENSIONS: frozenset[str] = frozenset({
    ".txt", ".md", ".rst", ".csv", ".json", ".yaml", ".yml",
    ".toml", ".ini", ".cfg", ".log",
})
SUPPORTED_CODE_EXTENSIONS: frozenset[str] = frozenset({
    ".py", ".js", ".ts", ".jsx", ".tsx", ".go", ".rs", ".java",
    ".cpp", ".c", ".h", ".cs", ".rb", ".php", ".swift", ".kt",
    ".html", ".css", ".scss", ".sql", ".sh", ".bash",
})
SUPPORTED_DOC_EXTENSIONS: frozenset[str] = frozenset({
    ".pdf", ".docx", ".doc", ".odt", ".pptx", ".xlsx",
})
SUPPORTED_IMAGE_EXTENSIONS: frozenset[str] = frozenset({
    ".png", ".jpg", ".jpeg", ".gif", ".bmp", ".webp", ".svg", ".ico",
})
SUPPORTED_AUDIO_EXTENSIONS: frozenset[str] = frozenset({
    ".mp3", ".wav", ".flac", ".ogg", ".m4a", ".aac",
})
SUPPORTED_VIDEO_EXTENSIONS: frozenset[str] = frozenset({
    ".mp4", ".avi", ".mkv", ".mov", ".webm", ".flv",
})
SUPPORTED_ARCHIVE_EXTENSIONS: frozenset[str] = frozenset({
    ".zip", ".tar", ".gz", ".bz2", ".7z", ".rar", ".xz",
})

ALL_SUPPORTED_EXTENSIONS: frozenset[str] = (
    SUPPORTED_TEXT_EXTENSIONS
    | SUPPORTED_CODE_EXTENSIONS
    | SUPPORTED_DOC_EXTENSIONS
    | SUPPORTED_IMAGE_EXTENSIONS
    | SUPPORTED_AUDIO_EXTENSIONS
    | SUPPORTED_VIDEO_EXTENSIONS
    | SUPPORTED_ARCHIVE_EXTENSIONS
)

# ── Queue ─────────────────────────────────────────────────────────────────────
QUEUE_TASK_MAX_RETRIES: int = 3
QUEUE_TASK_RETRY_DELAY_S: float = 1.0  # Base delay (exponential backoff applied)

# ── Observability ─────────────────────────────────────────────────────────────
METRICS_NAMESPACE: str = "neuronvault"
TRACE_HEADER_NAME: str = "X-Correlation-ID"
SPAN_MAX_ATTRIBUTES: int = 64

# ── Workers ───────────────────────────────────────────────────────────────────
WORKER_SHUTDOWN_TIMEOUT_S: float = 15.0
SCHEDULER_TICK_INTERVAL_S: float = 1.0

"""
NeuronVault — Domain Exception Hierarchy
==========================================
Typed, structured exceptions for every domain concern.

Design decisions:
- All exceptions carry a machine-readable `code` (e.g. "FILE_NOT_FOUND").
  FastAPI exception handlers convert these to structured JSON responses with
  consistent shape — no ad-hoc error formatting anywhere else.
- Category hierarchy: NeuronVaultError → domain subclass → specific error.
  Catch broad (NeuronVaultError) at API boundaries; raise specific deep in
  business logic.
- `details` dict: optional typed payload for the client — never leaks stack
  traces.  Actual tracebacks go to structured logs only.
"""

from __future__ import annotations

from typing import Any


# ── Base ──────────────────────────────────────────────────────────────────────


class NeuronVaultError(Exception):
    """Root exception for all NeuronVault domain errors."""

    code: str = "INTERNAL_ERROR"
    http_status: int = 500

    def __init__(
        self,
        message: str,
        *,
        code: str | None = None,
        details: dict[str, Any] | None = None,
    ) -> None:
        super().__init__(message)
        self.message = message
        if code is not None:
            self.code = code
        self.details: dict[str, Any] = details or {}

    def to_dict(self) -> dict[str, Any]:
        return {
            "error": {
                "code": self.code,
                "message": self.message,
                "details": self.details,
            }
        }


# ── Configuration errors ──────────────────────────────────────────────────────


class ConfigurationError(NeuronVaultError):
    """Raised when the application cannot start due to bad config."""

    code = "CONFIGURATION_ERROR"
    http_status = 500


# ── Filesystem errors ─────────────────────────────────────────────────────────


class FilesystemError(NeuronVaultError):
    """Base class for filesystem-domain errors."""

    code = "FILESYSTEM_ERROR"
    http_status = 500


class FileNotFoundError(FilesystemError):  # noqa: A001 (shadow builtin intentionally)
    code = "FILE_NOT_FOUND"
    http_status = 404


class FileAlreadyExistsError(FilesystemError):
    code = "FILE_ALREADY_EXISTS"
    http_status = 409


class FilePermissionError(FilesystemError):
    code = "FILE_PERMISSION_DENIED"
    http_status = 403


class FileTooLargeError(FilesystemError):
    code = "FILE_TOO_LARGE"
    http_status = 413


class UnsafePathError(FilesystemError):
    """Raised when a path escapes the workspace root (path traversal guard)."""

    code = "UNSAFE_PATH"
    http_status = 400


class DestructiveOperationError(FilesystemError):
    """Raised when a destructive op is attempted without approval in safe-mode."""

    code = "DESTRUCTIVE_OPERATION_REQUIRES_APPROVAL"
    http_status = 422


# ── Workspace errors ──────────────────────────────────────────────────────────


class WorkspaceError(NeuronVaultError):
    code = "WORKSPACE_ERROR"
    http_status = 500


class WorkspaceNotFoundError(WorkspaceError):
    code = "WORKSPACE_NOT_FOUND"
    http_status = 404


class WorkspaceAlreadyExistsError(WorkspaceError):
    code = "WORKSPACE_ALREADY_EXISTS"
    http_status = 409


# ── Indexing errors ───────────────────────────────────────────────────────────


class IndexingError(NeuronVaultError):
    code = "INDEXING_ERROR"
    http_status = 500


class ParserNotFoundError(IndexingError):
    code = "PARSER_NOT_FOUND"
    http_status = 422


# ── Queue / task errors ───────────────────────────────────────────────────────


class TaskQueueError(NeuronVaultError):
    code = "TASK_QUEUE_ERROR"
    http_status = 500


class TaskNotFoundError(TaskQueueError):
    code = "TASK_NOT_FOUND"
    http_status = 404


class TaskQueueFullError(TaskQueueError):
    code = "TASK_QUEUE_FULL"
    http_status = 503


class InvalidTaskTransitionError(TaskQueueError):
    """Raised by state machine when a transition is not allowed."""

    code = "INVALID_TASK_TRANSITION"
    http_status = 422


# ── AI / Agent errors ─────────────────────────────────────────────────────────


class AIError(NeuronVaultError):
    code = "AI_ERROR"
    http_status = 500


class AgentNotFoundError(AIError):
    code = "AGENT_NOT_FOUND"
    http_status = 404


class ToolExecutionError(AIError):
    code = "TOOL_EXECUTION_ERROR"
    http_status = 500


class SafetyGuardrailError(AIError):
    """Raised when an AI action is blocked by safety validation."""

    code = "SAFETY_GUARDRAIL_TRIGGERED"
    http_status = 422


# ── Plugin errors ─────────────────────────────────────────────────────────────


class PluginError(NeuronVaultError):
    code = "PLUGIN_ERROR"
    http_status = 500


class PluginNotFoundError(PluginError):
    code = "PLUGIN_NOT_FOUND"
    http_status = 404


class PluginLoadError(PluginError):
    code = "PLUGIN_LOAD_ERROR"
    http_status = 500


# ── Retrieval errors ──────────────────────────────────────────────────────────


class RetrievalError(NeuronVaultError):
    code = "RETRIEVAL_ERROR"
    http_status = 500


class EmbeddingError(RetrievalError):
    code = "EMBEDDING_ERROR"
    http_status = 500


class VectorStoreError(RetrievalError):
    code = "VECTOR_STORE_ERROR"
    http_status = 500


# ── Validation / application errors ──────────────────────────────────────────


class ValidationError(NeuronVaultError):
    code = "VALIDATION_ERROR"
    http_status = 422


class NotFoundError(NeuronVaultError):
    """Generic 404 for use-case / application layer."""

    code = "NOT_FOUND"
    http_status = 404


class ConflictError(NeuronVaultError):
    """Generic 409."""

    code = "CONFLICT"
    http_status = 409


# ── Rename workflow errors ────────────────────────────────────────────────────


class RenameWorkflowError(NeuronVaultError):
    """Base class for rename workflow errors."""

    code = "RENAME_WORKFLOW_ERROR"
    http_status = 500


class RenameSessionNotFoundError(RenameWorkflowError):
    """Raised when a rename session is not found in the store."""

    code = "RENAME_SESSION_NOT_FOUND"
    http_status = 404


class RenameSessionInvalidStateError(RenameWorkflowError):
    """Raised when an operation is attempted on a session in the wrong state.

    Example: trying to commit a session still in DRAFT state.
    """

    code = "RENAME_SESSION_INVALID_STATE"
    http_status = 409


class RenameConflictError(RenameWorkflowError):
    """Raised when a rename is blocked by a detected conflict.

    This is raised at execution time if a conflict appears that was not
    present during preview (race condition), or if a blocking conflict
    was not resolved before commit was attempted.
    """

    code = "RENAME_CONFLICT"
    http_status = 409


class RenameUndoError(RenameWorkflowError):
    """Raised when an undo operation cannot be completed.

    Common causes:
    - File at new_path no longer exists.
    - File at original_path already exists (would overwrite).
    - Permission denied.
    """

    code = "RENAME_UNDO_ERROR"
    http_status = 422


# ── Workspace organization analysis errors ────────────────────────────────────


class WorkspaceAnalysisError(NeuronVaultError):
    """Base class for workspace organization analysis errors."""

    code = "WORKSPACE_ANALYSIS_ERROR"
    http_status = 500


class InsufficientEmbeddingsError(WorkspaceAnalysisError):
    """Raised when too few files are embedded for meaningful analysis.

    The analysis pipeline requires a minimum number of embedded files to
    produce meaningful semantic groups. When this threshold is not met, the
    caller should guide the user to index more files first.

    Attributes:
        embedded_count:  Number of currently embedded files.
        min_required:    Minimum number required for analysis.
    """

    code = "INSUFFICIENT_EMBEDDINGS"
    http_status = 422

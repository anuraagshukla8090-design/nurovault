"""
NeuronVault — Intelligence Layer Interfaces
============================================
Domain-level Protocols for the contextual file intelligence system.

All interfaces are structural Protocols — implementations do not need
to inherit from these classes.  This keeps the infrastructure layer
fully decoupled from the domain and allows lightweight mocking in tests.

Contracts defined here:
- IContextAssembler:           Gather workspace-aware context for a file.
- IIntelligenceSignalProvider: Pluggable signal source for the pipeline.
- IRenameEngine:               Generate structured rename candidates.
- IRenameSessionStore:         Active session lifecycle storage.
- IRenameHistoryStore:         Append-only committed rename log.
- IFileAction:                 Extensible safe file action contract.

Design note on pluggability:
    The signal-provider pattern (IIntelligenceSignalProvider) allows
    Phase 4c to inject an LLM-based signal source without modifying
    the orchestrator.  The orchestrator iterates over all registered
    providers and merges their outputs — adding a provider is additive,
    not a rewrite.

    IRenameSessionStore and IRenameHistoryStore are intentionally simple:
    the in-memory session store can be swapped for a persistent store
    without touching any use case or domain code.
"""

from __future__ import annotations

from typing import TYPE_CHECKING, Any, Protocol, runtime_checkable
from uuid import UUID

if TYPE_CHECKING:
    from neuronvault.domain.models.intelligence import (
        FileIntelligenceContext,
        FileIntelligenceResult,
        NamingConvention,
        RenameSuggestion,
        WorkspaceConventionSummary,
    )
    from neuronvault.domain.models.rename_workflow import (
        ConflictInfo,
        RenameHistoryRecord,
        RenameOperation,
        RenameSession,
    )


@runtime_checkable
class IContextAssembler(Protocol):
    """Assembles workspace-aware context for a single file.

    The assembler is the intelligence layer's equivalent of the
    RetrievalOrchestrator — it gathers all available signals about
    a file's semantic position in its workspace.

    Implementations may use vector stores, FTS repositories, and
    relational repositories.  They must be async-safe and stateless
    (one instance can serve multiple concurrent requests).
    """

    async def assemble(
        self,
        file_id: UUID,
        workspace_id: UUID,
        *,
        neighbor_limit: int = 10,
        chunk_limit: int = 3,
    ) -> "FileIntelligenceContext":
        """Assemble intelligence context for the given file.

        Args:
            file_id:        The file to analyse.
            workspace_id:   Workspace scope for neighbor search.
            neighbor_limit: Maximum semantic neighbors to retrieve.
            chunk_limit:    Maximum own chunks to include as representative
                            content.

        Returns:
            FileIntelligenceContext with all available signals populated.
            If the file is not indexed, returns a minimal context with
            empty neighbors and low quality score.

        Raises:
            NotFoundError: If file_id does not exist in the workspace.
        """
        ...


@runtime_checkable
class IIntelligenceSignalProvider(Protocol):
    """A pluggable source of intelligence signals for a given context.

    Signal providers are registered with IntelligenceOrchestrator and
    called in sequence.  Each provider adds a list of typed signals to
    the orchestrator's accumulator.

    Examples of signal providers:
    - NamingConventionProvider → list[NamingConvention]
    - DuplicateDetectionProvider → list[DuplicateSignal]
    - LLMSummarizationProvider (Phase 4b) → augmented context

    The return type is ``list[Any]`` because different providers produce
    different signal types.  The orchestrator routes outputs by type.
    """

    @property
    def signal_type(self) -> str:
        """A stable string key identifying what this provider produces.

        Examples: "naming_conventions", "duplicate_signals", "llm_tags"
        Used by the orchestrator for routing and diagnostics.
        """
        ...

    async def analyze(
        self,
        context: "FileIntelligenceContext",
    ) -> list[Any]:
        """Run analysis and return structured signal objects.

        Must not raise — return an empty list on failure and log the error.
        """
        ...


@runtime_checkable
class IRenameEngine(Protocol):
    """Generates ranked rename suggestions from a FileIntelligenceContext.

    Implementations must be:
    - Deterministic: same input → same output (no randomness)
    - Explainable: every suggestion carries a RenameScoreBreakdown
    - Async-safe: callable from async contexts (may be pure sync internally)
    """

    async def suggest(
        self,
        context: "FileIntelligenceContext",
        *,
        max_suggestions: int = 5,
        min_confidence: float = 0.0,
    ) -> "list[RenameSuggestion]":
        """Generate rename suggestions sorted by confidence descending.

        Args:
            context:         Assembled intelligence context for the target file.
            max_suggestions: Maximum number of suggestions to return.
            min_confidence:  Filter out suggestions below this threshold.

        Returns:
            list[RenameSuggestion] sorted by confidence desc.
            May be empty if no good candidates can be generated.
        """
        ...


@runtime_checkable
class INamingAnalyzer(Protocol):
    """Infers naming conventions from a set of file names.

    This is intentionally a pure analysis interface — no I/O.
    The concrete implementation is fully deterministic and unit-testable
    without any fixtures.
    """

    def detect_style(self, name: str) -> str:
        """Classify a single file name stem into a NamingStyle.

        Args:
            name: The file name stem (no extension, no path).

        Returns:
            NamingStyle string value.
        """
        ...

    def analyze_names(
        self,
        names: list[str],
        *,
        category_filter: str | None = None,
    ) -> "list[NamingConvention]":
        """Infer naming conventions from a list of file name stems.

        Args:
            names:           List of file name stems to analyse.
            category_filter: If provided, tag conventions with this scope.

        Returns:
            list[NamingConvention] sorted by confidence desc.
        """
        ...

    def apply_style(self, stem: str, target_style: str) -> str:
        """Rewrite a name stem to conform to the target naming style.

        Examples:
            apply_style("myFileName",  "snake_case")  → "my_file_name"
            apply_style("my_file",     "PascalCase")  → "MyFile"
            apply_style("MyFile",      "kebab-case")  → "my-file"

        Returns the transformed stem.  If transformation is not possible
        (e.g. empty string), returns the original stem unchanged.
        """
        ...


# ── Rename workflow store interfaces ──────────────────────────────────────────


@runtime_checkable
class IRenameSessionStore(Protocol):
    """Storage contract for active rename sessions.

    The in-memory implementation (InMemoryRenameSessionStore) satisfies
    this contract for Phase 4b.  A persistent SQLite implementation
    can be swapped in by changing the container binding only.

    All methods are async to support both in-memory and I/O-backed stores
    without interface changes.
    """

    async def create(self, session: "RenameSession") -> None:
        """Store a new session.

        Raises:
            ConflictError: If a session with the same session_id exists.
        """
        ...

    async def get(self, session_id: UUID) -> "RenameSession | None":
        """Return the session, or None if not found."""
        ...

    async def update(self, session: "RenameSession") -> None:
        """Persist mutations to an existing session.

        Raises:
            NotFoundError: If session_id is not in the store.
        """
        ...

    async def delete(self, session_id: UUID) -> None:
        """Remove a session from the store (terminal state cleanup)."""
        ...

    async def list_by_workspace(self, workspace_id: UUID) -> "list[RenameSession]":
        """Return all active sessions for a workspace."""
        ...


@runtime_checkable
class IRenameHistoryStore(Protocol):
    """Append-only log of committed rename records.

    Records are never mutated after creation — undo writes a NEW record
    referencing the original.  This preserves full audit lineage.
    """

    async def append(self, record: "RenameHistoryRecord") -> None:
        """Append a new history record."""
        ...

    async def get(self, record_id: UUID) -> "RenameHistoryRecord | None":
        """Return a record by its record_id."""
        ...

    async def get_by_operation(self, operation_id: UUID) -> "RenameHistoryRecord | None":
        """Return the record for a given operation_id, or None."""
        ...

    async def list_by_session(
        self, session_id: UUID
    ) -> "list[RenameHistoryRecord]":
        """Return all history records for a committed session."""
        ...

    async def list_by_file(
        self, file_id: UUID, *, limit: int = 20
    ) -> "list[RenameHistoryRecord]":
        """Return the rename history for a specific file, newest first."""
        ...


@runtime_checkable
class IFileAction(Protocol):
    """Extensible contract for safe, reversible file actions.

    Rename is the first implementation.  Future actions (move, archive,
    tag, organize) will implement this same protocol, sharing the
    preview/execute/undo cycle without any orchestrator changes.

    Design invariants:
    - ``preview`` is side-effect free — never modifies disk or DB.
    - ``execute`` mutates disk atomically, then updates DB.
    - ``undo`` performs the logical inverse of ``execute``.
    - All methods are async and workspace-root-safe.
    """

    @property
    def action_type(self) -> str:
        """Stable string key for this action type, e.g. 'rename'."""
        ...

    async def preview(
        self,
        operation: "RenameOperation",
        workspace_root: Any,  # pathlib.Path — avoided import for Protocol cleanliness
    ) -> "list[ConflictInfo]":
        """Simulate the action and return any detected conflicts.

        Must never raise — return conflicts instead of exceptions.
        An empty list means the operation is safe to execute.
        """
        ...

    async def execute(
        self,
        operation: "RenameOperation",
        workspace_root: Any,
    ) -> "RenameHistoryRecord":
        """Execute the action on the filesystem and update the DB.

        Raises:
            RenameConflictError: If a conflict is detected at execution time
                that was not present during preview (race condition).
            UnsafePathError: If the target path escapes workspace root.
            FilesystemError: On any OS-level rename failure.
        """
        ...

    async def undo(
        self,
        record: "RenameHistoryRecord",
        workspace_root: Any,
    ) -> None:
        """Perform the logical inverse of execute.

        Raises:
            RenameUndoError: If the file at new_path no longer exists
                or cannot be reverted.
        """
        ...

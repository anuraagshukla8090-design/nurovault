"""
NeuronVault — Rename Workflow Use Cases
========================================
Application-layer orchestrators for the interactive rename workflow.

Use cases (6 total):
1. CreateRenameSessionUseCase     — analyse files, build session with operations
2. PreviewRenameSessionUseCase    — simulate all operations, detect conflicts
3. CommitRenameSessionUseCase     — apply PREVIEW_PASSED ops to disk
4. UndoRenameOperationUseCase     — revert a committed rename via history record
5. GetRenameSessionUseCase        — return current session state
6. GetRenameSuggestionsGroupedUseCase — batch recommendations grouped by tier/dir

Design rules:
- Depend on domain interfaces and IntelligenceOrchestrator via constructor.
- Accept/return DTOs only — never raw domain objects to callers.
- All use cases are async-first and stateless after construction.
- Session state mutations are performed via RenameSessionStateMachine only.
- EventBus events are emitted after domain state is fully updated.
"""

from __future__ import annotations

import time
from pathlib import Path
from uuid import UUID

from neuronvault.application.dto.rename_workflow import (
    GroupedRecommendationsDTO,
    RenameCommitResultDTO,
    RenameHistoryRecordDTO,
    RenamePreviewResultDTO,
    RenameSessionDTO,
    UndoResultDTO,
)
from neuronvault.core.exceptions import NotFoundError, RenameSessionInvalidStateError, RenameSessionNotFoundError
from neuronvault.core.logging import get_logger
from neuronvault.domain.events.rename_events import (
    RenameConflictDetected,
    RenameOperationApplied,
    RenameOperationUndone,
    RenameSessionAbandoned,
    RenameSessionCommitted,
    RenameSessionCreated,
    RenameSessionPreviewReady,
)
from neuronvault.domain.models.rename_workflow import (
    GroupedRenameRecommendations,
    RenameAuditEntry,
    RenameCommitResult,
    RenameDecision,
    RenameGroup,
    RenameOperation,
    RenameOperationStatus,
    RenameSession,
    RenameSessionState,
)
from neuronvault.domain.state_machines.rename_session_sm import RenameSessionStateMachine
from neuronvault.domain.value_objects.identifiers import WorkspaceId

from typing import TYPE_CHECKING

if TYPE_CHECKING:
    from neuronvault.domain.interfaces.file_node_repository import IFileNodeRepository
    from neuronvault.domain.interfaces.workspace_repository import IWorkspaceRepository
    from neuronvault.events.bus import EventBus
    from neuronvault.infrastructure.intelligence.orchestrator import IntelligenceOrchestrator
    from neuronvault.infrastructure.intelligence.rename_history_store import SQLiteRenameHistoryStore
    from neuronvault.infrastructure.intelligence.rename_preview_engine import RenamePreviewEngine
    from neuronvault.infrastructure.intelligence.rename_session_store import InMemoryRenameSessionStore
    from neuronvault.infrastructure.intelligence.safe_rename_executor import SafeRenameExecutor

logger = get_logger(__name__)

# Default batch cap per session (configurable, matches plan)
_DEFAULT_MAX_OPERATIONS = 100
# Default min confidence for session creation
_DEFAULT_MIN_CONFIDENCE = 0.50


# ── 1. CreateRenameSessionUseCase ─────────────────────────────────────────────


class CreateRenameSessionUseCase:
    """Analyse a list of files and build a rename session with proposed operations.

    For each file_id:
      1. Run IntelligenceOrchestrator.analyze() to get FileIntelligenceResult
      2. Pick the best suggestion above min_confidence
      3. Create a RenameOperation from that suggestion
      4. Store the session

    Returns RenameSessionDTO ready for the API response.
    """

    def __init__(
        self,
        orchestrator: "IntelligenceOrchestrator",
        session_store: "InMemoryRenameSessionStore",
        workspace_repo: "IWorkspaceRepository",
        file_repo: "IFileNodeRepository",
        event_bus: "EventBus",
    ) -> None:
        self._orchestrator = orchestrator
        self._session_store = session_store
        self._workspace_repo = workspace_repo
        self._file_repo = file_repo
        self._event_bus = event_bus

    async def execute(
        self,
        workspace_id: str,
        file_ids: list[str],
        *,
        min_confidence: float = _DEFAULT_MIN_CONFIDENCE,
        max_operations: int = _DEFAULT_MAX_OPERATIONS,
    ) -> RenameSessionDTO:
        ws_id = await self._validate_workspace(workspace_id)
        ws_uuid = UUID(str(ws_id))

        # Cap file list
        file_ids = file_ids[:max_operations]

        session = RenameSession.create(workspace_id=ws_uuid)

        for file_id_str in file_ids:
            try:
                fid = UUID(file_id_str)
            except ValueError:
                logger.warning("rename_session.invalid_file_id", file_id=file_id_str)
                continue

            try:
                result = await self._orchestrator.analyze(
                    fid,
                    ws_uuid,
                    max_suggestions=1,
                    min_confidence=min_confidence,
                )
            except Exception as exc:
                logger.warning(
                    "rename_session.analyze_failed",
                    file_id=file_id_str,
                    error=str(exc),
                )
                continue

            if not result.rename_suggestions:
                continue

            best = result.rename_suggestions[0]
            node = await self._file_repo.get_by_id(
                __import__("neuronvault.domain.value_objects.identifiers", fromlist=["FileId"]).FileId(fid)
            )
            if node is None:
                continue

            op = RenameOperation.create(
                session_id=session.session_id,
                file_id=fid,
                file_path=Path(node.path),
                original_name=node.name,
                proposed_name=best.full_name,
                source_suggestion=best,
            )
            session.add_operation(op)

        await self._session_store.create(session)

        await self._event_bus.emit(
            RenameSessionCreated(
                session_id=str(session.session_id),
                workspace_id=str(ws_uuid),
                operation_count=session.operation_count,
                min_confidence=min_confidence,
            )
        )

        logger.info(
            "rename_session.created",
            session_id=str(session.session_id),
            workspace_id=workspace_id,
            operations=session.operation_count,
        )

        return RenameSessionDTO.from_domain(session)

    async def _validate_workspace(self, workspace_id: str) -> WorkspaceId:
        try:
            ws_id = WorkspaceId.from_str(workspace_id)
        except (ValueError, AttributeError):
            raise NotFoundError(
                f"Workspace {workspace_id!r} not found.",
                details={"workspace_id": workspace_id},
            )
        workspace = await self._workspace_repo.get_by_id(ws_id)
        if workspace is None:
            raise NotFoundError(
                f"Workspace {workspace_id!r} not found.",
                details={"workspace_id": workspace_id},
            )
        return ws_id


# ── 2. PreviewRenameSessionUseCase ────────────────────────────────────────────


class PreviewRenameSessionUseCase:
    """Run conflict simulation for all operations in a session.

    Transitions the session:
      DRAFT → PREVIEW_PENDING → PREVIEW_READY (no blocking conflicts)
                              → DRAFT         (has blocking conflicts)

    Returns RenamePreviewResultDTO.
    """

    def __init__(
        self,
        session_store: "InMemoryRenameSessionStore",
        preview_engine: "RenamePreviewEngine",
        workspace_repo: "IWorkspaceRepository",
        event_bus: "EventBus",
    ) -> None:
        self._session_store = session_store
        self._preview_engine = preview_engine
        self._workspace_repo = workspace_repo
        self._event_bus = event_bus

    async def execute(
        self,
        workspace_id: str,
        session_id: str,
    ) -> RenamePreviewResultDTO:
        session = await self._load_session(session_id)
        self._assert_state(session, RenameSessionState.DRAFT, "preview")

        workspace = await self._load_workspace(workspace_id)
        workspace_root = workspace.root_path

        sm = RenameSessionStateMachine.for_session(session)
        await sm.submit_for_preview()
        await self._session_store.update(session)

        # Run simulation
        preview_result = await self._preview_engine.simulate_session(
            session, workspace_root
        )
        session.last_preview = preview_result

        # Transition based on outcome
        if preview_result.has_blocking_conflicts:
            await sm.preview_complete_conflicts()
        else:
            await sm.preview_complete_ok()
        await self._session_store.update(session)

        # Emit conflict events for each blocking conflict
        for op in session.operations:
            for conflict in op.conflict_infos:
                if conflict.is_blocking:
                    await self._event_bus.emit(
                        RenameConflictDetected(
                            operation_id=str(op.operation_id),
                            session_id=str(session.session_id),
                            workspace_id=workspace_id,
                            conflict_type=conflict.conflict_type,
                            conflicting_path=conflict.conflicting_path,
                            message=conflict.message,
                        )
                    )

        await self._event_bus.emit(
            RenameSessionPreviewReady(
                session_id=str(session.session_id),
                workspace_id=workspace_id,
                ready_count=preview_result.ready_count,
                conflict_count=preview_result.conflict_count,
                warning_count=preview_result.warning_count,
                has_blocking_conflicts=preview_result.has_blocking_conflicts,
            )
        )

        return RenamePreviewResultDTO.from_domain(preview_result)

    async def _load_session(self, session_id: str) -> RenameSession:
        try:
            sid = UUID(session_id)
        except ValueError:
            raise RenameSessionNotFoundError(
                f"Invalid session ID: {session_id!r}",
                details={"session_id": session_id},
            )
        session = await self._session_store.get(sid)
        if session is None:
            raise RenameSessionNotFoundError(
                f"Rename session {session_id!r} not found.",
                details={"session_id": session_id},
            )
        return session

    async def _load_workspace(self, workspace_id: str):
        ws_id = WorkspaceId.from_str(workspace_id)
        workspace = await self._workspace_repo.get_by_id(ws_id)
        if workspace is None:
            raise NotFoundError(f"Workspace {workspace_id!r} not found.")
        return workspace

    @staticmethod
    def _assert_state(
        session: RenameSession,
        expected: RenameSessionState,
        operation: str,
    ) -> None:
        if session.state != expected:
            raise RenameSessionInvalidStateError(
                f"Cannot {operation} a session in state '{session.state}'. "
                f"Expected state: '{expected}'.",
                details={
                    "session_id": str(session.session_id),
                    "current_state": session.state,
                    "expected_state": expected,
                },
            )


# ── 3. CommitRenameSessionUseCase ─────────────────────────────────────────────


class CommitRenameSessionUseCase:
    """Apply all PREVIEW_PASSED operations to the filesystem.

    For each ready operation:
      1. SafeRenameExecutor.execute() → atomic rename + DB update + reindex event
      2. history_store.append(record)
      3. history_store.append_audit_entry(ACCEPTED)

    Returns RenameCommitResultDTO.
    """

    def __init__(
        self,
        session_store: "InMemoryRenameSessionStore",
        history_store: "SQLiteRenameHistoryStore",
        executor: "SafeRenameExecutor",
        workspace_repo: "IWorkspaceRepository",
        file_repo: "IFileNodeRepository",
        event_bus: "EventBus",
    ) -> None:
        self._session_store = session_store
        self._history_store = history_store
        self._executor = executor
        self._workspace_repo = workspace_repo
        self._file_repo = file_repo
        self._event_bus = event_bus

    async def execute(
        self,
        workspace_id: str,
        session_id: str,
        *,
        operation_ids: list[str] | None = None,
    ) -> RenameCommitResultDTO:
        session = await self._load_session(session_id)

        if session.state != RenameSessionState.PREVIEW_READY:
            raise RenameSessionInvalidStateError(
                f"Cannot commit session in state '{session.state}'. "
                "Run preview first.",
                details={"current_state": session.state},
            )

        workspace = await self._load_workspace(workspace_id)
        workspace_root = workspace.root_path
        ws_uuid = UUID(workspace_id) if self._is_valid_uuid(workspace_id) else session.workspace_id

        # Determine target operations
        target_ops = session.get_ready_operations()
        if operation_ids is not None:
            id_set = {UUID(oid) for oid in operation_ids if self._is_valid_uuid(oid)}
            target_ops = [op for op in target_ops if op.operation_id in id_set]

        applied = 0
        skipped = 0
        failed: list[tuple[UUID, str]] = []

        for op in target_ops:
            try:
                record = await self._executor.execute(
                    op,
                    workspace_root,
                    file_repo=self._file_repo,
                )
                await self._history_store.append(record)

                # Write audit entry
                audit = RenameAuditEntry.create(
                    session_id=session.session_id,
                    file_id=op.file_id,
                    original_name=op.original_name,
                    suggested_name=op.proposed_name,
                    decision=RenameDecision.ACCEPTED,
                    source_suggestion=op.source_suggestion,
                )
                await self._history_store.append_audit_entry(audit)

                await self._event_bus.emit(
                    RenameOperationApplied(
                        operation_id=str(op.operation_id),
                        session_id=str(session.session_id),
                        workspace_id=workspace_id,
                        file_id=str(op.file_id),
                        original_path=str(op.file_path),
                        new_path=str(op.proposed_path),
                        original_name=op.original_name,
                        new_name=op.proposed_name,
                        record_id=str(record.record_id),
                    )
                )
                applied += 1

            except Exception as exc:
                logger.error(
                    "rename_commit.operation_failed",
                    operation_id=str(op.operation_id),
                    error=str(exc),
                    exc_info=True,
                )
                failed.append((op.operation_id, str(exc)))

        # Count skipped (non-ready) ops
        skipped = len(session.operations) - len(target_ops) - len(failed)

        # Transition session to COMMITTED
        sm = RenameSessionStateMachine.for_session(session)
        await sm.confirm_commit()
        await self._session_store.update(session)

        from datetime import datetime, timezone
        commit_time = session.committed_at or datetime.now(tz=timezone.utc)

        result = RenameCommitResult(
            session_id=session.session_id,
            applied_count=applied,
            skipped_count=max(0, skipped),
            failed_operations=failed,
            committed_at=commit_time,
        )

        await self._event_bus.emit(
            RenameSessionCommitted(
                session_id=str(session.session_id),
                workspace_id=workspace_id,
                applied_count=applied,
                skipped_count=max(0, skipped),
            )
        )

        logger.info(
            "rename_session.committed",
            session_id=session_id,
            applied=applied,
            skipped=skipped,
            failed=len(failed),
        )

        return RenameCommitResultDTO.from_domain(result)

    async def _load_session(self, session_id: str) -> RenameSession:
        try:
            sid = UUID(session_id)
        except ValueError:
            raise RenameSessionNotFoundError(f"Invalid session ID: {session_id!r}")
        session = await self._session_store.get(sid)
        if session is None:
            raise RenameSessionNotFoundError(f"Session {session_id!r} not found.")
        return session

    async def _load_workspace(self, workspace_id: str):
        try:
            ws_id = WorkspaceId.from_str(workspace_id)
        except Exception:
            raise NotFoundError(f"Workspace {workspace_id!r} not found.")
        workspace = await self._workspace_repo.get_by_id(ws_id)
        if workspace is None:
            raise NotFoundError(f"Workspace {workspace_id!r} not found.")
        return workspace

    @staticmethod
    def _is_valid_uuid(s: str) -> bool:
        try:
            UUID(s)
            return True
        except ValueError:
            return False


# ── 4. UndoRenameOperationUseCase ─────────────────────────────────────────────


class UndoRenameOperationUseCase:
    """Revert a committed rename via its RenameHistoryRecord.

    Looks up the record, calls SafeRenameExecutor.undo(), emits event.
    Returns UndoResultDTO.
    """

    def __init__(
        self,
        history_store: "SQLiteRenameHistoryStore",
        executor: "SafeRenameExecutor",
        workspace_repo: "IWorkspaceRepository",
        file_repo: "IFileNodeRepository",
        event_bus: "EventBus",
    ) -> None:
        self._history_store = history_store
        self._executor = executor
        self._workspace_repo = workspace_repo
        self._file_repo = file_repo
        self._event_bus = event_bus

    async def execute(
        self,
        workspace_id: str,
        record_id: str,
    ) -> UndoResultDTO:
        try:
            rid = UUID(record_id)
        except ValueError:
            raise NotFoundError(f"Invalid record ID: {record_id!r}")

        record = await self._history_store.get(rid)
        if record is None:
            raise NotFoundError(
                f"Rename history record {record_id!r} not found.",
                details={"record_id": record_id},
            )

        workspace = await self._load_workspace(workspace_id)
        workspace_root = workspace.root_path
        ws_uuid = UUID(workspace_id) if self._is_valid_uuid(workspace_id) else record.session_id

        result = await self._executor.undo(
            record,
            workspace_root,
            file_repo=self._file_repo,
            workspace_id=ws_uuid,
        )

        await self._event_bus.emit(
            RenameOperationUndone(
                operation_id=str(record.operation_id),
                record_id=str(record.record_id),
                workspace_id=workspace_id,
                file_id=str(record.file_id),
                reverted_to=str(result.reverted_to),
                content_changed_warning=result.content_changed_warning,
            )
        )

        logger.info(
            "rename_undo.complete",
            record_id=record_id,
            reverted_to=str(result.reverted_to),
        )

        return UndoResultDTO.from_domain(result)

    async def _load_workspace(self, workspace_id: str):
        try:
            ws_id = WorkspaceId.from_str(workspace_id)
        except Exception:
            raise NotFoundError(f"Workspace {workspace_id!r} not found.")
        workspace = await self._workspace_repo.get_by_id(ws_id)
        if workspace is None:
            raise NotFoundError(f"Workspace {workspace_id!r} not found.")
        return workspace

    @staticmethod
    def _is_valid_uuid(s: str) -> bool:
        try:
            UUID(s)
            return True
        except ValueError:
            return False


# ── 5. GetRenameSessionUseCase ────────────────────────────────────────────────


class GetRenameSessionUseCase:
    """Return the current state of a rename session."""

    def __init__(self, session_store: "InMemoryRenameSessionStore") -> None:
        self._session_store = session_store

    async def execute(self, session_id: str) -> RenameSessionDTO:
        try:
            sid = UUID(session_id)
        except ValueError:
            raise RenameSessionNotFoundError(f"Invalid session ID: {session_id!r}")

        session = await self._session_store.get(sid)
        if session is None:
            raise RenameSessionNotFoundError(
                f"Rename session {session_id!r} not found.",
                details={"session_id": session_id},
            )
        return RenameSessionDTO.from_domain(session)


# ── 6. AbandonRenameSessionUseCase ───────────────────────────────────────────


class AbandonRenameSessionUseCase:
    """Abandon a rename session — transitions to ABANDONED and removes from store."""

    def __init__(
        self,
        session_store: "InMemoryRenameSessionStore",
        event_bus: "EventBus",
    ) -> None:
        self._session_store = session_store
        self._event_bus = event_bus

    async def execute(self, workspace_id: str, session_id: str) -> dict:
        try:
            sid = UUID(session_id)
        except ValueError:
            raise RenameSessionNotFoundError(f"Invalid session ID: {session_id!r}")

        session = await self._session_store.get(sid)
        if session is None:
            raise RenameSessionNotFoundError(f"Session {session_id!r} not found.")

        sm = RenameSessionStateMachine.for_session(session)
        await sm.abandon()
        await self._session_store.update(session)

        await self._event_bus.emit(
            RenameSessionAbandoned(
                session_id=str(session.session_id),
                workspace_id=workspace_id,
                reason="user_cancelled",
            )
        )

        logger.info("rename_session.abandoned", session_id=session_id)
        return {"session_id": session_id, "state": "abandoned"}


# ── 7. GetRenameSuggestionsGroupedUseCase ─────────────────────────────────────


class GetRenameSuggestionsGroupedUseCase:
    """Scan workspace files and return grouped rename recommendations.

    Groups by confidence tier: strong (≥0.85), good (≥0.65), fair (≥0.50).
    Each group contains RenameOperation objects (not yet persisted to a session).

    Returns GroupedRecommendationsDTO.
    """

    def __init__(
        self,
        orchestrator: "IntelligenceOrchestrator",
        workspace_repo: "IWorkspaceRepository",
        file_repo: "IFileNodeRepository",
    ) -> None:
        self._orchestrator = orchestrator
        self._workspace_repo = workspace_repo
        self._file_repo = file_repo

    async def execute(
        self,
        workspace_id: str,
        *,
        min_confidence: float = _DEFAULT_MIN_CONFIDENCE,
        max_files: int = 50,
        group_by: str = "confidence",  # "confidence" | "directory"
    ) -> GroupedRecommendationsDTO:
        start = time.perf_counter()

        ws_id = WorkspaceId.from_str(workspace_id)
        ws_uuid = UUID(workspace_id) if self._is_valid_uuid(workspace_id) else UUID(str(ws_id))

        workspace = await self._workspace_repo.get_by_id(ws_id)
        if workspace is None:
            raise NotFoundError(f"Workspace {workspace_id!r} not found.")

        # Load files to analyse
        nodes = await self._file_repo.list_by_workspace(ws_id, limit=max_files, offset=0)
        file_nodes = [n for n in nodes if not n.is_directory and not n.is_deleted]

        # Fake session_id for operation grouping (operations are not stored)
        import uuid
        fake_session_id = uuid.uuid4()

        all_ops: list[RenameOperation] = []
        analysed = 0

        for node in file_nodes:
            try:
                fid = UUID(str(node.id))
                result = await self._orchestrator.analyze(
                    fid, ws_uuid,
                    max_suggestions=1,
                    min_confidence=min_confidence,
                )
                if result.rename_suggestions:
                    best = result.rename_suggestions[0]
                    op = RenameOperation.create(
                        session_id=fake_session_id,
                        file_id=fid,
                        file_path=Path(node.path),
                        original_name=node.name,
                        proposed_name=best.full_name,
                        source_suggestion=best,
                    )
                    all_ops.append(op)
                analysed += 1
            except Exception as exc:
                logger.debug(
                    "grouped_recs.file_skipped",
                    file_id=str(node.id),
                    error=str(exc),
                )

        groups = self._build_confidence_groups(all_ops, ws_uuid)
        elapsed_ms = round((time.perf_counter() - start) * 1000, 2)

        result_domain = GroupedRenameRecommendations(
            workspace_id=ws_uuid,
            groups=groups,
            total_files_analysed=analysed,
            total_suggestions=len(all_ops),
            analysis_time_ms=elapsed_ms,
        )

        return GroupedRecommendationsDTO.from_domain(result_domain)

    def _build_confidence_groups(
        self,
        ops: list[RenameOperation],
        workspace_id: UUID,
    ) -> list[RenameGroup]:
        tiers = {
            "strong": ("strong", "Strong Suggestions (≥0.85 confidence)", []),
            "good":   ("good",   "Good Suggestions (0.65–0.85 confidence)", []),
            "fair":   ("fair",   "Fair Suggestions (0.50–0.65 confidence)", []),
        }
        for op in ops:
            tier = op.source_suggestion.confidence_tier
            if tier in tiers:
                tiers[tier][2].append(op)

        groups: list[RenameGroup] = []
        for tier_key, (gkey, label, tier_ops) in tiers.items():
            if tier_ops:
                groups.append(RenameGroup(
                    group_key=f"confidence:{gkey}",
                    group_label=label,
                    group_type="confidence",
                    operations=tier_ops,
                ))
        return groups

    @staticmethod
    def _is_valid_uuid(s: str) -> bool:
        try:
            UUID(s)
            return True
        except ValueError:
            return False


# ── 8. GetRenameHistoryUseCase ────────────────────────────────────────────────


class GetRenameHistoryUseCase:
    """Return rename history records for a workspace (paginated)."""

    def __init__(self, history_store: "SQLiteRenameHistoryStore") -> None:
        self._history_store = history_store

    async def execute(
        self,
        workspace_id: str,
        session_id: str | None = None,
        file_id: str | None = None,
        limit: int = 20,
    ) -> list[RenameHistoryRecordDTO]:
        if session_id:
            try:
                sid = UUID(session_id)
            except ValueError:
                return []
            records = await self._history_store.list_by_session(sid)
        elif file_id:
            try:
                fid = UUID(file_id)
            except ValueError:
                return []
            records = await self._history_store.list_by_file(fid, limit=limit)
        else:
            return []

        return [RenameHistoryRecordDTO.from_domain(r) for r in records[:limit]]


"""
NeuronVault — Rename Preview Engine
=====================================
Deterministic simulation of a full rename session before any disk I/O.

The preview engine runs a pure dry-run simulation for every PENDING operation
in a session, detecting all conflicts without touching the filesystem, database
(write-side), or event bus.

Simulation steps (per operation, in order):
1. Path safety — target must stay within workspace root.
2. Source existence — source file must exist at its registered path.
3. Intra-batch collision — two operations in the same session targeting the
   same destination name/path.
4. Disk existence — a file already exists at the proposed target path.
5. Workspace registry conflict — a FileNode with the proposed name already
   exists in the workspace DB (even if not on disk — stale registry check).
6. Duplicate signal — the source suggestion already has a DuplicateSignal
   for the proposed name (informational warning, not a hard block).

Determinism guarantee:
    Given the same session state and filesystem state, simulate_session()
    always returns the same RenamePreviewResult in the same order.
    The only non-deterministic input is the actual filesystem state
    (files created/deleted between preview and commit), which is re-checked
    at commit time by SafeRenameExecutor.

Conflict severity:
    Blocking: UNSAFE_PATH, NAME_EXISTS_ON_DISK, NAME_COLLISION_IN_BATCH
    Warning only: DUPLICATE_DETECTED
    NAME_EXISTS_IN_WORKSPACE is blocking if the node is not the same file
    (same path but different file_id = workspace registry confusion).
"""

from __future__ import annotations

import time
from pathlib import Path
from typing import TYPE_CHECKING
from uuid import UUID

from neuronvault.core.logging import get_logger
from neuronvault.domain.models.rename_workflow import (
    ConflictInfo,
    ConflictType,
    RenameOperation,
    RenameOperationStatus,
    RenamePreviewResult,
    RenameSession,
)
from neuronvault.infrastructure.intelligence.safe_rename_executor import SafeRenameExecutor

if TYPE_CHECKING:
    from neuronvault.domain.interfaces.file_node_repository import IFileNodeRepository
    from neuronvault.domain.models.workspace import Workspace

logger = get_logger(__name__)


class RenamePreviewEngine:
    """Simulates all operations in a session and populates conflict_infos.

    Stateless after construction. Shared as a request-scoped service
    (constructed per request in the use case, bound to a DB session for
    workspace registry lookups).
    """

    def __init__(
        self,
        executor: SafeRenameExecutor,
        file_repo: "IFileNodeRepository",
    ) -> None:
        self._executor = executor
        self._file_repo = file_repo

    async def simulate_session(
        self,
        session: RenameSession,
        workspace_root: Path,
    ) -> RenamePreviewResult:
        """Run the full simulation for all PENDING operations in a session.

        Mutates operation.conflict_infos and operation.status in place.
        Returns a RenamePreviewResult summarising the outcome.

        This method is called exclusively by PreviewRenameSessionUseCase.
        """
        start = time.perf_counter()
        session_id = session.session_id

        # ── Build intra-batch collision index ─────────────────────────────────
        # Key: proposed_path (normalised) → list of operation_ids proposing it
        target_index: dict[str, list[UUID]] = {}
        for op in session.operations:
            if op.status == RenameOperationStatus.SKIPPED:
                continue
            key = str(op.proposed_path.resolve())
            target_index.setdefault(key, []).append(op.operation_id)

        # ── Load workspace file names for registry conflict check ─────────────
        workspace_name_index = await self._load_workspace_name_index(
            session.workspace_id
        )

        # ── Simulate each operation ───────────────────────────────────────────
        ready_count = 0
        conflict_count = 0
        warning_count = 0
        skipped_count = 0
        ops_with_conflicts: list[UUID] = []

        for op in session.operations:
            if op.status == RenameOperationStatus.SKIPPED:
                skipped_count += 1
                continue

            conflicts = await self._simulate_operation(
                op,
                workspace_root=workspace_root,
                target_index=target_index,
                workspace_name_index=workspace_name_index,
            )

            op.conflict_infos = conflicts

            blocking = [c for c in conflicts if c.is_blocking]
            warnings = [c for c in conflicts if not c.is_blocking]

            if blocking:
                op.status = RenameOperationStatus.PREVIEW_FAILED
                conflict_count += 1
                ops_with_conflicts.append(op.operation_id)
            elif warnings:
                # Non-blocking warnings: operation passes preview with notice
                op.status = RenameOperationStatus.PREVIEW_PASSED
                warning_count += 1
                ready_count += 1
            else:
                op.status = RenameOperationStatus.PREVIEW_PASSED
                ready_count += 1

        simulation_ms = round((time.perf_counter() - start) * 1000, 2)

        result = RenamePreviewResult(
            session_id=session_id,
            total_operations=len(session.operations),
            ready_count=ready_count,
            skipped_count=skipped_count,
            conflict_count=conflict_count,
            warning_count=warning_count,
            operations_with_conflicts=ops_with_conflicts,
            simulation_time_ms=simulation_ms,
        )

        logger.info(
            "rename_preview.complete",
            session_id=str(session_id),
            total=len(session.operations),
            ready=ready_count,
            conflicts=conflict_count,
            warnings=warning_count,
            ms=simulation_ms,
        )

        return result

    # ── Private per-operation simulation ──────────────────────────────────────

    async def _simulate_operation(
        self,
        op: RenameOperation,
        *,
        workspace_root: Path,
        target_index: dict[str, list[UUID]],
        workspace_name_index: dict[str, UUID],
    ) -> list[ConflictInfo]:
        """Run all simulation checks for a single operation."""
        conflicts: list[ConflictInfo] = []

        # 1 + 2 + 4: Delegate path safety, source existence, disk existence
        #            to the executor's pure simulation method
        fs_conflicts = await self._executor.simulate(op, workspace_root)
        conflicts.extend(fs_conflicts)

        # If UNSAFE_PATH detected, stop here — further checks are meaningless
        if any(c.conflict_type == ConflictType.UNSAFE_PATH for c in conflicts):
            return conflicts

        # 3. Intra-batch collision: two ops targeting the same path
        target_key = str(op.proposed_path.resolve())
        competing_ops = [
            oid for oid in target_index.get(target_key, [])
            if oid != op.operation_id
        ]
        if competing_ops:
            conflicts.append(ConflictInfo(
                conflict_type=ConflictType.NAME_COLLISION_IN_BATCH,
                conflicting_path=str(op.proposed_path),
                message=(
                    f"Multiple operations in this session propose the same target "
                    f"'{op.proposed_name}'. "
                    f"Conflicting operation IDs: "
                    f"{', '.join(str(oid)[:8] for oid in competing_ops[:3])}."
                ),
            ))

        # 5. Workspace registry conflict (file registered with same name)
        existing_file_id = workspace_name_index.get(op.proposed_name)
        if existing_file_id is not None and existing_file_id != op.file_id:
            conflicts.append(ConflictInfo(
                conflict_type=ConflictType.NAME_EXISTS_IN_WORKSPACE,
                conflicting_path=op.proposed_name,
                message=(
                    f"A different file named '{op.proposed_name}' is already "
                    "registered in this workspace. Renaming would create a name "
                    "collision in the workspace registry."
                ),
            ))

        # 6. Duplicate signal (non-blocking warning)
        if self._has_duplicate_signal_for_name(op, op.proposed_name):
            conflicts.append(ConflictInfo(
                conflict_type=ConflictType.DUPLICATE_DETECTED,
                conflicting_path=None,
                message=(
                    f"The rename target '{op.proposed_name}' may be similar to "
                    "an existing file detected during intelligence analysis. "
                    "Review before committing."
                ),
            ))

        return conflicts

    async def _load_workspace_name_index(
        self, workspace_id: UUID
    ) -> dict[str, UUID]:
        """Load a {file_name → file_id} index for the workspace.

        Used for registry conflict detection. Only non-deleted files.
        """
        from neuronvault.domain.value_objects.identifiers import WorkspaceId
        try:
            ws_id = WorkspaceId.from_str(str(workspace_id))
            nodes = await self._file_repo.list_by_workspace(ws_id, limit=2000, offset=0)
            return {
                node.name: UUID(str(node.id))
                for node in nodes
                if not node.is_deleted and not node.is_directory
            }
        except Exception as exc:
            logger.warning(
                "rename_preview.workspace_index_failed",
                workspace_id=str(workspace_id),
                error=str(exc),
            )
            return {}

    @staticmethod
    def _has_duplicate_signal_for_name(op: RenameOperation, proposed_name: str) -> bool:
        """Check if the source suggestion's context has a duplicate for proposed_name."""
        # The source_suggestion doesn't directly carry duplicate_signals (those are
        # on FileIntelligenceContext). We check via influencing_neighbors as a proxy:
        # if proposed_name appears among influencing neighbors, it's a potential duplicate.
        stem = proposed_name.rsplit(".", 1)[0] if "." in proposed_name else proposed_name
        return stem in op.source_suggestion.influencing_neighbors

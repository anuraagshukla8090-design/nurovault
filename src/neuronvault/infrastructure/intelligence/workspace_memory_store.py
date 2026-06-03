"""
NeuronVault — Workspace Memory Store
======================================
Persistent SQLite-backed store for typed workspace memory items.

Architecture:
    WorkspaceMemoryStore (app-scoped singleton, held by Container)
      │
      ├── upsert_memory()          Write/reinforce a memory item
      ├── get_memory()             Load items by workspace + optional type filter
      ├── get_project_snapshot()   Load the latest ProjectSnapshot if available
      ├── evict_expired()          Delete items past their expires_at TTL
      └── decay_importance()       Apply time-based decay to activity items

Memory consolidation strategy:
    - Structural facts (tech_stack, project_purpose, naming_pattern,
      structural_pattern) are PERMANENT — expires_at = NULL.
      Their importance stays at 1.0 and is never decayed.

    - Activity items (active_area, frequent_topic, duplicate_cluster) have a
      30-day TTL. Their importance decays linearly toward 0.1 if not reinforced.
      When evidence is re-observed, importance resets to 1.0 and
      last_reinforced_at is updated.

    - Upsert uses the UNIQUE(workspace_id, memory_type, key) constraint.
      If a row exists, the value/confidence/importance/last_reinforced_at are
      updated but id and created_at are preserved.

Write-through: every upsert is committed immediately.
In-memory cache: last 50 items per workspace cached for fast retrieval.
"""

from __future__ import annotations

import json
import uuid
from collections import defaultdict
from datetime import datetime, timezone, timedelta
from typing import Any

from sqlalchemy import text
from sqlalchemy.ext.asyncio import AsyncSession

from neuronvault.core.logging import get_logger
from neuronvault.domain.models.memory import (
    ACTIVITY_MEMORY_TTL_DAYS,
    PERMANENT_MEMORY_TYPES,
    MemoryType,
    ProjectMaturity,
    ProjectSnapshot,
    TechStackSignal,
    ActivityHotspot,
    WorkspaceMemoryItem,
)

logger = get_logger(__name__)

# In-memory cache: workspace_id → list[WorkspaceMemoryItem]
_CACHE_MAX_ITEMS = 50

# Importance decay per day for activity items (never below _MIN_IMPORTANCE)
_DECAY_PER_DAY = 0.03
_MIN_IMPORTANCE = 0.10


class WorkspaceMemoryStore:
    """Persistent, write-through workspace memory store.

    One instance is held as an application-scoped singleton by Container.
    Every mutating method receives an ``AsyncSession`` to stay compatible with
    FastAPI's request-scoped session management.
    """

    def __init__(self) -> None:
        # workspace_id → list of recently loaded/upserted items (cache)
        self._cache: dict[str, list[WorkspaceMemoryItem]] = defaultdict(list)

    # ── Public API ─────────────────────────────────────────────────────────────

    async def upsert_memory(
        self,
        session: AsyncSession,
        *,
        workspace_id: str,
        memory_type: MemoryType,
        key: str,
        value: Any,
        confidence: float,
        evidence: list[str],
        source: str,
    ) -> WorkspaceMemoryItem:
        """Write or reinforce a single memory item.

        Uses INSERT OR REPLACE semantics:
          - New items: id + created_at are generated; importance = 1.0.
          - Existing items: value, confidence, evidence, importance, and
            last_reinforced_at are updated; id and created_at preserved.

        Returns the written/updated WorkspaceMemoryItem.
        """
        now = datetime.now(tz=timezone.utc)
        now_iso = now.isoformat()
        value_json = json.dumps(value)
        evidence_json = json.dumps(evidence)
        expires_at = WorkspaceMemoryItem.make_expiry(memory_type)
        expires_at_iso = expires_at.isoformat() if expires_at else None

        try:
            # Check if a row already exists (to preserve id/created_at)
            row = await self._find_existing(session, workspace_id, memory_type, key)

            if row:
                item_id = row["id"]
                created_at_iso = row["created_at"]
                # Reinforce: reset importance to 1.0, update value + evidence
                await session.execute(
                    text("""
                        UPDATE workspace_memory
                        SET value = :value,
                            confidence = :confidence,
                            evidence = :evidence,
                            importance = 1.0,
                            last_reinforced_at = :now,
                            expires_at = :expires_at
                        WHERE workspace_id = :workspace_id
                          AND memory_type = :memory_type
                          AND key = :key
                    """),
                    {
                        "value": value_json,
                        "confidence": confidence,
                        "evidence": evidence_json,
                        "now": now_iso,
                        "expires_at": expires_at_iso,
                        "workspace_id": workspace_id,
                        "memory_type": memory_type,
                        "key": key,
                    },
                )
            else:
                item_id = str(uuid.uuid4())
                created_at_iso = now_iso
                await session.execute(
                    text("""
                        INSERT INTO workspace_memory
                            (id, workspace_id, memory_type, key, value,
                             confidence, evidence, source, importance,
                             created_at, last_reinforced_at, expires_at)
                        VALUES
                            (:id, :workspace_id, :memory_type, :key, :value,
                             :confidence, :evidence, :source, 1.0,
                             :created_at, :now, :expires_at)
                    """),
                    {
                        "id": item_id,
                        "workspace_id": workspace_id,
                        "memory_type": memory_type,
                        "key": key,
                        "value": value_json,
                        "confidence": confidence,
                        "evidence": evidence_json,
                        "source": source,
                        "created_at": now_iso,
                        "now": now_iso,
                        "expires_at": expires_at_iso,
                    },
                )
            await session.commit()

            item = WorkspaceMemoryItem(
                id=item_id,
                workspace_id=workspace_id,
                memory_type=memory_type,
                key=key,
                value=value_json,
                confidence=confidence,
                evidence=evidence_json,
                source=source,
                importance=1.0,
                created_at=datetime.fromisoformat(created_at_iso),
                last_reinforced_at=now,
                expires_at=expires_at,
            )
            self._invalidate_cache(workspace_id)
            logger.debug(
                "memory_store.upserted",
                workspace_id=workspace_id,
                type=memory_type,
                key=key,
                confidence=confidence,
            )
            return item

        except Exception as exc:
            logger.error(
                "memory_store.upsert_failed",
                workspace_id=workspace_id,
                type=memory_type,
                key=key,
                error=str(exc),
            )
            raise

    async def get_memory(
        self,
        session: AsyncSession,
        *,
        workspace_id: str,
        memory_type: MemoryType | None = None,
        min_confidence: float = 0.0,
        min_importance: float = 0.0,
        include_expired: bool = False,
        limit: int = 100,
    ) -> list[WorkspaceMemoryItem]:
        """Load memory items for a workspace, with optional type + quality filters.

        Results are sorted by importance DESC, then last_reinforced_at DESC.
        """
        # Check cache for unfiltered full load
        cached = self._cache.get(workspace_id)
        if cached and memory_type is None and min_confidence == 0.0 and min_importance == 0.0:
            items = cached
            if not include_expired:
                items = [i for i in items if not i.is_expired]
            return items[:limit]

        try:
            conditions = ["workspace_id = :workspace_id"]
            params: dict = {"workspace_id": workspace_id, "limit": limit}

            if memory_type is not None:
                conditions.append("memory_type = :memory_type")
                params["memory_type"] = memory_type

            if min_confidence > 0.0:
                conditions.append("confidence >= :min_confidence")
                params["min_confidence"] = min_confidence

            if min_importance > 0.0:
                conditions.append("importance >= :min_importance")
                params["min_importance"] = min_importance

            if not include_expired:
                conditions.append("(expires_at IS NULL OR expires_at > :now)")
                params["now"] = datetime.now(tz=timezone.utc).isoformat()

            where = " AND ".join(conditions)
            result = await session.execute(
                text(f"""
                    SELECT id, workspace_id, memory_type, key, value,
                           confidence, evidence, source, importance,
                           created_at, last_reinforced_at, expires_at
                    FROM workspace_memory
                    WHERE {where}
                    ORDER BY importance DESC, last_reinforced_at DESC
                    LIMIT :limit
                """),
                params,
            )
            items = [_row_to_item(row) for row in result.fetchall()]

            # Warm cache on full unfiltered load
            if memory_type is None:
                self._cache[workspace_id] = items[:_CACHE_MAX_ITEMS]

            return items

        except Exception as exc:
            logger.warning(
                "memory_store.get_failed",
                workspace_id=workspace_id,
                error=str(exc),
            )
            return []

    async def get_project_snapshot(
        self, session: AsyncSession, *, workspace_id: str
    ) -> ProjectSnapshot | None:
        """Load the latest ProjectSnapshot from memory, if available.

        The snapshot is stored as a structural_pattern item with key='_snapshot'.
        Returns None if no snapshot has been computed yet.
        """
        items = await self.get_memory(
            session,
            workspace_id=workspace_id,
            memory_type=MemoryType.STRUCTURAL_PATTERN,
            limit=10,
        )
        snap_item = next((i for i in items if i.key == "_snapshot"), None)
        if snap_item is None:
            return None
        try:
            return _deserialize_snapshot(snap_item.parse_value(), workspace_id)
        except Exception as exc:
            logger.warning(
                "memory_store.snapshot_deserialize_failed",
                workspace_id=workspace_id,
                error=str(exc),
            )
            return None

    async def evict_expired(self, session: AsyncSession) -> int:
        """Delete all memory items that have passed their expires_at TTL.

        Called periodically (e.g. on startup, or once per cognition run).
        Returns the number of rows deleted.
        """
        try:
            now_iso = datetime.now(tz=timezone.utc).isoformat()
            result = await session.execute(
                text("""
                    DELETE FROM workspace_memory
                    WHERE expires_at IS NOT NULL AND expires_at <= :now
                """),
                {"now": now_iso},
            )
            await session.commit()
            deleted = result.rowcount or 0
            if deleted:
                # Invalidate all caches — we don't know which workspaces were affected
                self._cache.clear()
                logger.info("memory_store.evicted_expired", count=deleted)
            return deleted
        except Exception as exc:
            logger.warning("memory_store.evict_failed", error=str(exc))
            return 0

    async def decay_importance(
        self,
        session: AsyncSession,
        *,
        workspace_id: str,
    ) -> int:
        """Apply time-based importance decay to activity-type items.

        Structural items (PERMANENT_MEMORY_TYPES) are never decayed.
        Decay rate: _DECAY_PER_DAY per day since last_reinforced_at.
        Importance never falls below _MIN_IMPORTANCE.

        Returns the number of rows updated.
        """
        try:
            permanent_types = [str(t) for t in PERMANENT_MEMORY_TYPES]
            placeholders = ",".join(f"'{t}'" for t in permanent_types)
            now = datetime.now(tz=timezone.utc)
            now_iso = now.isoformat()

            # Load activity items for this workspace
            result = await session.execute(
                text(f"""
                    SELECT id, importance, last_reinforced_at
                    FROM workspace_memory
                    WHERE workspace_id = :workspace_id
                      AND memory_type NOT IN ({placeholders})
                """),
                {"workspace_id": workspace_id},
            )
            rows = result.fetchall()
            updated = 0
            for row in rows:
                item_id, current_importance, last_reinforced_str = row
                try:
                    last_reinforced = datetime.fromisoformat(last_reinforced_str)
                    days_elapsed = (now - last_reinforced).total_seconds() / 86400.0
                    decay = _DECAY_PER_DAY * days_elapsed
                    new_importance = max(_MIN_IMPORTANCE, current_importance - decay)
                    if abs(new_importance - current_importance) > 0.005:
                        await session.execute(
                            text("UPDATE workspace_memory SET importance = :imp WHERE id = :id"),
                            {"imp": round(new_importance, 4), "id": item_id},
                        )
                        updated += 1
                except Exception:
                    continue

            if updated:
                await session.commit()
                self._invalidate_cache(workspace_id)
                logger.debug(
                    "memory_store.decayed",
                    workspace_id=workspace_id,
                    updated=updated,
                )
            return updated

        except Exception as exc:
            logger.warning(
                "memory_store.decay_failed",
                workspace_id=workspace_id,
                error=str(exc),
            )
            return 0

    async def clear_workspace_memory(
        self, session: AsyncSession, *, workspace_id: str
    ) -> int:
        """Delete all memory items for a workspace (audit-logged by caller).

        Returns the number of rows deleted.
        """
        try:
            result = await session.execute(
                text("DELETE FROM workspace_memory WHERE workspace_id = :wid"),
                {"wid": workspace_id},
            )
            await session.commit()
            deleted = result.rowcount or 0
            self._invalidate_cache(workspace_id)
            logger.info("memory_store.cleared", workspace_id=workspace_id, deleted=deleted)
            return deleted
        except Exception as exc:
            logger.error(
                "memory_store.clear_failed",
                workspace_id=workspace_id,
                error=str(exc),
            )
            return 0

    # ── Private helpers ───────────────────────────────────────────────────────

    def _invalidate_cache(self, workspace_id: str) -> None:
        self._cache.pop(workspace_id, None)

    async def _find_existing(
        self,
        session: AsyncSession,
        workspace_id: str,
        memory_type: MemoryType,
        key: str,
    ) -> dict | None:
        result = await session.execute(
            text("""
                SELECT id, created_at FROM workspace_memory
                WHERE workspace_id = :wid AND memory_type = :mt AND key = :key
            """),
            {"wid": workspace_id, "mt": memory_type, "key": key},
        )
        row = result.fetchone()
        if row:
            return {"id": row[0], "created_at": row[1]}
        return None


# ── Serialization helpers ─────────────────────────────────────────────────────


def _row_to_item(row: Any) -> WorkspaceMemoryItem:
    (id_, wid, mt, key, value, confidence, evidence, source,
     importance, created_at, last_reinforced_at, expires_at) = row
    return WorkspaceMemoryItem(
        id=id_,
        workspace_id=wid,
        memory_type=MemoryType(mt),
        key=key,
        value=value,
        confidence=confidence,
        evidence=evidence,
        source=source,
        importance=importance,
        created_at=datetime.fromisoformat(created_at),
        last_reinforced_at=datetime.fromisoformat(last_reinforced_at),
        expires_at=datetime.fromisoformat(expires_at) if expires_at else None,
    )


def _deserialize_snapshot(data: dict, workspace_id: str) -> ProjectSnapshot:
    """Reconstruct a ProjectSnapshot from its serialized JSON dict."""
    tech_stack = tuple(
        TechStackSignal(
            name=t["name"],
            category=t["category"],
            confidence=t["confidence"],
            file_count=t["file_count"],
            evidence_files=tuple(t.get("evidence_files", [])),
        )
        for t in data.get("tech_stack", [])
    )
    hotspots = tuple(
        ActivityHotspot(
            path=h["path"],
            is_directory=h["is_directory"],
            activity_score=h["activity_score"],
            last_modified_at=datetime.fromisoformat(h["last_modified_at"]),
            modification_count=h["modification_count"],
        )
        for h in data.get("activity_hotspots", [])
    )
    return ProjectSnapshot(
        workspace_id=workspace_id,
        tech_stack=tech_stack,
        project_purpose=data.get("project_purpose"),
        directory_map=data.get("directory_map", {}),
        activity_hotspots=hotspots,
        project_maturity=ProjectMaturity(data.get("project_maturity", "early")),
        file_count=data.get("file_count", 0),
        embedded_file_count=data.get("embedded_file_count", 0),
        dominant_language=data.get("dominant_language"),
        snapshoted_at=datetime.fromisoformat(
            data.get("snapshoted_at", datetime.now(tz=timezone.utc).isoformat())
        ),
    )

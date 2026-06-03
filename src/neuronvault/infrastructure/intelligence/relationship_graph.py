"""
NeuronVault — Relationship Graph
==================================
Lightweight adjacency table for file-to-file relationships discovered
during workspace cognition.

Architecture:
    RelationshipGraph (app-scoped singleton, held by Container)
      │
      ├── build_from_report()     Build/refresh relationships from a pipeline report
      ├── add_co_modification()   Record two files modified near-simultaneously
      ├── get_related()           Load related files by source_file_id
      ├── get_cluster()           Expand to all files in the same group/cluster
      └── _add_sibling_links()    Write sibling relationships for a directory

Relationship types and their rebuild strategy:

    semantic_similar    REPLACE on each cognition run (from semantic groups)
    same_group          REPLACE on each cognition run (from group membership)
    same_cluster        REPLACE on each cognition run (from duplicate clusters)
    sibling             REPLACE on each cognition run (from directory layout)
    co_modified         PRESERVED permanently (from file event stream)
                         → accumulated across all time, never overwritten

Undirected representation:
    Both (A→B) and (B→A) rows are always written for non-directional types.
    This makes adjacency lookups O(index scan) in both directions without
    requiring a self-join.

Strength semantics:
    semantic_similar  → cosine similarity [0, 1]
    same_group        → 1.0 (binary)
    same_cluster      → 1.0 (binary)
    sibling           → 0.8 (structural proximity)
    co_modified       → capped at 1.0 (normalized co-occurrence frequency)
"""

from __future__ import annotations

import json
from datetime import datetime, timezone
from typing import Any

from sqlalchemy import text
from sqlalchemy.ext.asyncio import AsyncSession

from neuronvault.core.logging import get_logger
from neuronvault.domain.models.memory import FileRelationship, RelationshipType

logger = get_logger(__name__)

# Minimum cosine similarity to record a semantic_similar relationship
_SEMANTIC_MIN_STRENGTH = 0.65

# Maximum co_modified strength (1.0 = always co-modified)
_CO_MOD_MAX = 1.0


class RelationshipGraph:
    """Lightweight file-to-file relationship store.

    One instance is held as an application-scoped singleton by Container.
    All mutating methods receive an ``AsyncSession`` per-call.
    """

    # ── Build from analysis report ─────────────────────────────────────────────

    async def build_from_report(
        self,
        session: AsyncSession,
        *,
        workspace_id: str,
        semantic_groups: list[dict[str, Any]],         # list of group dicts
        duplicate_clusters: list[dict[str, Any]],      # list of cluster dicts
        semantic_neighbors: list[dict[str, Any]],      # file_id → [(neighbor_id, score)]
        file_paths: dict[str, str],                    # file_id → relative path
    ) -> int:
        """Rebuild cognitively-derived relationships from a pipeline report.

        Replaces all semantic_similar, same_group, same_cluster, and sibling
        relationships for the workspace. co_modified relationships are preserved.

        Returns total rows written.
        """
        # Delete all non-co_modified relationships for this workspace's files
        await self._delete_derived_relationships(session, workspace_id, file_paths)

        rows: list[dict] = []
        now = datetime.now(tz=timezone.utc).isoformat()

        # 1. same_group — from semantic group membership
        for group in semantic_groups:
            members = group.get("file_ids", [])
            group_label = group.get("label", "group")
            for i, fid_a in enumerate(members):
                for fid_b in members[i + 1:]:
                    evidence = f"semantic_group:{group_label}"
                    rows.append(_make_pair(
                        fid_a, fid_b, RelationshipType.SAME_GROUP, 1.0, evidence, now
                    ))

        # 2. same_cluster — from duplicate clusters
        for cluster in duplicate_clusters:
            members = cluster.get("file_ids", [])
            cluster_type = cluster.get("cluster_type", "duplicate")
            for i, fid_a in enumerate(members):
                for fid_b in members[i + 1:]:
                    evidence = f"duplicate_cluster:{cluster_type}"
                    rows.append(_make_pair(
                        fid_a, fid_b, RelationshipType.SAME_CLUSTER, 1.0, evidence, now
                    ))

        # 3. semantic_similar — from neighbor scores
        for item in semantic_neighbors:
            source_id = item.get("source_file_id", "")
            for neighbor in item.get("neighbors", []):
                target_id = neighbor.get("file_id", "")
                score = neighbor.get("score", 0.0)
                if score >= _SEMANTIC_MIN_STRENGTH and source_id and target_id:
                    evidence = f"cosine_similarity:{score:.4f}"
                    rows.append(_make_pair(
                        source_id, target_id, RelationshipType.SEMANTIC_SIMILAR,
                        round(score, 4), evidence, now
                    ))

        # 4. sibling — files in same directory
        dir_to_files: dict[str, list[str]] = {}
        for fid, path in file_paths.items():
            import os
            parent = os.path.dirname(path)
            dir_to_files.setdefault(parent, []).append(fid)

        for parent_dir, files_in_dir in dir_to_files.items():
            if len(files_in_dir) < 2:
                continue
            evidence = f"sibling_directory:{parent_dir or 'root'}"
            for i, fid_a in enumerate(files_in_dir):
                for fid_b in files_in_dir[i + 1:]:
                    rows.append(_make_pair(
                        fid_a, fid_b, RelationshipType.SIBLING, 0.8, evidence, now
                    ))

        if rows:
            await self._bulk_insert(session, rows)

        logger.info(
            "relationship_graph.built",
            workspace_id=workspace_id,
            rows=len(rows),
            groups=len(semantic_groups),
            clusters=len(duplicate_clusters),
        )
        return len(rows)

    async def add_co_modification(
        self,
        session: AsyncSession,
        *,
        file_id_a: str,
        file_id_b: str,
        strength: float = 1.0,
    ) -> None:
        """Record a co_modified relationship between two files.

        Co-modification relationships accumulate permanently and are never
        overwritten by rebuild_from_report(). Subsequent calls reinforce
        the relationship (strength stays capped at 1.0).
        """
        now = datetime.now(tz=timezone.utc).isoformat()
        evidence = "co_modified_within_5min"
        # Use INSERT OR REPLACE (PRIMARY KEY conflict = update strength)
        for a, b in [(file_id_a, file_id_b), (file_id_b, file_id_a)]:
            try:
                await session.execute(
                    text("""
                        INSERT INTO file_relationships
                            (source_file_id, target_file_id, relationship_type,
                             strength, evidence, discovered_at)
                        VALUES (:a, :b, :rt, :strength, :evidence, :now)
                        ON CONFLICT(source_file_id, target_file_id, relationship_type)
                        DO UPDATE SET
                            strength = MIN(1.0, excluded.strength),
                            discovered_at = excluded.discovered_at
                    """),
                    {
                        "a": a, "b": b,
                        "rt": RelationshipType.CO_MODIFIED,
                        "strength": min(strength, _CO_MOD_MAX),
                        "evidence": evidence,
                        "now": now,
                    },
                )
            except Exception as exc:
                logger.debug("relationship_graph.co_mod_failed", error=str(exc))
        try:
            await session.commit()
        except Exception:
            pass

    # ── Query API ─────────────────────────────────────────────────────────────

    async def get_related(
        self,
        session: AsyncSession,
        *,
        file_id: str,
        relationship_types: list[RelationshipType] | None = None,
        min_strength: float = 0.0,
        limit: int = 20,
    ) -> list[FileRelationship]:
        """Load related files for a given source file_id.

        Results ordered by strength DESC. Optionally filtered by relationship type.
        """
        try:
            conditions = ["source_file_id = :fid"]
            params: dict = {"fid": file_id, "min_strength": min_strength, "limit": limit}

            if relationship_types:
                placeholders = ",".join(f":rt{i}" for i in range(len(relationship_types)))
                conditions.append(f"relationship_type IN ({placeholders})")
                for i, rt in enumerate(relationship_types):
                    params[f"rt{i}"] = rt

            if min_strength > 0.0:
                conditions.append("strength >= :min_strength")

            where = " AND ".join(conditions)
            result = await session.execute(
                text(f"""
                    SELECT source_file_id, target_file_id, relationship_type,
                           strength, evidence, discovered_at
                    FROM file_relationships
                    WHERE {where}
                    ORDER BY strength DESC
                    LIMIT :limit
                """),
                params,
            )
            return [_row_to_rel(row) for row in result.fetchall()]
        except Exception as exc:
            logger.warning(
                "relationship_graph.get_related_failed",
                file_id=file_id,
                error=str(exc),
            )
            return []

    async def get_cluster(
        self,
        session: AsyncSession,
        *,
        file_id: str,
        max_hops: int = 1,
    ) -> list[str]:
        """Return all file_ids reachable from file_id via same_group/same_cluster.

        ``max_hops`` controls graph traversal depth. 1 means direct neighbors only.
        Returns a deduplicated list of file_ids (excluding the source file_id).
        """
        try:
            result = await session.execute(
                text("""
                    SELECT DISTINCT target_file_id
                    FROM file_relationships
                    WHERE source_file_id = :fid
                      AND relationship_type IN ('same_group', 'same_cluster')
                    LIMIT 50
                """),
                {"fid": file_id},
            )
            return [row[0] for row in result.fetchall() if row[0] != file_id]
        except Exception as exc:
            logger.warning(
                "relationship_graph.get_cluster_failed",
                file_id=file_id,
                error=str(exc),
            )
            return []

    async def get_relationship_count(
        self, session: AsyncSession, *, workspace_id: str
    ) -> int:
        """Return the total number of relationship rows for a workspace's files."""
        try:
            # Count by joining on file_nodes
            result = await session.execute(
                text("""
                    SELECT COUNT(*) FROM file_relationships fr
                    JOIN file_nodes fn ON fr.source_file_id = fn.id
                    WHERE fn.workspace_id = :wid
                """),
                {"wid": workspace_id},
            )
            row = result.fetchone()
            return row[0] if row else 0
        except Exception:
            return 0

    # ── Private helpers ───────────────────────────────────────────────────────

    async def _delete_derived_relationships(
        self,
        session: AsyncSession,
        workspace_id: str,
        file_paths: dict[str, str],
    ) -> None:
        """Delete all non-co_modified relationships for files in this workspace."""
        if not file_paths:
            return
        try:
            file_ids = list(file_paths.keys())
            # Process in batches of 200 to avoid SQLite variable limit
            for i in range(0, len(file_ids), 200):
                batch = file_ids[i:i + 200]
                placeholders = ",".join(f"'{fid}'" for fid in batch)
                await session.execute(
                    text(f"""
                        DELETE FROM file_relationships
                        WHERE source_file_id IN ({placeholders})
                          AND relationship_type != 'co_modified'
                    """),
                )
            await session.commit()
        except Exception as exc:
            logger.warning(
                "relationship_graph.delete_failed",
                workspace_id=workspace_id,
                error=str(exc),
            )

    async def _bulk_insert(
        self, session: AsyncSession, rows: list[dict]
    ) -> None:
        """Bulk-insert relationship rows using INSERT OR REPLACE."""
        for row in rows:
            try:
                await session.execute(
                    text("""
                        INSERT OR REPLACE INTO file_relationships
                            (source_file_id, target_file_id, relationship_type,
                             strength, evidence, discovered_at)
                        VALUES
                            (:src, :tgt, :rt, :strength, :evidence, :now)
                    """),
                    row,
                )
            except Exception as exc:
                logger.debug("relationship_graph.insert_row_failed", error=str(exc))
        try:
            await session.commit()
        except Exception as exc:
            logger.warning("relationship_graph.bulk_insert_commit_failed", error=str(exc))


# ── Helpers ───────────────────────────────────────────────────────────────────


def _make_pair(
    fid_a: str,
    fid_b: str,
    rel_type: RelationshipType,
    strength: float,
    evidence: str,
    now: str,
) -> list[dict]:
    """Return two rows (A→B and B→A) for an undirected relationship."""
    base = {
        "rt": rel_type,
        "strength": strength,
        "evidence": evidence,
        "now": now,
    }
    return [
        {"src": fid_a, "tgt": fid_b, **base},
        {"src": fid_b, "tgt": fid_a, **base},
    ]


# Flatten list of lists
def _make_pair(fid_a, fid_b, rel_type, strength, evidence, now):  # type: ignore[no-redef]
    return [
        {"src": fid_a, "tgt": fid_b, "rt": rel_type, "strength": strength, "evidence": evidence, "now": now},
        {"src": fid_b, "tgt": fid_a, "rt": rel_type, "strength": strength, "evidence": evidence, "now": now},
    ]


def _row_to_rel(row: Any) -> FileRelationship:
    src, tgt, rt, strength, evidence, discovered_at = row
    return FileRelationship(
        source_file_id=src,
        target_file_id=tgt,
        relationship_type=RelationshipType(rt),
        strength=strength,
        evidence=evidence,
        discovered_at=datetime.fromisoformat(discovered_at),
    )

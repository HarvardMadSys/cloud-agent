"""Host-reported checkpoint receipts and the restore point they set."""

from __future__ import annotations

import json
from datetime import datetime
from typing import TYPE_CHECKING, Any, override

from cloud_agent.ports.sandbox import SandboxRepository
from cloud_agent.storage._sql.compute_admission import lock_compute_entry
from cloud_agent.storage._sql.hosts import (
    MOVING_OUT_HOST_SQL,
    release_covered_sandboxes,
)
from cloud_agent.storage._sql.sandbox_transitions import (
    CHECKPOINT_ENDED_RUN_SQL,
    RECORD_SANDBOX_CHECKPOINT_GROUP_SQL,
)
from cloud_agent.storage.repositories.sandbox._common import SandboxRepositoryBase
from cloud_agent_shared.sandbox_archive_keys import checkpoint_object_key, recorded_version_id

if TYPE_CHECKING:
    from collections.abc import Sequence


class CheckpointMixin(SandboxRepositoryBase, SandboxRepository):
    """Record the checkpoint receipts hosts report for a stopped group."""

    @override
    async def recorded_sandbox_checkpoints(
        self, *, checkpoint_ids: Sequence[str]
    ) -> dict[str, str]:
        if not checkpoint_ids:
            return {}
        async with self._pool.acquire() as conn:
            rows = await conn.fetch(
                f"""
                SELECT c.id, c.host FROM agent_sandbox_checkpoints c
                WHERE c.id = ANY($1::text[]) AND NOT EXISTS (
                    SELECT 1 FROM agent_sandboxes g
                    WHERE g.restore_checkpoint_id IS NULL AND {CHECKPOINT_ENDED_RUN_SQL}
                )
                """,
                list(checkpoint_ids),
            )
        return {row["id"]: row["host"] for row in rows}

    @override
    async def record_sandbox_checkpoint(
        self,
        *,
        host: str,
        thread_id: str,
        checkpoint: dict[str, Any],
    ) -> bool:
        if not _names_its_own_key(checkpoint) or not recorded_version_id(
            checkpoint.get("version_id")
        ):
            return False
        captured_at = checkpoint["created_at"]
        if isinstance(captured_at, str):
            captured_at = datetime.fromisoformat(captured_at)
        start_seq = checkpoint.get("start_seq")
        if isinstance(start_seq, bool) or not isinstance(start_seq, int) or start_seq < 0:
            start_seq = None
        async with self._pool.acquire() as conn, conn.transaction():
            # The fence a move-out hold changes under, before the group row.
            await lock_compute_entry(conn)
            group = await conn.fetchrow(
                """
                SELECT state, start_seq FROM agent_sandboxes
                WHERE id = $1 AND origin_thread_id = $2 AND host = $3
                  AND generation = $4 AND container_id = $5
                FOR UPDATE
                """,
                checkpoint["sandbox_id"],
                thread_id,
                host,
                int(checkpoint["generation"]),
                checkpoint["container_id"],
            )
            if group is None:
                return False
            inserted = await conn.fetchval(
                """
                INSERT INTO agent_sandbox_checkpoints (
                    id, sandbox_id, generation, host, container_id, base_image,
                    runtime_id, runtime_version, object_key, object_version_id,
                    sha256, size_bytes, new_layer_bytes, layer_count, members,
                    durations_ms, format_version, captured_at, start_seq
                )
                SELECT $1, g.id, $3, $4, $5, $6, $7, $8, $9, $10,
                       $11, $12, $13, $14, $15::jsonb, $16::jsonb, $17, $18, $20
                FROM agent_sandboxes g
                WHERE g.id = $2 AND g.origin_thread_id = $19 AND g.host = $4
                  AND g.generation = $3 AND g.container_id = $5
                ON CONFLICT (id) DO NOTHING
                RETURNING TRUE
                """,
                checkpoint["checkpoint_id"],
                checkpoint["sandbox_id"],
                int(checkpoint["generation"]),
                host,
                checkpoint["container_id"],
                checkpoint["base_image"],
                checkpoint["runtime_id"],
                checkpoint.get("runtime_version"),
                checkpoint["object_key"],
                checkpoint["version_id"],
                checkpoint["sha256"],
                int(checkpoint["size_bytes"]),
                int(checkpoint["new_layer_bytes"]),
                int(checkpoint["layer_count"]),
                json.dumps(checkpoint.get("members") or []),
                json.dumps(checkpoint.get("durations_ms") or {}),
                int(checkpoint.get("format_version") or 1),
                captured_at,
                thread_id,
                start_seq,
            )
            restore_point = await conn.fetchval(
                RECORD_SANDBOX_CHECKPOINT_GROUP_SQL,
                checkpoint["sandbox_id"],
                checkpoint["checkpoint_id"],
                bool(inserted),
            )
            if restore_point is not None and await conn.fetchval(
                "SELECT " + MOVING_OUT_HOST_SQL.format(host="$1"), host
            ):
                # The group's chats are waiting for it on another Host.
                await release_covered_sandboxes(
                    conn, [host], sandbox_ids=[checkpoint["sandbox_id"]], live_host=True
                )
        return bool(inserted) or restore_point is not None


def _names_its_own_key(checkpoint: dict[str, Any]) -> bool:
    """Whether the receipt's key is the one its sandbox, generation and id name."""
    try:
        expected = checkpoint_object_key(
            sandbox_id=checkpoint["sandbox_id"],
            generation=checkpoint["generation"],
            checkpoint_id=checkpoint["checkpoint_id"],
        )
    except (KeyError, ValueError):
        return False
    return checkpoint.get("object_key") == expected

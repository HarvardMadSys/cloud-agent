"""Enrollment tokens, host registration and host authentication."""

from __future__ import annotations

import json
from typing import TYPE_CHECKING, override

from cloud_agent.domain.host_pool import (
    HOST_DISABLED,
    HOST_DRAINING,
    HOST_ENROLLING,
    normalize_capabilities,
)
from cloud_agent.ports.errors import ConflictCode, StorageConflict
from cloud_agent.ports.host_pool import HostPoolRepository
from cloud_agent.storage._sql.compute_admission import lock_compute_entry
from cloud_agent.storage._sql.hosts import (
    CHANGING_NODE_SQL,
    HOST_COLUMNS,
    end_host_leases,
    lock_hosts_for_revocation,
)
from cloud_agent.storage.repositories.host_pool._common import HostPoolBase

if TYPE_CHECKING:
    from typing import Any


class EnrollmentMixin(HostPoolBase, HostPoolRepository):
    """Enroll, register and authenticate hosts."""

    @override
    async def issue_enroll_token(
        self, *, token_hash: str, host: str, ttl_seconds: float, issued_by: str | None = None
    ) -> dict[str, Any]:
        async with self._pool.acquire() as conn:
            row = await conn.fetchrow(
                """
                INSERT INTO agent_host_enroll_tokens (token_hash, host, issued_by, expires_at)
                VALUES ($1, $2, $3, clock_timestamp() + make_interval(secs => $4))
                RETURNING expires_at, created_at
                """,
                token_hash,
                host,
                issued_by,
                ttl_seconds,
            )
        return {"expires_at": row["expires_at"], "created_at": row["created_at"]}

    @override
    async def consume_enroll_token(self, *, token_hash: str, host: str) -> bool:
        async with self._pool.acquire() as conn, conn.transaction():
            locked = await conn.fetchval(
                "SELECT token_hash FROM agent_host_enroll_tokens "
                "WHERE token_hash = $1 AND consumed_at IS NULL AND host = $2 FOR UPDATE",
                token_hash,
                host,
            )
            if locked is None:
                return False
            consumed = await conn.fetchval(
                """
                UPDATE agent_host_enroll_tokens
                SET consumed_at = NOW(), consumed_host = $2
                WHERE token_hash = $1 AND consumed_at IS NULL AND expires_at > clock_timestamp()
                  AND host = $2
                RETURNING token_hash
                """,
                token_hash,
                host,
            )
        return consumed is not None

    @override
    async def get_host(self, *, host: str) -> dict[str, Any] | None:
        async with self._pool.acquire() as conn:
            row = await conn.fetchrow(
                f"SELECT {HOST_COLUMNS} FROM agent_runner_hosts WHERE host = $1", host
            )
        return None if row is None else self._host_row_to_dict(row)

    @override
    async def register_host(
        self,
        *,
        host: str,
        credential_hash: str,
        enrollment_token_hash: str | None = None,
        capabilities: list[str] | None = None,
        slots_total: int | None = None,
        sandbox_manager_url: str | None = None,
        runner_version: str | None = None,
        labels: dict[str, Any] | None = None,
    ) -> dict[str, Any]:
        async with self._pool.acquire() as conn, conn.transaction():
            # A host already here may be starting turns. Hold off claims and reservations, as a
            # removal does, or a claim could add an attempt that the locks below do not cover.
            replaces = await conn.fetchval(
                "SELECT EXISTS (SELECT 1 FROM agent_runner_hosts WHERE host = $1)", host
            )
            await lock_compute_entry(conn, exclusive=replaces)
            if enrollment_token_hash is not None and not await conn.fetchval(
                "SELECT 1 FROM agent_host_enroll_tokens "
                "WHERE token_hash=$1 AND host=$2 AND consumed_host=$2 AND consumed_at IS NOT NULL",
                enrollment_token_hash,
                host,
            ):
                # A removal may have invalidated the consumed token since.
                raise StorageConflict(ConflictCode.ENROLLMENT_TOKEN_REMOVED)
            # In the order every writer that ends an attempt takes them, the host row last.
            await lock_hosts_for_revocation(conn, [host])
            existing = await conn.fetchrow(
                "SELECT drain_fence_active, status, "
                f"{CHANGING_NODE_SQL.format(host='$1')} AS changing_node "
                "FROM agent_runner_hosts WHERE host = $1 FOR UPDATE",
                host,
            )
            if existing is not None and existing["drain_fence_active"]:
                raise StorageConflict(ConflictCode.HOST_DRAIN_FENCED)
            retiring = await conn.fetchval(
                """SELECT 1 FROM agent_runner_hosts h
                JOIN agent_compute_nodes n ON n.id=h.compute_node_id
                JOIN agent_compute_allocations a ON a.id=n.allocation_id
                WHERE h.host=$1 AND (a.desired_state='absent' OR a.release_committed_at IS NOT NULL)
            """,
                host,
            )
            if retiring:
                raise StorageConflict(ConflictCode.RESOURCE_RETIRING)
            # A replaced server is the same Host to the administrator who paused or removed it. Its
            # removal finishes after the move, also one that already revoked the credential.
            before = existing["status"] if existing and existing["changing_node"] else None
            row = await conn.fetchrow(
                f"""
                INSERT INTO agent_runner_hosts
                    (host, status, capabilities, slots_total, broker_url, runner_version,
                     labels, credential_hash)
                VALUES ($1, '{HOST_ENROLLING}', $2::jsonb, $3, $4, $5, $6::jsonb, $7)
                ON CONFLICT (host) DO UPDATE
                SET status = CASE WHEN $8 OR $9 THEN '{HOST_DRAINING}' ELSE '{HOST_ENROLLING}' END,
                    drain_fence_token = NULL,
                    drain_fence_status_before = NULL,
                    drain_fence_active = FALSE,
                    removal_requested_at = CASE WHEN $9 THEN NOW()
                        WHEN $8 THEN agent_runner_hosts.removal_requested_at END,
                    removal_moves_out = agent_runner_hosts.removal_moves_out AND NOT $9,
                    capabilities = EXCLUDED.capabilities,
                    slots_total = EXCLUDED.slots_total,
                    broker_url = EXCLUDED.broker_url,
                    runner_version = EXCLUDED.runner_version,
                    labels = EXCLUDED.labels,
                    credential_hash = EXCLUDED.credential_hash,
                    last_heartbeat_at = NULL,
                    last_seen_at = NOW(),
                    capacity_snapshot = NULL,
                    capacity_received_at = NULL,
                    capacity_sampled_at = NULL,
                    capacity_sample_id = NULL,
                    capacity_epoch = gen_random_uuid(),
                    -- What a host reports about its runtime settings belongs to
                    -- the runner that reported it, which re-enrollment may
                    -- have replaced; its next heartbeat says again. The values
                    -- an admin set for this name stay, as slots_desired does.
                    settings_applied = NULL,
                    settings_local = NULL,
                    sandbox_archive_settings_applied_revision = NULL,
                    host_loops = '{{}}'::jsonb,
                    -- The lifecycle archive namespace is the replaced
                    -- runner's deployment; the new one's first lifecycle
                    -- request records its own.
                    archive_namespace = NULL,
                    slots_used = (
                        SELECT count(*) FROM agent_attempts
                        WHERE host_id = EXCLUDED.host AND status = 'running'
                    )
                RETURNING {HOST_COLUMNS}
                """,
                host,
                json.dumps(normalize_capabilities(capabilities)),
                slots_total,
                sandbox_manager_url,
                runner_version,
                json.dumps(labels or {}),
                credential_hash,
                before == HOST_DRAINING,
                before == HOST_DISABLED,
            )
            if existing is not None:
                await end_host_leases(conn, [host])
        return self._host_row_to_dict(row)

    @override
    async def authenticate_host(self, *, host: str, credential_hash: str) -> dict[str, Any] | None:
        async with self._pool.acquire() as conn:
            row = await conn.fetchrow(
                f"""
                SELECT {HOST_COLUMNS} FROM agent_runner_hosts
                WHERE host = $1 AND credential_hash IS NOT NULL AND credential_hash = $2
                  AND status <> '{HOST_DISABLED}'
                """,
                host,
                credential_hash,
            )
        return None if row is None else self._host_row_to_dict(row)

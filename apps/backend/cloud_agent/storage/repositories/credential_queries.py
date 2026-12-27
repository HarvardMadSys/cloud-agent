"""Postgres implementation of the MCP relay's credential lookups."""

from __future__ import annotations

from typing import TYPE_CHECKING, override

from cloud_agent.ports.credential_queries import CredentialQueries
from cloud_agent.storage._sql.fences import (
    CURRENT_RUNNING_ATTEMPT,
    LIVE_ATTEMPT,
    RESIDENCY_CALLER_FROM,
    residency_caller_sql,
)
from cloud_agent.storage._sql.mcp import LIVE_RELAY_BINDING, mcp_binding_row
from cloud_agent.storage._sql.mcp_residency import residency_fence_sql

if TYPE_CHECKING:
    from collections.abc import Collection
    from typing import Any

    import asyncpg

    from cloud_agent.ports.credential_queries import AttemptFence


class PostgresCredentialQueries(CredentialQueries):
    """Which attempt an MCP credential speaks for, and the connections it may reach."""

    def __init__(self, pool: asyncpg.Pool) -> None:
        """Wrap the pool the control plane already owns."""
        self._pool = pool

    @override
    async def resolve_residency_attempt(
        self, *, thread_id: str, residency_generation: int
    ) -> dict[str, Any] | None:
        async with self._pool.acquire() as conn:
            row = await conn.fetchrow(
                f"""
                SELECT j.id AS job_id, a.id AS attempt_id, a.lease_generation
                FROM {RESIDENCY_CALLER_FROM}
                WHERE {residency_caller_sql("$1", "$2")}
                  AND {CURRENT_RUNNING_ATTEMPT}
                """,
                thread_id,
                residency_generation,
            )
        return dict(row) if row is not None else None

    @override
    async def live_mcp_connections(
        self, attempts: Collection[AttemptFence]
    ) -> dict[AttemptFence, set[int]]:
        # The same fence and bindings as resolve_model_credential with no
        # residency, whose residency predicate is then true, joined for every
        # attempt at once. The reaper kept a binding only while it was enabled,
        # its connection not deleted, its job owner's own and not disabled, and
        # so does this read (LIVE_RELAY_BINDING); the owner and status columns it
        # compares are NOT NULL, so SQL's comparisons are Python's.
        if not attempts:
            return {}
        job_ids, attempt_ids, generations = (list(column) for column in zip(*attempts, strict=True))
        async with self._pool.acquire() as conn:
            rows = await conn.fetch(
                f"""
                SELECT o.job_id, o.attempt_id, o.lease_generation, b.connection_id
                FROM unnest($1::text[], $2::bigint[], $3::bigint[])
                     AS o(job_id, attempt_id, lease_generation)
                JOIN agent_attempts a
                  ON a.id = o.attempt_id AND a.lease_generation = o.lease_generation
                JOIN agent_jobs j ON j.id = a.job_id AND j.id = o.job_id
                JOIN agent_mcp_thread_bindings b ON b.thread_id = j.thread_id
                JOIN agent_mcp_connections c ON c.id = b.connection_id
                WHERE {LIVE_ATTEMPT}
                  AND {LIVE_RELAY_BINDING}
                """,
                job_ids,
                attempt_ids,
                generations,
            )
        live: dict[AttemptFence, set[int]] = {}
        for row in rows:
            attempt = (row["job_id"], row["attempt_id"], row["lease_generation"])
            live.setdefault(attempt, set()).add(row["connection_id"])
        return live

    @override
    async def resolve_model_credential(
        self,
        *,
        job_id: str,
        attempt_id: int,
        lease_generation: int,
        residency_generation: int | None = None,
    ) -> dict[str, Any] | None:
        async with self._pool.acquire() as conn:
            row = await conn.fetchrow(
                f"""
                SELECT j.user_id, j.id AS job_id, j.model, j.state, j.thread_id
                FROM agent_attempts a
                JOIN agent_jobs j ON j.id = a.job_id
                WHERE a.id = $1
                  AND a.lease_generation = $2
                  AND j.id = $3
                  AND {LIVE_ATTEMPT}
                  AND {residency_fence_sql("$4")}
                """,
                attempt_id,
                lease_generation,
                job_id,
                residency_generation,
            )
            if row is None:
                return None
            bindings = await conn.fetch(
                """
                SELECT b.thread_id, b.connection_id, b.alias, b.enabled, b.selection_pending,
                       b.config_revision, b.authorization_epoch, b.capability_revision,
                       b.policy_revision, b.rules, b.resource_rules, b.prompt_rules,
                       c.user_id AS owner_id, c.status AS connection_status,
                       c.deleted_at, c.label, c.transport, c.location,
                       c.enabled AS connection_enabled,
                       c.config_revision AS connection_config_revision,
                       c.authorization_epoch AS connection_authorization_epoch,
                       c.credential_version AS connection_credential_version
                FROM agent_mcp_thread_bindings b
                JOIN agent_mcp_connections c ON c.id = b.connection_id
                -- A sandbox server runs behind the sandbox's own MCP gateway;
                -- the relay never dials it, so never lists it either.
                WHERE b.thread_id = $1 AND b.enabled AND c.location <> 'sandbox'
                ORDER BY b.alias, b.connection_id
                """,
                row["thread_id"],
            )
        return {
            "user_id": row["user_id"],
            "job_id": row["job_id"],
            "thread_id": row["thread_id"],
            # Read under the same fence, and never returned to the sandbox.
            "mcp_bindings": [mcp_binding_row(binding) for binding in bindings],
            "model": row["model"],
        }

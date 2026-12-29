"""The MCP relay's credential lookups.

Which attempt a resident process is serving, and that attempt's owner and MCP
bindings under the live fence.
"""

from __future__ import annotations

from typing import TYPE_CHECKING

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

    from cloud_agent.domain.execution import AttemptFence


class PostgresCredentialQueries:
    """Which attempt an MCP credential speaks for, and the connections it may reach."""

    def __init__(self, pool: asyncpg.Pool) -> None:
        """Wrap the pool the control plane already owns."""
        self._pool = pool

    async def resolve_residency_attempt(
        self, *, thread_id: str, residency_generation: int
    ) -> dict[str, Any] | None:
        """Name the attempt a resident process is serving right now.

        Return ``{"job_id", "attempt_id", "lease_generation"}`` only while
        ``residency_generation`` is the chat's current, unexpired residency and
        the chat's running turn, its job's current attempt, was admitted to
        that same membership on the residency's host. So a credential copied
        out of one sandbox cannot speak for a turn the chat runs anywhere else.
        ``None`` between turns, after a rotation, release or expiry, and for a
        deleted chat. The caller still applies :meth:`resolve_model_credential`
        to the answer, which owns Stop, the lease and host removal.
        """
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

    async def live_mcp_connections(
        self, attempts: Collection[AttemptFence]
    ) -> dict[AttemptFence, set[int]]:
        """Name, in one read, the MCP connections each attempt may still hold a session to.

        For each attempt, the connections of the bindings
        :meth:`resolve_model_credential` returns for it, with no residency,
        that are enabled, not deleted, its job owner's own and not disabled.
        An attempt that read refuses, or one with no such binding, is absent.
        The session reaper asks this once for every attempt holding a session.

        Connection ids come back as ``int``, as the store keeps them. A caller
        that compares them with ``SessionKey.connection_id``
        (``cloud_agent.mcp.host``), which is a ``str``, must convert them
        first, as the reaper does.
        """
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

    async def resolve_model_credential(
        self,
        *,
        job_id: str,
        attempt_id: int,
        lease_generation: int,
        residency_generation: int | None = None,
    ) -> dict[str, Any] | None:
        """Resolve Agent-owned job metadata for the MCP relay's live fence.

        When supplied, the residency must still be hot, unexpired and serving
        this exact attempt. Revalidation must never move a request to a later turn.

        Return the job's owner, model and MCP binding scope only while its
        current attempt has a live lease, its job is running and has not been
        asked to stop, and the machine it runs on is still enrolled. The relay
        uses that owner to resolve stored MCP connections and checks the
        admitted binding before forwarding a request.

        The last two are what make Stop and host removal take effect here.
        Neither changes the attempt's lease or the job's state at once — a
        stopped turn settles on the lease it holds, and a removed machine's
        worker tokens still verify — so without them the relay would keep
        serving tools to a turn its owner had stopped, or to a machine that
        was taken out of the pool, until the lease ran out.

        Only Agent-owned execution and connection state participates. The
        model connection's key reaches a member through its claim and
        residency, not through this MCP lookup.

        The bindings are read fresh on every call rather than carried on the
        job, so narrowing a session takes effect on its next tool call instead
        of at its next turn.

        Disabled bindings are filtered out here rather than refused later. A
        binding turned off with no capabilities selected would otherwise be
        handed to the runner as a server whose every call fails, and the model
        would spend its budget discovering that one tool at a time instead of
        being offered nothing at all.
        """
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

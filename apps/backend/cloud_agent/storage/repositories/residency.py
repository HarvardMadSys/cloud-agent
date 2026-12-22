"""Postgres implementation of the shared-residency port.

Lifted verbatim from the single storage class this package replaced: the
statements, their bound parameters and their transaction ownership are what
they were, and only the class holding them changed.
"""

from __future__ import annotations

from typing import TYPE_CHECKING, Any, override

from cloud_agent.ports.residency import ResidencyRepository
from cloud_agent.storage._sql.fences import attempt_lease_is_live
from cloud_agent.storage._sql.hosts import LIVE_ATTEMPT_HOST
from cloud_agent.storage._sql.sandbox_transitions import (
    ESTABLISH_RESIDENCY_MEMBERS_SQL,
    EXTEND_MEMBERS_SQL,
    REAP_EXPIRED_RESIDENCIES_MEMBERS_SQL,
    RELEASE_RESIDENCY_MEMBERS_SQL,
    RELEASE_SHARED_RESIDENCY_IF_QUIESCENT_MEMBERS_SQL,
)
from cloud_agent.storage.deadlocks import retry_deadlock_victim

if TYPE_CHECKING:
    from collections.abc import Sequence

    import asyncpg


class PostgresResidencyRepository(ResidencyRepository):
    """The lease that says which host may speak for a retained chat."""

    def __init__(self, pool: asyncpg.Pool) -> None:
        """Wrap the pool the control plane already owns."""
        self._pool = pool

    @override
    async def establish_residency(
        self,
        *,
        thread_id: str,
        attempt_id: int,
        lease_generation: int,
        host: str,
        runtime_id: str,
        runtime_version: str | None,
        ttl_seconds: float,
        sandbox_id: str | None = None,
    ) -> dict[str, Any] | None:
        del runtime_id, runtime_version
        async with self._pool.acquire() as conn, conn.transaction():
            attempt = await conn.fetchrow(
                f"""
                SELECT a.id, a.job_id FROM agent_attempts a
                WHERE a.id = $1 AND a.lease_generation = $2 AND a.host_id = $3
                  AND a.status = 'running'
                  AND {LIVE_ATTEMPT_HOST}
                FOR SHARE OF a
                """,
                attempt_id,
                lease_generation,
                host,
            )
            if attempt is None:
                return None
            earns = await conn.fetchrow(
                """
                SELECT j.id AS job_id, j.user_id, j.model, j.runtime, j.reasoning_effort,
                       j.model_connection_id
                FROM agent_jobs j
                WHERE j.id = $1 AND j.thread_id = $2
                  AND j.current_attempt_id = $3
                FOR SHARE
                """,
                attempt["job_id"],
                thread_id,
                attempt_id,
            )
            if earns is None or not await attempt_lease_is_live(conn, attempt_id):
                return None
            # Attempt, then membership: the order every admission writer keeps.
            member = await conn.fetchrow(
                """
                SELECT g.host, g.runtime_id, g.runtime_version
                FROM agent_thread_sandbox_memberships m
                JOIN agent_sandboxes g ON g.id = m.sandbox_id
                WHERE m.thread_id = $1 AND g.host = $2
                  AND ($3::text IS NULL OR m.sandbox_id = $3)
                  AND m.active_attempt_id = $4
                FOR UPDATE OF m
                """,
                thread_id,
                host,
                sandbox_id,
                attempt_id,
            )
            if member is None:
                return None
            # A deleted chat earns nothing, even from a still-live attempt:
            # the delete released its residency, and a new generation would
            # be one it never closes. The check lives in this statement, not
            # the reads above. Owner deletion updates the running job before
            # releasing the membership, so either it committed before the
            # job lock above was granted and this fresh snapshot sees the
            # tombstone, or it waits for this commit and its release then
            # takes the generation minted here as well. A local account whose
            # access ended earns nothing either, by the same argument: its
            # termination updates the running job before releasing. Nor does
            # a stopped turn: Stop writes the job row share-locked above, so
            # either it committed first and this statement sees it, or it
            # waits for this commit, and every relay then refuses the stopped
            # turn whatever generation this minted.
            row = await conn.fetchrow(
                ESTABLISH_RESIDENCY_MEMBERS_SQL,
                thread_id,
                ttl_seconds,
                attempt_id,
                host,
                lease_generation,
                sandbox_id,
            )
            if row is None:
                return None
        result = dict(row)
        result["host"] = member["host"]
        result["runtime_id"] = member["runtime_id"]
        result["runtime_version"] = member["runtime_version"]
        result["establishing_job_id"] = earns["job_id"]
        result["establishing_attempt_id"] = attempt["id"]
        result["user_id"] = earns["user_id"]
        result["model"] = earns["model"]
        # What the establishing turn runs on, so the caller hands this
        # residency the credential of the connection the turn runs on.
        result["runtime"] = earns["runtime"]
        result["reasoning_effort"] = earns["reasoning_effort"]
        result["model_connection_id"] = earns["model_connection_id"]
        return result

    @override
    async def heartbeat_residencies(
        self,
        *,
        residencies: Sequence[tuple[str, int]],
        ttl_seconds: float,
        host: str | None = None,
    ) -> set[tuple[str, int]]:
        # One transaction for the whole beat: it locks the rows in thread order
        # first, the order the storage lock order sets for several memberships.
        # Every writer that takes several takes them so, before writing any:
        # host revocation, the writes to all of a group's members, Fork and
        # owner deletion.
        #
        # Lapsed rows are locked too, though the update extends none: one a
        # concurrent beat extended just before it lapsed reads as lapsed to the
        # lock and as live to the update, which would then take it out of
        # order. The residency reaper skips locked rows, so it never waits here.
        beats = list(
            dict.fromkeys((str(thread), int(generation)) for thread, generation in residencies)
        )
        if not beats:
            return set()
        threads = [thread for thread, _ in beats]
        generations = [generation for _, generation in beats]

        async def extend() -> set[tuple[str, int]]:
            async with self._pool.acquire() as conn, conn.transaction():
                await conn.execute(
                    """
                    SELECT m.thread_id FROM agent_thread_sandbox_memberships m
                    JOIN unnest($1::text[], $2::bigint[]) AS beat(thread_id, generation)
                      ON beat.thread_id = m.thread_id
                     AND beat.generation = m.residency_generation
                    WHERE m.residency_status = 'hot'
                    ORDER BY m.thread_id
                    FOR UPDATE OF m
                    """,
                    threads,
                    generations,
                )
                rows = await conn.fetch(
                    EXTEND_MEMBERS_SQL,
                    threads,
                    generations,
                    ttl_seconds,
                    host,
                )
            return {(row["thread_id"], int(row["residency_generation"])) for row in rows}

        return await retry_deadlock_victim("heartbeat_residencies", extend)

    @override
    async def release_residency(
        self, *, thread_id: str, generation: int, host: str | None = None
    ) -> bool:
        async with self._pool.acquire() as conn:
            released = await conn.fetchval(
                RELEASE_RESIDENCY_MEMBERS_SQL,
                thread_id,
                generation,
                host,
            )
        return released is not None

    @override
    async def release_shared_residency_if_quiescent(
        self,
        *,
        thread_id: str,
        generation: int,
        process_generation: int,
        host: str,
        sandbox_id: str,
    ) -> bool:
        async with self._pool.acquire() as conn:
            released = await conn.fetchval(
                RELEASE_SHARED_RESIDENCY_IF_QUIESCENT_MEMBERS_SQL,
                thread_id,
                generation,
                host,
                sandbox_id,
                process_generation,
            )
        return released is not None

    @override
    async def open_shared_residencies(
        self, *, residencies: Sequence[tuple[str, str, int]]
    ) -> set[tuple[str, str, int]]:
        if not residencies:
            return set()
        async with self._pool.acquire() as conn:
            rows = await conn.fetch(
                """
                SELECT m.sandbox_id, m.thread_id, m.residency_generation
                FROM agent_thread_sandbox_memberships m
                JOIN unnest($1::text[], $2::text[], $3::bigint[])
                    AS asked(sandbox_id, thread_id, generation)
                  ON asked.thread_id = m.thread_id AND asked.sandbox_id = m.sandbox_id
                 AND asked.generation = m.residency_generation
                WHERE m.residency_status <> 'none'
                """,
                [sandbox_id for sandbox_id, _, _ in residencies],
                [thread_id for _, thread_id, _ in residencies],
                [int(generation) for _, _, generation in residencies],
            )
        return {
            (row["sandbox_id"], row["thread_id"], int(row["residency_generation"])) for row in rows
        }

    @override
    async def reap_expired_residencies(self, *, limit: int = 200) -> list[dict[str, Any]]:
        async with self._pool.acquire() as conn:
            rows = await conn.fetch(
                REAP_EXPIRED_RESIDENCIES_MEMBERS_SQL,
                limit,
            )
        return [dict(row) for row in rows]

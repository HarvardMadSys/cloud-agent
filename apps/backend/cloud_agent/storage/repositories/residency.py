"""Which host holds a sandbox group resident.

Establishment, heartbeat, release, and the reaper that expires what stopped heartbeating.
"""

from __future__ import annotations

from typing import TYPE_CHECKING, Any

from cloud_agent.domain.pending_messages import QUEUE_PAUSED_STOPPED
from cloud_agent.domain.residency import EndedResidencies
from cloud_agent.storage._sql.fences import attempt_lease_is_live
from cloud_agent.storage._sql.goals import arm_stopped_turn_wakeup
from cloud_agent.storage._sql.hosts import LIVE_ATTEMPT_HOST
from cloud_agent.storage._sql.pending_messages import PAUSE_QUEUE_SQL
from cloud_agent.storage._sql.residency_ends import (
    CONNECTION_CHANGED,
    STOPPED_TURN_LIMIT_S,
    end_stale_residencies,
    release_due_residencies,
)
from cloud_agent.storage._sql.sandbox import lock_memberships
from cloud_agent.storage._sql.sandbox_transitions import (
    CLEAR_MARKS_MEMBERS_SQL,
    DELETED_MEMBER_CLOSED_SQL,
    DELETED_MEMBERS_SQL,
    ESTABLISH_RESIDENCY_MEMBERS_SQL,
    EXTEND_MEMBERS_SQL,
    PROCESSES_TO_CLOSE_SQL,
    REAP_EXPIRED_RESIDENCIES_MEMBERS_SQL,
    RELEASE_ARCHIVED_MEMBERS_SQL,
    RELEASE_RESIDENCY_MEMBERS_SQL,
    RELEASE_SHARED_RESIDENCY_IF_QUIESCENT_MEMBERS_SQL,
    STALE_THREADS_SQL,
    STOPPING_TURNS_SQL,
)
from cloud_agent.storage.deadlocks import retry_deadlock_victim

if TYPE_CHECKING:
    from collections.abc import Sequence

    import asyncpg


class PostgresResidencyRepository:
    """The lease that says which host may speak for a retained chat."""

    def __init__(self, pool: asyncpg.Pool) -> None:
        """Wrap the pool the control plane already owns."""
        self._pool = pool

    async def establish_residency(
        self,
        *,
        thread_id: str,
        attempt_id: int,
        lease_generation: int,
        host: str,
        ttl_seconds: float,
        sandbox_id: str | None = None,
    ) -> dict[str, Any] | None:
        """Take (or rotate) a chat's residency; ``None`` = not earned.

        Residency is something the exact worker attempt earns by *currently*
        running the thread's turn on this host, while that host is still
        enrolled and nobody has stopped the turn. Attempt id, lease
        generation, current-job ownership, membership ownership, status, lease
        expiry, the job's state and Stop, and the host's enrollment are
        checked in the same transaction as rotation, so a delayed request from
        a superseded attempt cannot take over its successor's residency, and a
        removed machine's saved worker token cannot open a new one. The
        membership generation only ever increments, so every credential handed
        out for an earlier generation stops being accepted.

        Stop is read from the job, as every relay reads it
        (:data:`~cloud_agent.storage._sql.fences.LIVE_ATTEMPT`). The lease
        says nothing about it: a stopped turn's heartbeat still renews the
        lease, under which its host releases the activation and finishes the
        turn. Without the job's flag, that host could open a residency after
        the Stop, and be handed the owner's current key with it.
        """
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
                SELECT j.user_id, j.model, j.runtime, j.reasoning_effort,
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
                SELECT 1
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
            # A deleted chat, a stopped turn or an ended account earns nothing, even from a
            # live attempt; checked in this statement, not the reads above. Each of those
            # writes the job row share-locked above before it releases the membership, so
            # either this fresh snapshot sees it or its release takes this generation too.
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
        return {**dict(row), **dict(earns)}

    async def heartbeat_residencies(
        self,
        *,
        residencies: Sequence[tuple[str, int]],
        ttl_seconds: float,
        host: str | None = None,
    ) -> set[tuple[str, int]]:
        """Extend several residencies' leases at once.

        Returns the ``(thread_id, generation)`` of every residency extended;
        one missing from the answer was not extended. Only the generation that
        holds a residency extends it. ``host`` narrows the write to the machine
        the row names: a beat is a holder's statement, and a guessed (thread,
        generation) from anywhere else must extend nothing. Expiry is equally
        final: a hot row waiting for the reaper cannot use a late beat to
        regain authority.

        An archived conversation's residency ends here instead, once no turn
        or Fork uses it.

        The rows are locked in thread order, and the beat runs again if
        Postgres picks it as a deadlock's victim. Any other failure is raised,
        never answered as "not extended": a host tears a sandbox down on that
        answer.
        """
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
                await conn.execute(RELEASE_ARCHIVED_MEMBERS_SQL, threads, generations, host)
                rows = await conn.fetch(
                    EXTEND_MEMBERS_SQL,
                    threads,
                    generations,
                    ttl_seconds,
                    host,
                    STOPPED_TURN_LIMIT_S,
                )
            return {(row["thread_id"], int(row["residency_generation"])) for row in rows}

        return await retry_deadlock_victim("heartbeat_residencies", extend)

    async def release_residency(
        self, *, thread_id: str, generation: int, host: str | None = None
    ) -> bool:
        """End a residency (teardown/eviction) — only its own generation.

        Returns whether this released it.
        """
        async with self._pool.acquire() as conn:
            released = await conn.fetchval(
                RELEASE_RESIDENCY_MEMBERS_SQL,
                thread_id,
                generation,
                host,
            )
        return released is not None

    async def release_shared_residency_if_quiescent(
        self,
        *,
        thread_id: str,
        generation: int,
        process_generation: int,
        host: str,
        sandbox_id: str,
    ) -> bool:
        """Release a stopped shared member unless a durable transition owns it.

        A host observation is sampled before its heartbeat transaction. Native
        Fork can rotate and mint a new residency after that sample but before
        the heartbeat reaches this method. The group's durable operation fence,
        member attempt, and observed process generation therefore participate
        in the same UPDATE that releases the residency. The membership must also
        have accepted the stopped/lost observation; checking any of these in
        Python would recreate the revoke-after-mint race this method exists to
        prevent. Returns whether this released it.
        """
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

    async def open_shared_residencies(
        self, *, residencies: Sequence[tuple[str, str, int]]
    ) -> set[tuple[str, str, int]]:
        """Return which ``(sandbox_id, thread_id, generation)`` residencies are still open.

        Open is the generation its member still holds, not yet released. Read
        without locks, and enough to rule a release out: a member never
        changes group, its generation only grows, and a released generation
        is never held again, so one this read finds closed stays closed.
        Whether an open one may be released is
        :meth:`release_shared_residency_if_quiescent`'s to decide.
        """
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

    async def reap_expired_residencies(self, *, limit: int = 200) -> list[dict[str, Any]]:
        """Mark a bounded page of expired hot residencies as ``none``.

        The control plane's unilateral half of the fence: the host may still
        be running the sandbox, but its generation no longer opens anything —
        not heartbeats, not credentials — and the next turn goes COLD.
        """
        async with self._pool.acquire() as conn:
            rows = await conn.fetch(
                REAP_EXPIRED_RESIDENCIES_MEMBERS_SQL,
                limit,
            )
        return [dict(row) for row in rows]

    async def end_stale_residencies(
        self, *, connection_id: str | None = None, batch_size: int = 25
    ) -> EndedResidencies:
        """End the residencies started on an older revision of a connection, or on a dead one.

        ``None`` means every connection, which finds what an interrupted change left. A
        residency that serves no admitted turn is released. An admitted turn is stopped as by
        its owner's Stop, and its residency ends with it, or after a short time. Each
        transaction takes at most ``batch_size`` chats.
        """
        ended = EndedResidencies()
        batch: list[str] = []
        while True:
            async with self._pool.acquire() as conn:
                found = await conn.fetch(
                    STALE_THREADS_SQL, batch_size, connection_id, batch[-1] if batch else ""
                )
            batch = [str(row["thread_id"]) for row in found]
            if not batch:
                return ended

            async def end(chats: list[str] = batch) -> EndedResidencies:
                async with self._pool.acquire() as conn, conn.transaction():
                    return await _end_stale(conn, chats, connection_id)

            part = await retry_deadlock_victim("end_stale_residencies", end)
            ended.released += part.released
            ended.stopping += part.stopping

    async def stopping_turns(self) -> list[dict[str, Any]]:
        """The stopped turns whose residency still waits for them: what hosts should interrupt."""
        async with self._pool.acquire() as conn:
            return [dict(row) for row in await conn.fetch(STOPPING_TURNS_SQL)]

    async def end_due_residencies(self, *, thread_id: str | None = None) -> list[dict[str, Any]]:
        """Release the residencies whose stopped turn has ended, or did not in time.

        Returns every process still to close, until :meth:`residencies_closed` names it.
        """
        async with self._pool.acquire() as conn:
            await release_due_residencies(conn, thread_id)
            return [dict(row) for row in await conn.fetch(PROCESSES_TO_CLOSE_SQL, thread_id)]

    async def deleted_members(self, *, job_id: str) -> list[dict[str, Any]]:
        """The deleted chats that still have a place in this turn's sandbox and work on nothing.

        Each with its host and its last residency, whose process may still run there.
        """
        async with self._pool.acquire() as conn:
            return [dict(row) for row in await conn.fetch(DELETED_MEMBERS_SQL, job_id)]

    async def deleted_member_closed(self, *, thread_id: str, generation: int) -> None:
        """Record that the host has closed a deleted chat's process, so its place is free."""
        async with self._pool.acquire() as conn:
            await conn.execute(DELETED_MEMBER_CLOSED_SQL, thread_id, generation)

    async def residencies_closed(self, released: Sequence[dict[str, Any]]) -> None:
        """Forget the processes whose hosts were asked to close them.

        A host that did not answer closes its own at its next heartbeat, which refuses it.
        """
        async with self._pool.acquire() as conn:
            await conn.execute(
                CLEAR_MARKS_MEMBERS_SQL,
                [str(row["thread_id"]) for row in released],
                [int(row["generation"]) for row in released],
            )


async def _end_stale(conn: Any, threads: list[str], connection_id: str | None) -> EndedResidencies:
    """End these chats' stale residencies, and stop the turns that were running on them."""
    # Conversations, turns, memberships: the order of every write that stops turns.
    await conn.execute(
        "SELECT id FROM agent_threads WHERE id = ANY($1::text[]) ORDER BY id FOR NO KEY UPDATE",
        threads,
    )
    await conn.execute(
        "SELECT id FROM agent_jobs WHERE thread_id = ANY($1::text[]) AND state = 'running' "
        "ORDER BY id FOR NO KEY UPDATE",
        threads,
    )
    await lock_memberships(conn, threads)
    ended = await end_stale_residencies(conn, threads, connection_id)
    stopped = await conn.fetch(
        "UPDATE agent_jobs SET cancel_requested = TRUE, stop_reason = $2, updated_at = NOW() "
        "WHERE id = ANY($1::text[]) AND NOT cancel_requested RETURNING id, thread_id",
        [row["job_id"] for row in ended.stopping],
        CONNECTION_CHANGED,
    )
    # What the owner's own Stop does to the chat: its waiting messages and its goal wait too.
    await conn.execute(PAUSE_QUEUE_SQL, [row["thread_id"] for row in stopped], QUEUE_PAUSED_STOPPED)
    for row in stopped:
        await arm_stopped_turn_wakeup(conn, thread_id=row["thread_id"], job_id=row["id"])
    return ended

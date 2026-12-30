"""Stopping a sandbox group: by an admin, by a background sweep, or when its idle stop falls due."""

from __future__ import annotations

from typing import TYPE_CHECKING, Any

from cloud_agent.domain.sandbox_deletion import (
    FULL_DISK_RETRY_SECONDS,
    NEVER_CREATED_QUIET_SECONDS,
    SWEEP_MAX_WAIT_SECONDS,
)
from cloud_agent.domain.sandbox_group import (
    DeletionState,
    GroupState,
    sql_list,
)
from cloud_agent.storage._sql.admin_audit import insert_audit_row
from cloud_agent.storage._sql.compute_admission import lock_compute_entry
from cloud_agent.storage._sql.hosts import (
    MOVING_OUT_HOST_SQL,
    REMOVED_HOST_SQL,
    UNCONTAINED_GROUP_SQL,
    UNDELETED_GROUP_SQL,
    moving_out_hosts,
    release_covered_sandboxes,
)
from cloud_agent.storage._sql.rows import load_json
from cloud_agent.storage._sql.sandbox import member_turn_running
from cloud_agent.storage._sql.sandbox_transitions import REQUEST_GROUP_STOP_SQL
from cloud_agent.storage.repositories.sandbox._common import (
    _GROUP_WORK_PENDING_SQL,
    SandboxRepositoryBase,
)

if TYPE_CHECKING:
    from collections.abc import Mapping, Sequence
    from datetime import datetime

    import asyncpg

#: True when sandbox ``g`` has members and its owner deleted every one of
#: their chats. A failed Fork's placeholder is tombstoned the same way.
_EVERY_CHAT_DELETED_SQL = """
EXISTS (SELECT 1 FROM agent_thread_sandbox_memberships m WHERE m.sandbox_id = g.id)
AND NOT EXISTS (
    SELECT 1 FROM agent_thread_sandbox_memberships m
    JOIN agent_threads t ON t.id = m.thread_id
    WHERE m.sandbox_id = g.id AND t.deleted_at IS NULL
)
"""


def _sweep_wait_sql(seconds: int) -> str:
    """SQL: how long the sweep leaves sandbox ``g`` alone.

    ``seconds``, doubled for each time its deletion stopped at a failure, up to
    ``SWEEP_MAX_WAIT_SECONDS``. A failure that is tried again by itself does not count. Each
    request leaves audit rows, and may leave files on its host.
    """
    return f"""make_interval(secs => LEAST(
        {SWEEP_MAX_WAIT_SECONDS},
        {seconds} * power(2, LEAST(16, (
            SELECT COUNT(*) FROM agent_sandbox_events refused
            WHERE refused.sandbox_id = g.id AND refused.event_type = 'deletion_failed'
              AND refused.details->>'retry_scheduled' = 'false'
        )))
    ))"""


#: No deletion of sandbox ``g`` was asked for, or its host refused one that named no container. That
#: refusal waits for nobody: the host's next report adds the container, or it is asked again, later
#: after each refusal (``_NEVER_CREATED_SQL``). Any other failed deletion is an administrator's to resume.
_SWEEP_MAY_DELETE_SQL = f"""(
    g.deletion_state = {DeletionState.NONE.sql}
    OR (
        g.deletion_state = {DeletionState.FAILED.sql}
        AND g.deletion_request_id IS NOT NULL AND g.deletion_container_id IS NULL
    )
)"""

#: The host's disk was too full to pack the archive that was asked for sandbox ``g``. Nobody reads that
#: error when the sweep asked, so the sweep asks again, later after each refusal: nothing else frees
#: the space the sandbox takes. Only while ``$2``, archives are enabled. A request still pending has
#: stopped because the host did not confirm that it dropped what it packed. Going on with it repeats
#: only that, so nothing is packed again before the host has answered. If the host was never asked,
#: because the cleanup could not be recorded, the same request packs again. The host's answer and its
#: time are read from the sandbox's events, which commit with the request's changes. A write of the
#: attempt history may be dropped, but only that history names the full disk of a request from before
#: the events held the host's status.
_FULL_DISK_RETRY_SQL = f"""(
    $2::boolean AND NOT g.deletion_discard AND g.state = {GroupState.STOPPED.sql}
    AND (
        g.deletion_state = {DeletionState.FAILED.sql}
        OR (
            g.deletion_state = {DeletionState.PENDING.sql}
            AND g.deletion_retry_exhausted_at IS NOT NULL
        )
    )
    AND (
        SELECT (
                   bool_or(tried.details->>'sandbox_manager_status' = '507')
                   OR EXISTS (
                       SELECT 1 FROM agent_sandbox_deletion_attempts attempt
                       WHERE attempt.request_id = g.deletion_request_id
                         AND attempt.sandbox_manager_status = 507
                   )
               )
               AND max(tried.created_at) < NOW() - {_sweep_wait_sql(FULL_DISK_RETRY_SECONDS)}
        FROM agent_sandbox_events tried
        WHERE tried.sandbox_id = g.id
          AND tried.details->>'request_id' = g.deletion_request_id
    )
)"""

#: Sandbox ``g`` has a container on a host that can be asked to stop and delete it.
_RETAINED_SQL = f"""(
    g.state IN {sql_list(GroupState.RUNNING, GroupState.STOPPED)}
    AND g.container_id IS NOT NULL
    AND EXISTS (
        SELECT 1 FROM agent_runner_hosts h WHERE h.host = g.host AND h.status = 'online'
    )
)"""

#: Sandbox ``g`` never recorded a container and nothing is left of it but the row. The wait gives a
#: container that is being created time to be reported. It doubles with each request its host
#: refused, up to a day.
_NEVER_CREATED_SQL = f"""(
    {UNCONTAINED_GROUP_SQL}
    AND g.updated_at < NOW() - {_sweep_wait_sql(NEVER_CREATED_QUIET_SECONDS)}
    AND (
        {REMOVED_HOST_SQL.format(host="g.host")}
        OR EXISTS (
            SELECT 1 FROM agent_runner_hosts h WHERE h.host = g.host AND h.status = 'online'
        )
    )
    AND NOT EXISTS (
        SELECT 1 FROM agent_sandbox_checkpoints c
        WHERE c.sandbox_id = g.id AND c.state IN ('reported', 'verified')
    )
)"""

#: The stop fence of every listed group whose retained stop is due: idle past its deadline, or
#: stopping, dirty or lost, with nothing running in it. ``$1``..``$4`` are the listed groups' origin
#: threads, ids, containers and generations, all of which must match, and ``$5`` the host. Each
#: answer carries its listing's position.
_DUE_STOPS_SQL = f"""
SELECT beat.position, g.origin_thread_id AS thread_id, g.generation,
       CASE
           WHEN (g.state = {GroupState.STOPPING.sql} AND g.stop_requested_at IS NULL)
             OR origin.activation_generation = 0 THEN 0::bigint
           ELSE origin.activation_generation
       END AS activation_generation,
       CASE
           WHEN EXISTS (
               SELECT 1 FROM agent_thread_sandbox_memberships m
               WHERE m.sandbox_id = g.id
           ) AND NOT EXISTS (
               SELECT 1 FROM agent_thread_sandbox_memberships m
               WHERE m.sandbox_id = g.id
                 AND COALESCE(m.context_status, '') <> 'lost'
                 AND COALESCE(m.native_state, '') <> 'lost'
           ) THEN 'lost'
           WHEN g.state = {GroupState.LOST.sql} THEN 'lost'
           WHEN origin.activation_generation = 0 THEN 'orphaned_attempt'
           WHEN g.state = {GroupState.STOPPING.sql} AND g.stop_requested_at IS NULL
               THEN 'orphaned_attempt'
           ELSE 'idle'
       END AS reason,
       (
           SELECT COALESCE(
               jsonb_object_agg(m.thread_id, m.activation_generation),
               '{{}}'::jsonb
           )
           FROM agent_thread_sandbox_memberships m
           WHERE m.sandbox_id = g.id
       ) AS member_activation_generations
FROM unnest($1::text[], $2::text[], $3::text[], $4::bigint[])
    WITH ORDINALITY AS beat(thread_id, sandbox_id, container_id, generation, position)
JOIN agent_sandboxes g
  ON g.id = beat.sandbox_id AND g.origin_thread_id = beat.thread_id
 AND g.container_id = beat.container_id AND g.generation = beat.generation
JOIN agent_thread_sandbox_memberships origin
  ON origin.sandbox_id = g.id AND origin.thread_id = g.origin_thread_id
WHERE g.host = $5
  AND g.active_operation_count = 0
  AND NOT {member_turn_running("g")}
  AND (
        (g.state = {GroupState.RUNNING.sql} AND g.idle_deadline IS NOT NULL
            AND g.idle_deadline <= clock_timestamp())
        OR g.state IN {sql_list(GroupState.STOPPING, GroupState.LOST)}
  )
"""


async def _lock_group_to_stop(
    conn: asyncpg.Connection,
    sandbox_id: str,
    *,
    fence: Mapping[str, Any],
    eligible_sql: str = "TRUE",
) -> asyncpg.Record | str:
    """Lock a group that can stop now and return its row, else the request's answer.

    ``fence`` is the group's columns as the caller last read them, and
    ``eligible_sql`` what must hold of group ``g`` for this kind of stop. A
    stop already requested answers ``accepted``: there is nothing to write.
    """
    await conn.execute("SET LOCAL statement_timeout = '5s'")
    # Membership before group. Claims hold a shared group lock until committed.
    await conn.fetch(
        "SELECT thread_id FROM agent_thread_sandbox_memberships "
        "WHERE sandbox_id = $1 ORDER BY thread_id FOR UPDATE",
        sandbox_id,
    )
    group = await conn.fetchrow(
        f"""
        SELECT g.id, g.user_id, g.host, g.generation, g.container_id, g.last_activity_at,
               g.state, g.stop_requested_at, g.active_operation_count,
               g.terminal_count, g.terminal_count_observed_at, NOW() AS observed_at,
               ({eligible_sql}) AS eligible
        FROM agent_sandboxes g WHERE g.id = $1 FOR UPDATE
        """,
        sandbox_id,
    )
    if group is None:
        return "not_found"
    if any(group[column] != value for column, value in fence.items()) or not group["eligible"]:
        return "stale"
    if group["state"] == "stopping" and group["stop_requested_at"] is not None:
        return "accepted"
    if group["state"] != "running":
        return "not_running"
    busy = await conn.fetchval(_GROUP_WORK_PENDING_SQL, sandbox_id)
    if busy or group["active_operation_count"]:
        return "busy"
    return group


class GroupStopMixin(SandboxRepositoryBase):
    """Request and fence the stop of a sandbox group."""

    async def _mark_stop_requested(
        self,
        conn: asyncpg.Connection,
        group: asyncpg.Record,
        *,
        event_type: str,
        source: str,
        actor_id: str,
        details: dict[str, Any] | None = None,
    ) -> None:
        """Record the request and write its marker, on a group locked to stop."""
        await self._record_history_event(
            conn,
            group=group,
            event_type=event_type,
            source=source,
            actor_id=actor_id,
            from_state="running",
            to_state="stopping",
            details=details,
        )
        await conn.execute(REQUEST_GROUP_STOP_SQL, group["id"])

    async def _request_sweep_stop(
        self,
        *,
        sandbox_id: str,
        generation: int,
        container_id: str,
        actor_id: str,
        eligible_sql: str,
        event_type: str,
    ) -> str:
        """Ask for the stop a background sweep decided on, if the group still qualifies."""
        async with self._pool.acquire() as conn, conn.transaction():
            group = await _lock_group_to_stop(
                conn,
                sandbox_id,
                fence={"generation": generation, "container_id": container_id},
                eligible_sql=eligible_sql,
            )
            if isinstance(group, str):
                return group
            await self._mark_stop_requested(
                conn, group, event_type=event_type, source="system", actor_id=actor_id
            )
        return "accepted"

    async def request_admin_stop(
        self,
        *,
        sandbox_id: str,
        generation: int,
        container_id: str,
        last_activity_at: datetime,
        actor_id: str,
        admin_ip: str,
    ) -> str:
        """Queue a reviewed, quiescent container stop under its admission fence.

        The host still checks its local terminals and operations before acting.
        The database marker survives observations and excludes new admission
        until Docker confirms the stop. No container or workspace is deleted.
        """
        async with self._pool.acquire() as conn, conn.transaction():
            group = await _lock_group_to_stop(
                conn,
                sandbox_id,
                fence={
                    "generation": generation,
                    "container_id": container_id,
                    "last_activity_at": last_activity_at,
                },
            )
            if isinstance(group, str):
                return group
            if group["terminal_count"]:
                return "terminals_open"
            terminal_observed = group["terminal_count_observed_at"]
            if (
                group["terminal_count"] is None
                or terminal_observed is None
                or (group["observed_at"] - terminal_observed).total_seconds() > 90
            ):
                return "activity_unknown"
            await self._mark_stop_requested(
                conn,
                group,
                event_type="admin_stop_requested",
                source="admin",
                actor_id=actor_id,
                details={"container_present": True},
            )
            await insert_audit_row(
                conn,
                action="agent.sandbox.stop",
                actor_id=actor_id,
                admin_ip=admin_ip,
                target_user_id=group["user_id"],
                details={
                    "sandbox_id": sandbox_id,
                    "host": group["host"],
                    "generation": generation,
                    "container_id": container_id,
                },
            )
        return "accepted"

    async def sandboxes_of_deleted_sessions(
        self, *, archives_enabled: bool, limit: int = 20
    ) -> list[dict[str, Any]]:
        """List live sandboxes on online hosts whose every chat was deleted.

        Also those that never recorded a container, once unchanged for a while: their
        ``container_id`` is ``None``.

        One whose archive its host refused for a full disk is listed again later, but only with
        ``archives_enabled``: it must be archived, never deleted without that.

        Read without locks. The stop and deletion requests that act on a row
        lock the group and check its own fence again.
        """
        async with self._pool.acquire() as conn:
            rows = await conn.fetch(
                f"""
                SELECT g.id AS sandbox_id, g.generation, g.container_id,
                       g.last_activity_at, g.state
                FROM agent_sandboxes g
                WHERE ({_SWEEP_MAY_DELETE_SQL} OR {_FULL_DISK_RETRY_SQL})
                  AND ({_RETAINED_SQL} OR {_NEVER_CREATED_SQL})
                  AND {_EVERY_CHAT_DELETED_SQL}
                ORDER BY g.updated_at, g.id
                LIMIT $1
                """,
                limit,
                archives_enabled,
            )
        return [dict(row) for row in rows]

    async def request_deleted_sessions_stop(
        self, *, sandbox_id: str, generation: int, container_id: str, actor_id: str
    ) -> str:
        """Ask the host to stop a running sandbox whose every chat was deleted.

        The same durable marker an administrator's stop writes, so admission
        stays closed and the host's next heartbeat receives the stop. The host
        still refuses while a terminal or operation is open there, and the
        heartbeat retries. Nothing is deleted here: once the stop is observed,
        the sandbox deletion request takes over.
        """
        return await self._request_sweep_stop(
            sandbox_id=sandbox_id,
            generation=generation,
            container_id=container_id,
            actor_id=actor_id,
            eligible_sql=f"({_EVERY_CHAT_DELETED_SQL}) AND {_SWEEP_MAY_DELETE_SQL}",
            event_type="deleted_sessions_stop_requested",
        )

    async def sandboxes_moving_out(self, *, limit: int = 50) -> list[dict[str, Any]]:
        """List running groups on Hosts moving out, oldest activity first.

        Read without locks: :meth:`request_move_out_stop` locks the group and
        checks every fence again.
        """
        async with self._pool.acquire() as conn:
            rows = await conn.fetch(
                f"""
                SELECT g.id AS sandbox_id, g.host, g.generation, g.container_id
                FROM agent_sandboxes g
                WHERE g.state = {GroupState.RUNNING.sql} AND {UNDELETED_GROUP_SQL}
                  AND g.container_id IS NOT NULL AND g.stop_requested_at IS NULL
                  AND {MOVING_OUT_HOST_SQL.format(host="g.host")}
                ORDER BY g.last_activity_at NULLS FIRST, g.id
                LIMIT $1
                """,
                limit,
            )
        return [dict(row) for row in rows]

    async def request_move_out_stop(
        self, *, sandbox_id: str, generation: int, container_id: str, actor_id: str
    ) -> str:
        """Ask a Host moving out to stop one idle group so its checkpoint can move it.

        The durable marker the other stops write, so the Host's next heartbeat
        receives it. A turn, operation or snapshot still running leaves the
        group to a later pass; nothing running is ever interrupted, and the
        Host refuses while a terminal is open there.
        """
        return await self._request_sweep_stop(
            sandbox_id=sandbox_id,
            generation=generation,
            container_id=container_id,
            actor_id=actor_id,
            eligible_sql=f"{MOVING_OUT_HOST_SQL.format(host='g.host')} AND {UNDELETED_GROUP_SQL}",
            event_type="move_out_stop_requested",
        )

    async def release_moving_out_groups(self) -> list[str]:
        """Hand every covered stopped group on a Host moving out to another Host."""
        async with self._pool.acquire() as conn, conn.transaction():
            # Held to the end, so an extension cannot clear a hold before the hand-over below.
            await lock_compute_entry(conn)
            hosts = await moving_out_hosts(conn)
            if not hosts:
                return []
            # Waiting for a claim here lets the hand-over see its turn and leave the group.
            await conn.fetch(
                "SELECT g.id FROM agent_sandboxes g WHERE g.host = ANY($1::text[]) "
                f"AND g.state = {GroupState.STOPPED.sql} AND {UNDELETED_GROUP_SQL} ORDER BY g.id FOR UPDATE",
                hosts,
            )
            return await release_covered_sandboxes(conn, hosts, live_host=True)

    async def due_thread_sandbox_stops(
        self, *, host: str, observations: Sequence[Mapping[str, Any]]
    ) -> list[dict[str, Any] | None]:
        """Return the exact shared-group fence of each listed group whose stop is due.

        Each observation names a group as ``host`` lists it (``thread_id``,
        ``sandbox_id``, ``container_id`` and ``sandbox_generation``) and gets
        its answer, in order: the fence for its due retained stop, or ``None``.
        One statement checks them all, each against exactly the conditions it
        would meet alone, so a host beat listing thousands of groups costs one
        round trip rather than one per group.
        """
        if not observations:
            return []
        async with self._pool.acquire() as conn:
            rows = await conn.fetch(
                _DUE_STOPS_SQL,
                [str(observation["thread_id"]) for observation in observations],
                [str(observation["sandbox_id"]) for observation in observations],
                [str(observation["container_id"]) for observation in observations],
                [int(observation["sandbox_generation"]) for observation in observations],
                host,
            )
        answers: list[dict[str, Any] | None] = [None] * len(observations)
        for row in rows:
            result = dict(row)
            position = int(result.pop("position"))
            result["member_activation_generations"] = load_json(
                result["member_activation_generations"]
            )
            answers[position - 1] = result
        return answers

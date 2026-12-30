"""Moving conversation sandboxes off a compute Host."""

from __future__ import annotations

import json
from typing import TYPE_CHECKING, Any
from urllib.parse import urlsplit

from cloud_agent.domain.sandbox_group import DeletionState, GroupState, sql_list
from cloud_agent.sandbox_archive.sandbox_archive import (
    DELETION_ARCHIVE_PREFIX,
    deletion_archive_key,
)
from cloud_agent.storage._sql.host_slots import slots_beside_turns
from cloud_agent.storage._sql.hosts import (
    COVERED_GROUP_SQL,
    ERASED_COPY_SQL,
    GROUP_TURN_CLAIMED_SQL,
    UNDELETED_GROUP_SQL,
    authorize_superseded_removals,
    release_covered_sandboxes,
)
from cloud_agent.storage._sql.jobs import try_lock_queued_turns
from cloud_agent.storage._sql.move_out import (
    UNMOVABLE_GROUP_SQL,
    UNMOVED_GROUP_SQL,
    move_out_blocker,
)
from cloud_agent.storage._sql.sandbox_transitions import (
    LOSE_GROUP_MEMBERS_SQL,
    LOSE_RECLAIMED_GROUP_SQL,
)
from cloud_agent.storage._sql.turn_ledger import ContextLost, end_turns
from cloud_agent.storage.repositories.compute._common import (
    ComputeRepositoryBase,
    _allocation_hosts,
)

if TYPE_CHECKING:
    from collections.abc import Collection

#: The groups ``g`` still held by a Host ``h`` of allocation ``$1``, whose machine is gone.
_ENDED_MACHINE_GROUPS_SQL = f"""
    FROM agent_compute_allocations a
    JOIN agent_compute_nodes n ON n.allocation_id=a.id
    JOIN agent_runner_hosts h ON h.compute_node_id=n.id
    JOIN agent_sandboxes g ON g.host=h.host
    WHERE a.id=$1 AND a.observed_state='terminated' AND {UNMOVED_GROUP_SQL}
"""

#: Whether such a group is settled: its Host has been silent for ``$2`` seconds, and it has no
#: turn, claim or Fork in flight.
_SETTLED_GROUP_SQL = f"""(
    (h.last_heartbeat_at IS NULL
     OR h.last_heartbeat_at < NOW() - make_interval(secs => $2))
    AND NOT EXISTS (
        SELECT 1 FROM agent_thread_sandbox_memberships busy
        WHERE busy.sandbox_id = g.id
          AND (busy.active_attempt_id IS NOT NULL OR busy.fork_operation_id IS NOT NULL)
    )
    AND NOT {GROUP_TURN_CLAIMED_SQL}
)"""

#: The finished deletions of Host ``$1``'s sandboxes. Erasing an account deletes its sandboxes'
#: rows; the audit trail keeps each request with its result.
_FINISHED_DELETIONS_SQL = f"""
    SELECT deletion_request_id AS request_id, origin_thread_id AS thread_id, id AS sandbox_id,
           deletion_generation AS generation, deletion_container_id AS container_id,
           deletion_archive_key AS archive_uri, deletion_sha256 AS sha256,
           deletion_size_bytes AS size_bytes
    FROM agent_sandboxes
    WHERE host = $1 AND deletion_state = {DeletionState.DELETED.sql}
      AND deletion_request_id IS NOT NULL AND deletion_container_id IS NOT NULL
    UNION ALL
    SELECT l.details->>'request_id', l.details->>'thread_id', l.details->>'sandbox_id',
           (l.details->>'generation')::bigint, l.details->>'container_id',
           r.details->>'archive_key', r.details->>'sha256', (r.details->>'size_bytes')::bigint
    FROM agent_admin_audit_log l
    JOIN agent_admin_audit_outcomes r ON r.event_id = l.id AND r.outcome = 'applied'
    WHERE l.target_type = 'sandbox' AND l.details->>'host' = $1
      AND l.action IN ('agent.sandbox.delete.requested', 'agent.sandbox.delete.retry_resumed')
      AND l.details->>'thread_id' IS NOT NULL AND l.details->>'container_id' IS NOT NULL
      AND NOT EXISTS (SELECT 1 FROM agent_sandboxes g WHERE g.id = l.details->>'sandbox_id')
    ORDER BY request_id
"""

#: The deletion requests for Host ``$1``'s sandboxes that ended without success. A sandbox's row
#: names only its latest request. A request recorded without its conversation takes it from there.
#: A request that was resumed after a failure and still runs is listed too. That does no harm: its
#: directory is excused only with ``abort.json``, without a file of the archive or of a later step,
#: and once a deletion or removal of the sandbox is recorded and its container is gone.
_ABORTED_DELETIONS_SQL = """
    SELECT DISTINCT ON (l.details->>'request_id')
           l.details->>'request_id' AS request_id,
           COALESCE(l.details->>'thread_id', g.origin_thread_id) AS thread_id,
           l.details->>'sandbox_id' AS sandbox_id, (l.details->>'generation')::bigint AS generation,
           l.details->>'container_id' AS container_id
    FROM agent_admin_audit_log l
    JOIN agent_admin_audit_outcomes r
      ON r.event_id = l.id AND r.outcome IN ('failed', 'cancelled')
    LEFT JOIN agent_sandboxes g ON g.id = l.details->>'sandbox_id'
    WHERE l.target_type = 'sandbox' AND l.details->>'host' = $1
      AND l.action IN ('agent.sandbox.delete.requested', 'agent.sandbox.delete.retry_resumed')
      AND COALESCE(l.details->>'thread_id', g.origin_thread_id) IS NOT NULL
      AND l.details->>'container_id' IS NOT NULL
    ORDER BY l.details->>'request_id', l.id DESC
"""

#: The sandboxes whose rows an erasure deleted, with the last generation of each. An erasure is
#: refused until every sandbox of the account is deleted, or left on a removed server, and the audit
#: trail keeps both. The rows of the servers a sandbox had moved away from are gone too, so this
#: lists it for every Host. A container still on a Host is counted from its own list, not from this.
_ERASED_SANDBOXES_SQL = """
    SELECT sandbox_id, max(generation) AS generation FROM (
    SELECT l.details->>'sandbox_id' AS sandbox_id,
           (l.details->>'generation')::bigint AS generation
    FROM agent_admin_audit_log l
    JOIN agent_admin_audit_outcomes r ON r.event_id = l.id AND r.outcome = 'applied'
    WHERE l.target_type = 'sandbox'
      AND l.action IN ('agent.sandbox.delete.requested', 'agent.sandbox.delete.retry_resumed')
      AND l.details->>'generation' IS NOT NULL
      AND NOT EXISTS (SELECT 1 FROM agent_sandboxes g WHERE g.id = l.details->>'sandbox_id')
    UNION ALL
    SELECT sandbox->>'id', (sandbox->>'generation')::bigint
    FROM agent_admin_audit_log l
    CROSS JOIN jsonb_array_elements(l.details->'left_on_removed_hosts') AS held
    CROSS JOIN jsonb_array_elements(held->'sandboxes') AS sandbox
    WHERE l.action = 'agent.local_account.erase'
    ) AS gone GROUP BY sandbox_id
"""

#: The deleted sandboxes that were once on Host ``$1``, wherever they were deleted, with the last
#: generation of each. A sandbox leaves a Host only with a checkpoint recorded there, or after a
#: restore there that failed, which an attempt of one of its conversations names.
_DELETED_SANDBOXES_SQL = f"""
    SELECT g.id AS sandbox_id, g.generation FROM agent_sandboxes g
    WHERE g.deletion_state = {DeletionState.DELETED.sql} AND (
        g.host = $1
        OR g.id IN (SELECT c.sandbox_id FROM agent_sandbox_checkpoints c WHERE c.host = $1)
        OR g.id IN (
            SELECT m.sandbox_id FROM agent_attempts a
            JOIN agent_thread_sandbox_memberships m ON m.thread_id = a.thread_id
            WHERE a.host_id = $1
        )
    )
"""

_RECLAIMED_CAUSE = "the server holding this conversation's sandbox was reclaimed by its provider"


def _deletion_request(row: Any) -> dict[str, Any]:
    """One deletion request, as its Host's receipts name it if it asked for an archive."""
    return {
        "thread_id": str(row["thread_id"]),
        "sandbox_id": str(row["sandbox_id"]),
        "generation": int(row["generation"]),
        "container_id": str(row["container_id"]),
        "archive_key": deletion_archive_key(
            row["sandbox_id"], row["request_id"], prefix=DELETION_ARCHIVE_PREFIX
        ),
    }


def _finished_deletion(row: Any) -> dict[str, Any]:
    """One finished deletion, as its Host's receipts name it."""
    # A discard that began as a request for an archive had its key, and may have left receipts.
    uri = row["archive_uri"]
    return {
        **_deletion_request(row),
        **({"archive_key": urlsplit(uri).path.lstrip("/")} if uri else {}),
        "archived": bool(uri),
        "sha256": row["sha256"],
        "size_bytes": row["size_bytes"],
    }


class MoveOutMixin(ComputeRepositoryBase):
    """Groups still to move off a Host, what they left behind, and reclaimed groups."""

    async def unmoved_groups(self, *, allocation_id: str) -> int:
        """Count the groups still held only by this allocation's Hosts."""
        async with self._pool.acquire() as conn:
            return int(
                await conn.fetchval(
                    f"""SELECT count(*) FROM agent_sandboxes g
                       JOIN agent_runner_hosts h ON h.host=g.host
                       JOIN agent_compute_nodes n ON n.id=h.compute_node_id
                       WHERE n.allocation_id=$1 AND {UNMOVED_GROUP_SQL}""",
                    allocation_id,
                )
            )

    async def authorize_superseded_removals(
        self, *, host: str, containers: list[dict[str, Any]], operation_id: str
    ) -> list[dict[str, Any]]:
        """Record which containers ``host`` reports its moved groups left behind.

        See :func:`~cloud_agent.storage._sql.hosts.authorize_superseded_removals`.
        """
        async with self._pool.acquire() as conn, conn.transaction():
            return await authorize_superseded_removals(conn, host, containers, operation_id)

    async def authorize_erased_removals(
        self, *, host: str, containers: list[dict[str, Any]]
    ) -> list[dict[str, Any]]:
        """Record that ``host`` is to remove these containers of closed accounts' sandboxes.

        Of ``containers``, those :data:`~cloud_agent.storage._sql.hosts.ERASED_COPY_SQL` allows,
        with the ``request_id`` to send. A repeat answers the same ones.
        """
        asked = {str(item["container_id"]) for item in containers}
        async with self._pool.acquire() as conn, conn.transaction():
            authorized = await authorize_superseded_removals(
                conn, host, containers, None, ERASED_COPY_SQL
            )
        return [item for item in authorized if item["container_id"] in asked]

    async def record_superseded_removal(self, *, request_id: str) -> None:
        """Record that the Host confirmed an authorized removal."""
        async with self._pool.acquire() as conn:
            await conn.execute(
                "UPDATE agent_superseded_container_removals SET removed_at = NOW() "
                "WHERE request_id = $1 AND removed_at IS NULL",
                request_id,
            )

    async def superseded_removals(self, *, hosts: list[str]) -> int:
        """Count the confirmed removals of containers left behind on ``hosts``."""
        async with self._pool.acquire() as conn:
            return int(
                await conn.fetchval(
                    "SELECT count(*) FROM agent_superseded_container_removals "
                    "WHERE host = ANY($1::text[]) AND removed_at IS NOT NULL",
                    hosts,
                )
            )

    async def recorded_host_state(self, *, host: str) -> dict[str, Any]:
        """The receipts ``host`` keeps on disk that the control plane recorded.

        Each sandbox's latest checkpoint captured there, each confirmed
        removal of a container left behind there, each finished deletion of a
        sandbox there, and each request for one that ended without success. Also
        each deleted sandbox that was once there, and each erased one, wherever
        it was. See ``RecordedHostState``.
        """
        async with self._pool.acquire() as conn:
            checkpoints = await conn.fetch(
                """SELECT DISTINCT ON (sandbox_id)
                          id AS checkpoint_id, sandbox_id, generation, container_id,
                          base_image, runtime_id, runtime_version, object_key,
                          object_version_id AS version_id, sha256, size_bytes,
                          new_layer_bytes, layer_count, format_version, start_seq
                   FROM agent_sandbox_checkpoints WHERE host = $1
                   ORDER BY sandbox_id, captured_at DESC, recorded_at DESC""",
                host,
            )
            removals = await conn.fetch(
                "SELECT request_id, origin_thread_id, sandbox_id, generation, container_id "
                "FROM agent_superseded_container_removals "
                "WHERE host = $1 AND removed_at IS NOT NULL ORDER BY request_id",
                host,
            )
            deletions = await conn.fetch(_FINISHED_DELETIONS_SQL, host)
            aborted = await conn.fetch(_ABORTED_DELETIONS_SQL, host)
            erased = await conn.fetch(_ERASED_SANDBOXES_SQL)
            deleted = await conn.fetch(_DELETED_SANDBOXES_SQL, host)
        finished = {str(row["request_id"]): _finished_deletion(row) for row in deletions}
        return {
            "checkpoints": {str(row["sandbox_id"]): dict(row) for row in checkpoints},
            "removals": {
                str(row["request_id"]): {
                    "thread_id": str(row["origin_thread_id"]),
                    "sandbox_id": str(row["sandbox_id"]),
                    "generation": int(row["generation"]),
                    "container_id": str(row["container_id"]),
                }
                for row in removals
            },
            "deletions": finished,
            "aborted": {
                str(row["request_id"]): _deletion_request(row)
                for row in aborted
                # A request that was resumed, or given up for a discard, may have finished since.
                if str(row["request_id"]) not in finished
            },
            "erased": {str(row["sandbox_id"]): int(row["generation"]) for row in erased},
            "deleted": {str(row["sandbox_id"]): int(row["generation"]) for row in deleted},
        }

    async def move_out_report(self, *, allocation_id: str) -> dict[str, Any]:
        """Whether this allocation's groups are moving out, why not, and what stays.

        ``moving`` is whether its ``move_out`` hold is in place, ``blocker`` the
        reason code a move could not start or continue with now (``None`` when
        it can), ``unmoved`` the groups still held only by its Hosts, and
        ``unmovable`` those that will stay whatever happens: no checkpoint
        covers them, or their image cannot be pulled elsewhere.
        """
        async with self._pool.acquire() as conn:
            hosts = await _allocation_hosts(conn, allocation_id)
            moving = bool(
                await conn.fetchval(
                    "SELECT 1 FROM agent_host_admission_holds "
                    "WHERE allocation_id=$1 AND purpose='move_out' LIMIT 1",
                    allocation_id,
                )
            )
            blocker = await move_out_blocker(conn, hosts, need_target=not moving)
            counts = await conn.fetchrow(
                f"""SELECT count(*) FILTER (WHERE {UNMOVED_GROUP_SQL}) AS unmoved,
                           count(*) FILTER (WHERE {UNMOVABLE_GROUP_SQL}) AS unmovable
                    FROM agent_sandboxes g
                    JOIN agent_runner_hosts h ON h.host=g.host
                    JOIN agent_compute_nodes n ON n.id=h.compute_node_id
                    WHERE n.allocation_id=$1""",
                allocation_id,
            )
        return {
            "moving": moving,
            "blocker": blocker,
            "unmoved": int(counts["unmoved"]),
            "unmovable": int(counts["unmovable"]),
        }

    async def lose_reclaimed_groups(self, *, allocation_id: str, quiet_seconds: int) -> list[str]:
        """Mark LOST each group that went with a machine its provider reclaimed.

        Once the provider confirms the allocation ``terminated``, its disk is
        gone, and with it the only Docker copy of every group its Hosts still
        hold. A stopped group its checkpoint covers goes ``cold`` instead, so
        that another Host can restore it: most did when the end was observed
        (``observe_allocation``), and one whose checkpoint was recorded after
        that does here. The rest can never continue. Leaving them bound to the
        Host would queue their chats' messages forever and keep the Host from
        being removed, so each becomes ``lost`` as a confirmed Docker data loss
        does, and its queued turns fail with a reason.

        No group is marked lost while its Host beat within ``quiet_seconds`` or
        it has a turn, claim or Fork in flight; the attempt reaper settles
        those first, and a later pass takes the group. Returns the groups
        marked lost.
        """
        async with self._pool.acquire() as conn:
            candidates = await conn.fetch(
                f"SELECT g.id {_ENDED_MACHINE_GROUPS_SQL} "
                f"AND ({COVERED_GROUP_SQL} OR {_SETTLED_GROUP_SQL}) ORDER BY g.id",
                allocation_id,
                quiet_seconds,
            )
        lost = []
        for candidate in candidates:
            if await self._lose_reclaimed_group(
                sandbox_id=candidate["id"],
                allocation_id=allocation_id,
                quiet_seconds=quiet_seconds,
            ):
                lost.append(str(candidate["id"]))
        return lost

    async def _lose_reclaimed_group(
        self, *, sandbox_id: str, allocation_id: str, quiet_seconds: int
    ) -> bool:
        """Hand the group on when its checkpoint covers it, or mark it lost; whether it was lost.

        A checkpoint may be recorded after the machine's end was observed, when
        ``release_terminated_groups`` had already looked.
        """
        # Conversations, memberships, then the group: the lock order.
        async with self._pool.acquire() as conn, conn.transaction():
            await conn.execute(
                "SELECT t.id FROM agent_threads t "
                "JOIN agent_thread_sandbox_memberships m ON m.thread_id = t.id "
                "WHERE m.sandbox_id = $1 ORDER BY t.id FOR NO KEY UPDATE OF t",
                sandbox_id,
            )
            members = await conn.fetch(
                "SELECT thread_id FROM agent_thread_sandbox_memberships "
                "WHERE sandbox_id = $1 ORDER BY thread_id FOR UPDATE",
                sandbox_id,
            )
            group = await conn.fetchrow(
                f"SELECT g.generation, g.state, g.host, {_SETTLED_GROUP_SQL} AS settled "
                f"{_ENDED_MACHINE_GROUPS_SQL} AND g.id=$3 FOR UPDATE OF g",
                allocation_id,
                quiet_seconds,
                sandbox_id,
            )
            # A claim that holds one of its turns restores the group. The next pass looks again.
            if group is None or not await try_lock_queued_turns(
                conn, [member["thread_id"] for member in members]
            ):
                return False
            # Under the group's lock, so no checkpoint can arrive between this and the loss below.
            # ``live_host``: the Host may still run a turn it claimed before the end.
            if await release_covered_sandboxes(
                conn, [group["host"]], sandbox_ids=[sandbox_id], live_host=True
            ):
                return False
            if not group["settled"]:
                return False
            await conn.execute(
                LOSE_RECLAIMED_GROUP_SQL,
                sandbox_id,
            )
            await conn.execute(
                LOSE_GROUP_MEMBERS_SQL,
                sandbox_id,
            )
            await conn.execute(
                """INSERT INTO agent_sandbox_events (
                       sandbox_id, generation, event_type, from_state, to_state,
                       source, actor_id, details
                   ) VALUES ($1, $2, 'server_reclaimed', $3, 'lost', 'system',
                             'compute-reconciler', $4::jsonb)""",
                sandbox_id,
                group["generation"],
                group["state"],
                json.dumps({"allocation_id": allocation_id, "host": group["host"]}),
            )
            for member in members:
                await end_turns(conn, ContextLost(member["thread_id"], _RECLAIMED_CAUSE))
        return True

    async def recorded_containers(self, *, host: str) -> set[str]:
        """The ids of the containers of undeleted sandboxes that only this Host holds.

        Those of sandboxes recorded as lost are among them.
        """
        async with self._pool.acquire() as conn:
            rows = await conn.fetch(
                f"""SELECT g.container_id FROM agent_sandboxes g
                WHERE g.host=$1 AND g.container_id IS NOT NULL AND {UNDELETED_GROUP_SQL}
                  AND g.state NOT IN {sql_list(GroupState.COLD, GroupState.RESTORING)}""",
                host,
            )
        return {row["container_id"] for row in rows}

    async def undeleted_sandboxes(self, sandbox_ids: Collection[str]) -> set[str]:
        """Those of ``sandbox_ids`` that are not deleted, also while a deletion is under way."""
        async with self._pool.acquire() as conn:
            rows = await conn.fetch(
                "SELECT g.id FROM agent_sandboxes g WHERE g.id=ANY($1::text[]) "
                f"AND g.deletion_state<>{DeletionState.DELETED.sql}",
                sorted(sandbox_ids),
            )
        return {row["id"] for row in rows}

    async def running_attempts(self, *, host: str) -> int:
        """Count the turns a Host is executing now."""
        async with self._pool.acquire() as conn:
            return int(
                await conn.fetchval(
                    "SELECT count(*) FROM agent_attempts WHERE host_id=$1 AND status='running'",
                    host,
                )
            )

    async def work_beside_turns(self, *, host: str) -> int:
        """Count what else a stop of ``host`` would cut off now.

        Environment runs, sign-ins before a task, and Forks being made in its sandboxes. One
        whose lease has lapsed does not count.
        """
        async with self._pool.acquire() as conn:
            return int(
                await conn.fetchval(
                    f"""SELECT {slots_beside_turns("$1")} + (
                        SELECT count(*) FROM agent_session_forks f
                        JOIN agent_sandboxes g ON g.id = f.sandbox_id
                        WHERE g.host = $1 AND f.coordinator_lease_expires_at > clock_timestamp()
                    )""",
                    host,
                )
            )

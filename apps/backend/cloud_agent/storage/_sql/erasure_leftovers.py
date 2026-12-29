"""What servers may still hold of an account that is being erased.

A sandbox that moves to another server leaves its stopped container on the one it left, so every
server that ever held a sandbox counts, not only the one its row names. A server in the pool
deletes its container before the account is erased. One removed from the pool is never asked again:
erasure passes over it and names it, with the containers to delete there.
"""

from __future__ import annotations

from dataclasses import dataclass
from typing import TYPE_CHECKING, Any

from cloud_agent.domain.sandbox_group import DeletionState, GroupState
from cloud_agent.storage._sql.hosts import (
    COPIED_SERVERS_SQL,
    MOVE_KEEPS_FILES_SQL,
    REMOVED_HOST_SQL,
)
from cloud_agent_shared.shared_protocol import chat_container_name, environment_run_ids

if TYPE_CHECKING:
    from collections.abc import Collection
    from datetime import datetime

#: Environment run ``r`` ended without the cleanup only its host can report.
UNCLEANED_RUN_SQL = (
    "(r.host IS NOT NULL AND NOT r.cleanup_complete AND r.state IN ('failed', 'cancelled'))"
)
RUN_ON_REMOVED_HOST_SQL = REMOVED_HOST_SQL.format(host="r.host")

#: Sandbox ``g`` has a container on a host that was removed from the pool, so nothing can delete
#: it from here. One without a container, or that lives in its checkpoint, is deleted without a host.
_LEFT_ON_REMOVED_HOST = f"""(
    g.container_id IS NOT NULL AND g.state <> {GroupState.COLD.sql}
    AND (g.deletion_claim_expires_at IS NULL OR g.deletion_claim_expires_at <= clock_timestamp())
    AND {REMOVED_HOST_SQL.format(host="g.host")}
)"""
#: The account's sandboxes not yet deleted, which the host they are on can delete.
UNDELETED_SANDBOXES_SQL = (
    "SELECT g.id FROM agent_sandboxes g WHERE g.user_id = $1 "
    f"AND g.deletion_state <> {DeletionState.DELETED.sql} AND NOT {_LEFT_ON_REMOVED_HOST}"
)

#: Host ``held.host`` runs on a machine its provider confirmed gone, and its disk with it. While the
#: host changes servers this is false: the server it moves to may hold copies already.
_MACHINE_GONE = f"""(NOT {MOVE_KEEPS_FILES_SQL.format(host="held.host")} AND EXISTS (
    SELECT 1 FROM agent_runner_hosts gone
    JOIN agent_compute_nodes gone_node ON gone_node.id = gone.compute_node_id
    JOIN agent_compute_allocations gone_machine ON gone_machine.id = gone_node.allocation_id
    WHERE gone.host = held.host AND gone_machine.observed_state IN ('terminated', 'absent')
))"""

#: A host confirmed holding no container of the sandbox.
_NO_COPY = "erasure_copy_absent"

#: Host ``held.host`` deleted its container of sandbox ``g``, or confirmed holding none, and the
#: sandbox was not there again since. Only a turn places a sandbox on a host, so one that ended
#: before the answer placed it there before the answer. A checkpoint taken there says the same, and
#: keeps the host's name when the turns lose it. ``{before}`` limits when it answered.
_CLEARED_SQL = f"""EXISTS (
    SELECT 1 FROM (
        SELECT r.removed_at AS at FROM agent_superseded_container_removals r
        WHERE r.sandbox_id = g.id AND r.host = held.host AND r.removed_at IS NOT NULL
        UNION ALL
        SELECT e.created_at FROM agent_sandbox_events e
        WHERE e.sandbox_id = g.id AND e.event_type = '{_NO_COPY}'
          AND e.details->>'host' = held.host
    ) AS answer
    WHERE {{before}} NOT EXISTS (
        SELECT 1 FROM agent_thread_sandbox_memberships m
        JOIN agent_attempts a ON a.thread_id = m.thread_id
        WHERE m.sandbox_id = g.id AND a.host_id = held.host
          AND (a.finished_at IS NULL OR a.finished_at >= answer.at)
    ) AND NOT EXISTS (
        SELECT 1 FROM agent_sandbox_checkpoints c
        WHERE c.sandbox_id = g.id AND c.host = held.host AND c.recorded_at >= answer.at
    )
)"""
_CLEARED = _CLEARED_SQL.format(before="")

#: Each host ``held`` that sandbox ``g`` was on.
_HELD_SQL = """(
    SELECT g.host
    UNION SELECT c.host FROM agent_sandbox_checkpoints c WHERE c.sandbox_id = g.id
    UNION SELECT r.host FROM agent_superseded_container_removals r WHERE r.sandbox_id = g.id
    UNION SELECT a.host_id FROM agent_thread_sandbox_memberships m
          JOIN agent_attempts a ON a.thread_id = m.thread_id
          WHERE m.sandbox_id = g.id AND a.host_id IS NOT NULL
) AS held(host)"""

#: Host ``g.host`` deleted sandbox ``g`` or proved holding no container of it, or its machine is
#: gone. A sandbox that lives in its checkpoint, or that records no container, is also deleted
#: without asking a host that was removed or is silent; the event then says why nobody was asked.
#: ``{before}`` limits when.
_DELETED_THERE_SQL = f"""(g.deletion_state = {DeletionState.DELETED.sql} AND EXISTS (
    SELECT 1 FROM agent_sandbox_events e
    WHERE e.sandbox_id = g.id AND e.event_type = 'deletion_completed'
      AND NOT e.details ?| ARRAY['checkpoint_only', 'never_created', 'host_gone'] {{before}}
))"""

#: The servers a move left with a copy of a host that one of the account's sandboxes was on. A
#: sandbox deleted there before the move began is not in the copy.
_COPIES_SQL = f"""
SELECT DISTINCT copy.name FROM agent_sandboxes g
CROSS JOIN LATERAL {_HELD_SQL}
JOIN {COPIED_SERVERS_SQL} copy ON copy.host = held.host
WHERE g.user_id = $1
  AND NOT (held.host = g.host
           AND {_DELETED_THERE_SQL.format(before="AND e.created_at < copy.since")})
  AND NOT {_CLEARED_SQL.format(before="answer.at < copy.since AND")}
ORDER BY copy.name
"""

#: Each host that may hold a container of the account's sandboxes, once per sandbox. A sandbox was
#: on a host that recorded a checkpoint of it, that ran a turn of one of its conversations, or that
#: was asked to remove its container. Left out are the host that deleted the sandbox or proved
#: having none, one that confirmed holding nothing any more, and machines that are gone.
_HOLDERS_SQL = f"""
SELECT held.host, g.id, g.container_name, g.generation,
       held.host = g.host AND g.deletion_state <> {DeletionState.DELETED.sql} AS undeleted,
       {REMOVED_HOST_SQL.format(host="held.host")} AS removed
FROM agent_sandboxes g
CROSS JOIN LATERAL {_HELD_SQL}
WHERE g.user_id = $1
  AND NOT (held.host = g.host AND {_DELETED_THERE_SQL.format(before="")})
  AND (held.host = g.host AND g.deletion_state <> {DeletionState.DELETED.sql}
       OR NOT ({_MACHINE_GONE} OR {_CLEARED}))
ORDER BY held.host, g.id
"""
_LEFT_RUNS_SQL = f"""
SELECT r.host, r.id, r.lease_generation FROM agent_environment_runs r
WHERE r.user_id = $1 AND {UNCLEANED_RUN_SQL} AND {RUN_ON_REMOVED_HOST_SQL}
ORDER BY r.host, r.id
"""


@dataclass(frozen=True)
class Holders:
    """The hosts that may still hold containers of an account."""

    #: The sandboxes each host in the pool is to be asked about, by host.
    asked: dict[str, list[str]]
    #: What each removed host may hold: ``host``, ``sandboxes`` and ``environment_runs``. Each
    #: sandbox and run is its ``id``, its ``generation`` and the ``container_name`` it has on the
    #: host, which cannot be worked out from the sandbox's id once the conversation is gone.
    left: list[dict[str, Any]]


async def record_no_copies(
    conn: Any, account_id: str, *, closed_at: datetime, host: str, sandboxes: Collection[str]
) -> None:
    """Note that ``host`` confirmed holding no container of ``sandboxes``.

    Nothing is noted once the account is no longer closed since ``closed_at``: a sandbox may have
    moved to the host after its answer.
    """
    await conn.execute(
        f"""
        INSERT INTO agent_sandbox_events (sandbox_id, generation, event_type, source, details)
        SELECT g.id, g.generation, '{_NO_COPY}', 'host', jsonb_build_object('host', $3::text)
        FROM (SELECT id FROM agent_local_accounts
              WHERE id = $1 AND status = 'deleted' AND deleted_at = $2 FOR SHARE) closed
        JOIN agent_sandboxes g ON g.user_id = closed.id
        WHERE g.id = ANY($4::text[])
        """,
        account_id,
        closed_at,
        host,
        sorted(sandboxes),
    )


async def servers_with_copies(conn: Any, account_id: str) -> list[str]:
    """The names of the servers that a move left with files of the account."""
    return [row["name"] for row in await conn.fetch(_COPIES_SQL, account_id)]


async def account_holders(conn: Any, account_id: str) -> Holders:
    """The hosts that may still hold something of the account.

    A sandbox not yet deleted on a host in the pool is not counted there: it is deleted first.
    """
    rows = await conn.fetch(_HOLDERS_SQL, account_id)
    asked: dict[str, list[str]] = {}
    for row in rows:
        if not (row["removed"] or row["undeleted"]):
            asked.setdefault(row["host"], []).append(row["id"])
    return Holders(asked, await _left(conn, account_id, [row for row in rows if row["removed"]]))


async def _left(conn: Any, account_id: str, sandboxes: list[Any]) -> list[dict[str, Any]]:
    hosts: dict[str, dict[str, Any]] = {}

    def holder(host: str) -> dict[str, Any]:
        return hosts.setdefault(host, {"host": host, "sandboxes": [], "environment_runs": []})

    for row in sandboxes:
        holder(row["host"])["sandboxes"].append(
            {
                "id": row["id"],
                "container_name": row["container_name"],
                "generation": row["generation"],
            }
        )
    for run in await conn.fetch(_LEFT_RUNS_SQL, account_id):
        holder(run["host"])["environment_runs"].append(
            {
                "id": run["id"],
                "container_name": chat_container_name(*environment_run_ids(run["id"])),
                "generation": run["lease_generation"],
            }
        )
    return [hosts[host] for host in sorted(hosts)]

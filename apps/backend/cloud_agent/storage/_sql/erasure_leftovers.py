"""What servers may still hold of an account that is being erased.

A sandbox that moves to another server leaves its stopped container on the one it left, so every
server that ever held a sandbox counts, not only the one its row names. A server in the pool
deletes its container before the account is erased. One removed from the pool is never asked again:
erasure passes over it and names it, with the containers to delete there.
"""

from __future__ import annotations

from typing import TYPE_CHECKING, Any

from cloud_agent.domain.accounts import SandboxCopiesHeld
from cloud_agent.domain.sandbox_group import DeletionState, GroupState
from cloud_agent.storage._sql.hosts import REMOVED_HOST_SQL
from cloud_agent_shared.shared_protocol import chat_container_name, environment_run_ids

if TYPE_CHECKING:
    from collections.abc import Collection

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

#: Host ``held.host`` runs on a machine its provider confirmed gone, and its disk with it.
_MACHINE_GONE = """EXISTS (
    SELECT 1 FROM agent_runner_hosts gone
    JOIN agent_compute_nodes gone_node ON gone_node.id = gone.compute_node_id
    JOIN agent_compute_allocations gone_machine ON gone_machine.id = gone_node.allocation_id
    WHERE gone.host = held.host AND gone_machine.observed_state IN ('terminated', 'absent')
)"""

#: Each host that may hold a container of the account's sandboxes, once per sandbox. A sandbox was
#: on a host that recorded a checkpoint of it, that ran a turn of one of its conversations, or that
#: was asked to remove its container. Left out are the host that deleted the sandbox or proved
#: having none, one that confirmed such a removal, and machines that are gone.
_HOLDERS_SQL = f"""
SELECT held.host, g.id, g.container_name, g.generation,
       {REMOVED_HOST_SQL.format(host="held.host")} AS removed
FROM agent_sandboxes g
CROSS JOIN LATERAL (
    SELECT g.host
    UNION SELECT c.host FROM agent_sandbox_checkpoints c WHERE c.sandbox_id = g.id
    UNION SELECT r.host FROM agent_superseded_container_removals r WHERE r.sandbox_id = g.id
    UNION SELECT a.host_id FROM agent_thread_sandbox_memberships m
          JOIN agent_attempts a ON a.thread_id = m.thread_id
          WHERE m.sandbox_id = g.id AND a.host_id IS NOT NULL
) AS held(host)
WHERE g.user_id = $1
  AND NOT (held.host = g.host AND g.deletion_state = {DeletionState.DELETED.sql}
           AND (g.deletion_container_id IS NOT NULL
                OR EXISTS (SELECT 1 FROM agent_sandbox_events e
                           WHERE e.sandbox_id = g.id AND e.event_type = 'deletion_completed'
                             AND e.details->>'container_absent' = 'true')))
  AND (held.host = g.host AND g.deletion_state <> {DeletionState.DELETED.sql}
       OR NOT ({_MACHINE_GONE}
               OR EXISTS (SELECT 1 FROM agent_superseded_container_removals r
                          WHERE r.sandbox_id = g.id AND r.host = held.host
                            AND r.removed_at IS NOT NULL)))
ORDER BY held.host, g.id
"""
_LEFT_RUNS_SQL = f"""
SELECT r.host, r.id, r.lease_generation FROM agent_environment_runs r
WHERE r.user_id = $1 AND {UNCLEANED_RUN_SQL} AND {RUN_ON_REMOVED_HOST_SQL}
ORDER BY r.host, r.id
"""


async def left_on_removed_hosts(conn: Any, account_id: str) -> list[dict[str, Any]]:
    """What each removed host may still hold: ``host``, ``sandboxes`` and ``environment_runs``.

    Each sandbox and run is its ``id``, its ``generation`` and the ``container_name`` it has on the
    host, which cannot be worked out from the sandbox's id once the conversation is gone.
    """
    rows = await conn.fetch(_HOLDERS_SQL, account_id)
    return await _left(conn, account_id, [row for row in rows if row["removed"]])


async def require_holders_settled(
    conn: Any, account_id: str, cleared: Collection[tuple[str, str]]
) -> list[dict[str, Any]]:
    """What :func:`left_on_removed_hosts` answers, once no other host holds anything.

    ``cleared`` is each host and sandbox that the host confirmed holding nothing of. The caller has
    refused already while a sandbox is undeleted on a host in the pool.

    Raises:
        SandboxCopiesHeld: The hosts still to ask, by host.
    """
    rows = await conn.fetch(_HOLDERS_SQL, account_id)
    waiting: dict[str, list[str]] = {}
    for row in rows:
        if not row["removed"] and (row["host"], row["id"]) not in cleared:
            waiting.setdefault(row["host"], []).append(row["id"])
    if waiting:
        raise SandboxCopiesHeld(waiting)
    return await _left(conn, account_id, [row for row in rows if row["removed"]])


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

"""Fixed-round-trip compute inventory reads; callers own the snapshot."""

from __future__ import annotations

from collections.abc import Callable
from typing import Any

from cloud_agent.domain.sandbox_group import GroupState, sql_list
from cloud_agent.storage._sql.compute_accounts import with_account_status
from cloud_agent.storage._sql.compute_admission import compute_admission
from cloud_agent.storage._sql.host_slots import slots_beside_turns
from cloud_agent.storage._sql.hosts import COPIED_SERVERS_SQL, RETAINED_GROUP_SQL
from cloud_agent.storage._sql.rows import load_json

RowDecoder = Callable[[Any], dict[str, Any]]

#: What an allocation carries of its newest rotation and of the operation that creates it.
LEADING_OPERATION_SQL = """
    kind='rotate' AS is_rotation,id,kind,state,step,message,result,created_at,updated_at,
    completed_at FROM agent_compute_operations WHERE kind IN ('rotate','acquire','import')"""


async def load_allocations(conn: Any, decode: RowDecoder) -> list[dict[str, Any]]:
    """Hydrate every allocation in five reads, preserving child ordering."""
    allocations = [
        with_account_status(decode(row))
        for row in await conn.fetch("""
        SELECT a.*, m.state AS autoscaling_member_state,
               (m.allocation_id IS NOT NULL) AS autoscaling_owned,
               c.status AS connection_status,
               c.entered_for AS connection_entered_for, c.revision AS connection_revision,
               md5(c.secret_ciphertext) AS connection_secret_hash
        FROM agent_compute_allocations a
        LEFT JOIN agent_cloudlab_autoscaling_members m ON m.allocation_id=a.id
        LEFT JOIN agent_compute_connections c ON c.id=a.connection_id
        ORDER BY a.created_at,a.id
    """)
    ]
    by_id = {row["id"]: row for row in allocations}
    for row in allocations:
        row.update(nodes=[], hosts=[], holds=[], rotation=None, creation=None)
    ids = list(by_id)
    for row in await conn.fetch(
        "SELECT * FROM agent_compute_nodes WHERE allocation_id=ANY($1::text[]) ORDER BY id", ids
    ):
        by_id[row["allocation_id"]]["nodes"].append(decode(row))
    for row in await conn.fetch(
        f"""
        SELECT n.allocation_id AS inventory_allocation_id,h.host,h.status,h.compute_node_id,
               (h.slots_used+{slots_beside_turns("h.host")}) AS slots_used,
               h.last_heartbeat_at,h.broker_url AS sandbox_manager_url,h.drain_fence_active,
               (SELECT count(*) FROM agent_sandboxes g
                WHERE g.host=h.host AND {RETAINED_GROUP_SQL}) AS retained_groups
        FROM agent_runner_hosts h JOIN agent_compute_nodes n ON n.id=h.compute_node_id
        WHERE n.allocation_id=ANY($1::text[]) ORDER BY h.host
    """,
        ids,
    ):
        host = dict(row)
        by_id[host.pop("inventory_allocation_id")]["hosts"].append(host)
    for row in await conn.fetch(
        "SELECT * FROM agent_host_admission_holds WHERE allocation_id=ANY($1::text[]) "
        "ORDER BY host,purpose",
        ids,
    ):
        by_id[row["allocation_id"]]["holds"].append(dict(row))
    for row in await conn.fetch(
        f"SELECT DISTINCT ON (allocation_id,is_rotation) allocation_id,{LEADING_OPERATION_SQL} "
        "AND allocation_id=ANY($1::text[]) ORDER BY allocation_id,is_rotation,created_at DESC",
        ids,
    ):
        operation = decode(row)
        kept = "rotation" if operation.pop("is_rotation") else "creation"
        by_id[operation.pop("allocation_id")][kept] = operation
    return allocations


async def load_hosts(conn: Any, allocations: list[dict[str, Any]]) -> list[dict[str, Any]]:
    """Observe all Hosts and their admission without per-Host round trips."""
    by_id = {row["id"]: row for row in allocations}
    rows = await conn.fetch(f"""
        SELECT h.host,h.status,h.drain_fence_active,
               (h.removal_requested_at IS NOT NULL) AS removal_pending,h.compute_node_id,
               n.allocation_id,
               (h.slots_used+{slots_beside_turns("h.host")}) AS slots_used,
               h.slots_total,h.slots_desired,h.last_heartbeat_at,
               h.labels->>'physical_host' AS physical_host,h.broker_url AS sandbox_manager_url,
               (SELECT count(*) FROM agent_sandboxes g
                WHERE g.host=h.host AND {RETAINED_GROUP_SQL}) AS retained_groups,
               listed.running_sandboxes,listed.stopped_sandboxes,
               clock_timestamp() AS database_now,
               EXISTS (SELECT 1 FROM agent_host_admission_holds x WHERE x.host=h.host) AS held,
               EXISTS (SELECT 1 FROM agent_host_admission_holds x
                       WHERE x.host=h.host AND x.scope='all_claims') AS all_held
        FROM agent_runner_hosts h LEFT JOIN agent_compute_nodes n ON n.id=h.compute_node_id
        CROSS JOIN LATERAL (
            SELECT count(*) FILTER (WHERE g.state={GroupState.RUNNING.sql}) AS running_sandboxes,
                   count(*) FILTER (WHERE g.state={GroupState.STOPPED.sql}) AS stopped_sandboxes
            FROM agent_sandboxes g
            WHERE g.host=h.host AND g.archived_at IS NULL
              AND g.state IN {sql_list(GroupState.RUNNING, GroupState.STOPPED)}
        ) listed
        ORDER BY h.host
    """)
    hosts = []
    for row in rows:
        host = dict(row)
        admission = dict(by_id.get(host["allocation_id"], {"id": None}))
        admission.update({key: host.pop(key) for key in ("database_now", "held", "all_held")})
        host["allows_new_groups"], host["allows_claims"] = compute_admission(admission)
        hosts.append(host)
    return hosts


async def load_scheduling_operations(
    conn: Any, allocation_ids: list[str], decode: RowDecoder
) -> tuple[dict[str, list[dict[str, Any]]], dict[str, list[dict[str, Any]]]]:
    """Retain both recent-200 windows and all unresolved work per allocation.

    An ended inspection decides nothing in a pass, and a server has a day of them, so they are left
    out. The windows are independent: an old rotation must not be lost behind other operations.
    Nor must the newest upgrade, which says whether a release was rolled out.
    """
    rows = await conn.fetch(
        """
        WITH ranked AS (
            SELECT o.*,
                   row_number() OVER (PARTITION BY allocation_id ORDER BY created_at DESC) AS recent,
                   row_number() OVER (PARTITION BY allocation_id,(kind IN ('extend','rotate'))
                                      ORDER BY created_at DESC) AS lifecycle_recent,
                   (kind='upgrade' AND row_number() OVER (PARTITION BY allocation_id,kind
                                                          ORDER BY created_at DESC)=1)
                    AS newest_upgrade,
                   (state IN ('pending','running','waiting','unknown')
                    OR (state IN ('failed','blocked') AND kind IN ('acquire','import')
                        AND allocation_id IN (SELECT id FROM agent_compute_allocations
                                              WHERE observed_state NOT IN ('terminated','absent'))))
                    AS unresolved
            FROM agent_compute_operations o WHERE allocation_id=ANY($1::text[])
              AND (kind<>'inspect' OR state IN ('pending','running','waiting','unknown'))
        )
        SELECT * FROM ranked WHERE recent<=200 OR unresolved OR newest_upgrade
            OR (kind IN ('extend','rotate') AND lifecycle_recent<=200)
        ORDER BY created_at DESC
    """,
        allocation_ids,
    )
    operations: dict[str, list[dict[str, Any]]] = {}
    lifecycle: dict[str, list[dict[str, Any]]] = {}
    for row in rows:
        operation = decode(row)
        recent = operation.pop("recent")
        lifecycle_recent = operation.pop("lifecycle_recent")
        unresolved = operation.pop("unresolved")
        newest_upgrade = operation.pop("newest_upgrade")
        allocation_id = operation["allocation_id"]
        if recent <= 200 or unresolved or newest_upgrade:
            operations.setdefault(allocation_id, []).append(operation)
        if operation["kind"] in {"extend", "rotate"} and (lifecycle_recent <= 200 or unresolved):
            lifecycle.setdefault(allocation_id, []).append(operation)
    return operations, lifecycle


async def load_kept_moves(conn: Any, decode: RowDecoder) -> list[dict[str, Any]]:
    """The blocked moves that keep a replacement with the last copy, or that hold their Host.

    Also those whose servers have ended, which no operation history of a pass includes.
    ``keeps_copy`` and ``holds_host`` say which of the two it is.
    """
    rows = await conn.fetch(
        """SELECT * FROM (
            SELECT o.*,EXISTS (
                       SELECT 1 FROM agent_compute_allocations a
                       WHERE a.id=o.result->'last_copy'->>'candidate'
                         AND a.release_committed_at IS NULL
                         AND a.observed_state NOT IN ('terminated','absent')) AS keeps_copy,
                   EXISTS (
                       SELECT 1 FROM agent_host_admission_holds h
                       WHERE h.source_id=o.id AND h.purpose='rotation') AS holds_host
            FROM agent_compute_operations o WHERE o.kind='rotate' AND o.state='blocked'
        ) move WHERE keeps_copy OR holds_host ORDER BY id"""
    )
    return [decode(row) for row in rows]


async def load_kept_copies(conn: Any) -> list[dict[str, Any]]:
    """The servers that a move which has ended left with a copy of the files of a ``host``.

    One whose release is committed, or that is being given up, ends by itself.
    """
    rows = await conn.fetch(
        f"""SELECT copy.id,copy.host,min(copy.since) AS since FROM {COPIED_SERVERS_SQL} copy
            JOIN agent_compute_allocations a ON a.id=copy.id
            WHERE a.release_committed_at IS NULL AND NOT EXISTS (
                SELECT 1 FROM agent_compute_operations open
                WHERE open.state NOT IN ('succeeded','failed','cancelled')
                  AND ((open.allocation_id=copy.id AND (open.kind='rotate'
                            OR open.kind='discard' AND open.state<>'blocked'))
                       OR open.id IN (
                           SELECT acquired.parameters->>'rotation_operation_id'
                           FROM agent_compute_operations acquired
                           WHERE acquired.allocation_id=copy.id AND acquired.kind='acquire')))
            GROUP BY copy.id,copy.host ORDER BY copy.id,copy.host"""
    )
    return [dict(row) for row in rows]


async def load_taken_as_gone(conn: Any, allocation_id: str | None = None) -> list[dict[str, Any]]:
    """What operations recorded under ``taken_as_gone`` and still look for: one row for each server.

    ``looking`` says whether a look for the server's entries has not ended.
    """
    rows = await conn.fetch(
        """SELECT newest.allocation_id,jsonb_agg(newest.entry) AS entries,
                  EXISTS (SELECT 1 FROM agent_compute_operations look
                          WHERE look.allocation_id=newest.allocation_id AND look.kind='inspect'
                            AND look.parameters ? 'looks_for_gone'
                            AND look.state IN ('pending','running','waiting')) AS looking
           FROM (
               SELECT DISTINCT ON (o.allocation_id,item.entry->'resource_ref'->>'external_id')
                      o.allocation_id,item.entry
               FROM agent_compute_operations o
               CROSS JOIN LATERAL jsonb_array_elements(o.result->'taken_as_gone')
                   WITH ORDINALITY AS item(entry,position)
               WHERE (o.kind IN ('acquire','discard') OR o.parameters ? 'looks_for_gone')
                 AND o.result ? 'taken_as_gone'
                 AND ($1::text IS NULL OR o.allocation_id=$1)
               ORDER BY o.allocation_id,item.entry->'resource_ref'->>'external_id',
                        (item.entry->>'at')::timestamptz DESC,o.created_at DESC,item.position DESC
           ) newest
           WHERE NOT newest.entry ? 'closed'
           GROUP BY newest.allocation_id""",
        allocation_id,
    )
    return [{**dict(row), "entries": load_json(row["entries"])} for row in rows]

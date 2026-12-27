"""SQL rules for the slots a Host has filled beside its turns.

``agent_runner_hosts.slots_used`` counts turns alone. Environment runs hold slots too
(:mod:`cloud_agent.storage._sql.environment_runs`), and so does each sign-in an owner makes before
a task: its sandbox runs on the Host until the sign-in ends or its row in ``agent_sign_in_slots``
expires.
"""

from __future__ import annotations

from typing import Any

from cloud_agent.storage._sql.compute_admission import host_compute_admission, lock_compute_entry
from cloud_agent.storage._sql.environment_runs import (
    env_run_blocks_host,
    env_run_holds_slot,
    env_runs_holding_slots,
)
from cloud_agent.storage._sql.hosts import host_slots_exhausted


def slots_beside_turns(host: str) -> str:
    """SQL: how many slots environment runs and sign-ins hold on ``host``, in parentheses."""
    return (
        f"({env_runs_holding_slots(host)} + (SELECT COUNT(*) FROM agent_sign_in_slots i "
        f"WHERE i.host={host} AND i.expires_at>NOW()))"
    )


#: The same for every Host that has any: ``host`` and ``count``.
SLOTS_BESIDE_TURNS_SQL = f"""
    SELECT held.host, COUNT(*) AS count
    FROM (SELECT host FROM agent_environment_runs
          WHERE host IS NOT NULL AND {env_run_holds_slot()}
          UNION ALL
          SELECT host FROM agent_sign_in_slots WHERE expires_at > NOW()) held
    GROUP BY held.host
"""


async def hold_sign_in_slot(conn: Any, *, slot_id: str, host: str, max_s: float) -> bool:
    """Take a free slot of ``host`` for a sign-in, in the caller's transaction.

    Refused, as a claim of an environment run is, when the Host may not take a new sandbox now or
    has no slot free. The Host's row is locked, so that a claim counts the sign-in or is counted.
    """
    await lock_compute_entry(conn)
    pinned = await conn.fetchval("SELECT active_host FROM agent_runner_policy WHERE id")
    if pinned not in (None, host) or not all(await host_compute_admission(conn, host)):
        return False
    row = await conn.fetchrow(
        "SELECT status, slots_used, slots_total, slots_desired FROM agent_runner_hosts "
        "WHERE host = $1 FOR UPDATE",
        host,
    )
    if row is None or row["status"] != "online":
        return False
    # In a statement of its own: one that waited for the row would miss what was added meanwhile.
    held = await conn.fetchrow(
        f"SELECT {slots_beside_turns('$1')} AS slots, EXISTS (SELECT 1 "
        f"FROM agent_environment_runs WHERE host = $1 AND {env_run_blocks_host()}) AS blocked",
        host,
    )
    if held["blocked"] or host_slots_exhausted(
        {**dict(row), "slots_used": row["slots_used"] + held["slots"]}
    ):
        return False
    await conn.execute("DELETE FROM agent_sign_in_slots WHERE expires_at <= NOW()")
    await conn.execute(
        "INSERT INTO agent_sign_in_slots (id, host, expires_at) "
        "VALUES ($1, $2, NOW() + make_interval(secs => $3))",
        slot_id,
        host,
        max_s,
    )
    return True

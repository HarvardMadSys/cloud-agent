"""Compute admission fences shared by claim, Fork, binding, and retirement.

Lock order is policy, shared/exclusive topology fence, then domain rows. The
fence is global so that a Host's allocation lookup cannot race its rebinding;
none is held over a provider or SSH call.
"""

from __future__ import annotations

from typing import Any, Literal

from cloud_agent.domain.compute import OBSERVATION_FRESH_SECONDS, observation_error_blocks
from cloud_agent.storage._sql.rows import load_json
from cloud_agent.storage._sql.runner_policy import lock_runner_policy

_COMPUTE_FENCE = 597366831493327721


async def lock_compute_topology(conn: Any, *, exclusive: bool = False) -> None:
    """Call before domain row locks; the policy lock must already be held."""
    function = "pg_advisory_xact_lock" if exclusive else "pg_advisory_xact_lock_shared"
    await conn.execute(f"SELECT {function}($1::bigint)", _COMPUTE_FENCE)


async def lock_compute_entry(conn: Any, *, exclusive: bool = False) -> None:
    """Enter a resource-aware transaction that does not already lock policy."""
    await lock_runner_policy(conn)
    await lock_compute_topology(conn, exclusive=exclusive)


async def host_compute_admission(conn: Any, host: str) -> tuple[bool, bool]:
    """Return (may_create_group, may_claim) using DB time and durable holds.

    Hard deadlines work when the background worker is stopped. Unknown/stale
    resource observations pause new groups; existing retained turns are allowed
    only until a known deadline/explicit all-claims restriction. No host status
    is changed, so renewal cannot undo an administrator's Drain.
    """
    return compute_admission(await host_compute_row(conn, host))


async def host_compute_row(conn: Any, host: str) -> Any:
    """What :func:`compute_admission` decides from, or ``None`` for a host that is not there."""
    return await conn.fetchrow(
        """
        SELECT a.*, clock_timestamp() AS database_now,
               EXISTS (SELECT 1 FROM agent_host_admission_holds x WHERE x.host=h.host) AS held,
               EXISTS (SELECT 1 FROM agent_host_admission_holds x WHERE x.host=h.host
                       AND x.scope='all_claims') AS all_held
        FROM agent_runner_hosts h
        LEFT JOIN agent_compute_nodes n ON n.id=h.compute_node_id
        LEFT JOIN agent_compute_allocations a ON a.id=n.allocation_id
        WHERE h.host=$1
    """,
        host,
    )


#: A server that is no more, as far as its provider knows.
_ENDED = ("terminated", "absent", "failed")


def provider_refuses(row: Any, *, new_group: bool) -> Literal["not_ready", "not_read"] | None:
    """What its provider said last that keeps a turn from a host, whatever else holds it.

    ``not_read`` is an answer too old, or without what a new group needs. A turn in a group that
    exists goes on without one, until the server is known to have ended.
    """
    if row is None or row["id"] is None:
        return None
    if row["observed_state"] in _ENDED:
        return "not_ready"
    if not new_group:
        return None
    if (
        row["observed_at"] is None
        or (row["database_now"] - row["observed_at"]).total_seconds() > OBSERVATION_FRESH_SECONDS
        or observation_error_blocks(row["observation_error"])
    ):
        return "not_read"
    if row["observed_state"] != "ready":
        return "not_ready"
    complete = row["scope_complete"] and (row["expiration_known"] or not row["lease_managed"])
    return None if complete else "not_read"


def compute_admission(row: Any) -> tuple[bool, bool]:
    """Apply the same deadline/hold rules to a single or bulk DB observation."""
    if row is None:
        return False, False
    if row["id"] is None:
        return not row["held"], not row["all_held"]
    policy = load_json(row["policy"]) or {}
    now = row["database_now"]
    new = (
        not row["held"]
        and row["desired_state"] == "present"
        and provider_refuses(row, new_group=True) is None
    )
    claims = (
        not row["all_held"]
        and row["release_committed_at"] is None
        and provider_refuses(row, new_group=False) is None
    )
    if row["expires_at"] is not None:
        remaining = (row["expires_at"] - now).total_seconds()
        if remaining <= max(0, float(policy.get("stop_new_groups_before_seconds", 1800))):
            new = False
        if remaining <= max(0, float(policy.get("stop_claims_before_seconds", 300))):
            claims = False
    return new and claims, claims

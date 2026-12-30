"""Lease one queued environment run to the host that asked for it."""

from __future__ import annotations

import os
from typing import TYPE_CHECKING, Any

from cloud_agent.domain.execution_profiles import shared_sandbox_claim_attested
from cloud_agent.domain.metrics import BackgroundQueue
from cloud_agent.storage._sql import environment_runs
from cloud_agent.storage._sql.compute_admission import (
    host_compute_admission,
    lock_compute_topology,
)
from cloud_agent.storage._sql.host_slots import slots_beside_turns
from cloud_agent.storage._sql.queue_figures import queue_figures_sql
from cloud_agent.storage._sql.runner_policy import lock_runner_policy

if TYPE_CHECKING:
    from collections.abc import Callable

#: A prebuild whose snapshot was deleted since would install for nothing.
_STILL_WANTED_SQL = (
    "(purpose='test' OR EXISTS (SELECT 1 FROM agent_environment_snapshots s "
    "WHERE s.id=agent_environment_runs.snapshot_id AND s.state IN ('queued','building')))"
)
_MAY_START_SQL = f"(lease_generation=0 OR updated_at<=NOW()-{environment_runs.ENV_RUN_CLAIM_PAUSE})"

#: Every run counts, also one that only some hosts can run. A run that a host started and lost is
#: failed at once and shown to its owner; given up is one that no claim could start.
ENVIRONMENT_RUN_FIGURES_SQL = queue_figures_sql(
    BackgroundQueue.ENVIRONMENT_RUNS,
    f"""
    SELECT CASE WHEN {_MAY_START_SQL}
                THEN CASE WHEN lease_generation = 0 THEN created_at
                          ELSE updated_at + {environment_runs.ENV_RUN_CLAIM_PAUSE} END
           END AS due_since,
           FALSE AS given_up
    FROM agent_environment_runs
    WHERE state = 'queued' AND {_STILL_WANTED_SQL}
    UNION ALL
    SELECT NULL, TRUE FROM agent_environment_runs
    WHERE state = 'failed' AND lease_generation >= {environment_runs.ENV_RUN_MAX_CLAIMS}
    """,
)


async def claim_environment_run(
    pool: Any,
    host: str,
    credential_hash: str,
    attestation: dict[str, Any],
    *,
    run_view: Callable[[Any], dict[str, Any]],
) -> dict[str, Any] | None:
    """Lease a test or a prebuild within slot capacity."""
    if not shared_sandbox_claim_attested(
        attestation, expected_deployment_sha=os.environ.get("AGENT_DEPLOYMENT_SHA")
    ):
        return None
    kata = (
        attestation.get("sandbox_runtime") == "io.containerd.kata.v2"
        and bool(attestation.get("guest_kernel"))
        and attestation.get("guest_kernel") != attestation.get("host_kernel")
    )
    # Every idle host asks at least once a minute, so the common empty queue must
    # not take the host-row lock, which conflicts with that host's heartbeat.
    # The locked path re-checks.
    async with pool.acquire() as conn:
        if not await conn.fetchval(
            "SELECT EXISTS(SELECT 1 FROM agent_environment_runs WHERE state='queued')"
        ):
            return None
    async with pool.acquire() as conn, conn.transaction():
        await lock_runner_policy(conn)
        policy = await conn.fetchrow("SELECT active_host FROM agent_runner_policy WHERE id")
        await lock_compute_topology(conn)
        resource_new, resource_claims = await host_compute_admission(conn, host)
        if (
            not resource_new
            or not resource_claims
            or (policy and policy["active_host"] not in (None, host))
        ):
            return None
        host_row = await conn.fetchrow(
            "SELECT status,credential_hash,slots_used,slots_total,slots_desired "
            "FROM agent_runner_hosts WHERE host=$1 FOR UPDATE",
            host,
        )
        if (
            host_row is None
            or host_row["status"] != "online"
            or host_row["credential_hash"] != credential_hash
        ):
            return None
        if await conn.fetchval(
            f"SELECT EXISTS(SELECT 1 FROM agent_environment_runs WHERE host=$1 AND {environment_runs.env_run_blocks_host()})",
            host,
        ):
            return None
        beside_turns = await conn.fetchval(f"SELECT {slots_beside_turns('$1')}", host)
        used = int(host_row["slots_used"]) + int(beside_turns)
        if any(
            host_row[k] is not None and used >= int(host_row[k])
            for k in ("slots_total", "slots_desired")
        ):
            return None
        row = await conn.fetchrow(
            "SELECT * FROM agent_environment_runs WHERE state='queued' AND (execution_profile='trusted-v1' OR $1) "
            f"AND {_STILL_WANTED_SQL} AND {_MAY_START_SQL} "
            "ORDER BY purpose='prebuild', created_at FOR UPDATE SKIP LOCKED LIMIT 1",
            kata,
        )
        if row is None:
            return None
        claimed = await conn.fetchrow(
            "UPDATE agent_environment_runs SET state='running',host=$2,lease_generation=lease_generation+1,lease_expires_at=NOW()+INTERVAL '120 seconds',started_at=NOW(),updated_at=NOW() WHERE id=$1 RETURNING *",
            row["id"],
            host,
        )
        return run_view(claimed)

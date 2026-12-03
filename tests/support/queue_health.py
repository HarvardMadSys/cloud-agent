"""Hosts registered with a chosen capacity and runtime, for the queue-health tests.

:func:`enrol_host` registers a host and its heartbeat, and :func:`owned_host`
registers one that an autoscaled allocation owns.
"""

from __future__ import annotations

from tests.support.agent_jobs import SHARED_HOST_CAPABILITIES as _SHARED_HOST_CAPABILITIES

from cloud_agent_host.container.sandbox import KATA_RUNTIME


async def enrol_host(
    store,
    *,
    host: str = "runner-a",
    slots: int = 3,
    capabilities: list[str] | None = None,
    sandbox_runtime: str | None = KATA_RUNTIME,
) -> None:
    credential_hash = "test" if host == "runner-a" else f"{host}-credential"
    await store.host_pool.register_host(
        host=host,
        credential_hash=credential_hash,
        slots_total=slots,
    )
    await store.host_pool.record_host_heartbeat(
        host=host,
        capabilities=_SHARED_HOST_CAPABILITIES if capabilities is None else capabilities,
        sandbox_runtime=sandbox_runtime,
    )


async def owned_host(
    pool,
    store,
    *,
    host: str = "autoscaled-a",
    slots: int = 2,
    capabilities: list[str] | None = None,
    sandbox_runtime: str | None = KATA_RUNTIME,
) -> str:
    allocation_id = f"allocation-{host}"
    node_id = f"node-{host}"
    await enrol_host(
        store,
        host=host,
        slots=slots,
        capabilities=capabilities,
        sandbox_runtime=sandbox_runtime,
    )
    await pool.execute(
        """INSERT INTO agent_compute_allocations
               (id,name,provider_id,mode,management_mode,configuration,
                deployment_profile,policy,observed_state,scope_complete,observed_at)
           VALUES ($1,$2,'cloudlab','provision','manage','{}'::jsonb,
                   $3::jsonb,'{}'::jsonb,'ready',TRUE,NOW())""",
        allocation_id,
        f"Autoscaled {host}",
        f'{{"id":"profile-{host}"}}',
    )
    await pool.execute(
        """INSERT INTO agent_compute_nodes
               (id,allocation_id,provider_node_id,instance_identity,name)
           VALUES ($1,$2,$3,$3,$4)""",
        node_id,
        allocation_id,
        f"provider-{host}",
        host,
    )
    await pool.execute(
        "UPDATE agent_runner_hosts SET compute_node_id=$2 WHERE host=$1",
        host,
        node_id,
    )
    await pool.execute(
        """INSERT INTO agent_cloudlab_autoscaling_members
               (allocation_id,deployment_profile,state)
           VALUES ($1,$2,'active')""",
        allocation_id,
        f"profile-{host}",
    )
    return allocation_id

"""Compute records set up directly, for the storage tests of compute.

Each helper writes through the compute repository the way its worker would,
with no provider call: a resource observed ready (with a Host enrolled on it
when given the host repository), an operation a worker has claimed and the
fence it holds, a later observation of a machine's nodes, an owned autoscaling
member with its slots applied, and an owned autoscale acquisition. Two more
record a request in the audit trail and read back what came of each.
"""

from __future__ import annotations

from datetime import UTC, datetime, timedelta
from uuid import uuid4

from cloud_agent.domain.host_pool import hash_secret

SLOT_CAPACITY = {
    "cpu_logical_count": 16,
    "memory_total_bytes": 64 * 1024**3,
}


def node_identity(node: dict) -> dict:
    """A stored node as the provider reports it again."""
    return {key: node[key] for key in ("provider_node_id", "instance_identity", "name")}


async def observe_nodes(repo, allocation_id: str, *nodes: dict) -> None:
    """A later observation of a ready machine reporting ``nodes``, as reconciliation saves it."""
    await repo.observe_allocation(
        allocation_id=allocation_id,
        observation={
            "observed_state": "ready",
            "expiration_known": True,
            "expires_at": datetime.now(UTC) + timedelta(hours=4),
            "scope_complete": True,
            "nodes": list(nodes),
        },
    )


async def resource(store, hosts=None, *, name="machine", provision=False):
    """Create one observed resource; optionally bind an enrolled ready Host."""
    repo = store.compute_resources
    request = str(uuid4())
    op = await repo.create_allocation_operation(
        request_id=request,
        fingerprint=request,
        kind="acquire",
        allocation={
            "name": name,
            "provider_id": "cloudlab",
            "mode": "provision" if provision else "attach",
            "management_mode": "manage",
            "lease_managed": True,
            "release_supported": True,
        },
        parameters={},
        requested_by="admin",
    )
    allocation_id = op["allocation_id"]
    claimed = await repo.claim_operation(worker_id="fixture")
    assert claimed["id"] == op["id"]
    await repo.observe_allocation(
        allocation_id=allocation_id,
        observation={
            "external_id": request,
            "observed_state": "ready",
            "expiration_known": True,
            "expires_at": datetime.now(UTC) + timedelta(hours=4),
            "scope_complete": True,
            "nodes": [{"provider_node_id": "node-1", "instance_identity": request, "name": name}],
        },
    )
    (node,) = (await repo.get_allocation(allocation_id))["nodes"]
    if hosts:
        await repo.prepare_bootstrap_binding(node_id=node["id"], host=name, operation_id=op["id"])
        await hosts.register_host(
            host=name, credential_hash=hash_secret("cred-" + name), slots_total=2
        )
        await hosts.record_host_heartbeat(host=name)
        assert await repo.clear_bootstrap_hold(node_id=node["id"], host=name, operation_id=op["id"])
    assert await repo.finish_operation(
        operation_id=op["id"],
        generation=claimed["generation"],
        worker_id="fixture",
        state="succeeded",
        step="ready",
    )
    return allocation_id, node, op


async def autoscaling_slot_member(db, store, hosts, *, name: str):
    """An active autoscaling member on an online Host that already applies its six slots."""
    allocation_id, _, _ = await resource(store, hosts, name=name)
    async with db.acquire() as conn:
        await conn.execute(
            """INSERT INTO agent_compute_connections
               (id,name,provider_id,secret_ciphertext,status)
               VALUES ('pool-account','Pool','cloudlab','ciphertext','verified')"""
        )
        await conn.execute(
            """UPDATE agent_cloudlab_autoscaling_policy
               SET enabled=TRUE,min_hosts=0,max_hosts=1,connection_id='pool-account',
                   deployment_profiles=ARRAY[$1]""",
            name + "-route",
        )
        await conn.execute(
            """INSERT INTO agent_cloudlab_autoscaling_members
               (allocation_id,deployment_profile,state)
               VALUES ($1,$2,'active')""",
            allocation_id,
            name + "-route",
        )
        sampled_at = await conn.fetchval(
            """UPDATE agent_runner_hosts
               SET slots_total=6,slots_desired=6,last_heartbeat_at=NOW(),
                   launch_error=NULL,
                   capacity_snapshot=jsonb_build_object(
                       'cpu_logical_count',16,
                       'memory_total_bytes',$2::bigint
                   ),
                   capacity_received_at=NOW(),capacity_sampled_at=NOW()
               WHERE host=$1 RETURNING capacity_sampled_at""",
            name,
            SLOT_CAPACITY["memory_total_bytes"],
        )
        await conn.execute(
            """INSERT INTO agent_host_admission_holds
               (host,allocation_id,purpose,source_id,scope)
               VALUES ($1,$2,'autoscaling_slots',$2,'all_claims')""",
            name,
            allocation_id,
        )
    return allocation_id, sampled_at


async def operation(repo, allocation_id, kind="retire"):
    request = str(uuid4())
    await repo.create_operation(
        request_id=request,
        fingerprint=request,
        kind=kind,
        allocation_id=allocation_id,
        parameters={},
        requested_by="admin",
    )
    return await repo.claim_operation(worker_id="worker")


def fence(op):
    return {"operation_id": op["id"], "generation": op["generation"], "worker_id": "worker"}


async def autoscale_acquisition(
    db,
    store,
    *,
    request_id: str,
    state: str | None = "blocked",
    result: dict | None = None,
):
    """Create and optionally finish one owned acquisition without a provider call."""
    repo = store.compute_resources
    async with db.acquire() as conn:
        await conn.execute(
            """INSERT INTO agent_compute_connections
               (id,name,provider_id,secret_ciphertext,status)
               VALUES ('cancel-cloudlab','CloudLab','cloudlab','ciphertext','verified'),
                      ('cancel-ssh','SSH','existing_ssh','ciphertext','verified')"""
        )
        # Autoscaled servers sign in with the one key every server does.
        await conn.execute(
            """UPDATE agent_runner_policy SET compute_defaults=
               jsonb_set(compute_defaults,'{ssh_connection_id}',to_jsonb($1::text))
               WHERE id""",
            "cancel-ssh",
        )
        await conn.execute(
            """UPDATE agent_cloudlab_autoscaling_policy
               SET enabled=TRUE,min_hosts=0,max_hosts=1,
                   connection_id='cancel-cloudlab',
                   deployment_profiles=ARRAY['cancel-route']"""
        )
        await conn.execute(
            """INSERT INTO agent_cloudlab_autoscaling_profile_reservations
               (deployment_profile,profile_snapshot)
               VALUES ('cancel-route','{"id":"cancel-route"}')"""
        )
    created = await repo.create_autoscale_allocation_operation(
        expected_revision=0,
        expected_generation=0,
        request_id=request_id,
        fingerprint=request_id,
        name="cancel candidate",
        parameters={},
        requested_by="system:cloudlab-autoscaler",
        decision={"action": "scale_up"},
        cooldown_seconds=60,
    )
    claimed = await repo.claim_operation(worker_id="worker")
    assert claimed["id"] == created["operation"]["id"]
    if state is not None:
        assert await repo.finish_operation(
            **fence(claimed),
            state=state,
            step="pending",
            message="provider rejected before submission",
            result=result or {},
        )
    return created["operation"]["allocation_id"], claimed


async def record_request(store, action, operation_id):
    """Record a server request as its admin route does once the operation is queued."""
    return await store.audit.record_admin_action(
        action=f"agent.compute.{action}",
        actor_id="admin:u-1",
        admin_ip="203.0.113.9",
        details={"operation_id": operation_id},
    )


async def audit_results(store):
    """Each recorded row's final result and when it came, by the row's id."""
    return {
        row["id"]: (row["result"], row["result_at"])
        for row in await store.audit_log.list_admin_actions(limit=50)
    }

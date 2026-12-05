"""Permanent inventory removal against real foreign keys and worker claims."""

from __future__ import annotations

import asyncio
import json
from datetime import UTC, datetime, timedelta
from uuid import uuid4

import pytest
from tests.support.admin_sandboxes import member, seed
from tests.support.attempt_ledger import seed_attempt as _seed_attempt
from tests.support.compute_resources import fence, operation, resource
from tests.support.db import wait_for_lock_wait as _wait_for_lock_wait

pytestmark = [pytest.mark.dbtest, pytest.mark.asyncio]


async def pending_allocation(store):
    """Persist an acquisition which has never reached a provider or Host."""
    request = str(uuid4())
    operation = await store.compute_resources.create_allocation_operation(
        request_id=request,
        fingerprint=request,
        kind="acquire",
        allocation={
            "name": "never-created",
            "provider_id": "cloudlab",
            "mode": "provision",
            "management_mode": "manage",
            "release_supported": True,
        },
        parameters={},
        requested_by="admin",
    )
    return operation["allocation_id"], operation


async def remove_current(store, allocation_id):
    """Use the same revision the administrator's detail read would return."""
    allocation = await store.compute_resources.get_allocation(allocation_id)
    assert allocation is not None
    await store.compute_resources.remove_allocation(
        allocation_id=allocation_id, expected_revision=allocation["revision"]
    )


async def terminal_allocation(store, hosts, *, name="removed", state="terminated"):
    """Confirm that an observed machine is gone without deleting local metadata."""
    allocation_id, node, operation = await resource(store, hosts, name=name)
    await store.compute_resources.observe_allocation(
        allocation_id=allocation_id,
        observation={"observed_state": state, "scope_complete": True},
    )
    return allocation_id, node, operation


async def rotation_pair(db, store, hosts, *, rotation_state="pending"):
    """Persist the source, staging acquisition, and rotation's candidate journal."""
    source_id, _, _ = await terminal_allocation(store, hosts, name="rotation-source")
    candidate_id, acquisition = await pending_allocation(store)
    request = str(uuid4())
    rotation = await store.compute_resources.create_operation(
        request_id=request,
        fingerprint=request,
        kind="rotate",
        allocation_id=source_id,
        parameters={},
        requested_by="admin",
    )
    async with db.acquire() as conn:
        await conn.execute(
            """UPDATE agent_compute_allocations SET predecessor_id=$1,
               slot_host='rotation-source',slot_namespace='rotation-slot' WHERE id=$2""",
            source_id,
            candidate_id,
        )
        await conn.execute(
            "UPDATE agent_compute_operations SET state=$2,result=$3::jsonb WHERE id=$1",
            rotation["id"],
            rotation_state,
            json.dumps({"candidate": {"id": candidate_id, "operation_id": acquisition["id"]}}),
        )
        await conn.execute(
            "UPDATE agent_compute_operations SET parameters=$2::jsonb WHERE id=$1",
            acquisition["id"],
            json.dumps(
                {"rotation_operation_id": rotation["id"], "source_allocation_id": source_id}
            ),
        )
    return source_id, candidate_id, rotation, acquisition


@pytest.mark.parametrize("keep_profile", [False, True])
async def test_removal_cleans_owned_metadata_and_preserves_user_history(
    host_pool_db, host_pool_store, hosts, keep_profile
):
    allocation_id, node, operation = await terminal_allocation(host_pool_store, hosts)
    peer_id, peer_node, peer_operation = await resource(host_pool_store, hosts, name="successor")
    job = await seed(
        host_pool_db, host_pool_store, "removed-history", state="stopped", host="removed"
    )
    await member(host_pool_db, "removed-history", job, None)
    _, attempt_id = await _seed_attempt(
        host_pool_db, host_pool_store, job=job, finished_at=datetime.now(UTC)
    )
    rotation = await host_pool_store.compute_resources.create_operation(
        request_id="completed-move",
        fingerprint="completed-move",
        kind="rotate",
        allocation_id=allocation_id,
        parameters={},
        requested_by="admin",
    )
    async with host_pool_db.acquire() as conn:
        await conn.execute(
            "UPDATE agent_compute_operations SET state='succeeded',result=$2::jsonb WHERE id=$1",
            rotation["id"],
            json.dumps({"candidate": {"id": peer_id}, "rebound": True, "verified": True}),
        )
        await conn.execute("UPDATE agent_attempts SET host_id='removed' WHERE id=$1", attempt_id)
        await conn.execute(
            """UPDATE agent_sandboxes SET deletion_state='deleted',deletion_discard=TRUE,
               container_id=NULL,deleted_at=NOW() WHERE id='removed-history'"""
        )
        events_before = [
            dict(row)
            for row in await conn.fetch(
                "SELECT * FROM agent_sandbox_events WHERE sandbox_id='removed-history' ORDER BY id"
            )
        ]
        await conn.execute(
            """INSERT INTO agent_compute_connections
               (id,name,provider_id,secret_ciphertext)
               VALUES ('shared-provider','CloudLab','cloudlab','ciphertext'),
                      ('shared-ssh','SSH','existing_ssh','ciphertext')"""
        )
        await conn.execute(
            """INSERT INTO agent_compute_deployment_profiles
               (id,label,configuration,source_bundle,source_sha256,secret_ciphertext)
               VALUES ('shared-profile','Shared setup','{}',$1,$2,'ciphertext')""",
            b"source bundle",
            "a" * 64,
        )
        await conn.execute(
            """UPDATE agent_compute_allocations SET connection_id='shared-provider',
               ssh_connection_id='shared-ssh',deployment_profile='{"id":"shared-profile"}'
               WHERE id=$1""",
            allocation_id,
        )
        await conn.execute(
            "UPDATE agent_compute_allocations SET predecessor_id=$1 WHERE id=$2",
            allocation_id,
            peer_id,
        )
        await conn.execute(
            """INSERT INTO agent_compute_node_registrations
               (id,allocation_id,operation_id,token_hash,expires_at)
               VALUES ('removed-registration',$1,$2,'registration-hash',NOW()+INTERVAL '1 hour')""",
            allocation_id,
            operation["id"],
        )
        await conn.execute(
            """INSERT INTO agent_host_admission_holds
               (host,allocation_id,purpose,source_id,scope)
               VALUES ('removed',$1,'retirement','removed-hold','all_claims'),
                      ('successor',$1,'rotation','removed-cross-host-hold','all_claims'),
                      ('successor',$2,'rotation',$3,'all_claims'),
                      ('successor',$2,'lease_deadline','peer-hold','new_groups')""",
            allocation_id,
            peer_id,
            rotation["id"],
        )
        await conn.execute(
            """INSERT INTO agent_host_enroll_tokens
               (token_hash,host,consumed_host,expires_at)
               VALUES ('removed-token','removed',NULL,NOW()+INTERVAL '1 hour'),
                      ('removed-consumed-token','old-name','removed',NOW()+INTERVAL '1 hour'),
                      ('peer-token','successor',NULL,NOW()+INTERVAL '1 hour')"""
        )
        await conn.execute(
            """INSERT INTO agent_host_capacity_history
               (host,capacity_epoch,bucket_at,sampled_at,sample_id)
               SELECT host,capacity_epoch,NOW(),NOW(),gen_random_uuid()
               FROM agent_runner_hosts"""
        )
        await conn.execute(
            """INSERT INTO agent_cloudlab_autoscaling_members
               (allocation_id,deployment_profile,state) VALUES ($1,'shared-profile','released')""",
            allocation_id,
        )
        await conn.execute(
            """INSERT INTO agent_cloudlab_autoscaling_profile_reservations
               (deployment_profile,profile_snapshot,allocation_id)
               VALUES ('shared-profile','{"id":"shared-profile"}',$1)""",
            allocation_id,
        )
        if keep_profile:
            await conn.execute(
                """UPDATE agent_cloudlab_autoscaling_policy
                   SET deployment_profiles=ARRAY['shared-profile']"""
            )

    await remove_current(host_pool_store, allocation_id)

    assert await host_pool_store.compute_resources.get_allocation(allocation_id) is None
    successor = await host_pool_store.compute_resources.get_allocation(peer_id)
    assert successor is not None and successor["predecessor_id"] is None
    assert [row["id"] for row in successor["nodes"]] == [peer_node["id"]]
    assert [row["host"] for row in successor["hosts"]] == ["successor"]
    async with host_pool_db.acquire() as conn:
        for table, column, value in (
            ("agent_compute_nodes", "id", node["id"]),
            ("agent_runner_hosts", "host", "removed"),
            ("agent_host_capacity_history", "host", "removed"),
            ("agent_compute_node_registrations", "allocation_id", allocation_id),
            ("agent_host_admission_holds", "allocation_id", allocation_id),
            ("agent_compute_operations", "allocation_id", allocation_id),
            ("agent_cloudlab_autoscaling_members", "allocation_id", allocation_id),
        ):
            assert (
                await conn.fetchval(f"SELECT COUNT(*) FROM {table} WHERE {column}=$1", value) == 0
            )
        assert (
            await conn.fetchval(
                "SELECT COUNT(*) FROM agent_host_enroll_tokens WHERE host='removed' OR consumed_host='removed'"
            )
            == 0
        )
        reservation = await conn.fetchrow(
            """SELECT * FROM agent_cloudlab_autoscaling_profile_reservations
               WHERE deployment_profile='shared-profile'"""
        )
        if keep_profile:
            assert reservation is not None and reservation["allocation_id"] is None
        else:
            assert reservation is None
        assert await conn.fetchval("SELECT COUNT(*) FROM agent_compute_connections") == 2
        assert await conn.fetchval("SELECT COUNT(*) FROM agent_compute_deployment_profiles") == 1
        assert (
            await conn.fetchval(
                "SELECT COUNT(*) FROM agent_host_capacity_history WHERE host='successor'"
            )
            == 1
        )
        assert (
            await conn.fetchval(
                "SELECT COUNT(*) FROM agent_host_enroll_tokens WHERE token_hash='peer-token'"
            )
            == 1
        )
        assert (
            await conn.fetchval(
                "SELECT COUNT(*) FROM agent_host_admission_holds WHERE source_id='peer-hold'"
            )
            == 1
        )
        assert (
            await conn.fetchval(
                "SELECT COUNT(*) FROM agent_host_admission_holds WHERE source_id=$1",
                rotation["id"],
            )
            == 0
        )
        assert (
            await conn.fetchval(
                "SELECT COUNT(*) FROM agent_compute_operations WHERE id=$1", peer_operation["id"]
            )
            == 1
        )
        assert await conn.fetchval("SELECT COUNT(*) FROM agent_jobs WHERE id=$1", job["id"]) == 1
        assert (
            await conn.fetchval(
                "SELECT COUNT(*) FROM agent_thread_sandbox_memberships WHERE thread_id=$1",
                job["thread_id"],
            )
            == 1
        )
        attempt = await conn.fetchrow("SELECT * FROM agent_attempts WHERE id=$1", attempt_id)
        assert attempt["status"] == "finished" and attempt["host_id"] is None
        sandbox = await conn.fetchrow("SELECT * FROM agent_sandboxes WHERE id='removed-history'")
        assert sandbox["host"] == "removed" and sandbox["deletion_state"] == "deleted"
        assert [
            dict(row)
            for row in await conn.fetch(
                "SELECT * FROM agent_sandbox_events WHERE sandbox_id='removed-history' ORDER BY id"
            )
        ] == events_before


@pytest.mark.parametrize("state", ["pending", "waiting", "blocked", "failed", "cancelled"])
async def test_remove_never_created_acquisition(host_pool_db, host_pool_store, state):
    allocation_id, operation = await pending_allocation(host_pool_store)
    async with host_pool_db.acquire() as conn:
        await conn.execute(
            """UPDATE agent_compute_operations
               SET state=$2,result='{"external_pending":false}' WHERE id=$1""",
            operation["id"],
            state,
        )
    await remove_current(host_pool_store, allocation_id)
    assert await host_pool_store.compute_resources.get_allocation(allocation_id) is None
    assert await host_pool_store.compute_resources.get_operation(operation["id"]) is None


@pytest.mark.parametrize("terminal", [False, True])
@pytest.mark.parametrize(
    ("state", "result"),
    [("running", {}), ("unknown", {}), ("waiting", {"external_pending": True})],
)
async def test_unresolved_operation_blocks_even_confirmed_terminal_removal(
    host_pool_db, host_pool_store, hosts, terminal, state, result
):
    if terminal:
        allocation_id, _, operation = await terminal_allocation(host_pool_store, hosts)
    else:
        allocation_id, operation = await pending_allocation(host_pool_store)
    async with host_pool_db.acquire() as conn:
        await conn.execute(
            "UPDATE agent_compute_operations SET state=$2,result=$3::jsonb WHERE id=$1",
            operation["id"],
            state,
            json.dumps(result),
        )
    before = await host_pool_store.compute_resources.get_allocation(allocation_id)
    with pytest.raises(ValueError, match=r"^external_operation_unresolved$"):
        await remove_current(host_pool_store, allocation_id)
    assert await host_pool_store.compute_resources.get_allocation(allocation_id) == before
    assert await host_pool_store.compute_resources.get_operation(operation["id"]) is not None


async def confirm_again(db, repo, claimed, *, step):
    """Leave a provider call to be confirmed, then claim it as the next check."""
    assert await repo.finish_operation(
        **fence(claimed), state="waiting", step=step, result={"external_pending": True}
    )
    async with db.acquire() as conn:
        await conn.execute(
            "UPDATE agent_compute_operations SET next_attempt_at=NOW() WHERE id=$1", claimed["id"]
        )
    again = await repo.claim_operation(worker_id="worker")
    assert again["id"] == claimed["id"]
    return again


async def test_extension_unconfirmed_when_the_lease_ended_does_not_keep_the_server(
    host_pool_db, host_pool_store, hosts
):
    """The renewal timed out and the lease ran out while it was being confirmed.

    The check that found the machine gone stopped the extension blocked, with
    the flag of the call it had been confirming. Retrying it only finds the
    machine gone again, and a machine its provider ended offers no release.
    """
    repo = host_pool_store.compute_resources
    allocation_id, _, _ = await resource(host_pool_store, hosts, name="expired")
    extend = await operation(repo, allocation_id, kind="extend")
    assert await repo.checkpoint_operation(
        **fence(extend),
        step="extending",
        result={"extension_requested": True, "external_pending": True},
    )
    extend = await confirm_again(host_pool_db, repo, extend, step="confirming")
    await repo.observe_allocation(
        allocation_id=allocation_id,
        observation={"observed_state": "terminated", "scope_complete": True},
        **fence(extend),
    )
    assert await repo.finish_operation(
        **fence(extend),
        state="blocked",
        step="confirming",
        message="The resource can no longer be renewed",
        result={"blocked_reasons": [{"code": "resource_terminated", "message": "gone"}]},
    )
    assert (await repo.get_operation(extend["id"]))["result"]["external_pending"] is True

    await remove_current(host_pool_store, allocation_id)

    assert await repo.get_allocation(allocation_id) is None
    assert await hosts.get_host(host="expired") is None


async def test_acquisition_its_release_cancelled_does_not_keep_the_server(
    host_pool_db, host_pool_store
):
    """The release cancels an acquisition stopped for attention, keeping its result.

    It had been waiting for CloudLab to make the experiment ready, and stopped
    once the experiment could no longer be seen. The administrator released
    the server after its lease ran out, and the experiment was confirmed gone.
    """
    repo = host_pool_store.compute_resources
    allocation_id, acquisition = await pending_allocation(host_pool_store)
    claimed = await repo.claim_operation(worker_id="worker")
    assert claimed["id"] == acquisition["id"]
    ref = {"external_id": "provisioning", "config": {}}
    assert await repo.checkpoint_operation(
        **fence(claimed),
        step="resource_identified",
        result={"resource_ref": ref, "external_id": "provisioning"},
    )
    await repo.observe_allocation(
        allocation_id=allocation_id,
        observation={"external_id": "provisioning", "observed_state": "pending"},
        **fence(claimed),
    )
    claimed = await confirm_again(host_pool_db, repo, claimed, step="waiting_for_resource")
    assert await repo.finish_operation(
        **fence(claimed),
        state="blocked",
        step="waiting_for_resource",
        message="CloudLab cannot confirm this experiment's existence or visibility",
        result={"blocked_reasons": [{"code": "resource_visibility_unknown", "message": "hidden"}]},
    )
    retire = await operation(repo, allocation_id)
    await repo.begin_retirement(allocation_id=allocation_id, **fence(retire))
    await repo.observe_allocation(
        allocation_id=allocation_id,
        observation={"observed_state": "terminated", "scope_complete": True},
        **fence(retire),
    )
    assert (await repo.commit_release(allocation_id=allocation_id, **fence(retire)))[
        "release_committed"
    ]
    assert await repo.finish_operation(
        **fence(retire),
        state="succeeded",
        step="released",
        result={"external_pending": False, "blocked_reasons": []},
    )
    cancelled = await repo.get_operation(acquisition["id"])
    assert cancelled["state"] == "cancelled"
    assert cancelled["result"]["external_pending"] is True

    await remove_current(host_pool_store, allocation_id)

    assert await repo.get_allocation(allocation_id) is None


async def test_an_acquisition_past_an_unplaced_experiment_is_cancelled_by_the_release(
    host_pool_store,
):
    """CloudLab could not place the first experiment: it was deleted, and the
    acquisition waits to submit the next preferred type. Its identity was
    removed from the result, not nulled, so releasing the server stops the
    acquisition before it posts another experiment."""
    repo = host_pool_store.compute_resources
    allocation_id, acquisition = await pending_allocation(host_pool_store)
    claimed = await repo.claim_operation(worker_id="worker")
    assert claimed["id"] == acquisition["id"]
    ref = {"external_id": "unplaced", "config": {}}
    assert await repo.checkpoint_operation(
        **fence(claimed),
        step="resource_identified",
        result={"resource_ref": ref, "external_id": "unplaced", "external_pending": True},
    )
    unplaced = [{"node_type": "c6525-25g", "at": datetime.now(UTC).isoformat()}]
    assert await repo.checkpoint_operation(
        **fence(claimed),
        step="pending",
        result={"external_pending": False, "unplaced_node_types": unplaced},
        drop=("resource_ref", "external_id"),
    )
    result = (await repo.get_operation(acquisition["id"]))["result"]
    assert "resource_ref" not in result
    assert "external_id" not in result
    assert result["unplaced_node_types"] == unplaced
    assert await repo.finish_operation(
        **fence(claimed),
        state="waiting",
        step="pending",
        message="Trying c6620 next.",
        result={"blocked_reasons": []},
    )
    retire = await operation(repo, allocation_id)
    await repo.begin_retirement(allocation_id=allocation_id, **fence(retire))
    assert (await repo.commit_release(allocation_id=allocation_id, **fence(retire)))[
        "release_committed"
    ]
    cancelled = await repo.get_operation(acquisition["id"])
    assert cancelled["state"] == "cancelled"
    assert cancelled["message"] == "released before a provider resource existed"


@pytest.mark.parametrize("external_pending", [False, True])
async def test_a_retirement_takes_over_an_acquisition_waiting_for_its_scheduled_start(
    host_pool_store, external_pending
):
    """A reserved server waits days for its experiment to start. The experiment
    exists and is identified, so nothing is in flight: an administrator's
    retirement runs now instead of after the start. A provider call still
    being confirmed keeps it waiting, as before."""
    repo = host_pool_store.compute_resources
    allocation_id, acquisition = await pending_allocation(host_pool_store)
    claimed = await repo.claim_operation(worker_id="worker")
    assert claimed["id"] == acquisition["id"]
    ref = {"external_id": "scheduled", "config": {}}
    assert await repo.checkpoint_operation(
        **fence(claimed),
        step="resource_identified",
        result={"resource_ref": ref, "external_id": "scheduled"},
    )
    await repo.observe_allocation(
        allocation_id=allocation_id,
        observation={"external_id": "scheduled", "observed_state": "pending"},
        **fence(claimed),
    )
    assert await repo.finish_operation(
        **fence(claimed),
        state="waiting",
        step="waiting_for_resource",
        message="Reserved: the provider starts this server at 2026-11-30 17:00 UTC.",
        result={
            "external_pending": external_pending,
            "scheduled_start_at": "2026-11-30T17:00:00+00:00",
        },
        retry_after_seconds=900,
    )
    request = str(uuid4())
    await repo.create_operation(
        request_id=request,
        fingerprint=request,
        kind="retire",
        allocation_id=allocation_id,
        parameters={},
        requested_by="admin",
    )
    claimed = await repo.claim_operation(worker_id="worker")
    if external_pending:
        assert claimed is None
    else:
        assert claimed["kind"] == "retire"


@pytest.mark.parametrize(
    ("hours", "stale", "blocked"),
    [
        (47, False, []),
        (47, True, ["observation_stale"]),
        (-1, False, ["unmanaged_scope", "inventory_unverified"]),
    ],
)
async def test_a_server_waiting_for_its_reserved_start_retires_without_a_scope(
    host_pool_db, host_pool_store, hours, stale, blocked
):
    """CloudLab makes no machine before a reserved start: the experiment reports
    no node and an incomplete scope, and no inventory scan can run. Retiring it
    waits for neither, which only the start could bring. Only a fresh
    observation shows it still waits, and once the start has passed, both
    apply again."""
    repo = host_pool_store.compute_resources
    allocation_id, acquisition = await pending_allocation(host_pool_store)
    claimed = await repo.claim_operation(worker_id="worker")
    assert claimed["id"] == acquisition["id"]
    start = (datetime.now(UTC) + timedelta(hours=hours)).isoformat()
    scheduled = {
        "external_id": "scheduled",
        "configuration": {"reservation_id": "reservation", "scheduled_start_at": start},
        "observed_state": "pending",
        "scope_complete": False,
        "nodes": None,
    }
    await repo.observe_allocation(
        allocation_id=allocation_id, observation=scheduled, **fence(claimed)
    )
    assert await repo.finish_operation(
        **fence(claimed),
        state="waiting",
        step="waiting_for_resource",
        result={"external_pending": False, "scheduled_start_at": start},
        retry_after_seconds=900,
    )
    request = str(uuid4())
    await repo.create_operation(
        request_id=request,
        fingerprint=request,
        kind="retire",
        allocation_id=allocation_id,
        parameters={},
        requested_by="admin",
    )
    retire = await repo.claim_operation(worker_id="worker")
    assert retire["kind"] == "retire"
    if stale:
        async with host_pool_db.acquire() as conn:
            await conn.execute(
                "UPDATE agent_compute_allocations SET observed_at=NOW()-interval '10 minutes'"
                " WHERE id=$1",
                allocation_id,
            )

    impact = await repo.begin_retirement(allocation_id=allocation_id, **fence(retire))
    assert impact["blocked_reasons"] == blocked
    if blocked:
        return
    # The retirement's own observation names no node, so no scope can change.
    await repo.observe_allocation(
        allocation_id=allocation_id, observation=scheduled, **fence(retire)
    )
    committed = await repo.commit_release(allocation_id=allocation_id, **fence(retire))
    assert committed["release_committed"] is True
    assert committed["blocked_reasons"] == []
    assert (await repo.get_operation(acquisition["id"]))["state"] == "cancelled"


@pytest.mark.parametrize("state", ["pending", "running", "waiting", "unknown", "failed", "blocked"])
async def test_operation_keeping_a_server_stays_listed_behind_newer_inspections(
    host_pool_db, host_pool_store, state
):
    """The Servers page reaches an operation only through this listing.

    Each live server is inspected every two minutes by default, so a few of
    them put 200 newer operations ahead of an acquisition within hours. One
    whose outcome is unknown then left the page, and with it the adopt and
    retry controls that alone settle it, while it still refused removal. So
    did one that failed or blocked past its first step, which only a retry or
    "Nothing was created" settles.
    """
    repo = host_pool_store.compute_resources
    _, _, settled = await resource(host_pool_store, name="busy")
    allocation_id, acquisition = await pending_allocation(host_pool_store)
    async with host_pool_db.acquire() as conn:
        await conn.execute(
            "UPDATE agent_compute_operations SET state=$2,step='acquiring' WHERE id=$1",
            acquisition["id"],
            state,
        )
        await conn.execute(
            """INSERT INTO agent_compute_operations
               (id,request_id,fingerprint,kind,allocation_id,state,step,created_at)
               SELECT 'inspection-' || n, 'inspect:busy:' || n, 'inspect', 'inspect',
                      $1, 'succeeded', 'observed', NOW() + make_interval(secs => n)
               FROM generate_series(1, 200) AS n""",
            settled["allocation_id"],
        )

    listed = await repo.list_operations()

    # Newest first, as before; only the settled server's add has aged out.
    assert [row["id"] for row in listed] == [
        *(f"inspection-{n}" for n in range(200, 0, -1)),
        acquisition["id"],
    ]
    with pytest.raises(ValueError, match=r"^external_operation_unresolved$"):
        await remove_current(host_pool_store, allocation_id)


async def test_a_stopped_acquisition_of_a_server_confirmed_gone_ages_out_of_the_listing(
    host_pool_db, host_pool_store
):
    """Only a stopped acquisition that can still hold its server outlives the window."""
    repo = host_pool_store.compute_resources
    _, _, settled = await resource(host_pool_store, name="busy")
    allocation_id, acquisition = await pending_allocation(host_pool_store)
    async with host_pool_db.acquire() as conn:
        await conn.execute(
            "UPDATE agent_compute_operations SET state='failed',step='acquiring' WHERE id=$1",
            acquisition["id"],
        )
        await conn.execute(
            """UPDATE agent_compute_allocations
               SET observed_state='terminated',observed_at=NOW() WHERE id=$1""",
            allocation_id,
        )
        await conn.execute(
            """INSERT INTO agent_compute_operations
               (id,request_id,fingerprint,kind,allocation_id,state,step,created_at)
               SELECT 'inspection-' || n, 'inspect:busy:' || n, 'inspect', 'inspect',
                      $1, 'succeeded', 'observed', NOW() + make_interval(secs => n)
               FROM generate_series(1, 200) AS n""",
            settled["allocation_id"],
        )

    listed = await repo.list_operations()

    assert [row["id"] for row in listed] == [f"inspection-{n}" for n in range(200, 0, -1)]
    # Nothing it records can hold a server its provider confirmed gone.
    await remove_current(host_pool_store, allocation_id)
    assert await repo.get_allocation(allocation_id) is None


@pytest.mark.parametrize(
    "result",
    [
        {"external_pending": True},
        {"resource_ref": {"provider_id": "cloudlab", "external_id": "experiment"}},
        {"external_id": "experiment"},
        {"resolved_external_id": "experiment"},
    ],
)
async def test_provider_receipt_prevents_forgetting_no_identity_allocation(
    host_pool_db, host_pool_store, result
):
    allocation_id, operation = await pending_allocation(host_pool_store)
    async with host_pool_db.acquire() as conn:
        await conn.execute(
            "UPDATE agent_compute_operations SET state='failed',result=$2::jsonb WHERE id=$1",
            operation["id"],
            json.dumps(result),
        )
    with pytest.raises(ValueError, match=r"^external_operation_unresolved$"):
        await remove_current(host_pool_store, allocation_id)
    assert await host_pool_store.compute_resources.get_allocation(allocation_id) is not None


@pytest.mark.parametrize("state", ["failed", "blocked", "waiting"])
async def test_unfinished_submission_step_requires_provider_recovery(
    host_pool_db, host_pool_store, state
):
    allocation_id, operation = await pending_allocation(host_pool_store)
    async with host_pool_db.acquire() as conn:
        await conn.execute(
            "UPDATE agent_compute_operations SET state=$2,step='acquiring' WHERE id=$1",
            operation["id"],
            state,
        )
    with pytest.raises(ValueError, match=r"^external_operation_unresolved$"):
        await remove_current(host_pool_store, allocation_id)


async def test_registered_node_keys_prove_acquisition_has_provider_side_effects(host_pool_store):
    repo = host_pool_store.compute_resources
    allocation_id, operation = await pending_allocation(host_pool_store)
    claimed = await repo.claim_operation(worker_id="registration-worker")
    assert claimed["id"] == operation["id"]
    await repo.create_node_registration(
        allocation_id=allocation_id,
        token_hash="booted-provider-node",
        ttl_seconds=3600,
        operation_id=claimed["id"],
        generation=claimed["generation"],
        worker_id="registration-worker",
    )
    assert (
        await repo.complete_node_registration(
            token_hash="booted-provider-node", host_keys=["ssh-ed25519 AAAAbooted-node"]
        )
        == "registered"
    )
    assert await repo.finish_operation(
        operation_id=claimed["id"],
        generation=claimed["generation"],
        worker_id="registration-worker",
        state="blocked",
        step="pending",
        result={"external_pending": False},
    )
    with pytest.raises(ValueError, match=r"^external_operation_unresolved$"):
        await remove_current(host_pool_store, allocation_id)
    registration = await repo.node_registration(allocation_id=allocation_id)
    assert registration is not None and registration["registered_at"] is not None


@pytest.mark.parametrize(
    ("state", "result"),
    [
        ("unknown", {"external_pending": True}),
        ("failed", {"external_pending": False}),
        ("blocked", {}),
    ],
)
async def test_an_acquisition_confirmed_to_have_created_nothing_lets_its_server_go(
    host_pool_db, host_pool_store, state, result
):
    repo = host_pool_store.compute_resources
    allocation_id, operation = await pending_allocation(host_pool_store)
    async with host_pool_db.acquire() as conn:
        await conn.execute(
            """UPDATE agent_compute_operations
               SET state=$2,step='acquiring',result=$3::jsonb WHERE id=$1""",
            operation["id"],
            state,
            json.dumps(result),
        )
    with pytest.raises(ValueError, match=r"^external_operation_unresolved$"):
        await remove_current(host_pool_store, allocation_id)

    closed = await repo.confirm_acquisition_absent(operation_id=operation["id"])

    assert closed["state"] == "cancelled" and closed["result"]["confirmed_absent"] is True
    allocation = await repo.get_allocation(allocation_id)
    assert allocation is not None
    assert (allocation["desired_state"], allocation["observed_state"]) == ("absent", "absent")
    # Cancelled, it can never be retried into a fresh provider request.
    with pytest.raises(ValueError, match=r"^operation_not_retryable$"):
        await repo.retry_operation(operation["id"])
    await remove_current(host_pool_store, allocation_id)
    assert await repo.get_allocation(allocation_id) is None


@pytest.mark.parametrize(
    "result",
    [
        {"resource_ref": {"provider_id": "cloudlab", "external_id": "experiment"}},
        {"external_id": "experiment"},
        {"resolved_external_id": "experiment"},
    ],
)
async def test_an_acquisition_that_named_a_resource_cannot_be_closed_as_never_created(
    host_pool_db, host_pool_store, result
):
    repo = host_pool_store.compute_resources
    allocation_id, operation = await pending_allocation(host_pool_store)
    async with host_pool_db.acquire() as conn:
        await conn.execute(
            """UPDATE agent_compute_operations
               SET state='unknown',step='acquiring',result=$2::jsonb WHERE id=$1""",
            operation["id"],
            json.dumps(result),
        )
    before = await repo.get_allocation(allocation_id)
    with pytest.raises(ValueError, match=r"^absence_not_confirmable$"):
        await repo.confirm_acquisition_absent(operation_id=operation["id"])
    assert await repo.get_allocation(allocation_id) == before
    assert (await repo.get_operation(operation["id"]))["state"] == "unknown"


async def test_a_running_acquisition_cannot_be_closed_as_never_created(host_pool_store):
    repo = host_pool_store.compute_resources
    allocation_id, operation = await pending_allocation(host_pool_store)
    claimed = await repo.claim_operation(worker_id="worker")
    assert claimed["id"] == operation["id"] and claimed["state"] == "running"
    with pytest.raises(ValueError, match=r"^absence_not_confirmable$"):
        await repo.confirm_acquisition_absent(operation_id=operation["id"])
    assert (await repo.get_allocation(allocation_id))["observed_state"] != "absent"


async def test_a_registered_node_keeps_an_acquisition_from_closing_as_never_created(
    host_pool_store,
):
    repo = host_pool_store.compute_resources
    allocation_id, operation = await pending_allocation(host_pool_store)
    claimed = await repo.claim_operation(worker_id="registration-worker")
    assert claimed["id"] == operation["id"]
    await repo.create_node_registration(
        allocation_id=allocation_id,
        token_hash="node-of-a-lost-request",
        ttl_seconds=3600,
        operation_id=claimed["id"],
        generation=claimed["generation"],
        worker_id="registration-worker",
    )
    assert (
        await repo.complete_node_registration(
            token_hash="node-of-a-lost-request", host_keys=["ssh-ed25519 AAAAlost-request"]
        )
        == "registered"
    )
    assert await repo.finish_operation(
        operation_id=claimed["id"],
        generation=claimed["generation"],
        worker_id="registration-worker",
        state="unknown",
        step="acquiring",
        result={"external_pending": True},
    )
    with pytest.raises(ValueError, match=r"^provider_node_registered$"):
        await repo.confirm_acquisition_absent(operation_id=operation["id"])
    assert (await repo.get_operation(operation["id"]))["state"] == "unknown"
    assert (await repo.get_allocation(allocation_id))["observed_state"] != "absent"


async def lost_acquisition_with_open_registration(store, token_hash):
    """An acquisition whose outcome is unknown while its node's token is still open."""
    repo = store.compute_resources
    allocation_id, operation = await pending_allocation(store)
    claimed = await repo.claim_operation(worker_id="registration-worker")
    assert claimed["id"] == operation["id"]
    await repo.create_node_registration(
        allocation_id=allocation_id,
        token_hash=token_hash,
        ttl_seconds=3600,
        operation_id=claimed["id"],
        generation=claimed["generation"],
        worker_id="registration-worker",
    )
    assert await repo.finish_operation(
        operation_id=claimed["id"],
        generation=claimed["generation"],
        worker_id="registration-worker",
        state="unknown",
        step="acquiring",
        result={"external_pending": True},
    )
    return allocation_id, operation


async def test_a_registration_in_flight_keeps_an_acquisition_from_closing_as_never_created(
    host_pool_db, host_pool_store
):
    """A node's first boot registers under its registration row alone.

    The statement waits for that registration to commit, then sees the
    machine it proves, instead of reading past it and closing the request.
    """
    repo = host_pool_store.compute_resources
    allocation_id, operation = await lost_acquisition_with_open_registration(
        host_pool_store, "in-flight"
    )
    registering = await host_pool_db.acquire()
    try:
        transaction = registering.transaction()
        await transaction.start()
        # As complete_node_registration does: the row, then its keys.
        await registering.execute(
            "SELECT 1 FROM agent_compute_node_registrations WHERE token_hash='in-flight' FOR UPDATE"
        )
        await registering.execute(
            """UPDATE agent_compute_node_registrations
               SET host_keys='["ssh-ed25519 AAAAin-flight"]'::jsonb,registered_at=NOW()
               WHERE token_hash='in-flight'"""
        )
        confirming = asyncio.create_task(
            repo.confirm_acquisition_absent(operation_id=operation["id"])
        )
        try:
            await _wait_for_lock_wait(host_pool_db, "agent_compute_node_registrations")
            assert not confirming.done()
        finally:
            await transaction.commit()
    finally:
        await host_pool_db.release(registering)

    with pytest.raises(ValueError, match=r"^provider_node_registered$"):
        await confirming
    assert (await repo.get_operation(operation["id"]))["state"] == "unknown"
    assert (await repo.get_allocation(allocation_id))["observed_state"] != "absent"


async def test_a_node_registering_after_its_request_closed_as_never_created_is_refused(
    host_pool_store,
):
    repo = host_pool_store.compute_resources
    allocation_id, operation = await lost_acquisition_with_open_registration(
        host_pool_store, "late-node"
    )

    await repo.confirm_acquisition_absent(operation_id=operation["id"])

    assert (
        await repo.complete_node_registration(
            token_hash="late-node", host_keys=["ssh-ed25519 AAAAlate-node"]
        )
        == "invalid"
    )
    assert await repo.node_registration(allocation_id=allocation_id) is None


@pytest.mark.parametrize("state", ["terminated", "absent"])
async def test_confirmed_release_allows_historical_provider_receipts(
    host_pool_db, host_pool_store, hosts, state
):
    allocation_id, _, operation = await terminal_allocation(host_pool_store, hosts, state=state)
    async with host_pool_db.acquire() as conn:
        await conn.execute(
            "UPDATE agent_compute_operations SET result=$2::jsonb WHERE id=$1",
            operation["id"],
            json.dumps(
                {
                    "resource_ref": {"provider_id": "cloudlab", "external_id": "released"},
                    "external_id": "released",
                    "resolved_external_id": "released",
                }
            ),
        )
    await remove_current(host_pool_store, allocation_id)
    assert await host_pool_store.compute_resources.get_allocation(allocation_id) is None


@pytest.mark.parametrize("state", ["ready", "unknown", "failed", "absent"])
async def test_external_resource_requires_confirmed_release(host_pool_db, host_pool_store, state):
    allocation_id, _, _ = await resource(host_pool_store)
    async with host_pool_db.acquire() as conn:
        await conn.execute(
            "UPDATE agent_compute_allocations SET observed_state=$2,observed_at=NULL WHERE id=$1",
            allocation_id,
            state,
        )
    with pytest.raises(ValueError, match=r"^resource_release_required$"):
        await remove_current(host_pool_store, allocation_id)


async def test_attach_without_provider_release_requires_disabled_hosts(
    host_pool_db, host_pool_store, hosts
):
    allocation_id, _, _ = await resource(host_pool_store, hosts)
    async with host_pool_db.acquire() as conn:
        await conn.execute(
            "UPDATE agent_compute_allocations SET release_supported=FALSE WHERE id=$1",
            allocation_id,
        )
    with pytest.raises(ValueError, match=r"^resource_release_required$"):
        await remove_current(host_pool_store, allocation_id)
    assert await hosts.set_host_status(host="machine", status="disabled") == "ok"
    await remove_current(host_pool_store, allocation_id)
    assert await hosts.get_host(host="machine") is None


@pytest.mark.parametrize(
    "blocker",
    [
        "placement_pinned",
        "deployment_drain_active",
        "retained_groups_present",
        "active_attempts_present",
    ],
)
async def test_host_activity_guards_still_apply_after_provider_is_gone(
    host_pool_db, host_pool_store, hosts, blocker
):
    allocation_id, _, _ = await terminal_allocation(host_pool_store, hosts)
    if blocker == "placement_pinned":
        async with host_pool_db.acquire() as conn:
            await conn.execute("UPDATE agent_runner_policy SET active_host='removed' WHERE id")
    elif blocker == "deployment_drain_active":
        host = await hosts.get_host(host="removed")
        outcome, _, _ = await hosts.acquire_host_drain_fence(
            host="removed",
            expected_fence_token=None,
            expected_fence_epoch=host["drain_fence_epoch"],
            fence_token=uuid4(),
        )
        assert outcome == "ok"
    elif blocker == "retained_groups_present":
        await seed(
            host_pool_db, host_pool_store, "retained-removed", state="stopped", host="removed"
        )
    else:
        _, attempt_id = await _seed_attempt(host_pool_db, host_pool_store)
        async with host_pool_db.acquire() as conn:
            await conn.execute(
                "UPDATE agent_attempts SET host_id='removed' WHERE id=$1", attempt_id
            )
    before = await host_pool_store.compute_resources.get_allocation(allocation_id)
    with pytest.raises(ValueError, match=rf"^{blocker}$"):
        await remove_current(host_pool_store, allocation_id)
    assert await host_pool_store.compute_resources.get_allocation(allocation_id) == before
    assert await hosts.get_host(host="removed") is not None


async def test_a_cold_group_does_not_keep_a_released_servers_records(
    host_pool_db, host_pool_store, hosts
):
    """It waits in its checkpoint for whichever host claims it, not for this machine."""
    allocation_id, _, _ = await terminal_allocation(host_pool_store, hosts)
    await seed(host_pool_db, host_pool_store, "cold-removed", state="stopped", host="removed")
    async with host_pool_db.acquire() as conn:
        await conn.execute(
            """INSERT INTO agent_sandbox_checkpoints
               (id, sandbox_id, generation, host, container_id, base_image, runtime_id,
                object_key, sha256, size_bytes, new_layer_bytes, layer_count,
                format_version, captured_at, start_seq)
               VALUES ($1, 'cold-removed', 1, 'removed', 'container-cold-removed', $2,
                       'claude-code', 'cloud-agent/sandbox/v2/cold.oci.tar', $3,
                       4096, 2048, 3, 1, NOW(), 0)""",
            "c" * 32,
            "ghcr.io/example/cloud-agent-sandbox@sha256:" + "a" * 64,
            "e" * 64,
        )
        await conn.execute(
            "UPDATE agent_sandboxes SET state = 'cold', restore_checkpoint_id = $1 "
            "WHERE id = 'cold-removed'",
            "c" * 32,
        )

    await remove_current(host_pool_store, allocation_id)

    assert await host_pool_store.compute_resources.get_allocation(allocation_id) is None
    assert await hosts.get_host(host="removed") is None
    async with host_pool_db.acquire() as conn:
        group = await conn.fetchrow(
            "SELECT state, host, restore_checkpoint_id FROM agent_sandboxes "
            "WHERE id = 'cold-removed'"
        )
    assert dict(group) == {"state": "cold", "host": "removed", "restore_checkpoint_id": "c" * 32}


async def test_a_lost_group_does_not_keep_a_released_servers_records(
    host_pool_db, host_pool_store, hosts
):
    """It lost its only copy with the machine, and no turn on it is claimed again."""
    allocation_id, _, _ = await terminal_allocation(host_pool_store, hosts)
    await seed(host_pool_db, host_pool_store, "lost-removed", state="lost", host="removed")

    await remove_current(host_pool_store, allocation_id)

    assert await host_pool_store.compute_resources.get_allocation(allocation_id) is None
    assert await hosts.get_host(host="removed") is None
    async with host_pool_db.acquire() as conn:
        group = await conn.fetchrow(
            "SELECT state, host FROM agent_sandboxes WHERE id = 'lost-removed'"
        )
    assert dict(group) == {"state": "lost", "host": "removed"}


async def test_a_lost_group_keeps_a_machine_the_provider_has_not_confirmed_gone(
    host_pool_db, host_pool_store, hosts
):
    """An attached machine is only disabled: its host could still observe the container."""
    allocation_id, _, _ = await resource(host_pool_store, hosts)
    async with host_pool_db.acquire() as conn:
        await conn.execute(
            "UPDATE agent_compute_allocations SET release_supported=FALSE WHERE id=$1",
            allocation_id,
        )
    assert await hosts.set_host_status(host="machine", status="disabled") == "ok"
    await seed(host_pool_db, host_pool_store, "lost-attached", state="lost", host="machine")

    with pytest.raises(ValueError, match=r"^retained_groups_present$"):
        await remove_current(host_pool_store, allocation_id)
    assert await hosts.get_host(host="machine") is not None


async def test_removal_requires_current_revision(host_pool_store):
    allocation_id, _ = await pending_allocation(host_pool_store)
    with pytest.raises(ValueError, match=r"^revision_conflict$"):
        await host_pool_store.compute_resources.remove_allocation(
            allocation_id=allocation_id, expected_revision=0
        )
    assert await host_pool_store.compute_resources.get_allocation(allocation_id) is not None
    with pytest.raises(ValueError, match=r"^allocation_not_found$"):
        await host_pool_store.compute_resources.remove_allocation(
            allocation_id="missing", expected_revision=1
        )


@pytest.mark.parametrize("target", ["source", "candidate"])
@pytest.mark.parametrize("state", ["pending", "waiting", "blocked"])
async def test_active_rotation_preserves_both_source_and_candidate(
    host_pool_db, host_pool_store, hosts, target, state
):
    source_id, candidate_id, rotation, acquisition = await rotation_pair(
        host_pool_db, host_pool_store, hosts, rotation_state=state
    )
    allocation_id = source_id if target == "source" else candidate_id
    with pytest.raises(ValueError, match=r"^rotation_in_progress$"):
        await remove_current(host_pool_store, allocation_id)
    assert await host_pool_store.compute_resources.get_allocation(source_id) is not None
    assert await host_pool_store.compute_resources.get_allocation(candidate_id) is not None
    assert await host_pool_store.compute_resources.get_operation(rotation["id"]) is not None
    assert await host_pool_store.compute_resources.get_operation(acquisition["id"]) is not None


async def test_rotation_attempt_history_keeps_a_candidate_recoverable(
    host_pool_db, host_pool_store, hosts
):
    _, candidate_id, rotation, _ = await rotation_pair(host_pool_db, host_pool_store, hosts)
    async with host_pool_db.acquire() as conn:
        await conn.execute(
            "UPDATE agent_compute_allocations SET predecessor_id=NULL WHERE id=$1", candidate_id
        )
        await conn.execute(
            "UPDATE agent_compute_operations SET result=$2::jsonb WHERE id=$1",
            rotation["id"],
            json.dumps({"candidate": None, "attempts": [{"candidate": candidate_id}]}),
        )
    with pytest.raises(ValueError, match=r"^rotation_in_progress$"):
        await remove_current(host_pool_store, candidate_id)


async def test_acquisition_parameters_keep_its_parent_rotation_recoverable(
    host_pool_db, host_pool_store, hosts
):
    _, candidate_id, rotation, _ = await rotation_pair(host_pool_db, host_pool_store, hosts)
    async with host_pool_db.acquire() as conn:
        await conn.execute(
            "UPDATE agent_compute_allocations SET predecessor_id=NULL WHERE id=$1", candidate_id
        )
        await conn.execute(
            "UPDATE agent_compute_operations SET result='{}' WHERE id=$1", rotation["id"]
        )
    with pytest.raises(ValueError, match=r"^rotation_in_progress$"):
        await remove_current(host_pool_store, candidate_id)


@pytest.mark.parametrize("target", ["source", "candidate"])
async def test_retryable_failed_rotation_preserves_live_source_and_candidate(
    host_pool_db, host_pool_store, hosts, target
):
    source_id, candidate_id, _, _ = await rotation_pair(
        host_pool_db, host_pool_store, hosts, rotation_state="failed"
    )
    # No observation brings back a terminated resource; the fixture's source is live.
    async with host_pool_db.acquire() as conn:
        await conn.execute(
            "UPDATE agent_compute_allocations SET observed_state='ready' WHERE id=$1", source_id
        )
    allocation_id = source_id if target == "source" else candidate_id
    with pytest.raises(ValueError, match=r"^rotation_in_progress$"):
        await remove_current(host_pool_store, allocation_id)


@pytest.mark.parametrize("kind", ["acquire", "discard"])
async def test_source_remains_until_candidate_work_has_settled(
    host_pool_db, host_pool_store, hosts, kind
):
    source_id, _, _, acquisition = await rotation_pair(
        host_pool_db, host_pool_store, hosts, rotation_state="cancelled"
    )
    async with host_pool_db.acquire() as conn:
        await conn.execute(
            "UPDATE agent_compute_operations SET kind=$2 WHERE id=$1", acquisition["id"], kind
        )
    with pytest.raises(ValueError, match=r"^rotation_in_progress$"):
        await remove_current(host_pool_store, source_id)


async def test_source_remains_while_unbound_live_candidate_still_needs_release(
    host_pool_db, host_pool_store, hosts
):
    source_id, candidate_id, _, acquisition = await rotation_pair(
        host_pool_db, host_pool_store, hosts, rotation_state="cancelled"
    )
    async with host_pool_db.acquire() as conn:
        await conn.execute(
            "UPDATE agent_compute_operations SET state='succeeded',step='prepared' WHERE id=$1",
            acquisition["id"],
        )
    await host_pool_store.compute_resources.observe_allocation(
        allocation_id=candidate_id,
        observation={"external_id": "unbound-live-candidate", "observed_state": "ready"},
    )
    with pytest.raises(ValueError, match=r"^rotation_in_progress$"):
        await remove_current(host_pool_store, source_id)


async def test_claim_and_removal_never_leave_a_worker_for_deleted_allocation(host_pool_store):
    repo = host_pool_store.compute_resources
    for _ in range(6):
        allocation_id, operation = await pending_allocation(host_pool_store)
        removed, claimed = await asyncio.gather(
            remove_current(host_pool_store, allocation_id),
            repo.claim_operation(worker_id="removal-racer"),
            return_exceptions=True,
        )
        if isinstance(removed, Exception):
            assert isinstance(removed, ValueError)
            assert str(removed) == "external_operation_unresolved"
            assert isinstance(claimed, dict) and claimed["id"] == operation["id"]
            assert await repo.get_allocation(allocation_id) is not None
            assert await repo.finish_operation(
                operation_id=claimed["id"],
                generation=claimed["generation"],
                worker_id="removal-racer",
                state="failed",
                step="pending",
                result={"external_pending": False},
            )
            await remove_current(host_pool_store, allocation_id)
        else:
            assert removed is None and claimed is None
            assert await repo.get_allocation(allocation_id) is None


async def test_consumed_enrollment_token_cannot_resurrect_removed_host(host_pool_store, hosts):
    allocation_id, _, _ = await terminal_allocation(host_pool_store, hosts)
    token_hash = "removed-registration-token"
    await hosts.issue_enroll_token(token_hash=token_hash, host="removed", ttl_seconds=3600)
    assert await hosts.consume_enroll_token(token_hash=token_hash, host="removed")

    await remove_current(host_pool_store, allocation_id)

    with pytest.raises(ValueError, match=r"^enrollment_token_removed$"):
        await hosts.register_host(
            host="removed", credential_hash="late-credential", enrollment_token_hash=token_hash
        )
    assert await hosts.get_host(host="removed") is None

"""Move a Host to a replacement node with the real worker, store and enrollment."""

from __future__ import annotations

import json
from datetime import UTC, datetime, timedelta

import pytest
from tests.support.audit import BY_ADMIN
from tests.support.compute_rotation import (
    HOST_KEY,
    deployment_profile as _profile,
    ready_slot,
    rig,
    rotation_of,
    run_all,
    successor_of,
)

from cloud_agent.domain.compute import ComputeRefusal
from cloud_agent.domain.compute_values import RenewalPolicy
from cloud_agent.domain.host_pool import hash_secret
from cloud_agent.ports.external.compute_provider import (
    ProviderError,
    ProviderReceipt,
)
from cloud_agent.schemas.compute import RotateComputeRequest, UpdateComputePolicy
from cloud_agent.storage._sql.compute_admission import host_compute_admission

pytestmark = [pytest.mark.dbtest, pytest.mark.asyncio]


async def test_host_moves_to_a_staged_replacement_and_the_old_node_is_released(
    host_pool_db, host_pool_store, hosts, monkeypatch
):
    r = await rig(host_pool_store, hosts, monkeypatch)
    source, host = await ready_slot(r, host_pool_db)
    source_node = source["nodes"][0]["id"]

    queued = await r.commands.rotate(
        r.allocation_id,
        RotateComputeRequest(request_id="move-now", expected_revision=source["revision"]),
        actor="admin",
    )
    assert queued["kind"] == "rotate"
    await run_all(r, host_pool_db)

    rotation = await rotation_of(r, r.allocation_id)
    assert rotation["state"] == "succeeded", rotation
    [replacement] = await successor_of(host_pool_db, r.allocation_id)
    assert replacement["slot_host"] == host
    assert replacement["slot_namespace"] == "ca-" + source_node.replace("-", "").lower()
    target = await r.repo.get_allocation(replacement["id"])
    # The Host's name now belongs to the replacement node, enrolled again there.
    host_row = await hosts.get_host(host=host)
    assert host_row["enrolled"] and host_row["status"] == "online"
    assert [h["host"] for h in target["hosts"]] == [host]
    async with host_pool_db.acquire() as conn:
        holds = await conn.fetch("SELECT * FROM agent_host_admission_holds WHERE host=$1", host)
        new_groups, claims = await host_compute_admission(conn, host)
    assert not [hold for hold in holds if hold["purpose"] == "rotation"]
    assert claims and new_groups
    # Order of effects: stage and copy while the old node serves, stop, final
    # copy, start on the new node, and only then clear the old node.
    assert r.nodes.calls == [
        ("deploy", "first-node"),
        ("stage", "t1-node"),
        ("transfer-first", "first-node->t1-node"),
        ("inventory", "first-node"),
        ("stop", "first-node"),
        ("transfer-final", "first-node->t1-node"),
        ("deploy", "t1-node"),
        ("revoke", "first-node->t1-node"),
        ("wipe", "first-node"),
        ("quiesce", "first-node"),
        ("inventory", "first-node"),
    ]
    old = await r.repo.get_allocation(r.allocation_id)
    assert old["release_committed_at"] is not None and old["observed_state"] == "terminated"
    assert r.cloud.released == [old["external_id"]]
    assert target["release_committed_at"] is None


async def test_a_move_after_an_observation_reaches_each_node_by_its_pinned_key(
    host_pool_db, host_pool_store, hosts, monkeypatch
):
    """Observations never carry the key a node registered, so they must not drop it."""
    r = await rig(host_pool_store, hosts, monkeypatch)
    source, _ = await ready_slot(r, host_pool_db)
    unpinned = []

    def check(effect, *nodes):
        for node in nodes:
            if not (node.connection and node.connection.host_key == HOST_KEY):
                unpinned.append((effect, node.display_name))

    for effect in ("deploy", "readiness", "quiesce", "inventory", "stage", "stop", "wipe"):

        async def checked(node, *args, _effect=effect, _original=getattr(r.nodes, effect), **kw):
            check(_effect, node)
            return await _original(node, *args, **kw)

        monkeypatch.setattr(r.nodes, effect, checked)
    original_transfer = r.nodes.transfer

    async def transfer(source_node, target_node, *args, **kwargs):
        check("transfer", source_node, target_node)
        return await original_transfer(source_node, target_node, *args, **kwargs)

    monkeypatch.setattr(r.nodes, "transfer", transfer)
    # The scheduler observes every server periodically; observe the source once.
    await r.commands.queue_inspection(source, request_key="observe-source")
    await run_all(r, host_pool_db)
    source = await r.repo.get_allocation(r.allocation_id)
    await r.commands.rotate(
        r.allocation_id,
        RotateComputeRequest(request_id="move-now", expected_revision=source["revision"]),
        actor="admin",
    )
    await run_all(r, host_pool_db)
    rotation = await rotation_of(r, r.allocation_id)
    assert rotation["state"] == "succeeded", rotation
    assert unpinned == []
    assert ("inventory", "first-node") in r.nodes.calls


async def test_autoscaling_ownership_blocks_rotation_even_with_a_compatible_spare(
    host_pool_db, host_pool_store, hosts, monkeypatch
):
    r = await rig(host_pool_store, hosts, monkeypatch)
    source, _ = await ready_slot(r, host_pool_db)
    async with host_pool_db.acquire() as conn:
        await conn.execute(
            """INSERT INTO agent_cloudlab_autoscaling_members
               (allocation_id,deployment_profile,state) VALUES ($1,'slot-a','active')""",
            r.allocation_id,
        )
        await conn.execute(
            """INSERT INTO agent_cloudlab_autoscaling_profile_reservations
               (deployment_profile,profile_snapshot,allocation_id)
               VALUES ('slot-a',$1::jsonb,$2)""",
            json.dumps(_profile("slot-a").model_dump(mode="json")),
            r.allocation_id,
        )

    source = await r.repo.get_allocation(r.allocation_id)
    assert source["autoscaling_owned"] is True
    spare = await r.worker.reconciler.rotation._free_profile(exclude=source["deployment_profile"])
    assert spare is not None and spare.id == "slot-b"

    with pytest.raises(ComputeRefusal) as refused:
        await r.commands.update_policy(
            r.allocation_id,
            UpdateComputePolicy(expected_revision=source["revision"], policy=RenewalPolicy()),
            **BY_ADMIN,
        )
    assert refused.value.code == "autoscaling_managed"

    with pytest.raises(ComputeRefusal) as refused:
        await r.commands.rotate(
            r.allocation_id,
            RotateComputeRequest(request_id="owned-move", expected_revision=source["revision"]),
            actor="admin",
        )
    assert refused.value.code == "autoscaling_managed"
    assert not await r.repo.list_operations(allocation_id=r.allocation_id, kinds=["rotate"])

    parameters = {"allocation_id": r.allocation_id, "trigger": "manual"}
    await r.repo.create_operation(
        request_id="legacy-owned-move",
        fingerprint="legacy-owned-move",
        kind="rotate",
        allocation_id=r.allocation_id,
        parameters=parameters,
        requested_by="admin",
    )
    await run_all(r, host_pool_db)

    rotation = await rotation_of(r, r.allocation_id)
    assert rotation["state"] == "blocked"
    assert rotation["result"]["blocked_reasons"][0]["code"] == "autoscaling_managed"
    assert await successor_of(host_pool_db, r.allocation_id) == []
    assert r.cloud.created == ["first"]


@pytest.mark.parametrize("raced", [False, True])
async def test_a_move_passes_over_a_setup_reserved_for_autoscaling(
    host_pool_db, host_pool_store, hosts, monkeypatch, raced
):
    """The store refuses a reserved setup, so every retry of the move was blocked."""
    r = await rig(host_pool_store, hosts, monkeypatch)
    source, _ = await ready_slot(r, host_pool_db)
    r.commands.deployment_profiles.return_value = {
        name: _profile(name) for name in ("slot-a", "slot-b", "slot-c")
    }
    async with host_pool_db.acquire() as conn:
        await conn.execute(
            """INSERT INTO agent_cloudlab_autoscaling_profile_reservations
               (deployment_profile,profile_snapshot) VALUES ('slot-b',$1::jsonb)""",
            json.dumps(_profile("slot-b").model_dump(mode="json")),
        )
    if raced:
        # Reserved only after the move read the reservations.
        read = r.repo.list_reserved_deployment_profiles
        answers = [[]]

        async def list_reserved():
            return answers.pop() if answers else await read()

        monkeypatch.setattr(r.repo, "list_reserved_deployment_profiles", list_reserved)
    await r.commands.rotate(
        r.allocation_id,
        RotateComputeRequest(request_id="move-now", expected_revision=source["revision"]),
        actor="admin",
    )
    await run_all(r, host_pool_db)

    rotation = await rotation_of(r, r.allocation_id)
    assert rotation["state"] == "succeeded", rotation
    [replacement] = await successor_of(host_pool_db, r.allocation_id)
    target = await r.repo.get_allocation(replacement["id"])
    assert target["deployment_profile"]["id"] == "slot-c"


async def test_failed_node_type_is_released_and_the_next_type_takes_over(
    host_pool_db, host_pool_store, hosts, monkeypatch
):
    r = await rig(host_pool_store, hosts, monkeypatch)
    source, host = await ready_slot(r, host_pool_db)
    r.cloud.failing_types = {"t1"}
    await r.commands.rotate(
        r.allocation_id,
        RotateComputeRequest(request_id="move-now", expected_revision=source["revision"]),
        actor="admin",
    )
    await run_all(r, host_pool_db)

    rotation = await rotation_of(r, r.allocation_id)
    assert rotation["state"] == "succeeded", rotation
    [attempt] = rotation["result"]["attempts"]
    assert attempt["node_type"] == "t1" and attempt["class"] == "no_capacity"
    failed, replacement = await successor_of(host_pool_db, r.allocation_id)
    assert failed["release_committed_at"] is not None
    assert failed["observed_state"] == "terminated"
    # Its acquisition's DELETE proved the end: the release neither read nor deleted it again.
    [discard] = await r.repo.list_operations(allocation_id=failed["id"], kinds=["discard"])
    assert discard["state"] == "succeeded", discard
    assert discard["result"]["release_evidence"]["source"] == "delete_acknowledged"
    assert r.cloud.released == [failed["external_id"], source["external_id"]]
    assert r.cloud.created == ["first", "t1", "t2"]
    target = await r.repo.get_allocation(replacement["id"])
    assert [h["host"] for h in target["hosts"]] == [host]


async def test_a_replacement_known_only_to_its_acquisition_is_still_released(
    host_pool_db, host_pool_store, hosts, monkeypatch
):
    """The provider answered its create, then could not show the experiment."""
    r = await rig(host_pool_store, hosts, monkeypatch)
    source, host = await ready_slot(r, host_pool_db)
    acquire, inspect = r.cloud.acquire, r.cloud.inspect
    unobserved: list[str] = []
    missed: list[str] = []

    async def acquire_without_observation(request, intent):
        receipt = await acquire(request, intent)
        if request.config["bindings"]["phystype"] != "t1":
            return receipt
        unobserved.append(receipt.resource.external_id)
        return ProviderReceipt(outcome="pending", resource=receipt.resource)

    async def inspect_after_one_miss(ref):
        if ref.external_id in unobserved and ref.external_id not in missed:
            missed.append(ref.external_id)
            raise ProviderError("resource_visibility_unknown", "not visible yet")
        return await inspect(ref)

    monkeypatch.setattr(r.cloud, "acquire", acquire_without_observation)
    monkeypatch.setattr(r.cloud, "inspect", inspect_after_one_miss)
    await r.commands.rotate(
        r.allocation_id,
        RotateComputeRequest(request_id="move-now", expected_revision=source["revision"]),
        actor="admin",
    )
    await run_all(r, host_pool_db)

    rotation = await rotation_of(r, r.allocation_id)
    assert rotation["state"] == "succeeded", rotation
    assert r.cloud.created == ["first", "t1", "t2"]
    assert unobserved[0] in r.cloud.released
    abandoned, replacement = await successor_of(host_pool_db, r.allocation_id)
    assert (abandoned["external_id"], abandoned["observed_state"]) == (unobserved[0], "terminated")
    target = await r.repo.get_allocation(replacement["id"])
    assert [h["host"] for h in target["hosts"]] == [host]


async def test_a_failed_switch_rolls_back_to_the_original_node_first(
    host_pool_db, host_pool_store, hosts, monkeypatch
):
    r = await rig(host_pool_store, hosts, monkeypatch)
    source, host = await ready_slot(r, host_pool_db)
    r.nodes.fail_final_copy = True
    await r.commands.rotate(
        r.allocation_id,
        RotateComputeRequest(request_id="move-now", expected_revision=source["revision"]),
        actor="admin",
    )
    await run_all(r, host_pool_db)

    rotation = await rotation_of(r, r.allocation_id)
    assert rotation["state"] == "succeeded", rotation
    [attempt] = rotation["result"]["attempts"]
    assert attempt == {**attempt, "node_type": "t1", "class": "switch_failed"}
    calls = r.nodes.calls
    # The original node restarted with its own credential before anything else.
    rollback = calls.index(("deploy", "first-node"), 1)
    assert calls[rollback - 1] == ("transfer-final", "first-node->t1-node")
    assert calls[rollback + 1 :].count(("stage", "t2-node")) == 1
    failed, replacement = await successor_of(host_pool_db, r.allocation_id)
    assert failed["release_committed_at"] is not None
    target = await r.repo.get_allocation(replacement["id"])
    assert [h["host"] for h in target["hosts"]] == [host]


async def test_only_one_move_of_a_host_runs_at_a_time(
    host_pool_db, host_pool_store, hosts, monkeypatch
):
    r = await rig(host_pool_store, hosts, monkeypatch)
    source, _ = await ready_slot(r, host_pool_db)
    await r.commands.rotate(
        r.allocation_id,
        RotateComputeRequest(request_id="first", expected_revision=source["revision"]),
        actor="admin",
    )
    from cloud_agent.domain.compute import ComputeRefusal

    with pytest.raises(ComputeRefusal) as refused:
        await r.commands.rotate(
            r.allocation_id,
            RotateComputeRequest(request_id="second", expected_revision=source["revision"]),
            actor="admin",
        )
    assert refused.value.code == "rotation_in_progress"


async def test_a_failed_start_hands_the_name_back_and_enrolls_the_original_again(
    host_pool_db, host_pool_store, hosts, monkeypatch
):
    r = await rig(host_pool_store, hosts, monkeypatch)
    source, host = await ready_slot(r, host_pool_db)
    r.nodes.fail_start_on = {"t1-node"}
    await r.commands.rotate(
        r.allocation_id,
        RotateComputeRequest(request_id="move-now", expected_revision=source["revision"]),
        actor="admin",
    )
    await run_all(r, host_pool_db)

    rotation = await rotation_of(r, r.allocation_id)
    assert rotation["state"] == "succeeded", rotation
    [attempt] = rotation["result"]["attempts"]
    assert (attempt["node_type"], attempt["class"]) == ("t1", "takeover_failed")
    calls = r.nodes.calls
    failed_start = calls.index(("deploy", "t1-node"))
    # The replacement is stopped and the original enrolls again with a fresh
    # token, because the replacement may already have taken the credential.
    assert calls[failed_start + 1 : failed_start + 3] == [
        ("stop", "t1-node"),
        ("deploy-reenroll", "first-node"),
    ]
    failed, replacement = await successor_of(host_pool_db, r.allocation_id)
    assert failed["release_committed_at"] is not None
    target = await r.repo.get_allocation(replacement["id"])
    assert [h["host"] for h in target["hosts"]] == [host]


@pytest.mark.parametrize(
    ("failing", "state"), [(set(), "succeeded"), ({"t1-node", "t2-node"}, "blocked")]
)
async def test_the_end_of_a_move_ends_the_enrollment_tokens_it_issued(
    host_pool_db, host_pool_store, hosts, monkeypatch, failing, state
):
    r = await rig(host_pool_store, hosts, monkeypatch)
    source, host = await ready_slot(r, host_pool_db)
    r.nodes.fail_start_on = set(failing)
    deploy = r.nodes.deploy
    issued = []

    async def leave_the_token_unspent(node, profile, intent, token, **kwargs):
        issued.append(hash_secret(token.get_secret_value()))
        return await deploy(node, profile, intent, token, **kwargs)

    monkeypatch.setattr(r.nodes, "deploy", leave_the_token_unspent)
    await r.commands.rotate(
        r.allocation_id,
        RotateComputeRequest(request_id="move-now", expected_revision=source["revision"]),
        actor="admin",
    )
    await run_all(r, host_pool_db)

    assert (await rotation_of(r, r.allocation_id))["state"] == state
    # On its new node, or back on its original one after each failed start.
    assert len(issued) == (4 if failing else 1)
    for token in issued:
        assert not await hosts.consume_enroll_token(token_hash=token, host=host)
    # An administrator can still enroll the Host again.
    await hosts.issue_enroll_token(token_hash="new", host=host, ttl_seconds=60)
    assert await hosts.consume_enroll_token(token_hash="new", host=host)


async def test_running_turns_delay_the_switch_until_they_finish(
    host_pool_db, host_pool_store, hosts, monkeypatch
):
    r = await rig(host_pool_store, hosts, monkeypatch)
    source, _ = await ready_slot(r, host_pool_db)
    running = [2, 1, 1, 0, 0]
    seen = []

    async def running_attempts(*, host):
        seen.append(running[0] if len(running) == 1 else running.pop(0))
        return seen[-1]

    monkeypatch.setattr(r.repo, "running_attempts", running_attempts)
    await r.commands.rotate(
        r.allocation_id,
        RotateComputeRequest(request_id="move-now", expected_revision=source["revision"]),
        actor="admin",
    )
    stopped_while_busy = []
    original_stop = r.nodes.stop

    async def stop(node, profile, intent):
        stopped_while_busy.append(seen[-1])
        await original_stop(node, profile, intent)

    r.nodes.stop = stop
    await run_all(r, host_pool_db)
    rotation = await rotation_of(r, r.allocation_id)
    assert rotation["state"] == "succeeded", rotation
    assert stopped_while_busy == [0]
    assert seen[:3] == [2, 1, 1]


async def test_a_busy_host_is_paused_at_the_deadline_and_then_drained(
    host_pool_db, host_pool_store, hosts, monkeypatch
):
    r = await rig(host_pool_store, hosts, monkeypatch)
    source, _ = await ready_slot(r, host_pool_db)
    # Two hours left: a whole turn, the switch and a margin no longer fit, so
    # claims pause at once while the running turn finishes.
    r.cloud.experiments[source["external_id"]] = r.cloud.experiments[
        source["external_id"]
    ].model_copy(update={"expires_at": datetime.now(UTC) + timedelta(hours=1, minutes=30)})
    async with host_pool_db.acquire() as conn:
        await conn.execute(
            "UPDATE agent_compute_allocations SET expires_at=NOW()+interval '90 minutes' WHERE id=$1",
            r.allocation_id,
        )
    running = [1, 1, 1, 0]
    held_while_running = []

    async def running_attempts(*, host):
        value = running.pop(0) if len(running) > 1 else running[0]
        if value:
            async with host_pool_db.acquire() as conn:
                held_while_running.append(
                    await conn.fetchval(
                        "SELECT count(*) FROM agent_host_admission_holds WHERE host=$1 AND purpose='rotation'",
                        host,
                    )
                )
        return value

    monkeypatch.setattr(r.repo, "running_attempts", running_attempts)
    await r.commands.rotate(
        r.allocation_id,
        RotateComputeRequest(request_id="move-now", expected_revision=source["revision"]),
        actor="admin",
    )
    await run_all(r, host_pool_db)
    rotation = await rotation_of(r, r.allocation_id)
    assert rotation["state"] == "succeeded", rotation
    # The deadline pauses claims before even preparing the replacement, so
    # all checks of running turns see the pause in place.
    assert held_while_running and set(held_while_running) == {1}
    assert "compute_rotation_lead_time_short" in rotation["result"]["alerts"]


async def test_store_guards_the_host_name_and_the_candidate_release(
    host_pool_db, host_pool_store, hosts, monkeypatch
):
    r = await rig(host_pool_store, hosts, monkeypatch)
    source, host = await ready_slot(r, host_pool_db)
    await r.commands.rotate(
        r.allocation_id,
        RotateComputeRequest(request_id="move-now", expected_revision=source["revision"]),
        actor="admin",
    )
    # Run until the replacement is staged and the old node is about to stop.
    original_stop = r.nodes.stop

    async def refuse_stop(node, profile, intent):
        raise AssertionError("stop is not reached in this test")

    r.nodes.stop = refuse_stop
    for _ in range(10):
        claimed = await r.repo.claim_operation(worker_id="rotation-test")
        if claimed is None:
            async with host_pool_db.acquire() as conn:
                await conn.execute(
                    "UPDATE agent_compute_operations SET next_attempt_at=NOW() WHERE state='waiting'"
                )
            continue
        if claimed["kind"] == "rotate" and claimed["step"] in {"draining", "waiting_for_idle"}:
            break
        if claimed["kind"] == "rotate" and claimed["result"].get("candidate"):
            candidate = await r.repo.get_allocation(claimed["result"]["candidate"]["id"])
            if candidate["observed_state"] == "ready" and candidate["nodes"]:
                break
        await r.worker.execute_claimed(claimed)
    r.nodes.stop = original_stop
    rotation = await rotation_of(r, r.allocation_id)
    [replacement] = await successor_of(host_pool_db, r.allocation_id)
    target = await r.repo.get_allocation(replacement["id"])
    fence = {
        "operation_id": claimed["id"],
        "generation": claimed["generation"],
        "worker_id": "rotation-test",
    }

    # Only the rotation's own successor may take the name; nobody else's node.
    async with host_pool_db.acquire() as conn:
        await conn.execute(
            """INSERT INTO agent_compute_allocations (id,name,provider_id,mode)
            VALUES ('stranger','stranger','cloudlab','provision')"""
        )
        await conn.execute(
            """INSERT INTO agent_compute_nodes (id,allocation_id,provider_node_id,instance_identity,name)
            VALUES ('stranger-node','stranger','node0','stranger:node0','stranger')"""
        )
    with pytest.raises(ValueError, match="host_identity_conflict"):
        await r.repo.rebind_slot_host(
            host=host,
            from_node_id=source["nodes"][0]["id"],
            to_node_id="stranger-node",
            **fence,
        )
    # Hand it over, then the candidate can no longer be released without guards.
    await r.repo.rebind_slot_host(
        host=host,
        from_node_id=source["nodes"][0]["id"],
        to_node_id=target["nodes"][0]["id"],
        **fence,
    )
    discard = await r.repo.create_operation(
        request_id="discard-check",
        fingerprint="discard-check",
        kind="discard",
        allocation_id=replacement["id"],
        parameters={},
        requested_by="test",
    )
    async with host_pool_db.acquire() as conn:
        await conn.execute(
            "UPDATE agent_compute_operations SET state='running',worker_id='w',generation=7,lease_expires_at=NOW()+interval '1 minute' WHERE id=$1",
            discard["id"],
        )
    with pytest.raises(ValueError, match="candidate_bound"):
        await r.repo.commit_candidate_release(
            allocation_id=replacement["id"], operation_id=discard["id"], generation=7, worker_id="w"
        )
    # The operation's own allocation is fenced; an original node is no candidate.
    own = await r.repo.create_operation(
        request_id="discard-original",
        fingerprint="discard-original",
        kind="discard",
        allocation_id=r.allocation_id,
        parameters={},
        requested_by="test",
    )
    async with host_pool_db.acquire() as conn:
        await conn.execute(
            "UPDATE agent_compute_operations SET state='running',worker_id='w',generation=7,lease_expires_at=NOW()+interval '1 minute' WHERE id=$1",
            own["id"],
        )
    with pytest.raises(ValueError, match="operation_lease_lost"):
        await r.repo.commit_candidate_release(
            allocation_id=r.allocation_id, operation_id=discard["id"], generation=7, worker_id="w"
        )
    with pytest.raises(ValueError, match="not_a_candidate"):
        await r.repo.commit_candidate_release(
            allocation_id=r.allocation_id, operation_id=own["id"], generation=7, worker_id="w"
        )
    # Hand the name back (the rollback direction) so cancelling is possible.
    await r.repo.rebind_slot_host(
        host=host,
        from_node_id=target["nodes"][0]["id"],
        to_node_id=source["nodes"][0]["id"],
        **fence,
    )
    await r.repo.finish_operation(
        **fence, state="waiting", step="draining", message="", retry_after_seconds=60
    )
    # A candidate with work in flight cannot be abandoned safely.
    with pytest.raises(ValueError, match="operation_in_flight"):
        await r.repo.cancel_operation(rotation["id"])
    async with host_pool_db.acquire() as conn:
        await conn.execute(
            "UPDATE agent_compute_operations SET state='cancelled' WHERE request_id LIKE 'discard-%'"
        )
    cancelled = await r.repo.cancel_operation(rotation["id"])
    assert cancelled["state"] == "cancelled"
    async with host_pool_db.acquire() as conn:
        holds = await conn.fetchval(
            "SELECT count(*) FROM agent_host_admission_holds WHERE purpose='rotation'"
        )
        queued = await conn.fetchval(
            "SELECT count(*) FROM agent_compute_operations WHERE kind='discard' AND allocation_id=$1 AND request_id=$2",
            replacement["id"],
            "discard:" + replacement["id"],
        )
    assert holds == 0 and queued == 1


async def test_a_move_cannot_be_cancelled_once_the_old_node_stopped(
    host_pool_db, host_pool_store, hosts, monkeypatch
):
    r = await rig(host_pool_store, hosts, monkeypatch)
    source, _ = await ready_slot(r, host_pool_db)
    await r.commands.rotate(
        r.allocation_id,
        RotateComputeRequest(request_id="move-now", expected_revision=source["revision"]),
        actor="admin",
    )
    rotation = await rotation_of(r, r.allocation_id)
    async with host_pool_db.acquire() as conn:
        await conn.execute(
            """UPDATE agent_compute_operations SET state='waiting',
               result=result || '{"source_stopped": true}'::jsonb WHERE id=$1""",
            rotation["id"],
        )
    with pytest.raises(ValueError, match="rotation_switching"):
        await r.repo.cancel_operation(rotation["id"])

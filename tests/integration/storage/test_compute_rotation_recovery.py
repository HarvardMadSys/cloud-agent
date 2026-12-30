"""Crash and retry the Host move at real database and remote-effect boundaries."""

from __future__ import annotations

import asyncio
from datetime import UTC, datetime, timedelta

import asyncpg
import pytest
from tests.support.compute_rotation import ready_slot, rig, rotation_of, run_all, successor_of
from tests.support.storage import partial_storage

from cloud_agent.application.compute import compute_rotation, compute_steps
from cloud_agent.application.compute.compute_reconcile import ComputeReconciler
from cloud_agent.ports.errors import ConflictCode, StorageConflict
from cloud_agent.ports.external.compute_provider import ProviderError
from cloud_agent.schemas.compute import RotateComputeRequest
from cloud_agent.storage._sql.compute_admission import host_compute_admission
from cloud_agent.workers.compute_resources import ComputeResourceWorker

pytestmark = [pytest.mark.dbtest, pytest.mark.asyncio]


async def queue_move(r, source):
    return await r.commands.rotate(
        r.allocation_id,
        RotateComputeRequest(request_id="move-now", expected_revision=source["revision"]),
        actor="admin",
    )


async def restart_after_crash(r, db):
    """Lose one process, expire its lease, then recover in a fresh reconciler."""
    for _ in range(40):
        operation = await r.repo.claim_operation(worker_id="before-restart")
        if operation is None:
            async with db.acquire() as conn:
                await conn.execute(
                    "UPDATE agent_compute_operations SET next_attempt_at=NOW() WHERE state='waiting'"
                )
            continue
        try:
            await r.worker.reconciler.execute(operation)
        except asyncio.CancelledError:
            break
    else:
        raise AssertionError("the injected crash was never reached")
    async with db.acquire() as conn:
        await conn.execute(
            "UPDATE agent_compute_operations SET lease_expires_at=NOW()-interval '1 second' "
            "WHERE state='running'"
        )
    r.worker = ComputeResourceWorker(
        ComputeReconciler(
            commands=r.commands,
            store=partial_storage(compute_resources=r.repo, host_pool=r.hosts),
            bootstrap=r.nodes,
        ),
        autoscaler=r.worker.autoscaler,
    )
    await run_all(r, db)


async def test_recover_candidate_created_before_its_acknowledgement(
    host_pool_db, host_pool_store, hosts, monkeypatch
):
    r = await rig(host_pool_store, hosts, monkeypatch)
    source, host = await ready_slot(r, host_pool_db)
    original = r.repo.create_rotation_candidate
    crashed = False

    async def create(**kwargs):
        nonlocal crashed
        result = await original(**kwargs)
        if not crashed:
            crashed = True
            raise asyncio.CancelledError
        return result

    monkeypatch.setattr(r.repo, "create_rotation_candidate", create)
    await queue_move(r, source)
    await restart_after_crash(r, host_pool_db)
    rotation = await rotation_of(r, r.allocation_id)
    assert rotation["state"] == "succeeded", rotation
    assert len(await successor_of(host_pool_db, r.allocation_id)) == 1
    assert r.cloud.created == ["first", "t1"]
    assert (await hosts.get_host(host=host))["status"] == "online"


async def test_partial_stop_is_restarted_before_discarding_the_candidate(
    host_pool_db, host_pool_store, hosts, monkeypatch
):
    r = await rig(host_pool_store, hosts, monkeypatch)
    source, _ = await ready_slot(r, host_pool_db)
    original = r.nodes.stop
    failed = False

    async def stop(node, profile, intent):
        nonlocal failed
        await original(node, profile, intent)
        if node.display_name == "first-node" and not failed:
            failed = True
            raise ProviderError("host_stop_failed", "The stop lost its connection", retryable=True)

    monkeypatch.setattr(r.nodes, "stop", stop)
    await queue_move(r, source)
    await run_all(r, host_pool_db)
    rotation = await rotation_of(r, r.allocation_id)
    assert rotation["state"] == "succeeded", rotation
    calls = r.nodes.calls
    first_stop = calls.index(("stop", "first-node"))
    assert calls[first_stop + 1] == ("deploy", "first-node")


async def test_restart_during_rollback_retries_starting_the_original_node(
    host_pool_db, host_pool_store, hosts, monkeypatch
):
    r = await rig(host_pool_store, hosts, monkeypatch)
    source, _ = await ready_slot(r, host_pool_db)
    r.nodes.fail_final_copy = True
    original = r.nodes.deploy
    crashed = False

    async def deploy(node, *args, **kwargs):
        nonlocal crashed
        if node.display_name == "first-node" and not crashed:
            crashed = True
            raise asyncio.CancelledError
        return await original(node, *args, **kwargs)

    monkeypatch.setattr(r.nodes, "deploy", deploy)
    await queue_move(r, source)
    await restart_after_crash(r, host_pool_db)
    rotation = await rotation_of(r, r.allocation_id)
    assert rotation["state"] == "succeeded", rotation
    assert r.nodes.calls.count(("deploy", "first-node")) == 2


@pytest.mark.parametrize(
    "took", [timedelta(0), timedelta(minutes=14)], ids=["at-once", "after-waiting-for-a-stop"]
)
async def test_a_lost_connection_restarting_the_original_node_is_retried(
    host_pool_db, host_pool_store, hosts, monkeypatch, took
):
    r = await rig(host_pool_store, hosts, monkeypatch)
    source, _ = await ready_slot(r, host_pool_db)
    r.nodes.fail_final_copy = True
    original = r.nodes.deploy
    failed = False

    real_now = compute_rotation._now
    # The clock jumps to the right time once the connection breaks.
    monkeypatch.setattr(compute_rotation, "_now", lambda: real_now() - took)

    async def deploy(node, *args, **kwargs):
        nonlocal failed
        if node.display_name == "first-node" and not failed:
            failed = True
            monkeypatch.setattr(compute_rotation, "_now", real_now)
            raise ProviderError("result_unknown", "The SSH session broke")
        return await original(node, *args, **kwargs)

    monkeypatch.setattr(r.nodes, "deploy", deploy)
    await queue_move(r, source)
    await run_all(r, host_pool_db)
    rotation = await rotation_of(r, r.allocation_id)
    assert failed
    assert rotation["state"] == "succeeded", rotation
    # The first deployment, then the restart that succeeded on its retry.
    assert r.nodes.calls.count(("deploy", "first-node")) == 2


@pytest.mark.parametrize("code", ["remote_step_failed", "ssh_connection_failed"])
async def test_an_original_node_that_cannot_restart_alerts_and_keeps_claims_paused(
    host_pool_db, host_pool_store, hosts, monkeypatch, code
):
    """With the Host down on both nodes, the move stops for an administrator, urgently."""
    r = await rig(host_pool_store, hosts, monkeypatch)
    source, host = await ready_slot(r, host_pool_db)
    r.nodes.fail_final_copy = True
    alerts = []

    async def deliver(event, details):
        alerts.append((event, details["reason"]))

    monkeypatch.setattr(compute_steps, "deliver_event", deliver)
    real_now = compute_rotation._now
    attempts = 0

    async def deploy(node, *args, **kwargs):
        nonlocal attempts
        if node.display_name != "first-node":
            raise AssertionError("only the original node is started in this test")
        attempts += 1
        if attempts == 2:
            # A connection that stays down outlasts the retry window.
            monkeypatch.setattr(
                compute_rotation, "_now", lambda: real_now() + timedelta(minutes=26)
            )
        raise ProviderError(code, "SSH verification or remote deployment step failed")

    monkeypatch.setattr(r.nodes, "deploy", deploy)
    await queue_move(r, source)
    await run_all(r, host_pool_db)
    rotation = await rotation_of(r, r.allocation_id)
    assert rotation["state"] == "blocked", rotation
    assert attempts == (1 if code == "remote_step_failed" else 2)
    assert rotation["result"]["blocked_reasons"][0]["code"] == "rotation_rollback_failed"
    assert ("compute_rotation_failed", "rotation_rollback_failed") in alerts
    async with host_pool_db.acquire() as conn:
        assert await conn.fetchval(
            "SELECT 1 FROM agent_host_admission_holds WHERE host=$1 AND purpose='rotation'", host
        )
    # A retry starts a fresh window and resumes the rollback where it stopped.
    monkeypatch.setattr(compute_rotation, "_now", real_now)
    monkeypatch.setattr(r.nodes, "deploy", type(r.nodes).deploy.__get__(r.nodes))
    await r.repo.retry_operation(rotation["id"])
    await run_all(r, host_pool_db)
    assert (await rotation_of(r, r.allocation_id))["state"] == "succeeded"


def _shifted_clock(monkeypatch):
    """The rotation's clock; the returned function moves it forward."""
    real_now = compute_rotation._now
    offset = timedelta(0)

    def advance(**elapsed):
        nonlocal offset
        offset += timedelta(**elapsed)

    monkeypatch.setattr(compute_rotation, "_now", lambda: real_now() + offset)
    return advance


@pytest.mark.parametrize("slow_step", ["stage", "deploy"])
async def test_a_second_takeover_gets_its_own_time_to_come_online(
    host_pool_db, host_pool_store, hosts, monkeypatch, slow_step
):
    """Neither the first takeover nor a slow start counts against the second one's wait."""
    r = await rig(host_pool_store, hosts, monkeypatch)
    source, _ = await ready_slot(r, host_pool_db)
    r.nodes.fail_start_on = {"t1-node"}
    advance = _shifted_clock(monkeypatch)
    original = getattr(r.nodes, slow_step)

    async def slow(node, *args, **kwargs):
        if node.display_name == "t2-node":
            advance(minutes=30)
        return await original(node, *args, **kwargs)

    monkeypatch.setattr(r.nodes, slow_step, slow)
    polls = []

    async def serving(host, node, *_, since):
        if node.display_name != "t2-node":
            return True
        polls.append(since)
        return len(polls) > 1

    monkeypatch.setattr(r.worker.reconciler.rotation, "_serving", serving)
    await queue_move(r, source)
    await run_all(r, host_pool_db)

    rotation = await rotation_of(r, r.allocation_id)
    assert rotation["state"] == "succeeded", rotation
    assert [attempt["node_type"] for attempt in rotation["result"]["attempts"]] == ["t1"]


async def test_a_retry_restarts_an_original_node_that_never_came_back(
    host_pool_db, host_pool_store, hosts, monkeypatch
):
    r = await rig(host_pool_store, hosts, monkeypatch)
    source, _ = await ready_slot(r, host_pool_db)
    r.nodes.fail_final_copy = True
    advance = _shifted_clock(monkeypatch)

    async def serving(*_, **__):
        if r.nodes.calls.count(("deploy", "first-node")) > 2:
            return True
        advance(minutes=11)
        return False

    monkeypatch.setattr(r.worker.reconciler.rotation, "_serving", serving)
    await queue_move(r, source)
    await run_all(r, host_pool_db)
    rotation = await rotation_of(r, r.allocation_id)
    assert rotation["state"] == "blocked", rotation
    assert r.nodes.calls.count(("deploy", "first-node")) == 2

    await r.repo.retry_operation(rotation["id"])
    await run_all(r, host_pool_db)

    assert (await rotation_of(r, r.allocation_id))["state"] == "succeeded"
    assert r.nodes.calls.count(("deploy", "first-node")) == 3


async def test_a_slow_restart_leaves_the_original_node_time_to_come_back(
    host_pool_db, host_pool_store, hosts, monkeypatch
):
    r = await rig(host_pool_store, hosts, monkeypatch)
    source, _ = await ready_slot(r, host_pool_db)
    r.nodes.fail_final_copy = True
    advance = _shifted_clock(monkeypatch)
    original = r.nodes.deploy

    async def deploy(node, *args, **kwargs):
        if node.display_name == "first-node":
            advance(minutes=11)
        return await original(node, *args, **kwargs)

    monkeypatch.setattr(r.nodes, "deploy", deploy)
    polls = 0

    async def serving(*_, **__):
        nonlocal polls
        polls += 1
        return polls > 1

    monkeypatch.setattr(r.worker.reconciler.rotation, "_serving", serving)
    await queue_move(r, source)
    await run_all(r, host_pool_db)

    rotation = await rotation_of(r, r.allocation_id)
    assert rotation["state"] == "succeeded", rotation


async def test_an_unexpected_failure_before_the_stop_resumes_claims(
    host_pool_db, host_pool_store, hosts, monkeypatch
):
    r = await rig(host_pool_store, hosts, monkeypatch)
    source, host = await ready_slot(r, host_pool_db)
    async with host_pool_db.acquire() as conn:
        await conn.execute(
            "UPDATE agent_compute_allocations SET expires_at=NOW()+interval '90 minutes' WHERE id=$1",
            r.allocation_id,
        )

    def refuse(mode, config):
        raise ProviderError("invalid_configuration", "The replacement request is invalid")

    monkeypatch.setattr(r.cloud, "validate_config", refuse)
    await queue_move(r, source)
    await run_all(r, host_pool_db)
    rotation = await rotation_of(r, r.allocation_id)
    assert rotation["state"] == "blocked", rotation
    assert rotation["result"]["blocked_reasons"][0]["code"] == "invalid_configuration"
    assert rotation["result"]["hold_set"] is False
    async with host_pool_db.acquire() as conn:
        assert not await conn.fetchval(
            "SELECT 1 FROM agent_host_admission_holds WHERE host=$1 AND purpose='rotation'", host
        )
    assert ("stop", "first-node") not in r.nodes.calls


@pytest.mark.parametrize("failing", ["running_attempts", "checkpoint_operation"])
async def test_a_database_error_after_claims_paused_resumes_them_and_alerts(
    host_pool_db, host_pool_store, hosts, monkeypatch, failing
):
    """The pause is stored before the checkpoint that records it, so either may fail."""
    r = await rig(host_pool_store, hosts, monkeypatch)
    source, host = await ready_slot(r, host_pool_db)
    alerts = []

    async def deliver(event, details):
        alerts.append((event, details["reason"]))

    monkeypatch.setattr(compute_steps, "deliver_event", deliver)
    original = getattr(r.repo, failing)
    failed = False

    async def deadlock_once_paused(**kwargs):
        nonlocal failed
        async with host_pool_db.acquire() as conn:
            paused = await conn.fetchval(
                "SELECT 1 FROM agent_host_admission_holds WHERE host=$1 AND purpose='rotation'",
                host,
            )
        if paused and not failed:
            failed = True
            raise asyncpg.DeadlockDetectedError("deadlock detected")
        return await original(**kwargs)

    monkeypatch.setattr(r.repo, failing, deadlock_once_paused)
    await queue_move(r, source)
    await run_all(r, host_pool_db)
    rotation = await rotation_of(r, r.allocation_id)
    assert failed
    assert rotation["state"] == "blocked", rotation
    assert rotation["result"]["blocked_reasons"][0]["code"] == "internal_error"
    assert alerts == [("compute_rotation_blocked", "internal_error")]
    assert ("stop", "first-node") not in r.nodes.calls
    async with host_pool_db.acquire() as conn:
        assert await host_compute_admission(conn, host) == (True, True)
    await r.repo.retry_operation(rotation["id"])
    await run_all(r, host_pool_db)
    assert (await rotation_of(r, r.allocation_id))["state"] == "succeeded"


async def test_the_source_never_stops_with_claims_open_after_an_error_while_blocking(
    host_pool_db, host_pool_store, hosts, monkeypatch
):
    """Resuming claims takes two writes; the run may be cut short between them."""
    r = await rig(host_pool_store, hosts, monkeypatch)
    source, host = await ready_slot(r, host_pool_db)

    async def paused():
        async with host_pool_db.acquire() as conn:
            return bool(
                await conn.fetchval(
                    "SELECT 1 FROM agent_host_admission_holds WHERE host=$1 AND purpose='rotation'",
                    host,
                )
            )

    running, checkpoint = r.repo.running_attempts, r.repo.checkpoint_operation
    failures = []

    async def fail_once_paused(**kwargs):
        if not failures and await paused():
            failures.append("pass")
            raise asyncpg.DeadlockDetectedError("deadlock detected")
        return await running(**kwargs)

    async def fail_while_blocking(**kwargs):
        if failures == ["pass"] and (kwargs.get("result") or {}).get("hold_set") is False:
            failures.append("block")
            raise asyncpg.DeadlockDetectedError("deadlock detected")
        return await checkpoint(**kwargs)

    stop, stopped_while_paused = r.nodes.stop, []

    async def stop_source(node, *args):
        if node.display_name == "first-node":
            stopped_while_paused.append(await paused())
        await stop(node, *args)

    monkeypatch.setattr(r.repo, "running_attempts", fail_once_paused)
    monkeypatch.setattr(r.repo, "checkpoint_operation", fail_while_blocking)
    monkeypatch.setattr(r.nodes, "stop", stop_source)
    await queue_move(r, source)
    await run_all(r, host_pool_db)
    rotation = await rotation_of(r, r.allocation_id)
    assert failures == ["pass", "block"]
    if rotation["state"] != "succeeded":
        await r.repo.retry_operation(rotation["id"])
        await run_all(r, host_pool_db)
    assert (await rotation_of(r, r.allocation_id))["state"] == "succeeded"
    assert stopped_while_paused == [True]


async def test_a_database_error_after_the_stop_alerts_urgently_and_keeps_claims_paused(
    host_pool_db, host_pool_store, hosts, monkeypatch
):
    r = await rig(host_pool_store, hosts, monkeypatch)
    source, host = await ready_slot(r, host_pool_db)
    alerts = []

    async def deliver(event, details):
        alerts.append((event, details["reason"]))

    monkeypatch.setattr(compute_steps, "deliver_event", deliver)
    original = r.repo.rebind_slot_host
    failed = False

    async def rebind(**kwargs):
        nonlocal failed
        if not failed:
            failed = True
            raise asyncpg.DeadlockDetectedError("deadlock detected")
        return await original(**kwargs)

    monkeypatch.setattr(r.repo, "rebind_slot_host", rebind)
    await queue_move(r, source)
    await run_all(r, host_pool_db)
    rotation = await rotation_of(r, r.allocation_id)
    assert rotation["state"] == "blocked", rotation
    assert alerts == [("compute_rotation_failed", "internal_error")]
    async with host_pool_db.acquire() as conn:
        assert await host_compute_admission(conn, host) == (False, False)
    # A retry goes on from the final copy it had already made.
    await r.repo.retry_operation(rotation["id"])
    await run_all(r, host_pool_db)
    assert (await rotation_of(r, r.allocation_id))["state"] == "succeeded"
    assert r.nodes.calls.count(("transfer-final", "first-node->t1-node")) == 1


@pytest.mark.parametrize("failures", [1, 2])
async def test_cancelling_a_move_releases_a_replacement_it_never_recorded(
    host_pool_db, host_pool_store, hosts, monkeypatch, failures
):
    """The replacement is created before the move saves it; a retry recovers it the same way."""
    r = await rig(host_pool_store, hosts, monkeypatch)
    source, _ = await ready_slot(r, host_pool_db)
    checkpoint = r.repo.checkpoint_operation
    failed = 0

    async def fail_to_record_the_candidate(**kwargs):
        nonlocal failed
        if failed < failures and (kwargs.get("result") or {}).get("candidate"):
            failed += 1
            raise asyncpg.DeadlockDetectedError("deadlock detected")
        return await checkpoint(**kwargs)

    monkeypatch.setattr(r.repo, "checkpoint_operation", fail_to_record_the_candidate)
    await queue_move(r, source)
    await run_all(r, host_pool_db)
    if failures == 2:
        await r.repo.retry_operation((await rotation_of(r, r.allocation_id))["id"])
        await run_all(r, host_pool_db)
    rotation = await rotation_of(r, r.allocation_id)
    assert (failed, rotation["state"]) == (failures, "blocked"), rotation
    assert not rotation["result"].get("candidate")
    [candidate] = await successor_of(host_pool_db, r.allocation_id)
    assert candidate["observed_state"] == "ready"

    await r.repo.cancel_operation(rotation["id"])
    await run_all(r, host_pool_db)

    [candidate] = await successor_of(host_pool_db, r.allocation_id)
    assert candidate["observed_state"] == "terminated"
    assert r.cloud.released == [candidate["external_id"]]


async def test_cancelling_a_move_keeps_the_release_it_already_queued(
    host_pool_db, host_pool_store, hosts, monkeypatch
):
    r = await rig(host_pool_store, hosts, monkeypatch)
    source, _ = await ready_slot(r, host_pool_db)
    r.nodes.fail_final_copy = True
    await queue_move(r, source)
    discards = []
    for _ in range(60):
        operation = await r.repo.claim_operation(worker_id="rotation-test")
        if operation is None:
            async with host_pool_db.acquire() as conn:
                await conn.execute(
                    "UPDATE agent_compute_operations SET next_attempt_at=NOW() WHERE state='waiting'"
                )
            continue
        await r.worker.execute_claimed(operation)
        discards = await r.repo.list_operations(kinds=["discard"])
        if discards:
            break
    assert [discard["state"] for discard in discards] == ["pending"]

    await r.repo.cancel_operation((await rotation_of(r, r.allocation_id))["id"])
    await run_all(r, host_pool_db)

    [candidate] = await successor_of(host_pool_db, r.allocation_id)
    assert candidate["observed_state"] == "terminated"
    assert (await r.repo.get_operation(discards[0]["id"]))["state"] == "succeeded"


async def test_a_move_whose_last_write_fails_alerts_once(
    host_pool_db, host_pool_store, hosts, monkeypatch
):
    r = await rig(host_pool_store, hosts, monkeypatch)
    source, _ = await ready_slot(r, host_pool_db)
    alerts = []

    async def deliver(event, details):
        alerts.append((event, details["reason"]))

    async def none_spare(*, exclude):
        return None

    finish = r.repo.finish_operation
    failed = False

    async def fail_once(**kwargs):
        nonlocal failed
        if not failed:
            failed = True
            raise asyncpg.DeadlockDetectedError("deadlock detected")
        return await finish(**kwargs)

    monkeypatch.setattr(compute_steps, "deliver_event", deliver)
    monkeypatch.setattr(r.worker.reconciler.rotation, "_free_profile", none_spare)
    monkeypatch.setattr(r.repo, "finish_operation", fail_once)
    await queue_move(r, source)
    await run_all(r, host_pool_db)
    assert failed
    assert alerts == [("compute_rotation_blocked", "deployment_profile_unavailable")]


async def test_an_error_after_a_rollback_is_not_taken_for_a_stopped_host(
    host_pool_db, host_pool_store, hosts, monkeypatch
):
    """Once the original node serves again, no message may say that claims stay paused."""
    r = await rig(host_pool_store, hosts, monkeypatch)
    source, host = await ready_slot(r, host_pool_db)
    r.nodes.fail_final_copy = True
    alerts = []

    async def deliver(event, details):
        alerts.append((event, details["reason"]))

    checkpoint = r.repo.checkpoint_operation
    failed = False

    async def fail_once_undone(**kwargs):
        nonlocal failed
        if not failed and kwargs["step"] == "releasing_candidate":
            failed = True
            raise asyncpg.DeadlockDetectedError("deadlock detected")
        return await checkpoint(**kwargs)

    monkeypatch.setattr(compute_steps, "deliver_event", deliver)
    monkeypatch.setattr(r.repo, "checkpoint_operation", fail_once_undone)
    await queue_move(r, source)
    await run_all(r, host_pool_db)
    rotation = await rotation_of(r, r.allocation_id)
    assert failed
    assert rotation["state"] == "blocked", rotation
    assert alerts == [
        ("compute_rotation_attempt_failed", "transfer_failed"),
        ("compute_rotation_blocked", "internal_error"),
    ]
    async with host_pool_db.acquire() as conn:
        assert await host_compute_admission(conn, host) == (True, True)
    await r.repo.retry_operation(rotation["id"])
    await run_all(r, host_pool_db)
    assert (await rotation_of(r, r.allocation_id))["state"] == "succeeded"
    assert r.nodes.calls.count(("deploy", "first-node")) == 2


@pytest.mark.parametrize("errors", [2, 3])
async def test_an_error_outside_the_move_repeats_it_and_then_stops_it_for_attention(
    host_pool_db, host_pool_store, hosts, monkeypatch, errors
):
    """The worker reads the server before the move takes over; its Host's claims are paused."""
    r = await rig(host_pool_store, hosts, monkeypatch)
    source, host = await ready_slot(r, host_pool_db)
    alerts = []

    async def deliver(event, details):
        alerts.append((event, details["reason"]))

    monkeypatch.setattr(compute_steps, "deliver_event", deliver)
    rotate = r.worker.reconciler.rotation.rotate
    raised = 0

    async def fail_while_paused(operation, allocation):
        nonlocal raised
        if operation["result"].get("hold_set") and raised < errors:
            raised += 1
            raise asyncpg.ConnectionDoesNotExistError("connection was closed")
        await rotate(operation, allocation)

    running = r.repo.running_attempts
    counts = [0, 1]

    async def one_turn_starts_before_the_pause(**kwargs):
        return counts.pop(0) if counts else await running(**kwargs)

    monkeypatch.setattr(r.repo, "running_attempts", one_turn_starts_before_the_pause)
    monkeypatch.setattr(r.worker.reconciler.rotation, "rotate", fail_while_paused)
    await queue_move(r, source)
    await run_all(r, host_pool_db)

    rotation = await rotation_of(r, r.allocation_id)
    assert raised == errors
    if errors == 2:
        assert rotation["state"] == "succeeded", rotation
        assert alerts == []
        return
    assert rotation["state"] == "blocked", rotation
    assert alerts == [("compute_rotation_blocked", "internal_error")]
    assert ("stop", "first-node") not in r.nodes.calls
    async with host_pool_db.acquire() as conn:
        assert await host_compute_admission(conn, host) == (True, True)
    await r.repo.retry_operation(rotation["id"])
    await run_all(r, host_pool_db)
    assert (await rotation_of(r, r.allocation_id))["state"] == "succeeded"


async def test_a_retried_move_has_all_its_tries_again(
    host_pool_db, host_pool_store, hosts, monkeypatch
):
    """Whichever error stopped it, those from before the retry no longer count."""
    r = await rig(host_pool_store, hosts, monkeypatch)
    source, _ = await ready_slot(r, host_pool_db)
    rotation = r.worker.reconciler.rotation
    rotate, resume = rotation.rotate, rotation._resume
    fails = ["outside", "outside", "inside"]

    async def fail_outside(operation, allocation):
        if fails and fails[0] == "outside":
            raise RuntimeError(fails.pop(0))
        await rotate(operation, allocation)

    async def fail_inside(operation, allocation):
        if fails:
            raise RuntimeError(fails.pop(0))
        await resume(operation, allocation)

    monkeypatch.setattr(rotation, "rotate", fail_outside)
    monkeypatch.setattr(rotation, "_resume", fail_inside)
    await queue_move(r, source)
    await run_all(r, host_pool_db)
    move = await rotation_of(r, r.allocation_id)
    assert (fails, move["state"]) == ([], "blocked")

    fails += ["outside", "outside"]
    await r.repo.retry_operation(move["id"])
    await run_all(r, host_pool_db)
    assert fails == []
    assert (await rotation_of(r, r.allocation_id))["state"] == "succeeded"


async def test_an_unexpected_failure_after_takeover_only_retries_cleanup(
    host_pool_db, host_pool_store, hosts, monkeypatch
):
    r = await rig(host_pool_store, hosts, monkeypatch)
    source, _ = await ready_slot(r, host_pool_db)
    original = r.repo.set_rotation_hold
    failed = False

    async def set_hold(**kwargs):
        nonlocal failed
        if kwargs["scope"] is None and kwargs["allocation_id"] != r.allocation_id and not failed:
            failed = True
            raise StorageConflict(ConflictCode.HOST_NOT_FOUND)
        return await original(**kwargs)

    monkeypatch.setattr(r.repo, "set_rotation_hold", set_hold)
    await queue_move(r, source)
    await run_all(r, host_pool_db)
    rotation = await rotation_of(r, r.allocation_id)
    assert failed
    assert rotation["state"] == "succeeded", rotation
    # The verified replacement kept the Host: nothing was rolled back.
    assert r.nodes.calls.count(("deploy", "first-node")) == 1
    assert r.cloud.released == [source["external_id"]]


@pytest.mark.parametrize("failing", ["create_operation", "get_allocation"])
async def test_a_move_ends_when_its_old_server_is_released_before_it_recorded_that(
    host_pool_db, host_pool_store, hosts, monkeypatch, failing
):
    """The release goes ahead while the move waits to try its cleanup again."""
    r = await rig(host_pool_store, hosts, monkeypatch)
    source, _ = await ready_slot(r, host_pool_db)
    create, read = r.repo.create_operation, r.repo.get_allocation
    queued = failed = False

    async def create_operation(**kwargs):
        nonlocal queued, failed
        operation = await create(**kwargs)
        if kwargs["kind"] == "retire" and not queued:
            queued = True
            if failing == "create_operation":
                failed = True
                raise ConnectionResetError("the answer was lost")
        return operation

    async def get_allocation(allocation_id):
        nonlocal failed
        if queued and not failed:
            failed = True
            raise ConnectionResetError("the answer was lost")
        return await read(allocation_id)

    monkeypatch.setattr(r.repo, "create_operation", create_operation)
    monkeypatch.setattr(r.repo, "get_allocation", get_allocation)
    move = await queue_move(r, source)
    for _ in range(80):
        operation = await r.repo.claim_operation(worker_id="rotation-test")
        if operation is not None:
            await r.worker.execute_claimed(operation)
        elif failed:
            break
        else:
            async with host_pool_db.acquire() as conn:
                await conn.execute(
                    "UPDATE agent_compute_operations SET next_attempt_at=NOW() WHERE state='waiting'"
                )
    old = await r.repo.get_allocation(r.allocation_id)
    assert (old["observed_state"], bool(old["release_committed_at"])) == ("terminated", True)
    rotation = await r.repo.get_operation(move["id"])
    assert (rotation["state"], rotation["step"]) == ("waiting", "cleaning_up")

    async with host_pool_db.acquire() as conn:
        await conn.execute(
            "UPDATE agent_compute_operations SET next_attempt_at=NOW() WHERE state='waiting'"
        )
    await run_all(r, host_pool_db)

    rotation = await r.repo.get_operation(move["id"])
    assert rotation["state"] == "succeeded", rotation
    assert len(await r.repo.list_operations(kinds=["retire"])) == 1
    assert r.cloud.released == [source["external_id"]]
    # Neither the old server's records nor its setup wait for the move any more.
    await r.repo.remove_allocation(allocation_id=old["id"], expected_revision=old["revision"])
    assert await r.repo.get_allocation(old["id"]) is None


async def test_a_finished_move_and_the_release_of_its_old_server_never_run_together(
    host_pool_db, host_pool_store, hosts, monkeypatch
):
    r = await rig(host_pool_store, hosts, monkeypatch)
    source, _ = await ready_slot(r, host_pool_db)
    move = await queue_move(r, source)

    async def claimed() -> str | None:
        operation = await r.repo.claim_operation(worker_id="worker")
        return operation and operation["id"]

    async def update(operation, change: str) -> None:
        async with host_pool_db.acquire() as conn:
            await conn.execute(
                f"UPDATE agent_compute_operations SET {change} WHERE id=$1", operation["id"]
            )

    due = "state='waiting',next_attempt_at=NOW()-INTERVAL '1 minute'"
    expired = "lease_expires_at=NOW()-INTERVAL '1 minute'"
    await update(move, due + ",result='{\"verified\": true}'")
    release = await r.repo.create_operation(
        request_id="release",
        fingerprint="release",
        kind="retire",
        allocation_id=r.allocation_id,
        parameters={},
        requested_by="admin",
    )

    # The older one goes first, and holds the other back even when its worker is lost.
    assert await claimed() == move["id"]
    assert await claimed() is None
    await update(move, expired)
    assert await claimed() == move["id"]

    await update(move, "state='waiting',next_attempt_at=NOW()+INTERVAL '1 hour'")
    async with host_pool_db.acquire() as conn:
        await conn.execute(
            "UPDATE agent_compute_allocations SET release_committed_at=NOW() WHERE id=$1",
            r.allocation_id,
        )
    assert await claimed() == release["id"]
    await update(move, due)
    assert await claimed() is None
    await update(release, expired)
    assert await claimed() == release["id"]
    # Nor does the move run while the provider's answer to the release is awaited.
    await update(
        release,
        "state='waiting',next_attempt_at=NOW()+INTERVAL '1 hour',"
        "result='{\"external_pending\": true}'",
    )
    assert await claimed() is None
    await update(release, "state='succeeded'")
    assert await claimed() == move["id"]


async def test_resuming_claims_is_durable_before_new_work_can_start(
    host_pool_db, host_pool_store, hosts, monkeypatch
):
    r = await rig(host_pool_store, hosts, monkeypatch)
    source, _ = await ready_slot(r, host_pool_db)
    original = r.repo.set_rotation_hold
    crashed = False

    async def set_hold(**kwargs):
        nonlocal crashed
        await original(**kwargs)
        if kwargs["scope"] is None and kwargs["allocation_id"] != r.allocation_id and not crashed:
            rotation = await r.repo.get_operation(kwargs["operation_id"])
            # From here the new node can write state. Recovery must never copy
            # the old state again or roll back to it, even if readiness later fails.
            assert rotation["result"].get("verified") is True
            crashed = True
            raise asyncio.CancelledError

    monkeypatch.setattr(r.repo, "set_rotation_hold", set_hold)
    await queue_move(r, source)
    await restart_after_crash(r, host_pool_db)
    assert (await rotation_of(r, r.allocation_id))["state"] == "succeeded"
    assert r.nodes.calls.count(("transfer-final", "first-node->t1-node")) == 1


async def test_discard_can_retry_after_committing_release(
    host_pool_db, host_pool_store, hosts, monkeypatch
):
    r = await rig(host_pool_store, hosts, monkeypatch)
    source, _ = await ready_slot(r, host_pool_db)
    r.nodes.fail_final_copy = True
    original = r.cloud.release
    failed = False

    async def release(*args):
        nonlocal failed
        if not failed:
            failed = True
            raise ProviderError("provider_unavailable", "Temporary outage", retryable=True)
        return await original(*args)

    monkeypatch.setattr(r.cloud, "release", release)
    await queue_move(r, source)
    await run_all(r, host_pool_db)
    rotation = await rotation_of(r, r.allocation_id)
    assert rotation["state"] == "succeeded", rotation
    failed_node, _ = await successor_of(host_pool_db, r.allocation_id)
    assert failed_node["external_id"] in r.cloud.released


@pytest.mark.parametrize(
    "effect", ["stop", "transfer", "rebind_slot_host", "deploy", "revoke_transfer", "wipe"]
)
async def test_restart_after_remote_effect_keeps_one_host_and_one_copy(
    host_pool_db, host_pool_store, hosts, monkeypatch, effect
):
    r = await rig(host_pool_store, hosts, monkeypatch)
    source, host = await ready_slot(r, host_pool_db)
    owner = r.repo if effect == "rebind_slot_host" else r.nodes
    original = getattr(owner, effect)
    crashed = False

    async def perform(*args, **kwargs):
        nonlocal crashed
        result = await original(*args, **kwargs)
        boundary = effect != "transfer" or kwargs.get("final")
        if boundary and not crashed:
            crashed = True
            raise asyncio.CancelledError
        return result

    monkeypatch.setattr(owner, effect, perform)
    await queue_move(r, source)
    await restart_after_crash(r, host_pool_db)
    rotation = await rotation_of(r, r.allocation_id)
    assert rotation["state"] == "succeeded", rotation
    [replacement] = await successor_of(host_pool_db, r.allocation_id)
    target = await r.repo.get_allocation(replacement["id"])
    assert [h["host"] for h in target["hosts"]] == [host]
    assert r.cloud.released == [source["external_id"]]


async def test_retirement_request_is_recovered_after_revision_changes(
    host_pool_db, host_pool_store, hosts, monkeypatch
):
    r = await rig(host_pool_store, hosts, monkeypatch)
    source, _ = await ready_slot(r, host_pool_db)
    original = r.commands.retire
    crashed = False

    async def retire(*args, **kwargs):
        nonlocal crashed
        result = await original(*args, **kwargs)
        if not crashed:
            crashed = True
            # An allocation may be edited while the worker is down. Its saved
            # retirement request must still be recovered with its original body.
            async with host_pool_db.acquire() as conn:
                await conn.execute(
                    "UPDATE agent_compute_allocations SET revision=revision+1 WHERE id=$1",
                    r.allocation_id,
                )
            raise asyncio.CancelledError
        return result

    monkeypatch.setattr(r.commands, "retire", retire)
    await queue_move(r, source)
    await restart_after_crash(r, host_pool_db)
    rotation = await rotation_of(r, r.allocation_id)
    assert rotation["state"] == "succeeded", rotation
    retirements = await r.repo.list_operations(request_id=f"retire:{rotation['id']}")
    assert len(retirements) == 1
    assert retirements[0]["state"] == "succeeded"
    assert r.cloud.released == [source["external_id"]]


@pytest.mark.parametrize("effect", ["revoke_transfer", "wipe"])
async def test_cleanup_failure_retries_without_rolling_back(
    host_pool_db, host_pool_store, hosts, monkeypatch, effect
):
    r = await rig(host_pool_store, hosts, monkeypatch)
    source, _ = await ready_slot(r, host_pool_db)
    original = getattr(r.nodes, effect)
    attempts = 0

    async def perform(*args):
        nonlocal attempts
        attempts += 1
        if attempts == 1:
            raise ProviderError("ssh_connection_failed", "Temporary outage")
        return await original(*args)

    monkeypatch.setattr(r.nodes, effect, perform)
    await queue_move(r, source)
    await run_all(r, host_pool_db)
    assert attempts == 2
    assert (await rotation_of(r, r.allocation_id))["state"] == "succeeded"
    assert r.nodes.calls.count(("deploy", "first-node")) == 1
    assert r.cloud.released == [source["external_id"]]


async def test_rollback_does_not_start_the_old_copy_until_the_target_is_stopped(
    host_pool_db, host_pool_store, hosts, monkeypatch
):
    r = await rig(host_pool_store, hosts, monkeypatch)
    source, host = await ready_slot(r, host_pool_db)
    r.nodes.fail_start_on = {"t1-node"}
    original = r.nodes.stop

    async def stop(node, *args):
        if node.display_name == "t1-node":
            raise ProviderError("ssh_connection_failed", "Cannot confirm target stopped")
        return await original(node, *args)

    monkeypatch.setattr(r.nodes, "stop", stop)
    await queue_move(r, source)
    await run_all(r, host_pool_db)
    rotation = await rotation_of(r, r.allocation_id)
    assert rotation["state"] == "blocked", rotation
    assert r.nodes.calls.count(("deploy-reenroll", "first-node")) == 0
    assert not r.cloud.released
    async with host_pool_db.acquire() as conn:
        assert await conn.fetchval(
            "SELECT 1 FROM agent_host_admission_holds WHERE host=$1 AND purpose='rotation'", host
        )


async def test_deadline_pauses_claims_before_the_replacement_is_ready(
    host_pool_db, host_pool_store, hosts, monkeypatch
):
    r = await rig(host_pool_store, hosts, monkeypatch)
    source, host = await ready_slot(r, host_pool_db)
    async with host_pool_db.acquire() as conn:
        await conn.execute(
            "UPDATE agent_compute_allocations SET expires_at=NOW()+interval '90 minutes' WHERE id=$1",
            r.allocation_id,
        )
    await queue_move(r, source)
    operation = await r.repo.claim_operation(worker_id="deadline-test")
    await r.worker.reconciler.execute(operation)
    assert not any(call[0] == "stage" for call in r.nodes.calls)
    async with host_pool_db.acquire() as conn:
        assert (
            await conn.fetchval(
                "SELECT scope FROM agent_host_admission_holds WHERE host=$1 AND purpose='rotation'",
                host,
            )
            == "all_claims"
        )


async def test_even_an_urgent_move_waits_for_running_turns(
    host_pool_db, host_pool_store, hosts, monkeypatch
):
    r = await rig(host_pool_store, hosts, monkeypatch)
    source, _ = await ready_slot(r, host_pool_db)
    expires = datetime.now(UTC) + timedelta(minutes=15)
    async with host_pool_db.acquire() as conn:
        await conn.execute(
            "UPDATE agent_compute_allocations SET expires_at=$2 WHERE id=$1",
            r.allocation_id,
            expires,
        )
    r.cloud.experiments[source["external_id"]] = r.cloud.experiments[
        source["external_id"]
    ].model_copy(update={"expires_at": expires})
    checks = 0

    async def running(*, host):
        nonlocal checks
        checks += 1
        return 1 if checks < 3 else 0

    original = r.nodes.stop

    async def stop(*args):
        assert checks >= 3, "migration stopped an active native turn"
        return await original(*args)

    monkeypatch.setattr(r.repo, "running_attempts", running)
    monkeypatch.setattr(r.nodes, "stop", stop)
    await queue_move(r, source)
    await run_all(r, host_pool_db)
    rotation = await rotation_of(r, r.allocation_id)
    assert rotation["state"] == "succeeded", rotation
    assert "compute_rotation_drain_overdue" in rotation["result"]["alerts"]


async def test_a_failed_type_deleted_just_before_a_crash_gives_way_to_the_next(
    host_pool_db, host_pool_store, hosts, monkeypatch
):
    """The provider answers the DELETE once; a later read of the experiment proves nothing."""
    r = await rig(host_pool_store, hosts, monkeypatch)
    source, _ = await ready_slot(r, host_pool_db)
    r.cloud.failing_types = {"t1"}
    original = r.repo.observe_allocation
    crashed = False

    async def observe(**kwargs):
        nonlocal crashed
        if kwargs["observation"]["observed_state"] == "terminated" and not crashed:
            crashed = True
            raise asyncio.CancelledError
        return await original(**kwargs)

    monkeypatch.setattr(r.repo, "observe_allocation", observe)
    await queue_move(r, source)
    await restart_after_crash(r, host_pool_db)
    rotation = await rotation_of(r, r.allocation_id)
    assert rotation["state"] == "succeeded", rotation
    [attempt] = rotation["result"]["attempts"]
    assert (attempt["class"], attempt["code"]) == ("no_capacity", "resource_failed")
    assert r.cloud.created == ["first", "t1", "t2"]
    failed, _ = await successor_of(host_pool_db, r.allocation_id)
    assert failed["observed_state"] == "terminated"
    assert r.cloud.released.count(failed["external_id"]) == 1


async def test_after_a_change_of_account_an_unanswered_delete_is_settled_by_the_lease_end(
    host_pool_db, host_pool_store, hosts, monkeypatch
):
    """The 404 comes for another account than the one that saw the replacement before its DELETE."""
    r = await rig(host_pool_store, hosts, monkeypatch)
    source, _ = await ready_slot(r, host_pool_db)
    r.nodes.fail_final_copy = True
    original = r.cloud.release
    lost = []

    async def release(ref, intent):
        receipt = await original(ref, intent)
        if lost:
            return receipt
        lost.append(ref.external_id)
        async with host_pool_db.acquire() as conn:
            await conn.execute(
                """UPDATE agent_compute_allocations
                   SET configuration=configuration||'{"credential_ref":"another-account"}'
                   WHERE external_id=$1""",
                ref.external_id,
            )
        # The control plane is not told, and is cut short before it can read.
        raise ProviderError("result_unknown", "no answer")

    monkeypatch.setattr(r.cloud, "release", release)
    await queue_move(r, source)
    await run_all(r, host_pool_db)
    [failed] = await successor_of(host_pool_db, r.allocation_id)
    [discard] = await r.repo.list_operations(allocation_id=failed["id"], kinds=["discard"])
    # While its lease runs, a 404 may only mean that the account cannot see it.
    assert lost == [failed["external_id"]]
    assert discard["state"] == "blocked", discard
    assert discard["result"]["blocked_reasons"][0]["code"] == "resource_visibility_unknown"

    async with host_pool_db.acquire() as conn:
        await conn.execute(
            "UPDATE agent_compute_allocations SET expires_at=NOW()-interval '1 hour' WHERE id=$1",
            failed["id"],
        )
    await r.repo.retry_operation(discard["id"])
    await run_all(r, host_pool_db)
    discard = await r.repo.get_operation(discard["id"])
    assert discard["state"] == "succeeded", discard
    assert discard["result"]["release_evidence"]["source"] == "expired_not_found"
    await r.repo.retry_operation((await rotation_of(r, r.allocation_id))["id"])
    await run_all(r, host_pool_db)
    assert (await rotation_of(r, r.allocation_id))["state"] == "succeeded"
    assert r.cloud.released.count(failed["external_id"]) == 1


async def test_a_cleanup_names_the_file_on_the_old_server_it_cannot_read(
    host_pool_db, host_pool_store, hosts, monkeypatch
):
    r = await rig(host_pool_store, hosts, monkeypatch)
    source, _ = await ready_slot(r, host_pool_db)
    wipe, shown = r.nodes.wipe, []

    async def unreadable_once(*args):
        shown.append((await rotation_of(r, r.allocation_id))["result"].get("blocked_reasons"))
        if len(shown) == 1:
            raise ProviderError("deployment_identity_unreadable", "It could not be removed.")
        await wipe(*args)

    r.nodes.wipe = unreadable_once
    await r.commands.rotate(
        r.allocation_id,
        RotateComputeRequest(request_id="move-now", expected_revision=source["revision"]),
        actor="admin",
    )
    await run_all(r, host_pool_db)

    # What the administrator saw while the cleanup waited for its next try.
    [reason] = shown[1]
    assert reason["code"] == "deployment_identity_unreadable"
    assert ".compute-identity.json" in reason["message"]

"""Host updates of servers that are paused, or whose disk is full."""

from __future__ import annotations

import json
from datetime import timedelta

import pytest
from tests.support.compute_rotation import ready_slot, rig

from cloud_agent.application.compute import compute_reconcile, compute_steps
from cloud_agent.domain.host_pool import hash_secret
from cloud_agent.ports.external.host_bootstrap import BootstrapResult
from cloud_agent_shared.shared_protocol import shared_deployment_capability

pytestmark = [pytest.mark.dbtest, pytest.mark.asyncio]

NEW = "1" * 40


@pytest.fixture
async def server(host_pool_db, host_pool_store, hosts, monkeypatch, tmp_path):
    r = await rig(host_pool_store, hosts, monkeypatch)
    _, r.host = await ready_slot(r, host_pool_db)
    release = compute_reconcile.HostRelease(
        sha=NEW, digest="2" * 64, bundle=b"x", path=tmp_path / "x"
    )
    monkeypatch.setattr(compute_reconcile, "load_control_plane_host_release", lambda: release)

    async def reachable(host):
        return None

    monkeypatch.setattr(r.worker.reconciler, "require_fresh_host", reachable)
    r.alerts, r.deployed, r.refusals = [], [], []

    async def deliver(event, fields):
        r.alerts.append((event, fields["reason"]))

    monkeypatch.setattr(compute_steps, "deliver_event", deliver)

    async def deploy(node, profile, intent, token, **_):
        r.deployed.append(profile.deployment_sha)
        if r.refusals and (refusal := r.refusals.pop(0)):
            return BootstrapResult(
                ready=False, host=r.host, deployment_sha=profile.deployment_sha, **refusal
            )
        await hosts.record_host_heartbeat(
            host=r.host,
            credential_hash=hash_secret("credential-" + node.display_name),
            capabilities=[shared_deployment_capability(profile.deployment_sha)],
        )
        return BootstrapResult(ready=True, host=r.host, deployment_sha=profile.deployment_sha)

    r.nodes.deploy = deploy

    async def update(rounds: int = 1) -> dict | None:
        """Schedule, and run what is due, as ``rounds`` later passes of the worker."""
        for _ in range(rounds):
            await r.worker.reconciler.schedule()
            async with host_pool_db.acquire() as conn:
                await conn.execute("UPDATE agent_compute_operations SET next_attempt_at=NOW()")
            while (claimed := await r.repo.claim_operation(worker_id="w")) is not None:
                await r.worker.execute_claimed(claimed)
        found = await r.repo.list_operations(allocation_id=r.allocation_id, kinds=["upgrade"])
        return found[0] if found else None

    r.update = update
    return r


FULL = {"blocked_reasons": ("host_disk_full",)}


async def test_a_paused_server_is_updated_and_stays_paused(server, hosts):
    assert await hosts.set_host_status(host=server.host, status="draining") == "ok"
    updated = await server.update()
    assert updated["state"] == "succeeded", updated
    assert server.deployed == [NEW]
    assert (await hosts.get_host(host=server.host))["status"] == "draining"


@pytest.mark.parametrize("why", ["silent", "being removed"])
async def test_a_paused_server_that_is_silent_or_leaves_is_not_updated(
    server, hosts, host_pool_db, why
):
    assert await hosts.set_host_status(host=server.host, status="draining") == "ok"
    change = (
        ("last_heartbeat_at=NOW()-$2::interval", timedelta(minutes=5))
        if why == "silent"
        else ("removal_requested_at=NOW()-$2::interval", timedelta(0))
    )
    async with host_pool_db.acquire() as conn:
        await conn.execute(
            f"UPDATE agent_runner_hosts SET {change[0]} WHERE host=$1", server.host, change[1]
        )
    assert await server.update() is None
    assert server.deployed == []


async def test_a_full_disk_is_reported_once_and_the_update_ends_when_there_is_room(server):
    server.refusals += [FULL] * 5
    waiting = await server.update(5)
    assert waiting["state"] == "waiting"
    assert [reason["code"] for reason in waiting["result"]["blocked_reasons"]] == ["host_disk_full"]
    delay = waiting["next_attempt_at"] - waiting["updated_at"]
    assert timedelta(minutes=9) < delay < timedelta(minutes=11)
    assert server.alerts == [("compute_operation_failing", "upgrade waits: host_disk_full")]

    done = await server.update()
    assert done["state"] == "succeeded"
    assert done["result"]["blocked_reasons"] == []
    assert set(server.deployed) == {NEW}
    assert len(server.alerts) == 1


async def test_a_restore_that_meets_a_full_disk_goes_on_with_the_restore(server):
    """The new release has failed: deploying it again would take a restored Host down."""
    dark = {"blocked_reasons": ("host_deployment_failed",), "advertising": False}
    server.refusals += [dark, FULL]
    waiting = await server.update()
    assert waiting["state"] == "waiting"
    old = server.deployed[1]
    assert server.deployed == [NEW, old]
    assert old != NEW

    restored = await server.update()
    assert (restored["state"], restored["step"]) == ("blocked", "restored")
    reasons = [reason["code"] for reason in restored["result"]["blocked_reasons"]]
    assert reasons == ["host_deployment_failed"]
    assert server.deployed == [NEW, old, old]


async def _queue_then(server, change) -> None:
    await server.worker.reconciler.schedule()
    [queued] = await server.repo.list_operations(kinds=["upgrade"])
    assert queued["state"] == "pending"
    await change()


async def _remove_with_a_turn_running(db, host: str) -> None:
    async with db.acquire() as conn:
        await conn.execute(
            "UPDATE agent_runner_hosts SET status='draining',removal_requested_at=NOW() "
            "WHERE host=$1",
            host,
        )


async def test_an_update_queued_before_a_removal_leaves_the_server_alone(
    server, hosts, host_pool_db
):
    await _queue_then(server, lambda: _remove_with_a_turn_running(host_pool_db, server.host))
    waiting = await server.update()
    assert (waiting["state"], waiting["step"]) == ("waiting", "waiting_for_removal")

    assert await hosts.finish_host_removals() == [server.host]
    ended = await server.update()
    assert (ended["state"], ended["step"]) == ("cancelled", "host_removed")
    assert server.deployed == [] and server.alerts == []


async def test_a_server_resumed_instead_of_removed_is_updated(server, hosts, host_pool_db):
    await _queue_then(server, lambda: _remove_with_a_turn_running(host_pool_db, server.host))
    await server.update()
    assert await hosts.set_host_status(host=server.host, status="online") == "ok"
    assert (await server.update())["state"] == "succeeded"


async def test_a_full_disk_met_before_a_removal_does_not_restart_the_server(
    server, hosts, host_pool_db
):
    server.refusals += [{**FULL, "advertising": True}]
    await server.update()
    await _remove_with_a_turn_running(host_pool_db, server.host)
    assert (await server.update())["step"] == "waiting_for_removal"
    assert server.deployed == [NEW]


async def test_a_failed_update_puts_the_old_release_back_also_during_a_removal(
    server, host_pool_db
):
    dark = {"blocked_reasons": ("host_deployment_failed",), "advertising": False}
    server.refusals += [dark, FULL]
    await server.update()
    await _remove_with_a_turn_running(host_pool_db, server.host)
    assert (await server.update())["step"] == "restored"


async def _update_beside_a_move(server, db, state: str, result: dict) -> dict:
    """Run only the update that is due, while a move is in this state."""
    async with db.acquire() as conn:
        await conn.execute(
            "INSERT INTO agent_compute_operations(id,request_id,fingerprint,kind,allocation_id,"
            "parameters,state,step,result,next_attempt_at) "
            "VALUES ('move','move','move','rotate',$1,'{}',$2,'x',$3::jsonb,"
            "NOW()+INTERVAL '1 day')",
            server.allocation_id,
            state,
            json.dumps(result),
        )
        await conn.execute(
            "UPDATE agent_compute_operations SET next_attempt_at=NOW() WHERE kind='upgrade'"
        )
    while (
        claimed := await server.repo.claim_operation(worker_id="w", kinds=("upgrade",))
    ) is not None:
        await server.worker.execute_claimed(claimed)
    [update] = await server.repo.list_operations(kinds=["upgrade"])
    return update


@pytest.mark.parametrize(
    ("state", "result", "waits"),
    [
        ("waiting", {}, True),
        ("blocked", {"source_stopped": True}, True),
        ("blocked", {}, False),
        ("succeeded", {"source_stopped": True}, False),
    ],
)
async def test_an_update_waits_for_a_move_that_works_on_the_server(
    server, host_pool_db, state, result, waits
):
    """Deploying would start the Host that the move has stopped."""

    await server.worker.reconciler.schedule()
    update = await _update_beside_a_move(server, host_pool_db, state, result)
    assert (update["step"] == "waiting_for_move") is waits
    assert (server.deployed == []) is waits


@pytest.mark.parametrize(
    ("state", "result", "restored"),
    [
        ("waiting", {"slot": {"host": "h"}}, True),
        ("waiting", {"source_stopping": True}, False),
        ("blocked", {"source_stopped": True}, False),
    ],
)
async def test_a_server_that_an_update_took_down_is_put_back_before_a_move_stops_it(
    server, host_pool_db, state, result, restored
):
    dark = {"blocked_reasons": ("host_deployment_failed",), "advertising": False}
    server.refusals += [dark, FULL]
    await server.update()
    assert len(server.deployed) == 2

    update = await _update_beside_a_move(server, host_pool_db, state, result)

    assert update["step"] == ("restored" if restored else "waiting_for_move")
    assert len(server.deployed) == (3 if restored else 2)

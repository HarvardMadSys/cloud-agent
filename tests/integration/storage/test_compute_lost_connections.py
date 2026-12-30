"""One lost SSH connection or unreadable answer does not stop a server, its pool or its update."""

from __future__ import annotations

from types import SimpleNamespace

import pytest
from tests.support.compute_workflow import rig, run_next
from tests.support.storage import partial_storage

from cloud_agent.application.compute.compute_autoscale import CloudLabAutoscaler
from cloud_agent.ports.external.compute_provider import ProviderError, ProviderReceipt
from cloud_agent.ports.external.host_bootstrap import BootstrapResult
from cloud_agent.schemas.compute import RetireComputeRequest

pytestmark = [pytest.mark.dbtest, pytest.mark.asyncio]


@pytest.fixture
def alerts(monkeypatch) -> list[tuple[str, str]]:
    sent: list[tuple[str, str]] = []

    async def deliver(event, details):
        sent.append((event, details["reason"]))

    monkeypatch.setattr("cloud_agent.application.compute.compute_steps.deliver_event", deliver)
    return sent


def _lost_connection() -> ProviderError:
    # What ``providers/compute/ssh.py`` raises for exit status 255.
    return ProviderError(
        "ssh_connection_failed", "SSH verification or remote deployment step failed"
    )


async def _run_what_is_due(r, db, passes: int) -> None:
    for _ in range(passes):
        await r.worker.reconciler.schedule()
        async with db.acquire() as conn:
            await conn.execute("UPDATE agent_compute_operations SET next_attempt_at=NOW()")
        claimed = await r.repo.claim_operation(worker_id="workflow")
        if claimed is not None:
            await r.worker.execute_claimed(claimed)


async def _in_the_pool(r, db) -> None:
    """Make the rig's server the only member of an enabled pool."""
    async with db.acquire() as conn:
        await conn.execute(
            "UPDATE agent_cloudlab_autoscaling_policy SET enabled=TRUE,min_hosts=1,max_hosts=3"
        )
        await conn.execute(
            """INSERT INTO agent_cloudlab_autoscaling_members (allocation_id,deployment_profile)
               VALUES ($1,'test')""",
            r.op["allocation_id"],
        )
        await conn.execute(
            """INSERT INTO agent_compute_connections
               (id,name,provider_id,secret_ciphertext,status)
               VALUES ('lab','Fixture','fixture','ciphertext','verified'),
                      ('key','SSH','existing_ssh','ciphertext','verified')"""
        )
        await conn.execute(
            "UPDATE agent_compute_allocations SET connection_id='lab',ssh_connection_id='key'"
        )


async def _pool_blocker(r, hosts) -> str | None:
    autoscaler = CloudLabAutoscaler(
        store=partial_storage(compute_resources=r.repo, host_pool=hosts), expected_deployment_sha=""
    )
    await autoscaler.reconcile()
    return (await r.repo.get_cloudlab_autoscaling())["runtime"]["blocker_code"]


@pytest.mark.parametrize("where", ["deploy", "readiness"])
async def test_a_pools_acquisition_goes_on_after_one_lost_connection(
    where, host_pool_db, host_pool_store, hosts, monkeypatch, alerts
):
    r = await rig(host_pool_store, hosts, monkeypatch)
    await _in_the_pool(r, host_pool_db)
    step = getattr(r.bootstrap, where)
    works, calls = step.side_effect, []

    async def blip(*args, **kwargs):
        calls.append(1)
        if len(calls) == 1:
            raise _lost_connection()
        return await works(*args, **kwargs)

    step.side_effect = blip
    first = await run_next(r)
    assert first["state"] == "waiting"
    assert await _pool_blocker(r, hosts) is None
    await _run_what_is_due(r, host_pool_db, 1)
    assert (await r.repo.get_operation(first["id"]))["state"] == "succeeded"
    assert await _pool_blocker(r, hosts) is None
    r.provider.acquire.assert_awaited_once()
    assert alerts == []


async def test_a_pool_that_stops_over_its_connection_says_so_once(
    host_pool_db, host_pool_store, hosts, monkeypatch, alerts
):
    r = await rig(host_pool_store, hosts, monkeypatch)
    await _in_the_pool(r, host_pool_db)
    r.bootstrap.deploy.side_effect = _lost_connection()
    await _run_what_is_due(r, host_pool_db, 12)
    stopped = await r.repo.get_operation(r.op["id"])
    assert stopped["state"] == "blocked"
    assert r.bootstrap.deploy.await_count == 6
    assert await _pool_blocker(r, hosts) == "acquire_blocked"
    assert alerts == [
        ("compute_operation_failing", "acquire failed 6 times: ssh_connection_failed")
    ]


async def test_an_acquisition_goes_on_after_one_unreadable_answer(
    host_pool_db, host_pool_store, hosts, monkeypatch, alerts
):
    r = await rig(host_pool_store, hosts, monkeypatch)
    booting = r.observation.model_copy(
        update={"state": "pending", "raw_state": "booting", "scope_complete": False}
    )
    r.provider.acquire.return_value = ProviderReceipt(
        outcome="confirmed", resource=booting.ref, observation=booting
    )
    r.provider.inspect.side_effect = [
        ProviderError("invalid_response", "CloudLab returned invalid JSON", retryable=True),
        *[r.observation] * 5,
    ]
    await _run_what_is_due(r, host_pool_db, 3)
    assert (await r.repo.get_operation(r.op["id"]))["state"] == "succeeded"
    r.provider.acquire.assert_awaited_once()
    assert alerts == []


@pytest.mark.parametrize("where", ["inventory", "quiesce"])
async def test_a_release_goes_on_after_one_lost_connection(
    where, host_pool_db, host_pool_store, hosts, monkeypatch, alerts
):
    r = await rig(host_pool_store, hosts, monkeypatch)
    assert (await run_next(r))["state"] == "succeeded"
    row = await r.repo.get_allocation(r.op["allocation_id"])
    retire = await r.commands.retire(
        row["id"],
        RetireComputeRequest(request_id="release", expected_revision=row["revision"]),
        actor="admin",
    )
    ended = r.observation.model_copy(update={"state": "terminated", "nodes": ()})

    async def release(ref, _intent):
        r.provider.inspect.return_value = ended
        return ProviderReceipt(outcome="confirmed", resource=ref, observation=ended)

    r.provider.release.side_effect = release
    step = getattr(r.bootstrap, where)
    step.side_effect = [_lost_connection(), step.return_value]
    assert (await run_next(r))["state"] == "waiting"
    r.provider.release.assert_not_awaited()
    await _run_what_is_due(r, host_pool_db, 1)
    assert (await r.repo.get_operation(retire["id"]))["state"] == "succeeded"
    r.provider.release.assert_awaited_once()
    assert alerts == []


@pytest.mark.parametrize("lost", [1, 100])
async def test_an_update_is_repeated_after_a_lost_connection_and_alerts_when_it_stops(
    lost, host_pool_db, host_pool_store, hosts, monkeypatch, alerts
):
    r = await rig(host_pool_store, hosts, monkeypatch)
    assert (await run_next(r))["state"] == "succeeded"
    old, new = "b" * 40, "c" * 40

    async def advertise(commit: str) -> None:
        async with host_pool_db.acquire() as conn:
            await conn.execute(
                "UPDATE agent_runner_hosts SET capabilities=jsonb_build_array($1::text)",
                f"shared-sandbox-deployment:{commit}",
            )

    await advertise(old)
    release = SimpleNamespace(sha=new, digest="d" * 64, bundle=b"bundle", path="/release")
    monkeypatch.setattr(
        "cloud_agent.application.compute.compute_reconcile.load_control_plane_host_release",
        lambda *_: release,
    )
    calls = 0

    async def deploy(node, profile, intent, token, **_kwargs):
        nonlocal calls
        calls += 1
        if calls <= lost:
            raise _lost_connection()
        await advertise(new)
        return BootstrapResult(ready=True, host=intent.host, deployment_sha=profile.deployment_sha)

    r.bootstrap.deploy.side_effect = deploy
    await _run_what_is_due(r, host_pool_db, 12)
    upgrades = [op for op in await r.repo.list_operations() if op["kind"] == "upgrade"]
    assert len(upgrades) == 1
    if lost == 1:
        assert (upgrades[0]["state"], calls, alerts) == ("succeeded", 2, [])
    else:
        failing = ("compute_operation_failing", "upgrade failed 6 times: ssh_connection_failed")
        assert (upgrades[0]["state"], calls, alerts) == ("blocked", 6, [failing])


@pytest.mark.parametrize("sent", [True, False])
async def test_the_next_release_reaches_a_host_that_an_unfinished_update_left_offline(
    sent, host_pool_db, host_pool_store, hosts, monkeypatch, alerts
):
    """A Host that no deployment took down is waited for, as before."""
    r = await rig(host_pool_store, hosts, monkeypatch)
    assert (await run_next(r))["state"] == "succeeded"
    release = SimpleNamespace(sha="c" * 40, digest="d" * 64, bundle=b"bundle", path="/release")
    monkeypatch.setattr(
        "cloud_agent.application.compute.compute_reconcile.load_control_plane_host_release",
        lambda *_: release,
    )

    async def host_is(status: str, commit: str) -> None:
        async with host_pool_db.acquire() as conn:
            await conn.execute(
                """UPDATE agent_runner_hosts SET status=$1,
                   capabilities=jsonb_build_array($2::text)""",
                status,
                f"shared-sandbox-deployment:{commit}",
            )

    deployed = []

    async def deploy(_node, profile, intent, _token, **kwargs):
        deployed.append((profile.deployment_sha[0], kwargs["resume"]))
        if profile.deployment_sha == "c" * 40:
            await host_is("offline", "b" * 40)
            raise _lost_connection()
        await host_is("online", profile.deployment_sha)
        return BootstrapResult(ready=True, host=intent.host, deployment_sha=profile.deployment_sha)

    r.bootstrap.deploy.side_effect = deploy
    await host_is("online", "b" * 40)
    await r.worker.reconciler.schedule()
    if sent:
        assert (await run_next(r))["step"] == "deploying"
    else:
        await host_is("offline", "b" * 40)
        assert (await run_next(r))["step"] == "waiting_for_heartbeat"
    # The control plane is replaced by the next release, and that one before its update ran.
    release.sha = "d" * 40
    async with host_pool_db.acquire() as conn:
        await conn.execute("UPDATE agent_compute_operations SET next_attempt_at=NOW()")
    assert (await run_next(r))["step"] == "superseded"
    await r.worker.reconciler.schedule()
    release.sha = "e" * 40
    await _run_what_is_due(r, host_pool_db, 6)

    upgrades = [op for op in await r.repo.list_operations() if op["kind"] == "upgrade"]
    if sent:
        assert [op["state"] for op in upgrades] == ["succeeded", "cancelled", "cancelled"]
        assert deployed == [("c", False), ("e", True)]
    else:
        assert [op["state"] for op in upgrades] == ["cancelled"]
        assert deployed == []
    assert alerts == []


@pytest.mark.parametrize("pool", [True, False])
async def test_a_committed_release_that_stops_names_the_server_at_its_provider(
    pool, host_pool_db, host_pool_store, hosts, monkeypatch, alerts
):
    """Nobody uses the server any more, and it costs money, whoever added it."""
    r = await rig(host_pool_store, hosts, monkeypatch)
    if pool:
        await _in_the_pool(r, host_pool_db)
    assert (await run_next(r))["state"] == "succeeded"
    async with host_pool_db.acquire() as conn:
        await conn.execute(
            """UPDATE agent_compute_allocations
               SET configuration=configuration||'{"name":"agent-one"}'"""
        )
    row = await r.repo.get_allocation(r.op["allocation_id"])
    retire = await r.commands.retire(
        row["id"],
        RetireComputeRequest(request_id="release", expected_revision=row["revision"]),
        actor="admin",
    )
    r.provider.inspect.return_value.ref.config["name"] = "agent-one"
    r.provider.release.side_effect = ProviderError("credential_invalid", "Expired")
    await _run_what_is_due(r, host_pool_db, 3)
    assert (await r.repo.get_operation(retire["id"]))["state"] == "blocked"
    [(event, reason)] = alerts
    assert event == "compute_operation_failing"
    assert reason.startswith("retire stopped: credential_invalid. Look for agent-one (")
    assert row["external_id"] in reason

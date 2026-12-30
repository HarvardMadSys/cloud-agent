"""A deployed Host that the control plane never reaches is not waited for without an end."""

from __future__ import annotations

import pytest
from tests.support.compute_workflow import rig, run_next
from tests.support.host_pool import create_job

from cloud_agent.domain.host_pool import hash_secret
from cloud_agent.ports.external.compute_provider import ProviderReceipt
from cloud_agent.ports.external.host_bootstrap import BootstrapResult
from cloud_agent.sandbox_manager.sandbox_manager_client import SandboxManagerError

pytestmark = [pytest.mark.dbtest, pytest.mark.asyncio]


@pytest.fixture
def alerts(monkeypatch) -> list[tuple[str, str]]:
    sent: list[tuple[str, str]] = []

    async def deliver(event, details):
        sent.append((event, details["reason"]))

    monkeypatch.setattr("cloud_agent.application.compute.compute_steps.deliver_event", deliver)
    return sent


async def _silent(store, hosts, monkeypatch, db, *, pool: bool, silent: str = "host"):
    """A server whose deployment succeeds and whose Host, or sandbox manager, is not reached."""
    r = await rig(store, hosts, monkeypatch)
    if silent == "host":

        async def deploy(_node, profile, intent, _token):
            return BootstrapResult(
                ready=True, host=intent.host, deployment_sha=profile.deployment_sha
            )

        r.bootstrap.deploy.side_effect = deploy
    else:
        r.sandbox_manager.health.side_effect = SandboxManagerError(503, "unreachable")
    ended = r.observation.model_copy(update={"state": "terminated", "nodes": ()})

    async def release(ref, _intent):
        r.provider.inspect.return_value = ended
        return ProviderReceipt(outcome="confirmed", resource=ref, observation=ended)

    r.provider.release.side_effect = release
    if pool:
        async with db.acquire() as conn:
            for connection, provider in (("lab", "fixture"), ("key", "existing_ssh")):
                await conn.execute(
                    """INSERT INTO agent_compute_connections
                       (id,name,provider_id,secret_ciphertext,status)
                       VALUES ($1,$1,$2,'ciphertext','verified')""",
                    connection,
                    provider,
                )
            await conn.execute(
                "UPDATE agent_compute_allocations SET connection_id='lab',ssh_connection_id='key'"
            )
            await conn.execute(
                """INSERT INTO agent_cloudlab_autoscaling_members (allocation_id,deployment_profile)
                   VALUES ($1,'test')""",
                r.op["allocation_id"],
            )
    return r


async def _minutes_pass(r, db, minutes: int, *, step: int = 5) -> dict:
    """Run the acquisition every ``step`` minutes of its own clock."""
    operation = await r.repo.get_operation(r.op["id"])
    for _ in range(minutes // step):
        async with db.acquire() as conn:
            await conn.execute(
                """UPDATE agent_compute_operations SET next_attempt_at=NOW(),
                   result=CASE WHEN result ? 'host_looked_at' THEN jsonb_set(
                       result,'{host_looked_at}',to_jsonb(
                           ((result->>'host_looked_at')::timestamptz
                            -make_interval(mins=>$1))::text)) ELSE result END""",
                step,
            )
        if (await r.repo.get_operation(r.op["id"]))["state"] not in {"pending", "waiting"}:
            break
        operation = await run_next(r)
    return operation


@pytest.mark.parametrize("silent", ["host", "sandbox manager"])
async def test_a_pools_server_that_is_never_reached_is_released(
    silent, host_pool_db, host_pool_store, hosts, monkeypatch, alerts
):
    r = await _silent(host_pool_store, hosts, monkeypatch, host_pool_db, pool=True, silent=silent)
    waiting = await _minutes_pass(r, host_pool_db, 30)
    assert waiting["state"] == "waiting"
    r.provider.release.assert_not_awaited()

    ended = await _minutes_pass(r, host_pool_db, 5)
    assert (ended["state"], ended["result"]["gave_up"]) == ("failed", "host_not_answering")
    assert "did not reach this server's Host within 30 minutes" in ended["message"]
    r.provider.release.assert_awaited_once()
    r.provider.acquire.assert_awaited_once()
    row = await r.repo.get_allocation(r.op["allocation_id"])
    assert (row["observed_state"], row["autoscaling_member_state"]) == ("terminated", "released")
    # It counts as a failed server, so a pool whose servers all end like this stops.
    [member] = (await r.repo.get_cloudlab_autoscaling())["members"]
    assert member["latest_acquire_server_failed"]
    assert alerts == []


_WORK = {
    "a chat": """INSERT INTO agent_sandboxes
                 (id,user_id,origin_thread_id,host,container_name,runtime_id,execution_profile,state)
                 SELECT 'group','u1',thread_id,$1,'container','claude-code','trusted-v1','stopped'
                 FROM agent_jobs LIMIT 1""",
    # An earlier run ended its hold, and stopped before it could record that the server is ready.
    "an earlier opening": """UPDATE agent_compute_operations
                             SET result=result||'{"host_opened":true}' WHERE $1::text<>''""",
    # As above, but nothing was recorded. This run holds the Host again.
    "an unrecorded opening": """DELETE FROM agent_host_admission_holds
                                WHERE purpose='bootstrap' AND host=$1""",
    "a used slot": "UPDATE agent_runner_hosts SET slots_used=1 WHERE host=$1",
    "the global location": "UPDATE agent_runner_policy SET active_host=$1",
}


@pytest.mark.parametrize("work", _WORK)
async def test_a_pools_server_that_may_hold_work_is_kept(
    work, host_pool_db, host_pool_store, hosts, monkeypatch, alerts
):
    r = await _silent(
        host_pool_store, hosts, monkeypatch, host_pool_db, pool=True, silent="sandbox manager"
    )
    await create_job(host_pool_store)
    await _minutes_pass(r, host_pool_db, 30)
    [host] = (await r.repo.get_allocation(r.op["allocation_id"]))["hosts"]
    async with host_pool_db.acquire() as conn:
        await conn.execute(_WORK[work], host["host"])

    ended = await _minutes_pass(r, host_pool_db, 10)

    r.provider.release.assert_not_awaited()
    assert ended["state"] == "blocked"
    assert ended["result"]["blocked_reasons"][0]["code"] == "host_not_answering"
    assert alerts == [("compute_operation_failing", "acquire stopped: host_not_answering")]


async def test_an_administrators_server_is_kept_and_a_retry_waits_again(
    host_pool_db, host_pool_store, hosts, monkeypatch, alerts
):
    r = await _silent(host_pool_store, hosts, monkeypatch, host_pool_db, pool=False)
    ended = await _minutes_pass(r, host_pool_db, 40)
    assert ended["state"] == "blocked"
    assert "Retry to wait 30 more minutes" in ended["message"]
    r.provider.release.assert_not_awaited()
    assert alerts == [("compute_operation_failing", "acquire stopped: host_not_answering")]

    await r.repo.retry_operation(r.op["id"])
    assert (await _minutes_pass(r, host_pool_db, 30))["state"] == "waiting"

    # The Host comes up after all.
    [host] = (await r.repo.get_allocation(r.op["allocation_id"]))["hosts"]
    await hosts.register_host(
        host=host["host"], credential_hash=hash_secret("host-credential"), slots_total=2
    )
    await hosts.record_host_heartbeat(host=host["host"])
    assert (await _minutes_pass(r, host_pool_db, 5))["state"] == "succeeded"
    assert len(alerts) == 1


async def test_a_release_that_has_begun_goes_on_though_the_host_reports_now(
    host_pool_db, host_pool_store, hosts, monkeypatch, alerts
):
    """Its DELETE may still take effect, so the Host must not take work."""
    r = await _silent(host_pool_store, hosts, monkeypatch, host_pool_db, pool=True)
    release = r.provider.release.side_effect

    async def unconfirmed(ref, _intent):
        return ProviderReceipt(outcome="unknown", resource=ref)

    r.provider.release.side_effect = unconfirmed
    pending = await _minutes_pass(r, host_pool_db, 35)
    assert (pending["state"], pending["step"]) == ("waiting", "releasing_failed")
    [host] = (await r.repo.get_allocation(r.op["allocation_id"]))["hosts"]
    await hosts.register_host(
        host=host["host"], credential_hash=hash_secret("host-credential"), slots_total=2
    )
    await hosts.record_host_heartbeat(host=host["host"])
    r.provider.release.side_effect = release
    assert (await _minutes_pass(r, host_pool_db, 5))["state"] == "failed"
    async with host_pool_db.acquire() as conn:
        # Its credential ends with the server.
        assert not await conn.fetchval(
            "SELECT credential_hash IS NOT NULL FROM agent_runner_hosts WHERE host=$1", host["host"]
        )

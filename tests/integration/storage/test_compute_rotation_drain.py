"""What a move of a whole server lets finish before it stops the old one."""

from __future__ import annotations

import pytest
from tests.integration.storage.test_compute_rotation_capacity import move, rig, settle
from tests.support.agent_jobs import create_job

pytestmark = [pytest.mark.dbtest, pytest.mark.asyncio]


async def _environment_run(pool, host: str) -> None:
    async with pool.acquire() as conn:
        await conn.execute("INSERT INTO agent_environment_bindings (id, user_id) VALUES ('b', 'u')")
        await conn.execute(
            "INSERT INTO agent_environment_runs (id, user_id, repo, base_sha, binding_id, host,"
            " state, lease_generation, lease_expires_at, started_at) VALUES "
            "('run', 'u', 'o/r', 'sha', 'b', $1, 'running', 1, "
            "NOW() + INTERVAL '5 minutes', NOW())",
            host,
        )


async def _sign_in(pool, host: str) -> None:
    async with pool.acquire() as conn:
        await conn.execute(
            "INSERT INTO agent_sign_in_slots (id, host, expires_at) "
            "VALUES ('s', $1, NOW() + INTERVAL '5 minutes')",
            host,
        )


async def _fork(pool, store, host: str) -> None:
    job = await create_job(store)
    async with pool.acquire() as conn:
        await conn.execute(
            "INSERT INTO agent_sandboxes (id, user_id, origin_thread_id, host, container_name,"
            " container_id, runtime_id, execution_profile, state) VALUES "
            "('box', 'user-1', $1, $2, 'box', 'container', 'claude-code', 'trusted-v1', 'running')",
            job["thread_id"],
            host,
        )
        await conn.execute(
            "INSERT INTO agent_session_forks (id, user_id, idempotency_key, sandbox_id,"
            " sandbox_generation, container_id, runtime_id, source_thread_id, source_job_id,"
            " source_native_session_id, source_activation_generation, target_thread_id,"
            " target_resident_slot_id, coordinator_token, coordinator_lease_expires_at) VALUES "
            "('fork', 'user-1', 'k', 'box', 1, 'container', 'claude-code', $1, $2, 'n', 1, $1,"
            " 1, 'token', NOW() + INTERVAL '5 minutes')",
            job["thread_id"],
            job["id"],
        )


#: How each kind of work ends: by itself, or by a lease nobody renewed.
_ENDS = {
    "environment run": "UPDATE agent_environment_runs SET state = 'succeeded', cleanup_complete = TRUE",
    "sign-in": "DELETE FROM agent_sign_in_slots",
    "fork": "UPDATE agent_session_forks SET coordinator_lease_expires_at = NOW()",
}


@pytest.mark.parametrize("work", _ENDS)
async def test_the_old_server_is_stopped_once_work_beside_turns_has_ended(
    host_pool_db, host_pool_store, hosts, monkeypatch, work
):
    r = await rig(host_pool_db, host_pool_store, hosts, monkeypatch)
    if work == "environment run":
        await _environment_run(host_pool_db, r.host)
    elif work == "sign-in":
        await _sign_in(host_pool_db, r.host)
    else:
        await _fork(host_pool_db, host_pool_store, r.host)
    stopped = []
    stop = r.nodes.stop

    async def stopping(node, *args, **kwargs):
        stopped.append(node.display_name)
        return await stop(node, *args, **kwargs)

    monkeypatch.setattr(r.nodes, "stop", stopping)
    await move(r)
    await settle(r, host_pool_db, passes=25)
    [waiting] = [op for op in await r.repo.list_operations() if op["kind"] == "rotate"]
    assert "first-1" not in stopped, f"stopped under the {work}: {stopped}"
    assert (waiting["state"], waiting["step"]) == ("waiting", "waiting_for_idle")
    assert "1 environment run, sign-in or fork" in waiting["message"]

    async with host_pool_db.acquire() as conn:
        await conn.execute(_ENDS[work])
    await settle(r, host_pool_db, passes=25)

    assert "first-1" in stopped

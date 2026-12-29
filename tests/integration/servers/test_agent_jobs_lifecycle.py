"""End-to-end agent job lifecycle over the real Postgres-backed store.

The router over a real ``Storage``, so the HTTP layer and the fencing SQL are
exercised together, a reaped attempt's still-valid token included.
"""

from __future__ import annotations

import asyncio
import contextlib
from typing import Any

import pytest
import pytest_asyncio
from fastapi import FastAPI
from httpx import ASGITransport, AsyncClient
from tests.support.db import assert_pool_idle
from tests.support.model_connections import (
    OWNER_ID,
    use_test_cipher,
    verified_connection,
)
from tests.support.owners import CONNECTION_ID, CONNECTION_MODELS, on_connection
from tests.support.services import use_services
from tests.support.stand_in_manager import stand_in_manager

from cloud_agent.accounts.agent_access import AgentAccess
from cloud_agent.api import routes as agent_jobs_router, worker
from cloud_agent.api._owner_auth import authenticate_agent_owner
from cloud_agent.api.deps import (
    get_agent_app_credentials,
    get_owner_directory,
    get_storage,
)
from cloud_agent.api.errors import install_domain_errors
from cloud_agent.api.hosts import authenticate_host
from cloud_agent.sandbox_manager import sandbox_manager_routing
from cloud_agent.storage.assembly import Storage
from cloud_agent.workers.attempts import reap_expired_attempts
from cloud_agent.workers.environment_maintenance import run_environment_maintenance
from cloud_agent_shared.shared_protocol import (
    SHARED_SANDBOX_CAPABILITY,
    SHARED_SANDBOX_HELPER_PINS,
    SHARED_SANDBOX_RUNTIME_PINS,
    shared_deployment_capability,
)

pytestmark = [pytest.mark.dbtest, pytest.mark.asyncio]

_OWNER = OWNER_ID
_TEST_MODEL = "glm-5.1"


def _claim_body(worker_id: str) -> dict[str, Any]:
    return {
        "worker_id": worker_id,
        "attestation": {
            "sandbox_image_digest": "sha256:lifecycle-test-image",
            "runner_capabilities": [
                SHARED_SANDBOX_CAPABILITY,
                shared_deployment_capability("test-deployment"),
            ],
            "runtime_versions": dict(SHARED_SANDBOX_RUNTIME_PINS),
            "helper_versions": dict(SHARED_SANDBOX_HELPER_PINS),
        },
    }


class _FakeOwners:
    """Explicit Agent access, the only question job creation asks the directory."""

    async def agent_access(self, user_id: str) -> AgentAccess:
        return AgentAccess(allowed=True, permissions=["agent.use"])


@pytest_asyncio.fixture()
async def api(monkeypatch, db):
    """Mount the router over a real Storage with auth stubbed."""
    monkeypatch.setenv("AGENT_CONTROL_TOKEN_SECRET", "lifecycle-test-secret")
    monkeypatch.setenv("AGENT_REPO_ALLOWLIST", "owner/name")
    monkeypatch.setenv("AGENT_MODEL_CONNECTIONS_ENABLED", "true")
    use_test_cipher(monkeypatch)

    store = Storage(db)
    # The owner's verified connection, the one `on_connection` names.
    await verified_connection(
        store,
        _OWNER,
        connection_id=CONNECTION_ID,
        models=tuple(dict.fromkeys((_TEST_MODEL, *CONNECTION_MODELS))),
    )
    await store.host_pool.register_host(
        host="runner-test",
        credential_hash="test-credential-hash",
        capabilities=[SHARED_SANDBOX_CAPABILITY],
        slots_total=4,
    )
    await store.host_pool.record_host_heartbeat(
        host="runner-test",
        capabilities=[SHARED_SANDBOX_CAPABILITY],
    )

    app = FastAPI()
    use_services(app)
    app.include_router(agent_jobs_router.router)
    install_domain_errors(app)
    app.dependency_overrides[get_storage] = lambda: store
    app.dependency_overrides[get_owner_directory] = _FakeOwners
    app.dependency_overrides[get_agent_app_credentials] = lambda: None
    app.dependency_overrides[authenticate_agent_owner] = lambda: {
        "user_id": _OWNER,
        "role": "free",
        "authenticated": True,
    }
    # /worker/claim is machine-to-machine; stand in for an enrolled host credential.
    app.dependency_overrides[authenticate_host] = lambda: {
        "host": "runner-test",
        "credential_hash": "test-credential-hash",
    }

    transport = ASGITransport(app=app)
    async with AsyncClient(transport=transport, base_url="http://test") as client:
        yield client, store, db


async def test_reaped_worker_token_is_rejected_end_to_end(api):
    """A zombie worker's token parses but every write is fenced out with 409."""
    client, store, pool = api

    created = await client.post(
        "/v1/agent/jobs",
        json=on_connection({"repo": "owner/name", "task_prompt": "slow task", "model": "glm-5.1"}),
    )
    job_id = created.json()["id"]
    claim = await client.post("/v1/agent/worker/claim", json=_claim_body("w1"))
    zombie_auth = {"Authorization": f"Bearer {claim.json()['worker_token']}"}
    attempt_id = claim.json()["attempt_id"]

    # The lease expires and the reaper requeues the job as a new attempt.
    async with pool.acquire() as conn:
        await conn.execute(
            "UPDATE agent_attempts SET lease_expires_at = NOW() - INTERVAL '1 second' "
            "WHERE id = $1",
            attempt_id,
        )
    actions = await store.attempt_commands.reap_expired(max_attempts=3)
    assert actions[0]["action"] == "queued"

    # Every remaining worker write path of the zombie is now rejected.
    for path, payload in (
        (f"/v1/agent/worker/jobs/{job_id}/heartbeat", {}),
        (
            f"/v1/agent/worker/jobs/{job_id}/events:batch",
            {"events": [{"event_type": "message", "event_seq": 1}]},
        ),
        (f"/v1/agent/worker/jobs/{job_id}/finish", {"state": "succeeded"}),
    ):
        response = await client.post(path, json=payload, headers=zombie_auth)
        assert response.status_code == 409, path

    # A fresh worker takes over and can write.
    retry = await client.post("/v1/agent/worker/claim", json=_claim_body("w2"))
    assert retry.json()["attempt_no"] == 2
    live_auth = {"Authorization": f"Bearer {retry.json()['worker_token']}"}
    assert (
        await client.post(
            f"/v1/agent/worker/jobs/{job_id}/events:batch",
            json={
                "events": [{"event_type": "message", "payload": {"text": "retry"}, "event_seq": 1}]
            },
            headers=live_auth,
        )
    ).status_code == 201

    # The supersede is visible to the owner as an append-only control event.
    events = (await client.get(f"/v1/agent/jobs/{job_id}/events")).json()["events"]
    assert [event["event_type"] for event in events] == ["attempt_superseded", "message"]


async def test_a_turn_waits_unspent_while_its_host_refuses_the_credential(api, monkeypatch):
    """From the claim that found it out to the claim after the host's update."""
    client, store, pool = api
    created = await client.post(
        "/v1/agent/jobs",
        json=on_connection({"repo": "owner/name", "task_prompt": "go on", "model": "glm-5.1"}),
    )
    job_id = created.json()["id"]
    credentials = {"now": "the-credential-the-host-has"}
    monkeypatch.setattr(
        sandbox_manager_routing, "sandbox_manager_token", lambda *, host: credentials["now"]
    )

    async def due() -> None:
        await pool.execute("UPDATE agent_jobs SET claim_retry_at = NULL WHERE id = $1", job_id)

    with stand_in_manager(credentials["now"]) as url:
        client._transport.app.dependency_overrides[authenticate_host] = lambda: {
            "host": "runner-test",
            "credential_hash": "test-credential-hash",
            "sandbox_manager_url": url,
        }
        first = (await client.post("/v1/agent/worker/claim", json=_claim_body("w1"))).json()
        assert first["attempt_no"] == 1

        # The control plane is replaced: its credential is another, and it knows no host yet.
        credentials["now"] = "the-credential-after-the-update"
        await sandbox_manager_routing.close_sandbox_manager_clients()
        released = await client.post(
            f"/v1/agent/worker/jobs/{job_id}/release",
            json={"reason": "control_plane_unavailable"},
            headers={"Authorization": f"Bearer {first['worker_token']}"},
        )
        assert released.status_code == 200, released.text
        for _ in range(5):
            await due()
            claim = await client.post("/v1/agent/worker/claim", json=_claim_body("w1"))
            assert (claim.status_code, claim.json()) == (200, None)
        await store.attempt_commands.reap_expired(max_attempts=3)
        assert (await store.conversation_queries.get_job(job_id))["state"] == "queued"
        attempts = "SELECT COUNT(*) FROM agent_attempts WHERE job_id = $1"
        assert await pool.fetchval(attempts, job_id) == 1

        # The host's update gives it the credential, and nothing else has to be told.
        credentials["now"] = "the-credential-the-host-has"
        second = (await client.post("/v1/agent/worker/claim", json=_claim_body("w1"))).json()
        assert (second["job_id"], second["attempt_no"]) == (job_id, 2)
    await sandbox_manager_routing.close_sandbox_manager_clients()


async def test_a_runners_batch_is_stored_in_order_through_the_real_endpoint(api):
    """One request, the real fence and store: in order, and sent again whole without duplicates."""
    client, _store, pool = api
    created = await client.post(
        "/v1/agent/jobs",
        json=on_connection(
            {"repo": "owner/name", "task_prompt": "batched task", "model": "glm-5.1"}
        ),
    )
    job_id = created.json()["id"]
    claim = await client.post("/v1/agent/worker/claim", json=_claim_body("w1"))
    auth = {"Authorization": f"Bearer {claim.json()['worker_token']}"}
    path = f"/v1/agent/worker/jobs/{job_id}/events:batch"
    batch = {
        "events": [
            {"event_type": "lifecycle", "payload": {"phase": "turn_started"}, "event_seq": 1},
            {"event_type": "message", "payload": {"text": "done"}, "event_seq": 2},
            {"event_type": "tool_use", "payload": {"name": "ls"}, "event_seq": 3},
        ]
    }

    first = await client.post(path, json=batch, headers=auth)
    replay = await client.post(path, json=batch, headers=auth)

    assert first.status_code == replay.status_code == 201
    assert first.json() == replay.json()
    events = (await client.get(f"/v1/agent/jobs/{job_id}/events")).json()["events"]
    assert [(event["seq"], event["event_type"]) for event in events] == [
        (1, "lifecycle"),
        (2, "message"),
        (3, "tool_use"),
    ]

    # Once the lease has run out, a batch is refused whole.
    async with pool.acquire() as conn:
        await conn.execute(
            "UPDATE agent_attempts SET lease_expires_at = NOW() - INTERVAL '1 second' "
            "WHERE id = $1",
            claim.json()["attempt_id"],
        )
    late = {"events": [{"event_type": "message", "payload": {"text": "late"}, "event_seq": 4}]}
    assert (await client.post(path, json=late, headers=auth)).status_code == 409
    events = (await client.get(f"/v1/agent/jobs/{job_id}/events")).json()["events"]
    assert len(events) == 3


async def test_environment_maintenance_lock_does_not_delay_attempt_reaper(api, monkeypatch):
    """A real maintenance query blocked on PostgreSQL cannot hold up lease recovery."""
    client, store, pool = api
    created = await client.post(
        "/v1/agent/jobs",
        json=on_connection(
            {"repo": "owner/name", "task_prompt": "lock test", "model": _TEST_MODEL}
        ),
    )
    assert created.status_code == 201
    claim = await client.post("/v1/agent/worker/claim", json=_claim_body("lock-test"))
    attempt_id = claim.json()["attempt_id"]
    async with pool.acquire() as conn:
        await conn.execute(
            "UPDATE agent_attempts SET lease_expires_at=NOW()-INTERVAL '1 second' WHERE id=$1",
            attempt_id,
        )

    maintenance_completed = asyncio.Event()
    original_maintenance = store.environments.maintain_environments

    async def observed_maintenance() -> None:
        await original_maintenance()
        maintenance_completed.set()

    monkeypatch.setattr(store.environments, "maintain_environments", observed_maintenance)

    lock_connection = await pool.acquire()
    lock_transaction = lock_connection.transaction()
    await lock_transaction.start()
    await lock_connection.execute("LOCK TABLE agent_environment_runs IN ACCESS EXCLUSIVE MODE")
    lock_held = True
    maintenance_task = asyncio.create_task(
        run_environment_maintenance(
            store.environments,
            store.environment_snapshots,
            interval_seconds=0.001,
            deadline_seconds=10,
        ),
        name="dbtest-environment-maintenance",
    )
    reaper_task: asyncio.Task[None] | None = None
    try:
        async with asyncio.timeout(3):
            while not await pool.fetchval(
                """
                SELECT EXISTS (
                    SELECT 1 FROM pg_stat_activity
                    WHERE datname = current_database()
                      AND state = 'active'
                      AND wait_event_type = 'Lock'
                      AND query LIKE 'UPDATE agent_environment_runs SET state=%'
                )
                """
            ):
                await asyncio.sleep(0.005)

        reaper_task = asyncio.create_task(
            reap_expired_attempts(
                store,
                interval_seconds=0.01,
                max_attempts=3,
            ),
            name="dbtest-attempt-reaper",
        )
        async with asyncio.timeout(3):
            while (
                await pool.fetchval("SELECT status FROM agent_attempts WHERE id=$1", attempt_id)
                != "superseded"
            ):
                await asyncio.sleep(0.01)

        await lock_transaction.commit()
        lock_held = False
        await pool.release(lock_connection)
        lock_connection = None
        async with asyncio.timeout(3):
            await maintenance_completed.wait()
    finally:
        if lock_connection is not None:
            if lock_held:
                with contextlib.suppress(Exception):
                    await lock_transaction.rollback()
            await pool.release(lock_connection)
        tasks = [maintenance_task]
        if reaper_task is not None:
            tasks.append(reaper_task)
        for task in tasks:
            task.cancel()
        await asyncio.gather(*tasks, return_exceptions=True)

    assert await pool.fetchval("SELECT status FROM agent_attempts WHERE id=$1", attempt_id) == (
        "superseded"
    )
    assert maintenance_completed.is_set(), "releasing the lock must let maintenance finish"
    await assert_pool_idle(pool, "worker shutdown must return every pool connection")


async def test_a_claim_the_database_holds_up_goes_back_to_the_queue(api, monkeypatch):
    """The host stops waiting for a claim, so a late one is returned, not left to its lease."""
    client, _store, pool = api
    monkeypatch.setattr(worker, "CLAIM_HAND_OVER_DEADLINE_S", 1.0)
    created = await client.post(
        "/v1/agent/jobs",
        json=on_connection({"repo": "owner/name", "task_prompt": "slow", "model": _TEST_MODEL}),
    )
    job_id = created.json()["id"]
    async with asyncio.timeout(10), pool.acquire() as conn, conn.transaction():
        # The hand-over reads this table once the claim has committed.
        await conn.execute("LOCK TABLE agent_job_attachments IN ACCESS EXCLUSIVE MODE")
        late = await client.post("/v1/agent/worker/claim", json=_claim_body("w1"))

    assert late.status_code == 503, late.text
    assert late.json()["detail"]["error"]["type"] == "claim_failed"
    states = "SELECT j.state, a.status FROM agent_jobs j JOIN agent_attempts a ON a.job_id = j.id"
    assert [tuple(row) for row in await pool.fetch(states)] == [("queued", "aborted")]

    await pool.execute("UPDATE agent_jobs SET claim_retry_at = NULL WHERE id = $1", job_id)
    retry = await client.post("/v1/agent/worker/claim", json=_claim_body("w2"))
    assert retry.json()["job_id"] == job_id
    await assert_pool_idle(pool, "a hand-over cut short must return its pool connection")


async def test_cancel_running_job_is_delivered_via_heartbeat_and_the_next_event_upload(api):
    """Owner cancel surfaces to the worker on both routes; the worker performs the transition."""
    client, _store, _pool = api

    created = await client.post(
        "/v1/agent/jobs",
        json=on_connection({"repo": "owner/name", "task_prompt": "long task", "model": "glm-5.1"}),
    )
    job_id = created.json()["id"]
    claim = await client.post("/v1/agent/worker/claim", json=_claim_body("w1"))
    auth = {"Authorization": f"Bearer {claim.json()['worker_token']}"}
    batch = f"/v1/agent/worker/jobs/{job_id}/events:batch"

    def message(seq: int) -> dict[str, Any]:
        return {"event_type": "message", "payload": {"text": f"part {seq}"}, "event_seq": seq}

    answers = [await client.post(batch, json={"events": [message(1)]}, headers=auth)]
    cancel = await client.post(f"/v1/agent/jobs/{job_id}/cancel")
    assert cancel.status_code == 200
    assert cancel.json()["state"] == "running"
    assert cancel.json()["cancel_requested"] is True
    # The upload route answers the owner's Stop over the real store, as the heartbeat does.
    answers.append(await client.post(batch, json={"events": [message(2)]}, headers=auth))
    beat = await client.post(f"/v1/agent/worker/jobs/{job_id}/heartbeat", json={}, headers=auth)

    assert [answer.status_code for answer in answers] == [201] * 2
    assert [answer.json()["cancel_requested"] for answer in answers] == [False, True]
    assert beat.json()["cancel_requested"] is True
    events = (await client.get(f"/v1/agent/jobs/{job_id}/events")).json()["events"]
    assert [event["seq"] for event in events] == [1, 2]

    finish = await client.post(
        f"/v1/agent/worker/jobs/{job_id}/finish", json={"state": "cancelled"}, headers=auth
    )
    assert finish.status_code == 200
    assert (await client.get(f"/v1/agent/jobs/{job_id}")).json()["state"] == "cancelled"


async def test_a_success_reported_before_settlement_is_refused_and_changes_nothing(api):
    """The turn stays with its host, which can still finish it another way."""
    client, _store, _pool = api
    created = await client.post(
        "/v1/agent/jobs",
        json=on_connection({"repo": "owner/name", "task_prompt": "early", "model": _TEST_MODEL}),
    )
    job_id = created.json()["id"]
    claim = await client.post("/v1/agent/worker/claim", json=_claim_body("w1"))
    auth = {"Authorization": f"Bearer {claim.json()['worker_token']}"}
    finish = f"/v1/agent/worker/jobs/{job_id}/finish"

    early = await client.post(finish, json={"state": "succeeded"}, headers=auth)

    assert early.status_code == 409, early.text
    assert early.json()["detail"]["error"]["type"] == "turn_not_settled"
    assert (await client.get(f"/v1/agent/jobs/{job_id}")).json()["state"] == "running"
    failed = await client.post(finish, json={"state": "failed"}, headers=auth)
    assert failed.status_code == 200, failed.text

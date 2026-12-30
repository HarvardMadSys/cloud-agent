"""A turn whose sandbox reservation is refused, over the real store and the host's own request."""

from __future__ import annotations

from typing import Any

import pytest
from fastapi import FastAPI
from httpx import ASGITransport, AsyncClient, Response
from tests.support.agent_jobs import (
    SHARED_HOST_CAPABILITIES,
    claim_job,
    create_job,
    expire_attempt,
    job_events,
    reserve_shared_chat,
)
from tests.support.follow_ups import append_follow_up
from tests.support.session_forks import run_turn

from cloud_agent.api import routes
from cloud_agent.api.deps import get_storage
from cloud_agent.domain.file_restores import asked_at
from cloud_agent.storage.assembly import Storage
from cloud_agent.tokens import mint_worker_token

pytestmark = [pytest.mark.dbtest, pytest.mark.asyncio]

_HOST = "shared-runner"
_NEW_SANDBOX = {
    "sandbox_id": "asbx_" + "1" * 32,
    "container_name": "shared-chat-new",
    "sandbox_image_digest": "sha256:shared-image",
}


@pytest.fixture(autouse=True)
def _token_secret(monkeypatch):
    monkeypatch.setenv("AGENT_CONTROL_TOKEN_SECRET", "reservation-test-secret")


async def _enrol(store: Storage, capabilities: list[str] = SHARED_HOST_CAPABILITIES) -> None:
    await store.host_pool.register_host(
        host=_HOST,
        credential_hash="test-credential-hash",
        capabilities=capabilities,
        slots_total=4,
    )
    await _heartbeat(store, capabilities)


async def _heartbeat(store: Storage, capabilities: list[str] = SHARED_HOST_CAPABILITIES) -> None:
    await store.host_pool.record_host_heartbeat(
        host=_HOST, capabilities=capabilities, sandbox_image_digest="sha256:shared-image"
    )


async def _claim(store: Storage) -> dict[str, Any] | None:
    return await claim_job(
        store,
        worker_id="w",
        lease_ttl_seconds=120,
        host=_HOST,
        host_credential_hash="test-credential-hash",
    )


async def _claimed(store: Storage) -> dict[str, Any]:
    claim = await _claim(store)
    assert claim is not None
    return claim


async def _reserve(store: Storage, claim: dict[str, Any], sandbox: dict[str, Any]) -> Response:
    app = FastAPI()
    app.include_router(routes.router)
    app.dependency_overrides[get_storage] = lambda: store
    token = mint_worker_token(
        job_id=claim["id"],
        attempt_id=claim["attempt_id"],
        lease_generation=claim["lease_generation"],
    )
    async with AsyncClient(transport=ASGITransport(app=app), base_url="http://test") as client:
        return await client.post(
            f"/v1/agent/worker/jobs/{claim['id']}/sandbox/reserve",
            headers={"Authorization": f"Bearer {token}"},
            json={
                "host": _HOST,
                "execution_profile": "trusted-v1",
                "runtime_id": "claude-code",
                "runtime_version": claim.get("runtime_version"),
                **sandbox,
            },
        )


async def _next_message(store: Storage, pool: Any) -> tuple[dict, dict[str, Any], dict[str, Any]]:
    """A chat with one settled turn, its next turn claimed, and what the host reserves for it."""
    job, first, sandbox = await reserve_shared_chat(store)
    await run_turn(store, job, first, sandbox)
    await append_follow_up(pool, parent_job_id=job["id"], user_id=job["user_id"], prompt="next")
    fields = (
        "sandbox_id",
        "container_name",
        "sandbox_image_digest",
        "runtime_version",
        "resident_slot_capacity",
        "memory_limit",
        "cpu_limit",
        "disk_limit_mib",
        "stop_timeout_seconds",
    )
    return job, await _claimed(store), {key: sandbox[key] for key in fields}


async def _state(pool: Any, claim: dict[str, Any]) -> tuple[str, str]:
    """The turn's state and its claimed attempt's."""
    row = await pool.fetchrow(
        "SELECT j.state, a.status FROM agent_attempts a JOIN agent_jobs j ON j.id = a.job_id "
        "WHERE a.id = $1",
        claim["attempt_id"],
    )
    return row["state"], row["status"]


async def _assert_returned_for(
    store: Storage, pool: Any, claim: dict[str, Any], reason: str
) -> None:
    """For ``reason``, and without a wait: a claim refuses the turn until the reason has passed."""
    waits = "SELECT claim_retry_at FROM agent_jobs WHERE id = $1"
    assert await pool.fetchval(waits, claim["id"]) is None
    events = await job_events(store, claim["id"])
    assert [event["payload"] for event in events if event["event_type"] == "attempt_aborted"] == [
        {"reason": reason}
    ]


async def test_a_new_chat_goes_back_when_its_host_drains_after_the_claim(db):
    store = Storage(db)
    await _enrol(store)
    await create_job(store)
    claim = await _claimed(store)
    assert await store.host_pool.set_host_status(host=_HOST, status="draining") == "ok"

    refused = await _reserve(store, claim, _NEW_SANDBOX)

    # A 409, which makes the host stop.
    assert refused.status_code == 409, refused.text
    assert refused.json()["detail"]["error"]["type"] == "host_not_online"
    assert await _state(db, claim) == ("queued", "aborted")
    await _assert_returned_for(store, db, claim, "host_not_online")
    # The host that refused it does not get it back while it drains.
    assert await _claim(store) is None

    assert await store.host_pool.set_host_status(host=_HOST, status="online") == "ok"
    again = await _claimed(store)
    assert again["id"] == claim["id"]
    reserved = await _reserve(store, again, _NEW_SANDBOX)
    assert reserved.status_code == 200, reserved.text


async def test_a_message_goes_back_when_its_chat_is_forked_after_the_claim(db):
    store = Storage(db)
    job, claim, sandbox = await _next_message(store, db)
    assert await store.session_fork.prepare_session_fork(
        source_job_id=job["id"], user_id=job["user_id"], idempotency_key="fork"
    )

    refused = await _reserve(store, claim, sandbox)

    assert refused.status_code == 409, refused.text
    assert refused.json()["detail"]["error"]["type"] == "fork_in_progress"
    assert await _state(db, claim) == ("queued", "aborted")
    await _assert_returned_for(store, db, claim, "fork_in_progress")
    # No host gets the turn while the Fork copies the chat.
    assert await _claim(store) is None

    assert await store.session_fork.reap_stalled_session_forks(stall_seconds=0)
    again = await _claimed(store)
    assert again["id"] == claim["id"]
    reserved = await _reserve(store, again, sandbox)
    assert reserved.status_code == 200, reserved.text


async def test_a_returned_turn_keeps_all_its_attempts(db):
    store = Storage(db)
    await _enrol(store)
    await create_job(store)
    for _ in range(3):
        returned = await _claimed(store)
        await store.host_pool.set_host_status(host=_HOST, status="draining")
        assert (await _reserve(store, returned, _NEW_SANDBOX)).status_code == 409
        await store.host_pool.set_host_status(host=_HOST, status="online")

    lapsed = await _claimed(store)
    await expire_attempt(db, store, lapsed["attempt_id"])
    actions = await store.attempt_commands.reap_expired(max_attempts=2)

    assert [action["action"] for action in actions] == ["queued"]


async def test_a_refusal_that_lasts_leaves_the_turn_to_its_lease(db):
    """Returned to the queue, the turn would be claimed and refused again without end."""
    store = Storage(db)
    _job, claim, sandbox = await _next_message(store, db)

    refused = await _reserve(store, claim, {**sandbox, "container_name": "another-container"})

    assert refused.status_code == 409, refused.text
    assert "immutable identity" in refused.json()["detail"]
    assert await _state(db, claim) == ("running", "running")


async def test_an_online_host_without_shared_sandboxes_leaves_the_turn_to_its_lease(db):
    """A claim does not read this off the host's row, so it would hand the turn out again."""
    store = Storage(db)
    await _enrol(store)
    await create_job(store)
    claim = await _claimed(store)
    await _heartbeat(store, capabilities=[])

    refused = await _reserve(store, claim, _NEW_SANDBOX)

    assert refused.status_code == 409, refused.text
    assert refused.json()["detail"] == "host has not advertised shared-sandbox-v1"
    assert await _state(db, claim) == ("running", "running")


async def test_a_refused_reservation_whose_lease_is_gone_says_so(db):
    """The reaper has decided the turn by then, so there is nothing left to return."""
    store = Storage(db)
    await _enrol(store)
    await create_job(store)
    claim = await _claimed(store)
    await store.host_pool.set_host_status(host=_HOST, status="draining")
    release_claim = store.attempt_commands.release_claim

    async def release_after_the_lease_ran_out(**fence: Any) -> bool:
        await expire_attempt(db, store, claim["attempt_id"])
        return await release_claim(**fence)

    store.attempt_commands.release_claim = release_after_the_lease_ran_out

    refused = await _reserve(store, claim, _NEW_SANDBOX)

    assert refused.status_code == 409, refused.text
    assert refused.json()["detail"]["error"]["type"] == "lease_lost"
    assert await _state(db, claim) == ("running", "running")


async def test_a_reservation_says_whether_a_restore_of_the_files_has_no_end(db):
    store = Storage(db)
    await _enrol(store)
    job, claim, sandbox = await _next_message(store, db)
    before = (await _reserve(store, claim, sandbox)).json()
    begun = await store.file_restores.begin(
        restore_id="r1",
        sandbox_id=sandbox["sandbox_id"],
        thread_id=job["thread_id"],
        job_id=job["id"],
        reverses=None,
        point="0123456789abcdef",
    )
    after = (await _reserve(store, claim, sandbox)).json()
    assert (before["restores_unanswered"], after["restores_unanswered"]) == (False, True)
    asked = asked_at(begun.restore)
    assert before["restores_asked_until"] < asked < after["restores_asked_until"]

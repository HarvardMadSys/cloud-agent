"""A runner's batch of events through the worker route."""

from __future__ import annotations

from typing import TYPE_CHECKING

import pytest

# Imported pytest fixtures are intentionally named by test parameters.
# ruff: noqa: F811
from tests.support.jobs import (  # noqa: F401 - shared pytest fixtures
    _api_key_secret,
    _claim_body,
    _create_job,
    client,
    store,
)

if TYPE_CHECKING:
    from httpx import AsyncClient
    from tests.support.fake_storage import (
        FakeStorage,
    )

pytestmark = pytest.mark.asyncio


async def _worker_auth(client: AsyncClient) -> tuple[str, dict[str, str]]:
    """Create a job, claim it as a worker, and return its id and the worker's header."""
    job_id = await _create_job(client)
    claim = await client.post("/v1/agent/worker/claim", json=_claim_body())
    return job_id, {"Authorization": f"Bearer {claim.json()['worker_token']}"}


async def test_worker_batch_stores_events_in_order_and_answers_a_replay_with_their_ids(
    client: AsyncClient, store: FakeStorage
):
    """A batch whose answer was lost is sent again whole, and duplicates nothing."""
    job_id, auth = await _worker_auth(client)
    batch = {
        "events": [
            {"event_type": "lifecycle", "payload": {"phase": "turn_started"}, "event_seq": 1},
            {"event_type": "message", "payload": {"text": "done"}, "event_seq": 2},
        ]
    }
    path = f"/v1/agent/worker/jobs/{job_id}/events:batch"

    first = await client.post(path, json=batch, headers=auth)
    replay = await client.post(path, json=batch, headers=auth)

    assert first.status_code == replay.status_code == 201
    assert first.json() == replay.json() == {"cancel_requested": False}
    assert [(event["client_seq"], event["event_type"]) for event in store.events] == [
        (1, "lifecycle"),
        (2, "message"),
    ]
    assistant = [message["content"] for message in store.messages if message["role"] == "assistant"]
    assert assistant == ["done"]


async def test_worker_question_hint_is_thread_scoped_and_fenced(
    client: AsyncClient, store: FakeStorage, monkeypatch
):
    job_id, auth = await _worker_auth(client)
    hints = []

    async def notify(*, job_id, attempt_id, lease_generation):
        if not store._fenced(attempt_id, lease_generation):
            return False
        job = store.jobs[job_id]
        hints.append((job["user_id"], job["thread_id"]))
        return True

    monkeypatch.setattr(store, "notify_question_change", notify, raising=False)

    response = await client.post(f"/v1/agent/worker/jobs/{job_id}/questions:changed", headers=auth)

    assert response.status_code == 204
    expected = (store.jobs[job_id]["user_id"], store.jobs[job_id]["thread_id"])
    assert hints == [expected]

    store.live_fence = (101, 2)
    stale = await client.post(f"/v1/agent/worker/jobs/{job_id}/questions:changed", headers=auth)
    assert stale.status_code == 409
    assert hints == [expected]


@pytest.mark.parametrize(
    "events",
    [
        [],
        [{"event_type": "message", "payload": {"text": "unnumbered"}}],
        [{"event_type": "message", "event_seq": 2}, {"event_type": "message", "event_seq": 1}],
        [{"event_type": "message", "event_seq": 1}, {"event_type": "message", "event_seq": 1}],
        [{"event_type": "message", "event_seq": seq} for seq in range(1, 102)],
        [{"event_type": "message\nevent: forged", "event_seq": 1}],
    ],
    ids=["empty", "unnumbered", "out_of_order", "repeated", "too_many", "unsafe_type"],
)
async def test_worker_batch_refuses_a_malformed_batch_whole(
    client: AsyncClient, store: FakeStorage, events
):
    job_id, auth = await _worker_auth(client)

    response = await client.post(
        f"/v1/agent/worker/jobs/{job_id}/events:batch", json={"events": events}, headers=auth
    )

    assert response.status_code == 422
    assert store.events == []


async def test_worker_batch_keeps_each_environment_receipt_after_its_events_in_order(
    client: AsyncClient, store: FakeStorage, monkeypatch
):
    """The receipt runs after the commit and in the batch's order, as the single append runs it."""
    job_id, auth = await _worker_auth(client)
    receipts: list[tuple[str, int]] = []

    async def record(_job_id, _attempt_id, _generation, receipt):
        receipts.append((receipt["binding_id"], len(store.events)))
        return True

    monkeypatch.setattr(store, "record_worker_environment_preparation", record, raising=False)
    prepared = {"phase": "environment_prepared", "binding_id": "first"}

    response = await client.post(
        f"/v1/agent/worker/jobs/{job_id}/events:batch",
        json={
            "events": [
                {"event_type": "lifecycle", "payload": prepared, "event_seq": 1},
                {"event_type": "message", "payload": {"text": "between"}, "event_seq": 2},
                {
                    "event_type": "lifecycle",
                    "payload": {**prepared, "binding_id": "second"},
                    "event_seq": 3,
                },
            ]
        },
        headers=auth,
    )

    assert response.status_code == 201
    assert receipts == [("first", 3), ("second", 3)]


async def test_worker_batch_keeps_the_models_a_subscription_cli_listed(
    client: AsyncClient, store: FakeStorage
):
    """Only the model ids, and only for an agent with a vendor; the store fences the job."""
    job_id, auth = await _worker_auth(client)
    listed = {
        "phase": "subscription_models",
        "runtime": "codex",
        "models": ["gpt-6.2-sol", "not a model", 7, "gpt-6.2-sol", "gpt-6-luna"],
    }

    response = await client.post(
        f"/v1/agent/worker/jobs/{job_id}/events:batch",
        json={
            "events": [
                {"event_type": "lifecycle", "payload": listed, "event_seq": 1},
                {
                    "event_type": "lifecycle",
                    "payload": {**listed, "runtime": "opencode"},
                    "event_seq": 2,
                },
                {
                    "event_type": "lifecycle",
                    "payload": {**listed, "models": ["not a model"]},
                    "event_seq": 3,
                },
                {"event_type": "message", "payload": listed, "event_seq": 4},
            ]
        },
        headers=auth,
    )

    assert response.status_code == 201
    assert store.recorded_listed_models == [(job_id, "codex", ("gpt-6.2-sol", "gpt-6-luna"))]


async def test_worker_batch_records_passive_rate_limit_snapshots(
    client: AsyncClient, store: FakeStorage
):
    """Only lifecycle rate_limit events carrying a dict info payload are forwarded."""
    job_id, auth = await _worker_auth(client)
    info = {
        "rateLimits": {
            "primary": {"usedPercent": 35, "windowDurationMins": 300, "resetsAt": 1776105600}
        }
    }

    response = await client.post(
        f"/v1/agent/worker/jobs/{job_id}/events:batch",
        json={
            "events": [
                {
                    "event_type": "lifecycle",
                    "payload": {"phase": "rate_limit", "info": info},
                    "event_seq": 1,
                },
                {
                    "event_type": "lifecycle",
                    "payload": {"phase": "rate_limit", "info": "not-a-dict"},
                    "event_seq": 2,
                },
                {
                    "event_type": "message",
                    "payload": {"phase": "rate_limit", "info": info},
                    "event_seq": 3,
                },
            ]
        },
        headers=auth,
    )

    assert response.status_code == 201
    assert store.recorded_rate_limits == [(job_id, info)]


async def test_worker_batch_names_the_conversation_after_its_agents_name_for_it(
    client: AsyncClient, store: FakeStorage
):
    """Each name is tidied as a title first, and one with no word left is not offered."""
    job_id, auth = await _worker_auth(client)
    named = {"phase": "session_title", "title": '"Rattle language examples."'}

    response = await client.post(
        f"/v1/agent/worker/jobs/{job_id}/events:batch",
        json={
            "events": [
                {"event_type": "lifecycle", "payload": named, "event_seq": 1},
                {
                    "event_type": "lifecycle",
                    "payload": {**named, "title": "\u200b ... \n"},
                    "event_seq": 2,
                },
                {"event_type": "lifecycle", "payload": {**named, "title": 7}, "event_seq": 3},
                {"event_type": "message", "payload": named, "event_seq": 4},
                {
                    "event_type": "lifecycle",
                    "payload": {**named, "title": "word " * 40},
                    "event_seq": 5,
                },
            ]
        },
        headers=auth,
    )

    assert response.status_code == 201
    assert store.adopted_agent_titles == [
        (job_id, "Rattle language examples"),
        (job_id, ("word " * 15).strip() + "…"),
    ]
    assert len(store.events) == 5


@pytest.mark.parametrize("sent", [str(2**63), "9" * 40, "-1", "not-a-number"])
async def test_a_last_event_id_this_server_never_sent_is_ignored(
    client: AsyncClient, store: FakeStorage, sent: str
):
    """It reaches the event query, where a wider number than an id can be is an error."""
    job_id, auth = await _worker_auth(client)
    await client.post(
        f"/v1/agent/worker/jobs/{job_id}/events:batch",
        json={"events": [{"event_seq": 1, "event_type": "message", "payload": {"text": "one"}}]},
        headers=auth,
    )
    await client.post(
        f"/v1/agent/worker/jobs/{job_id}/finish", json={"state": "succeeded"}, headers=auth
    )

    async with client.stream(
        "GET", f"/v1/agent/jobs/{job_id}/stream", headers={"Last-Event-ID": sent}
    ) as response:
        body = "".join([chunk async for chunk in response.aiter_text()])

    assert '"text": "one"' in body


async def test_an_events_number_is_bounded_by_its_bigint_column(
    client: AsyncClient, store: FakeStorage
):
    job_id, auth = await _worker_auth(client)

    async def send(event_seq: int) -> int:
        event = {"event_seq": event_seq, "event_type": "message", "payload": {"text": "one"}}
        response = await client.post(
            f"/v1/agent/worker/jobs/{job_id}/events:batch", json={"events": [event]}, headers=auth
        )
        return response.status_code

    assert await send(2**31) == 201
    assert await send(2**63) == 422

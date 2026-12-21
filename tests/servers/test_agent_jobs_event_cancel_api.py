"""An owner's Stop, answered to a runner's event uploads and handed to its host.

The upload route says whether the job has been asked to stop, so a runner
whose turn is producing output learns of a Stop with its next upload rather
than its next heartbeat. The answer adds to what the route already did and
changes none of it: a replay is still answered with the stored ids, a lost
lease is still a 409, and a Stop does not refuse the events the runner still
reports while it stops. A turn waiting on its model provider uploads nothing,
so the Stop route also asks the host running the attempt to interrupt it at
once; the Stop is answered however that request goes. These cases reuse the
route suite's in-memory store.
"""

from __future__ import annotations

from typing import TYPE_CHECKING

import pytest

# Imported pytest fixtures are intentionally named by test parameters.
# ruff: noqa: F811
from tests.support.jobs import (  # noqa: F401 - shared pytest fixtures
    _api_key_secret,
    _create_job,
    client,
    store,
)

from cloud_agent.sandbox_manager import sandbox_manager_routing
from cloud_agent.sandbox_manager.sandbox_manager_client import SandboxManagerError

if TYPE_CHECKING:
    from httpx import AsyncClient, Response
    from tests.support.fake_storage import (
        FakeStorage,
    )

pytestmark = pytest.mark.asyncio


async def _claimed(client: AsyncClient) -> tuple[str, dict[str, str]]:
    """Create a job, claim it as a worker, and return its id and the worker's header."""
    job_id = await _create_job(client)
    claim = await client.post("/v1/agent/worker/claim", json={"worker_id": "w1"})
    return job_id, {"Authorization": f"Bearer {claim.json()['worker_token']}"}


async def _upload(
    client: AsyncClient, job_id: str, auth: dict[str, str], seq: int, text: str
) -> Response:
    """Upload one numbered message event."""
    event = {"event_type": "message", "payload": {"text": text}, "event_seq": seq}
    return await client.post(
        f"/v1/agent/worker/jobs/{job_id}/events:batch", json={"events": [event]}, headers=auth
    )


async def _stop(client: AsyncClient, job_id: str) -> None:
    """The owner presses Stop on the running turn."""
    response = await client.post(f"/v1/agent/jobs/{job_id}/cancel")
    assert response.status_code == 200, response.text
    assert response.json()["state"] == "running"
    assert response.json()["cancel_requested"] is True


async def test_an_upload_answers_whether_the_owner_asked_to_stop(
    client: AsyncClient, store: FakeStorage
):
    """A replay too: an answer lost on the wire is sent again whole; its Stop is current."""
    job_id, auth = await _claimed(client)

    before = await _upload(client, job_id, auth, 1, "working")
    await _stop(client, job_id)
    replay = await _upload(client, job_id, auth, 1, "working")
    after = await _upload(client, job_id, auth, 2, "stopping")

    assert before.status_code == replay.status_code == after.status_code == 201
    assert replay.json()["event_ids"] == before.json()["event_ids"]
    assert before.json()["cancel_requested"] is False
    assert replay.json()["cancel_requested"] is True
    assert after.json()["cancel_requested"] is True
    # The Stop refuses nothing: the turn still reports what it does while it stops.
    assert [(event["client_seq"], event["payload"]["text"]) for event in store.events] == [
        (1, "working"),
        (2, "stopping"),
    ], "nothing stored twice"
    heartbeat = await client.post(
        f"/v1/agent/worker/jobs/{job_id}/heartbeat", json={}, headers=auth
    )
    assert heartbeat.json()["cancel_requested"] is True, "the same flag the heartbeat answers"


async def test_a_lost_lease_is_still_refused_once_the_owner_asked_to_stop(
    client: AsyncClient, store: FakeStorage
):
    job_id, auth = await _claimed(client)
    await _stop(client, job_id)
    # The reaper hands ownership to a new attempt/generation.
    store.live_fence = (101, 2)

    response = await _upload(client, job_id, auth, 1, "late")

    assert response.status_code == 409
    assert response.json()["detail"]["error"]["type"] == "lease_lost"
    assert store.events == []


class _Host:
    """The sandbox manager of the host running the turn, recording each Stop."""

    def __init__(self, failure: Exception | None = None) -> None:
        self.failure = failure
        self.stops: list[tuple[str, str]] = []

    async def stop_shared_turn(self, thread_id: str, *, owner: str) -> dict[str, bool]:
        self.stops.append((thread_id, owner))
        if self.failure is not None:
            raise self.failure
        return {"interrupted": True}


async def test_a_stop_is_handed_to_the_host_running_the_attempt(
    client: AsyncClient, store: FakeStorage, monkeypatch
):
    host = _Host()
    monkeypatch.setattr(sandbox_manager_routing, "_client_for", lambda _host: host)
    job_id, _auth = await _claimed(client)
    job = store.jobs[job_id]

    await _stop(client, job_id)

    # Named by its attempt, so the Stop never reaches a later attempt's turn.
    assert host.stops == [(str(job["thread_id"]), f"attempt:{job['current_attempt_id']}")]


@pytest.mark.parametrize(
    "failure",
    [SandboxManagerError(503, "sandbox manager restarting"), RuntimeError("no route to host")],
)
async def test_a_stop_is_answered_when_the_host_cannot_take_it(
    client: AsyncClient, store: FakeStorage, monkeypatch, failure
):
    host = _Host(failure)
    monkeypatch.setattr(sandbox_manager_routing, "_client_for", lambda _host: host)
    job_id, _auth = await _claimed(client)

    await _stop(client, job_id)

    assert len(host.stops) == 1
    assert store.jobs[job_id]["cancel_requested"] is True, "the runner still acts on the flag"


async def test_a_queued_stop_reaches_no_host(client: AsyncClient, monkeypatch):
    host = _Host()
    monkeypatch.setattr(sandbox_manager_routing, "_client_for", lambda _host: host)
    job_id = await _create_job(client)

    response = await client.post(f"/v1/agent/jobs/{job_id}/cancel")

    assert response.status_code == 200
    assert response.json()["state"] == "cancelled"
    assert host.stops == []

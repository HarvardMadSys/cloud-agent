"""An owner's Stop, answered to a runner's event uploads.

Both upload routes say whether the job has been asked to stop, so a runner
whose turn is producing output learns of a Stop with its next upload rather
than its next heartbeat. The answer adds to what the routes already did and
changes none of it: a replay is still answered with the stored ids, a lost
lease is still a 409, and a Stop does not refuse the events the runner still
reports while it stops. These cases reuse the route suite's in-memory store.
"""

from __future__ import annotations

from typing import TYPE_CHECKING

import pytest

# Imported pytest fixtures are intentionally named by test parameters.
# ruff: noqa: F811
from tests.servers.test_agent_jobs_api import (  # noqa: F401 - shared pytest fixtures
    FakeStorage,
    _api_key_secret,
    _create_job,
    client,
    store,
)
from tests.support.owners import connection_claim

if TYPE_CHECKING:
    from httpx import AsyncClient, Response

pytestmark = pytest.mark.asyncio

#: Each upload route, and the body it takes for one numbered event.
ROUTES = {
    "events": lambda seq, text: {
        "event_type": "message",
        "payload": {"text": text},
        "event_seq": seq,
    },
    "events:batch": lambda seq, text: {
        "events": [{"event_type": "message", "payload": {"text": text}, "event_seq": seq}]
    },
}


async def _claimed(client: AsyncClient) -> tuple[str, dict[str, str]]:
    """Create a job, claim it as a worker, and return its id and the worker's header."""
    job_id = await _create_job(client)
    claim = await client.post("/v1/agent/worker/claim", json=connection_claim({"worker_id": "w1"}))
    return job_id, {"Authorization": f"Bearer {claim.json()['worker_token']}"}


async def _upload(
    client: AsyncClient, route: str, job_id: str, auth: dict[str, str], seq: int, text: str
) -> Response:
    return await client.post(
        f"/v1/agent/worker/jobs/{job_id}/{route}", json=ROUTES[route](seq, text), headers=auth
    )


async def _stop(client: AsyncClient, job_id: str) -> None:
    """The owner presses Stop on the running turn."""
    response = await client.post(f"/v1/agent/jobs/{job_id}/cancel")
    assert response.status_code == 200, response.text
    assert response.json()["state"] == "running"
    assert response.json()["cancel_requested"] is True


@pytest.mark.parametrize("route", ROUTES)
async def test_an_upload_answers_whether_the_owner_asked_to_stop(
    client: AsyncClient, store: FakeStorage, route: str
):
    job_id, auth = await _claimed(client)

    before = await _upload(client, route, job_id, auth, 1, "working")
    await _stop(client, job_id)
    after = await _upload(client, route, job_id, auth, 2, "stopping")

    assert before.status_code == after.status_code == 201
    assert before.json()["cancel_requested"] is False
    assert after.json()["cancel_requested"] is True
    # The Stop refuses nothing: the turn still reports what it does while it stops.
    assert [event["payload"]["text"] for event in store.events] == ["working", "stopping"]
    heartbeat = await client.post(
        f"/v1/agent/worker/jobs/{job_id}/heartbeat", json={}, headers=auth
    )
    assert heartbeat.json()["cancel_requested"] is True, "the same flag the heartbeat answers"


@pytest.mark.parametrize("route", ROUTES)
async def test_a_replay_is_answered_with_its_stored_ids_and_the_stop_as_it_is_now(
    client: AsyncClient, store: FakeStorage, route: str
):
    """An answer lost on the wire is sent again whole; the Stop it reports is current."""
    job_id, auth = await _claimed(client)

    first = await _upload(client, route, job_id, auth, 1, "working")
    await _stop(client, job_id)
    replay = await _upload(client, route, job_id, auth, 1, "working")

    assert first.status_code == replay.status_code == 201
    ids = "event_id" if route == "events" else "event_ids"
    assert replay.json()[ids] == first.json()[ids]
    assert (first.json()["cancel_requested"], replay.json()["cancel_requested"]) == (False, True)
    assert [event["client_seq"] for event in store.events] == [1], "nothing stored twice"


@pytest.mark.parametrize("route", ROUTES)
async def test_a_lost_lease_is_still_refused_once_the_owner_asked_to_stop(
    client: AsyncClient, store: FakeStorage, route: str
):
    job_id, auth = await _claimed(client)
    await _stop(client, job_id)
    # The reaper hands ownership to a new attempt/generation.
    store.live_fence = (101, 2)

    response = await _upload(client, route, job_id, auth, 1, "late")

    assert response.status_code == 409
    assert response.json()["detail"]["error"]["type"] == "lease_lost"
    assert store.events == []

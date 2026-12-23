"""What the owner does with the queue after a Stop, while the stopped turn is still ending."""

from __future__ import annotations

from typing import TYPE_CHECKING, Any

import pytest
from tests.integration.servers.test_pending_message_queue import api as api

if TYPE_CHECKING:
    from tests.integration.servers.test_pending_message_queue import Api

pytestmark = [pytest.mark.dbtest, pytest.mark.asyncio]


async def _stop(api: Api, job: dict[str, Any]) -> None:
    response = await api.client.post(f"/v1/agent/jobs/{job['id']}/cancel")
    assert response.status_code == 200, response.text


async def _prompts(api: Api, thread_id: str) -> list[tuple[str, str]]:
    return [(turn["task_prompt"], turn["state"]) for turn in await api.turns(thread_id)]


# However the stopped turn ends: a runner can finish or lose it before it hears of the Stop.
@pytest.mark.parametrize("ending", ["cancelled", "succeeded", "failed"])
async def test_a_message_sent_after_the_stop_is_the_next_turn(api: Api, ending: str):
    job = await api.create()
    thread_id = job["thread_id"]
    turn = await api.start(job)
    await _stop(api, job)

    sent = await api.send(thread_id, "do this instead")
    assert sent.status_code == 201, sent.text
    assert sent.json()["pending"]["prompt"] == "do this instead"
    assert await _prompts(api, thread_id) == [("fix it", "running")]
    await api.finish(turn, ending)

    assert await _prompts(api, thread_id) == [("fix it", ending), ("do this instead", "queued")]
    assert (await api.queue(thread_id))["queue_paused_reason"] is None


async def test_continue_pressed_after_the_stop_sends_what_waits(api: Api):
    job = await api.create()
    thread_id = job["thread_id"]
    turn = await api.start(job)
    await api.send(thread_id, "waiting before the stop")
    await _stop(api, job)

    resumed = await api.resume(thread_id)
    assert resumed.status_code == 200, resumed.text
    await api.finish(turn, "cancelled")

    assert await _prompts(api, thread_id) == [
        ("fix it", "cancelled"),
        ("waiting before the stop", "queued"),
    ]


async def test_continue_pressed_after_a_message_sent_after_the_stop_keeps_it_next(api: Api):
    job = await api.create()
    thread_id = job["thread_id"]
    turn = await api.start(job)
    await _stop(api, job)
    await api.send(thread_id, "do this instead")

    assert (await api.resume(thread_id)).status_code == 200
    await api.finish(turn, "cancelled")

    assert await _prompts(api, thread_id) == [
        ("fix it", "cancelled"),
        ("do this instead", "queued"),
    ]


async def test_a_message_sent_after_the_stop_goes_behind_what_already_waits(api: Api):
    """As one sent once the turn has ended does."""
    job = await api.create()
    thread_id = job["thread_id"]
    turn = await api.start(job)
    await api.send(thread_id, "older")
    await _stop(api, job)

    newer = await api.send(thread_id, "newer")
    assert newer.json()["queue_paused_reason"] is None
    await api.finish(turn, "cancelled")

    assert await _prompts(api, thread_id) == [("fix it", "cancelled"), ("older", "queued")]
    assert [row["prompt"] for row in (await api.queue(thread_id))["messages"]] == ["newer"]


async def test_a_stop_pressed_again_after_the_message_pauses_it(api: Api):
    job = await api.create()
    thread_id = job["thread_id"]
    turn = await api.start(job)
    await _stop(api, job)
    await api.send(thread_id, "do this instead")

    await _stop(api, job)
    await api.finish(turn, "cancelled")

    assert await _prompts(api, thread_id) == [("fix it", "cancelled")]
    assert (await api.queue(thread_id))["queue_paused_reason"] == "stopped"


async def test_continue_does_not_excuse_the_failure_of_a_turn_that_runs_on(api: Api):
    job = await api.create()
    thread_id = job["thread_id"]
    turn = await api.start(job)
    await api.send(thread_id, "waiting")

    assert (await api.resume(thread_id)).status_code == 200
    await api.finish(turn, "failed")

    assert await _prompts(api, thread_id) == [("fix it", "failed")]
    assert (await api.queue(thread_id))["queue_paused_reason"] == "failed"

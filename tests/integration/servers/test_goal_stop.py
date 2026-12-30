"""The owner's Stop on a chat that has a goal: no round follows until they ask for one."""

from __future__ import annotations

from typing import TYPE_CHECKING, Any

import pytest
from tests.integration.servers.test_pending_message_queue import api as api

from cloud_agent.application.detached_work import finish_detached_work
from cloud_agent.application.goals.controller import run_goal_wakeups
from cloud_agent.settings import number_setting

if TYPE_CHECKING:
    from tests.integration.servers.test_pending_message_queue import Api

pytestmark = [pytest.mark.dbtest, pytest.mark.asyncio]

_OBJECTIVE = "the export works"


async def _stop(api: Api, job_id: str) -> None:
    response = await api.client.post(f"/v1/agent/jobs/{job_id}/cancel")
    assert response.status_code == 200, response.text
    await finish_detached_work(30)


async def _goal(api: Api, thread_id: str) -> tuple[str, str | None]:
    goal = await api.store.goals.get_goal(thread_id=thread_id)
    assert goal is not None
    return goal["state"], goal["pause_reason"]


async def _after_a_pass(api: Api, thread_id: str) -> list[tuple[str, str]]:
    """The chat's turns once the periodic goal pass has had its say."""
    await api.store.goals.sweep_goal_scheduling(
        arm_after_seconds=number_setting("goals.arm_after_seconds"),
        stalled_after_seconds=number_setting("goals.stalled_after_seconds"),
    )
    await run_goal_wakeups(store=api.store, owners=api.owners)
    return [(turn["turn_source"], turn["state"]) for turn in await api.turns(thread_id)]


async def _running_round(api: Api) -> tuple[str, dict[str, Any]]:
    """A goal whose first automatic round has started: the chat and that turn."""
    job = await api.create(prompt="ship it", goal={"objective": _OBJECTIVE})
    await api.run(job)
    return job["thread_id"], await api.start((await api.turns(job["thread_id"]))[-1])


async def _write_goal(api: Api, thread_id: str, write: str) -> None:
    """One of the owner's goal writes, each of which asks for the next round itself."""
    url = f"/v1/agent/threads/{thread_id}/goal"
    if write == "pause_resume":
        responses = [await api.client.post(f"{url}/{step}") for step in ("pause", "resume")]
    else:
        goal = {
            "new_objective": {"objective": f"{_OBJECTIVE}, as CSV"},
            "new_bound": {"objective": _OBJECTIVE, "max_rounds": 9},
            "last_round": {"objective": _OBJECTIVE, "max_rounds": 1},
        }[write]
        responses = [await api.client.put(url, json={"goal": goal})]
    assert [response.status_code for response in responses] == [200] * len(responses)


_WRITES = pytest.mark.parametrize("write", ["new_objective", "new_bound", "pause_resume"])


# A turn can outrun the Stop: the runner had its result before it heard of it.
@pytest.mark.parametrize("ending", ["cancelled", "succeeded", "failed"])
async def test_no_round_follows_a_stopped_first_turn(api: Api, ending: str):
    job = await api.create(prompt="ship it", goal={"objective": _OBJECTIVE})
    turn = await api.start(job)

    await _stop(api, job["id"])
    # The goal waits for the turn's ending, however often it is looked at before.
    assert await _after_a_pass(api, job["thread_id"]) == [("human", "running")]
    await api.finish(turn, ending)

    # Paused by the finish itself, so the page never shows a goal that goes on.
    reason = "execution_failed" if ending == "failed" else "cancelled"
    assert await _goal(api, job["thread_id"]) == ("paused", reason)
    assert await _after_a_pass(api, job["thread_id"]) == [("human", ending)]


async def test_no_round_follows_a_first_turn_stopped_before_a_host_took_it(api: Api):
    job = await api.create(prompt="ship it", goal={"objective": _OBJECTIVE})

    await _stop(api, job["id"])

    assert await _after_a_pass(api, job["thread_id"]) == [("human", "cancelled")]
    assert await _goal(api, job["thread_id"]) == ("paused", "cancelled")


async def test_no_round_follows_a_stopped_turn_whose_claim_is_handed_back(api: Api):
    job = await api.create(prompt="ship it", goal={"objective": _OBJECTIVE})
    claim = await api.claim(job["id"])
    await _stop(api, job["id"])

    assert await api.store.attempt_commands.release_claim(
        job_id=job["id"],
        attempt_id=claim["attempt_id"],
        lease_generation=claim["lease_generation"],
    )

    assert await _after_a_pass(api, job["thread_id"]) == [("human", "cancelled")]
    assert await _goal(api, job["thread_id"]) == ("paused", "cancelled")


async def test_no_round_follows_a_round_that_outran_its_stop(api: Api):
    thread_id, turn = await _running_round(api)

    await _stop(api, turn["job_id"])
    await api.finish(turn, "succeeded")

    assert await _after_a_pass(api, thread_id) == [("human", "succeeded"), ("goal", "succeeded")]
    assert await _goal(api, thread_id) == ("paused", "cancelled")


@_WRITES
@pytest.mark.parametrize("ending", ["cancelled", "succeeded"])
async def test_a_stop_wins_over_an_earlier_goal_write(api: Api, write: str, ending: str):
    thread_id, turn = await _running_round(api)
    await _write_goal(api, thread_id, write)

    await _stop(api, turn["job_id"])
    await api.finish(turn, ending)

    assert await _after_a_pass(api, thread_id) == [("human", "succeeded"), ("goal", ending)]
    assert await _goal(api, thread_id) == ("paused", "cancelled")


@_WRITES
@pytest.mark.parametrize("ending", ["cancelled", "succeeded"])
async def test_a_goal_write_after_the_stop_continues_the_goal(
    api: Api,
    write: str,
    ending: str,
):
    thread_id, turn = await _running_round(api)
    await _stop(api, turn["job_id"])

    await _write_goal(api, thread_id, write)
    await api.finish(turn, ending)

    assert await _after_a_pass(api, thread_id) == [
        ("human", "succeeded"),
        ("goal", ending),
        ("goal", "queued"),
    ]
    assert await _goal(api, thread_id) == ("active", None)


async def _report(api: Api, turn: dict[str, Any], outcome: str) -> None:
    report = f'{{"version":1,"outcome":"{outcome}","reason":"the export"}}'
    said = await api.client.post(
        f"/v1/agent/worker/jobs/{turn['job_id']}/events:batch",
        json={
            "events": [
                {
                    "event_type": "message",
                    "payload": {"text": f"```cloud-agent-goal-report\n{report}\n```"},
                    "event_seq": 1,
                }
            ]
        },
        headers={"Authorization": f"Bearer {turn['worker_token']}"},
    )
    assert said.status_code == 201, said.text


@pytest.mark.parametrize("written_first", [True, False])
@pytest.mark.parametrize("write", ["pause_resume", "new_bound", "last_round"])
@pytest.mark.parametrize(
    ("outcome", "goal"),
    [("complete", ("complete", None)), ("needs_input", ("paused", "needs_input"))],
)
async def test_a_report_counts_although_the_goal_was_written_during_the_round(
    api: Api, outcome: str, goal: tuple[str, str | None], write: str, written_first: bool
):
    """The write asks for a next round, but the one it was made in has settled the goal."""
    thread_id, turn = await _running_round(api)
    if written_first:
        await _write_goal(api, thread_id, write)
    await _report(api, turn, outcome)
    if not written_first:
        await _write_goal(api, thread_id, write)

    await api.finish(turn, "succeeded")

    assert await _after_a_pass(api, thread_id) == [("human", "succeeded"), ("goal", "succeeded")]
    assert await _goal(api, thread_id) == goal


async def test_a_goal_resumed_during_a_round_without_a_report_gets_its_next_round(api: Api):
    thread_id, turn = await _running_round(api)
    await _write_goal(api, thread_id, "pause_resume")

    await api.finish(turn, "succeeded")

    assert await _after_a_pass(api, thread_id) == [
        ("human", "succeeded"),
        ("goal", "succeeded"),
        ("goal", "queued"),
    ]
    assert await _goal(api, thread_id) == ("active", None)


async def test_a_round_that_failed_after_its_report_does_not_settle_the_goal(api: Api):
    thread_id, turn = await _running_round(api)
    await _write_goal(api, thread_id, "pause_resume")
    await _report(api, turn, "complete")

    await api.finish(turn, "failed")

    await _after_a_pass(api, thread_id)
    assert (await _goal(api, thread_id))[0] != "complete"


@pytest.mark.parametrize("stopped", [True, False])
async def test_a_round_of_a_replaced_goal_never_completes_the_new_one(api: Api, stopped: bool):
    """Its report is about the objective it worked on, which the new goal is not."""
    thread_id, turn = await _running_round(api)
    await _report(api, turn, "complete")
    await _write_goal(api, thread_id, "new_objective")
    if stopped:
        await _stop(api, turn["job_id"])

    await api.finish(turn, "succeeded")

    turns = [("human", "succeeded"), ("goal", "succeeded")]
    if stopped:
        assert await _after_a_pass(api, thread_id) == turns
        assert await _goal(api, thread_id) == ("paused", "cancelled")
    else:
        assert await _after_a_pass(api, thread_id) == [*turns, ("goal", "queued")]
        assert await _goal(api, thread_id) == ("active", None)


async def test_a_goal_resumed_after_the_stop_outlives_a_lost_runner(api: Api):
    thread_id, turn = await _running_round(api)
    await _stop(api, turn["job_id"])
    await _write_goal(api, thread_id, "pause_resume")

    await api.pool.execute(
        "UPDATE agent_attempts SET lease_expires_at = NOW() - INTERVAL '1 second' WHERE id = $1",
        turn["attempt_id"],
    )
    actions = await api.store.attempt_commands.reap_expired()

    assert [action["action"] for action in actions] == ["cancelled"]
    assert await _goal(api, thread_id) == ("active", None)


async def test_a_second_stop_wins_over_the_goal_write_before_it(api: Api):
    thread_id, turn = await _running_round(api)
    await _stop(api, turn["job_id"])
    await _write_goal(api, thread_id, "pause_resume")

    await _stop(api, turn["job_id"])
    await api.finish(turn, "cancelled")

    assert await _after_a_pass(api, thread_id) == [("human", "succeeded"), ("goal", "cancelled")]
    assert await _goal(api, thread_id) == ("paused", "cancelled")


async def test_a_message_sent_after_the_stop_does_not_start_the_goal_again(api: Api):
    job = await api.create(prompt="ship it", goal={"objective": _OBJECTIVE})
    thread_id = job["thread_id"]
    await _stop(api, job["id"])

    sent = (await api.send(thread_id, "do this instead")).json()["job"]
    await api.run(sent)

    assert await _after_a_pass(api, thread_id) == [("human", "cancelled"), ("human", "succeeded")]
    assert await _goal(api, thread_id) == ("paused", "cancelled")

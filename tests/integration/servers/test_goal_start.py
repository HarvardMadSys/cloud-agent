"""A goal set or resumed on a chat that stands still: its first round comes with the answer."""

from __future__ import annotations

import asyncio
from typing import TYPE_CHECKING, Any

import pytest
from tests.integration.servers.test_pending_message_queue import api as api
from tests.support.due_chats import advance_due

from cloud_agent.application.detached_work import finish_detached_work
from cloud_agent.application.goals import controller
from cloud_agent.application.turns import goal_start as start

if TYPE_CHECKING:
    from tests.integration.servers.test_pending_message_queue import Api

pytestmark = [pytest.mark.dbtest, pytest.mark.asyncio]


@pytest.fixture(params=["set", "resume"])
def write(request: pytest.FixtureRequest) -> str:
    """The request that makes the goal active."""
    return request.param


async def _write(api: Api, thread_id: str, write: str) -> dict[str, Any]:
    url = f"/v1/agent/threads/{thread_id}/goal"
    if write == "resume":
        response = await api.client.post(f"{url}/resume")
    else:
        response = await api.client.put(url, json={"goal": {"objective": "the tests pass"}})
    assert response.status_code == 200, response.text
    goal: dict[str, Any] = response.json()["goal"]
    return goal


async def _ask(api: Api, thread_id: str, write: str) -> None:
    assert (await _write(api, thread_id, write))["state"] == "active"


async def _idle_chat(api: Api, write: str) -> str:
    """A chat with no turn waiting or running and, for ``resume``, a paused goal."""
    job = await api.create()
    await api.run(job)
    thread_id: str = job["thread_id"]
    if write == "resume":
        await _ask(api, thread_id, "set")
        paused = await api.client.post(f"/v1/agent/threads/{thread_id}/goal/pause")
        assert paused.status_code == 200, paused.text
    return thread_id


async def _states(api: Api, thread_id: str) -> list[tuple[str, str]]:
    return [(turn["turn_source"], turn["state"]) for turn in await api.turns(thread_id)]


async def _waiting_rounds(api: Api, thread_id: str) -> int:
    return (await _states(api, thread_id)).count(("goal", "queued"))


async def test_the_first_round_is_queued_with_the_answer(api: Api, write: str) -> None:
    thread_id = await _idle_chat(api, write)

    await _ask(api, thread_id, write)

    assert await _waiting_rounds(api, thread_id) == 1


async def test_a_pass_at_the_same_moment_adds_no_second_round(api: Api, write: str) -> None:
    thread_id = await _idle_chat(api, write)

    async def passes() -> None:
        for _ in range(20):
            await advance_due(api.store, owners=api.owners)

    await asyncio.gather(_ask(api, thread_id, write), passes(), passes())

    assert await _waiting_rounds(api, thread_id) == 1


async def test_a_start_that_fails_is_left_to_the_pass(
    api: Api, write: str, monkeypatch: pytest.MonkeyPatch
) -> None:
    thread_id = await _idle_chat(api, write)

    async def broken(**_kwargs: object) -> list[object]:
        raise ConnectionError("no database")

    with monkeypatch.context() as failing:
        failing.setattr(api.store.goal_wakeups, "claim_wakeups", broken)
        await _ask(api, thread_id, write)
    assert await _waiting_rounds(api, thread_id) == 0

    await advance_due(api.store, owners=api.owners)

    assert await _waiting_rounds(api, thread_id) == 1


async def test_a_slow_access_check_does_not_hold_the_answer(
    api: Api, write: str, monkeypatch: pytest.MonkeyPatch
) -> None:
    thread_id = await _idle_chat(api, write)
    answered, real = asyncio.Event(), controller._check_access

    async def slow(*args: object, **kwargs: object) -> object:
        await answered.wait()
        return await real(*args, **kwargs)

    monkeypatch.setattr(controller, "_check_access", slow)
    monkeypatch.setattr(start, "START_WAIT_S", 0.05)

    try:
        await asyncio.wait_for(_ask(api, thread_id, write), timeout=10)
        assert await _waiting_rounds(api, thread_id) == 0
    finally:
        answered.set()
        await finish_detached_work(10)

    assert await _waiting_rounds(api, thread_id) == 1


async def test_the_answer_says_that_the_goal_cannot_start(api: Api, write: str) -> None:
    """The page shows the goal as this answer and its next read have it."""
    thread_id = await _idle_chat(api, write)
    archived = await api.client.post(
        "/v1/agent/sessions/archive", json={"thread_ids": [thread_id], "archived": True}
    )
    assert archived.status_code == 200, archived.text

    goal = await _write(api, thread_id, write)

    assert (goal["state"], goal["pause_reason"]) == ("paused", "archived")
    assert await _waiting_rounds(api, thread_id) == 0


async def test_writes_in_quick_succession_share_one_start(
    api: Api, monkeypatch: pytest.MonkeyPatch
) -> None:
    thread_id = await _idle_chat(api, "resume")
    may_look, real = asyncio.Event(), start.advance
    at_once: list[int] = []
    looking = 0

    async def look(*args: Any, **kwargs: Any) -> object:
        nonlocal looking
        looking += 1
        at_once.append(looking)
        try:
            await may_look.wait()
            return await real(*args, **kwargs)
        finally:
            looking -= 1

    monkeypatch.setattr(start, "advance", look)
    monkeypatch.setattr(start, "START_WAIT_S", 0.05)
    try:
        for _ in range(3):
            await _write(api, thread_id, "resume")
            paused = await api.client.post(f"/v1/agent/threads/{thread_id}/goal/pause")
            assert paused.status_code == 200, paused.text
        await _write(api, thread_id, "resume")
    finally:
        may_look.set()
        await finish_detached_work(10)

    # The first look, and one more for all that was written during it.
    assert at_once == [1, 1]
    assert await _waiting_rounds(api, thread_id) == 1


async def test_setting_the_same_goal_again_keeps_the_round_that_waits(api: Api) -> None:
    thread_id = await _idle_chat(api, "set")
    first = await _write(api, thread_id, "set")

    assert await _write(api, thread_id, "set") == first

    assert await _states(api, thread_id) == [("human", "succeeded"), ("goal", "queued")]
    url = f"/v1/agent/threads/{thread_id}/goal"
    goal = {"objective": "the tests pass", "max_rounds": 3}
    bounded = await api.client.put(url, json={"goal": goal})
    assert bounded.json()["goal"]["max_rounds"] == 3
    assert (await _states(api, thread_id))[1:] == [("goal", "cancelled"), ("goal", "queued")]


async def test_a_goal_that_was_saved_is_the_answer_when_it_cannot_be_read_again(
    api: Api, write: str, monkeypatch: pytest.MonkeyPatch
) -> None:
    thread_id = await _idle_chat(api, write)
    real = start.start_goal

    async def started(*args: Any, **kwargs: Any) -> None:
        await real(*args, **kwargs)

        async def broken(**_kwargs: object) -> None:
            raise ConnectionError("no database")

        monkeypatch.setattr(api.store.goals, "get_goal", broken)

    monkeypatch.setattr("cloud_agent.api.jobs.start_goal", started)

    await _ask(api, thread_id, write)

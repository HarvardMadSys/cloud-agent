"""A goal's round goes behind every message that is due, and holds up no request about another matter.

Whether a message may go, and whether a goal may go on, can both be a question to GitHub. The answer
to one may be missing for a while, and take long for the other.
"""

from __future__ import annotations

import asyncio
import dataclasses
from typing import TYPE_CHECKING, Any

import pytest
from tests.integration.servers.test_next_turn_races import _once_after, _parked_behind, _turns
from tests.integration.servers.test_next_turns import (
    _OBJECTIVE,
    _Scene,
    _scene as _scene,
)
from tests.integration.servers.test_pending_message_queue import (
    api as api,
    limit_queued_turns as limit_queued_turns,
)

from cloud_agent.application.detached_work import finish_detached_work
from cloud_agent.application.goals import controller
from cloud_agent.application.messages import pending_messages
from cloud_agent.application.turns import advance
from cloud_agent.domain.conversation_refusals import AttachmentsUnavailable

if TYPE_CHECKING:
    from collections.abc import Awaitable, Callable

pytestmark = [pytest.mark.dbtest, pytest.mark.asyncio]


def _no_check_answers(patch: pytest.MonkeyPatch, *, times: float = float("inf")) -> None:
    """The next checks of a message fail as a request that finds nobody does."""
    real, failed = pending_messages.prepare_follow_up, 0

    async def check(*args: Any, **kwargs: Any) -> Any:
        nonlocal failed
        if failed < times:
            failed += 1
            raise ConnectionError("nobody answers")
        return await real(*args, **kwargs)

    patch.setattr(pending_messages, "prepare_follow_up", check)


def _every_check_comes_late(patch: pytest.MonkeyPatch) -> None:
    """The message changes during each check, so a settlement runs out of its looks."""
    real = pending_messages.prepare_message

    async def check(*args: Any, **kwargs: Any) -> Any:
        checked = await real(*args, **kwargs)
        assert checked is not None
        return dataclasses.replace(checked, revision=checked.revision - 1)

    patch.setattr(pending_messages, "prepare_message", check)


async def _wakeups_are_due(scene: _Scene) -> None:
    await scene.api.pool.execute("UPDATE agent_goal_wakeups SET not_before = NOW()")


async def test_one_check_that_fails_holds_up_a_message_only_without_a_goal(
    scene: _Scene, monkeypatch: pytest.MonkeyPatch
) -> None:
    """The goal's own look checks the message again. Without a goal the next pass does."""
    await scene.round_runs()
    await scene.send()
    await scene.settle()
    _no_check_answers(monkeypatch, times=1)

    await scene.finish("succeeded")

    assert (await _turns(scene))[2:] == [("human", "queued")]


async def test_a_message_whose_check_failed_once_goes_with_the_next_pass(
    scene: _Scene, monkeypatch: pytest.MonkeyPatch
) -> None:
    await scene.first_turn()
    await scene.send()
    await scene.settle()
    _no_check_answers(monkeypatch, times=1)

    await scene.finish("succeeded")
    assert await _turns(scene) == [("human", "succeeded")]

    await scene.sweep()
    assert await _turns(scene) == [("human", "succeeded"), ("human", "queued")]


@pytest.mark.parametrize("goal", [None, _OBJECTIVE], ids=["no goal", "goal"])
@pytest.mark.parametrize("check", [_no_check_answers, _every_check_comes_late])
async def test_a_message_that_cannot_be_checked_still_goes_before_the_goal(
    scene: _Scene,
    monkeypatch: pytest.MonkeyPatch,
    check: Callable[[pytest.MonkeyPatch], None],
    goal: dict[str, Any] | None,
) -> None:
    await scene.first_turn(goal=goal)
    await scene.send()
    await scene.settle()

    with monkeypatch.context() as failing:
        check(failing)
        await scene.finish("succeeded")
        for _ in range(3):
            assert await _turns(scene) == [("human", "succeeded")]
            # None of its attempts is spent, so the goal is not paused either, however long it takes.
            assert await scene.api.pool.fetch(
                "SELECT attempts, not_before > NOW() + INTERVAL '25 seconds' AS later "
                "FROM agent_goal_wakeups WHERE state = 'pending'"
            ) == ([(0, True)] if goal else [])
            await _wakeups_are_due(scene)
            await scene.sweep()

    await scene.sweep()
    assert await _turns(scene) == [("human", "succeeded"), ("human", "queued")]
    if goal:
        # The goal follows that turn at once, although it was put back for longer than it took.
        await scene.newest_runs()
        await scene.settle()
        await scene.finish("succeeded")
        assert (await _turns(scene))[2:] == [("goal", "queued")]


async def _waits_for_a_message_nobody_can_check(
    scene: _Scene, monkeypatch: pytest.MonkeyPatch
) -> dict[str, Any]:
    """A goal that was put back because of the message, which is returned."""
    await scene.first_turn(goal=_OBJECTIVE)
    message = await scene.send()
    await scene.settle()
    _no_check_answers(monkeypatch)
    await scene.finish("succeeded")
    assert await _turns(scene) == [("human", "succeeded")]
    return message


async def _is_held(scene: _Scene, message: dict[str, Any]) -> Any:
    return await scene.api.edit(scene.chat, message, state="held")


async def _is_deleted(scene: _Scene, message: dict[str, Any]) -> Any:
    return await scene.api.delete(scene.chat, message)


@pytest.mark.parametrize("message_", [_is_held, _is_deleted])
async def test_a_goal_goes_on_at_once_when_the_message_before_it_goes_away(
    scene: _Scene,
    monkeypatch: pytest.MonkeyPatch,
    message_: Callable[[_Scene, dict[str, Any]], Awaitable[Any]],
) -> None:
    message = await _waits_for_a_message_nobody_can_check(scene, monkeypatch)

    assert (await message_(scene, message)).status_code == 200
    await finish_detached_work(30)

    assert await _turns(scene) == [("human", "succeeded"), ("goal", "queued")]


async def test_a_goal_goes_on_with_the_next_pass_when_the_message_before_it_is_refused(
    scene: _Scene, monkeypatch: pytest.MonkeyPatch
) -> None:
    await _waits_for_a_message_nobody_can_check(scene, monkeypatch)

    async def refused(*_args: Any, **_kwargs: Any) -> None:
        raise AttachmentsUnavailable

    monkeypatch.setattr(pending_messages, "prepare_follow_up", refused)
    await scene.sweep()
    await scene.sweep()

    assert await _turns(scene) == [("human", "succeeded"), ("goal", "queued")]


async def test_a_goal_that_failed_keeps_its_time_when_a_message_goes_away(
    scene: _Scene, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Or an owner who clears a queue during an outage would spend all of the goal's attempts."""
    await scene.first_turn(goal=_OBJECTIVE)
    held = await scene.hold(await scene.send())
    await scene.settle()

    async def fails(*_args: Any, **_kwargs: Any) -> None:
        raise RuntimeError("a fault")

    monkeypatch.setattr(controller, "chat_repository_access", fails)
    await scene.finish("succeeded")
    assert (await scene.api.delete(scene.chat, held)).status_code == 200
    await finish_detached_work(30)

    [wakeup] = await scene.api.pool.fetch(
        "SELECT attempts, not_before > NOW() AS later FROM agent_goal_wakeups "
        "WHERE state = 'pending'"
    )
    assert dict(wakeup) == {"attempts": 1, "later": True}


@pytest.mark.parametrize("message_", [_is_held, _is_deleted])
async def test_a_goal_goes_on_when_the_message_goes_away_as_it_is_put_back(
    scene: _Scene,
    monkeypatch: pytest.MonkeyPatch,
    message_: Callable[[_Scene, dict[str, Any]], Awaitable[Any]],
) -> None:
    """The write finds the wakeup taken, so it is for whoever has it to look again."""
    await scene.first_turn(goal=_OBJECTIVE)
    message = await scene.send()
    await scene.settle()
    _no_check_answers(monkeypatch)

    async def goes_away() -> None:
        assert (await message_(scene, message)).status_code == 200

    _once_after(monkeypatch, controller, "settle_queue", goes_away)
    await scene.finish("succeeded")

    assert await _turns(scene) == [("human", "succeeded"), ("goal", "queued")]


async def test_a_goal_waits_for_the_turn_that_starts_as_it_is_put_back(
    scene: _Scene, monkeypatch: pytest.MonkeyPatch
) -> None:
    """The loop could check the first message meanwhile. The second one waits behind its turn."""
    await scene.first_turn(goal=_OBJECTIVE)
    await scene.send()
    await scene.send("and the changelog")
    await scene.settle()
    _no_check_answers(monkeypatch, times=2)
    _once_after(monkeypatch, controller, "settle_queue", scene.sweep)

    await scene.finish("succeeded")

    assert await _turns(scene) == [("human", "succeeded"), ("human", "queued")]
    assert await _parked_behind(scene) == [(await scene.api.turns(scene.chat))[-1]["id"]]


async def test_a_message_let_go_while_the_goal_is_judged_goes_first(
    scene: _Scene, monkeypatch: pytest.MonkeyPatch
) -> None:
    """The settlement found it held. Then its owner lets it go, and its own check fails."""
    await scene.first_turn(goal=_OBJECTIVE)
    held = await scene.hold(await scene.send())
    await scene.settle()

    async def let_go() -> None:
        _no_check_answers(monkeypatch, times=1)
        edited = await scene.api.edit(scene.chat, held, state="queued")
        assert edited.status_code == 200 and edited.json()["job"] is None, edited.text

    _once_after(monkeypatch, controller, "chat_repository_access", let_go)
    await scene.finish("succeeded")

    assert await _turns(scene) == [("human", "succeeded"), ("human", "queued")]


async def _sends_behind_it(scene: _Scene, _held: dict[str, Any]) -> Any:
    return await scene.api.send(scene.chat, "and the changelog")


async def _edits_it(scene: _Scene, held: dict[str, Any]) -> Any:
    return await scene.api.edit(scene.chat, held, prompt="and all the docs", state="held")


async def _deletes_it(scene: _Scene, held: dict[str, Any]) -> Any:
    return await scene.api.delete(scene.chat, held)


async def _stops_the_turn(scene: _Scene, _held: dict[str, Any]) -> Any:
    return await scene.api.client.post(f"/v1/agent/jobs/{scene.job['id']}/cancel")


@pytest.mark.parametrize("request_", [_sends_behind_it, _edits_it, _deletes_it, _stops_the_turn])
async def test_a_request_does_not_wait_for_the_check_of_a_goal(
    scene: _Scene,
    monkeypatch: pytest.MonkeyPatch,
    request_: Callable[[_Scene, dict[str, Any]], Awaitable[Any]],
) -> None:
    """A goal is due behind a held message, and GitHub does not answer whether it may go on."""
    await scene.first_turn(goal=_OBJECTIVE)
    held = await scene.hold(await scene.send())
    await scene.settle()
    await scene.finish_is_stored()
    real, asked, answers = controller.chat_repository_access, asyncio.Event(), asyncio.Event()

    async def slow(*args: Any, **kwargs: Any) -> Any:
        asked.set()
        await answers.wait()
        return await real(*args, **kwargs)

    monkeypatch.setattr(controller, "chat_repository_access", slow)
    async with asyncio.timeout(60):
        answer = await request_(scene, held)
        assert answer.status_code in (200, 201), answer.text
        await asked.wait()
    assert await _turns(scene) == [("human", "succeeded")]

    answers.set()
    await finish_detached_work(30)
    assert await _turns(scene) == [("human", "succeeded"), ("goal", "queued")]


async def test_a_stop_answers_once_the_goal_waits_for_the_turn(
    scene: _Scene, monkeypatch: pytest.MonkeyPatch
) -> None:
    """So the end of the turn, which can follow at once, finds the goal and pauses it."""
    monkeypatch.setattr(advance, "_PARKING_WAIT_S", 60.0)
    await scene.first_turn(goal=_OBJECTIVE)

    assert (await _stops_the_turn(scene, {})).status_code == 200

    assert await _parked_behind(scene) == [scene.job["id"]]


@pytest.mark.parametrize("step", ["prepare_message", "chat_repository_access"])
async def test_a_look_that_is_cut_short_gives_the_goal_back(
    scene: _Scene, monkeypatch: pytest.MonkeyPatch, step: str
) -> None:
    """A pass has a deadline. The next one judges the goal, with all of its attempts left."""
    await scene.first_turn(goal=_OBJECTIVE)
    if step == "prepare_message":
        await scene.send()
    await scene.settle()
    await scene.finish_is_stored()
    asked = asyncio.Event()

    async def hangs(*_args: Any, **_kwargs: Any) -> None:
        asked.set()
        await asyncio.Event().wait()

    owner = pending_messages if step == "prepare_message" else controller
    with monkeypatch.context() as silent:
        silent.setattr(owner, step, hangs)
        looking = asyncio.create_task(scene.sweep())
        await asyncio.wait_for(asked.wait(), 60)
        looking.cancel()
        await asyncio.wait({looking})

    [wakeup] = await scene.api.pool.fetch(
        "SELECT attempts, lease_owner, lease_expires_at, not_before <= NOW() AS due "
        "FROM agent_goal_wakeups WHERE state = 'pending'"
    )
    assert dict(wakeup) == {
        "attempts": 0,
        "lease_owner": None,
        "lease_expires_at": None,
        "due": True,
    }

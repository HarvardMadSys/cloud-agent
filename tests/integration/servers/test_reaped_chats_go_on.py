"""What follows a turn that the reaper ended, or a message that recovery gave back.

The reaper ends a turn whose host is not heard of again. No request comes that would start the
chat's next turn, so it wakes the loop that does. That loop waits an hour here if nothing wakes it.
"""

from __future__ import annotations

import asyncio
import contextlib
from dataclasses import fields
from typing import TYPE_CHECKING, Any

import pytest
from tests.integration.servers.test_pending_message_queue import api as api
from tests.support.due_chats import advance_due

from cloud_agent import settings
from cloud_agent.application.messages import pending_messages
from cloud_agent.bootstrap.loops import MAIN_LOOPS, MainNeeds
from cloud_agent.domain.turn_endings import SettledOutcome
from cloud_agent.workers import recovery_maintenance
from cloud_agent.workers.attempts import reap_expired_attempts

if TYPE_CHECKING:
    from collections.abc import AsyncIterator, Callable

    from tests.integration.servers.test_pending_message_queue import Api

pytestmark = [pytest.mark.dbtest, pytest.mark.asyncio]


@contextlib.asynccontextmanager
async def _loops(api: Api, monkeypatch: pytest.MonkeyPatch) -> AsyncIterator[None]:
    """The reaper with its recovery, and the sweep, as the process runs them."""
    monkeypatch.setattr(recovery_maintenance, "REAP_INTERVAL_S", 3600.0)
    monkeypatch.setitem(reap_expired_attempts.__kwdefaults__, "interval_seconds", 0.05)
    # These two ask for nothing else. The event with which one wakes the other is the process's own.
    needs: dict[str, Any] = {field.name: None for field in fields(MainNeeds)}
    del needs["chats_due"]
    process = MainNeeds(**needs | {"storage": api.store, "owners": api.owners})
    listed = {loop.name: loop for loop in MAIN_LOOPS}
    loops = [
        asyncio.create_task(listed[name].run(process))
        for name in ("reaper_task", "conversation_advance_task")
    ]
    try:
        yield
    finally:
        for loop in loops:
            loop.cancel()
        await asyncio.gather(*loops, return_exceptions=True)


async def _until(what: Callable[[], Any]) -> None:
    async with asyncio.timeout(60):
        while not await what():
            await asyncio.sleep(0.02)


async def _runs_with_a_message_behind(api: Api) -> dict[str, Any]:
    """A turn whose host has settled it as a success, and a message that waits for its end."""
    job = await api.create()
    turn = await api.start(job)
    assert (await api.send(job["thread_id"], "and the docs")).status_code == 201
    assert await api.store.sandbox.settle_thread_sandbox(
        **turn["fence"],
        residency_generation=turn["residency_generation"],
        job_id=turn["job_id"],
        context_status="live",
        native_session_id=f"native-{turn['thread_id']}",
        idle_timeout_seconds=1800,
        base_sha=turn.get("base_sha"),
        outcome=SettledOutcome("succeeded", None),
    )
    return turn


async def _hosts_are_lost(api: Api, *turns: dict[str, Any]) -> None:
    await api.pool.execute(
        "UPDATE agent_attempts SET lease_expires_at = NOW() - INTERVAL '1 second' "
        "WHERE id = ANY($1::bigint[])",
        [turn["attempt_id"] for turn in turns],
    )


async def _count(api: Api, state: str) -> int:
    return await api.pool.fetchval("SELECT count(*) FROM agent_jobs WHERE state = $1", state)


async def _newest(api: Api, thread_id: str) -> tuple[str, str]:
    turn = (await api.turns(thread_id))[-1]
    return turn["task_prompt"], turn["state"]


async def test_a_chat_goes_on_at_once_when_the_reaper_has_ended_its_turn(
    api: Api, monkeypatch: pytest.MonkeyPatch
) -> None:
    turn = await _runs_with_a_message_behind(api)

    async with _loops(api, monkeypatch):
        await _hosts_are_lost(api, turn)
        await _until(lambda: _count(api, "queued"))

    assert await _newest(api, turn["thread_id"]) == ("and the docs", "queued")


async def test_a_chat_goes_on_at_once_when_a_message_comes_back_from_a_turn_that_ended(
    api: Api, monkeypatch: pytest.MonkeyPatch
) -> None:
    """The process that was handing the message over has stopped."""
    job = await api.create()
    await api.run(job)
    await api.pool.execute(
        "INSERT INTO agent_pending_messages (id, thread_id, user_id, state, prompt, "
        "send_now_job_id, send_now_requested_at, updated_at) "
        "SELECT 'apmsg_1', thread_id, user_id, 'sending', 'and the docs', id, "
        "NOW() - INTERVAL '5 minutes', NOW() - INTERVAL '5 minutes' FROM agent_jobs WHERE id = $1",
        job["id"],
    )

    async with _loops(api, monkeypatch):
        await _until(lambda: _count(api, "queued"))

    assert await _newest(api, job["thread_id"]) == ("and the docs", "queued")


async def test_many_turns_that_end_at_once_start_only_as_many_as_their_owner_may_queue(
    api: Api, monkeypatch: pytest.MonkeyPatch
) -> None:
    limits = {"turns.max_running_per_user": 0, "turns.max_queued_per_user": 0}
    read = settings.get_setting
    monkeypatch.setattr(
        settings, "get_setting", lambda key: limits[key] if key in limits else read(key)
    )
    await api.pool.execute("UPDATE agent_runner_hosts SET slots_total = 100")
    turns = [await _runs_with_a_message_behind(api) for _ in range(12)]
    limits["turns.max_queued_per_user"] = 5

    async with _loops(api, monkeypatch):
        await _hosts_are_lost(api, *turns)
        await _until(lambda: _count(api, "queued"))
        await _until(lambda: _is(api, succeeded=12, queued=5))
        # The five are queued before the pass has looked at every chat.
        await _until(lambda: _no_chat_is_due(api))
    # A pass that looks again adds none, and the rest still wait in line.
    assert await advance_due(api.store, owners=api.owners) == 0

    assert await _is(api, succeeded=12, queued=5)
    waiting = await api.pool.fetch(
        "SELECT p.state, t.queue_paused_reason FROM agent_pending_messages p "
        "JOIN agent_threads t ON t.id = p.thread_id"
    )
    assert [tuple(row) for row in waiting] == [("queued", None)] * 7


async def test_a_slow_check_for_one_chat_holds_up_no_other_lease(
    api: Api, monkeypatch: pytest.MonkeyPatch
) -> None:
    """The reaper goes on with its next pass while GitHub does not answer for the chat before."""
    first, second = [await _runs_with_a_message_behind(api) for _ in range(2)]
    asked = asyncio.Event()

    async def hangs(*_args: Any, **_kwargs: Any) -> None:
        asked.set()
        await asyncio.Event().wait()

    monkeypatch.setattr(pending_messages, "prepare_message", hangs)
    async with _loops(api, monkeypatch):
        await _hosts_are_lost(api, first)
        await asyncio.wait_for(asked.wait(), 60)
        await _hosts_are_lost(api, second)
        await _until(lambda: _is(api, succeeded=2))


async def _is(api: Api, **turns: int) -> bool:
    return all([await _count(api, state) == count for state, count in turns.items()])


async def _no_chat_is_due(api: Api) -> bool:
    return not await api.store.conversation_queries.chats_to_advance(
        limit=1,
        after=None,
        max_queued_turns_per_user=settings.integer_setting("turns.max_queued_per_user"),
    )

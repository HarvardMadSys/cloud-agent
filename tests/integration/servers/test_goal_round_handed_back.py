"""One goal write asks for one round, also when the round it was made in goes back to the queue."""

from __future__ import annotations

from contextlib import nullcontext
from typing import TYPE_CHECKING
from unittest.mock import AsyncMock, patch

import pytest
from tests.integration.servers.test_goal_stop import (
    _WRITES,
    _after_a_pass,
    _goal,
    _report,
    _write_goal,
)
from tests.integration.servers.test_pending_message_queue import api as api

from cloud_agent.application.detached_work import finish_detached_work
from cloud_agent.application.goals.controller import consume_wakeup
from cloud_agent.settings import number_setting

if TYPE_CHECKING:
    from tests.integration.servers.test_pending_message_queue import Api

pytestmark = [pytest.mark.dbtest, pytest.mark.asyncio]


async def _round_handed_back(api: Api, write: str, *, looked_at: bool) -> str:
    """A chat whose owner wrote the goal while a host held a round it then gave back unrun."""
    job = await api.create(prompt="ship it", goal={"objective": "the export works"})
    await api.run(job)
    held = (await api.turns(job["thread_id"]))[-1]
    claim = await api.claim(held["id"])
    # The write looks at its own wakeup, which then waits for the round that holds the chat. Not
    # looked at: the control plane stopped between the two.
    stopped = patch("cloud_agent.api.jobs.start_goal", AsyncMock())
    with nullcontext() if looked_at else stopped:
        await _write_goal(api, job["thread_id"], write)
    await finish_detached_work(10)
    assert await api.store.attempt_commands.release_claim(
        job_id=held["id"],
        attempt_id=claim["attempt_id"],
        lease_generation=claim["lease_generation"],
    )
    return job["thread_id"]


@_WRITES
@pytest.mark.parametrize("looked_at", [True, False])
async def test_one_pass_withdraws_the_round_and_starts_the_next(
    api: Api, write: str, looked_at: bool
):
    thread_id = await _round_handed_back(api, write, looked_at=looked_at)

    assert await _after_a_pass(api, thread_id) == [
        ("human", "succeeded"),
        ("goal", "cancelled"),
        ("goal", "queued"),
    ]
    assert await _pending_wakeups(api, thread_id) == 0


@_WRITES
@pytest.mark.parametrize(
    ("outcome", "goal"),
    [("complete", ("complete", None)), ("needs_input", ("paused", "needs_input"))],
)
async def test_no_round_follows_the_one_that_settles_the_goal(
    api: Api, outcome: str, goal: tuple[str, str | None], write: str
):
    thread_id = await _round_handed_back(api, write, looked_at=False)
    for _ in range(3):  # A wakeup left behind by the first pass waits for the round at the second.
        await _after_a_pass(api, thread_id)
    turn = await api.start((await api.turns(thread_id))[-1])
    await _report(api, turn, outcome)

    await api.finish(turn)

    assert await _after_a_pass(api, thread_id) == [
        ("human", "succeeded"),
        ("goal", "cancelled"),
        ("goal", "succeeded"),
    ]
    assert await _goal(api, thread_id) == goal


async def test_a_worker_that_already_holds_the_writes_request_starts_no_second_round(api: Api):
    thread_id = await _round_handed_back(api, "new_bound", looked_at=False)
    (held,) = [
        wakeup
        for wakeup in await api.store.goal_wakeups.claim_wakeups(thread_id=thread_id)
        if wakeup["trigger_ref"].startswith("set:") and wakeup["revision"] == 2
    ]

    await api.store.goals.sweep_goal_scheduling(
        arm_after_seconds=number_setting("goals.arm_after_seconds"),
        stalled_after_seconds=number_setting("goals.stalled_after_seconds"),
    )
    assert await consume_wakeup(store=api.store, owners=api.owners, wakeup=held) == "none"

    turns = await _after_a_pass(api, thread_id)
    assert turns == [("human", "succeeded"), ("goal", "cancelled"), ("goal", "queued")]
    assert await _pending_wakeups(api, thread_id) == 0


async def _pending_wakeups(api: Api, thread_id: str) -> int:
    return int(
        await api.pool.fetchval(
            "SELECT count(*) FROM agent_goal_wakeups WHERE thread_id = $1 AND state = 'pending'",
            thread_id,
        )
    )

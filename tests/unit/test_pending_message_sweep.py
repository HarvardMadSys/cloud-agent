"""A queue sweep that is cut short goes on with the queues after the one that held it up."""

from __future__ import annotations

import asyncio
from types import SimpleNamespace
from typing import Any

import pytest

from cloud_agent.application import pending_messages
from cloud_agent.application.pending_messages import QueueSweep, settle_waiting_queues
from cloud_agent.domain.pending_messages import SettleOutcome


class _SweepRepository:
    def __init__(self, thread_ids: list[str]) -> None:
        self.thread_ids = thread_ids
        self.after_values: list[str | None] = []

    async def threads_to_settle(
        self, *, limit: int, after: str | None, max_queued_turns_per_user: int
    ) -> list[str]:
        self.after_values.append(after)
        return [thread_id for thread_id in self.thread_ids if after is None or thread_id > after][
            :limit
        ]


@pytest.mark.asyncio
async def test_a_queue_that_outlasts_the_pass_does_not_hold_up_the_ones_after_it(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    repository = _SweepRepository(["thread-a", "thread-b", "thread-c"])
    store = SimpleNamespace(pending_messages=repository)
    entered_second = asyncio.Event()
    visited: list[str] = []

    async def settle(
        _store: Any, *, thread_id: str, owners: Any, app_credentials: Any
    ) -> SettleOutcome:
        del owners, app_credentials
        visited.append(thread_id)
        if thread_id == "thread-b":
            entered_second.set()
            await asyncio.Event().wait()
        return SettleOutcome()

    monkeypatch.setattr(pending_messages, "settle_queue_with", settle)
    sweep = QueueSweep()
    task = asyncio.create_task(
        settle_waiting_queues(store, owners=None, github_app=None, limit=3, sweep=sweep)
    )
    await asyncio.wait_for(entered_second.wait(), timeout=1)
    task.cancel()
    with pytest.raises(asyncio.CancelledError):
        await task

    # The second queue would hold up every pass that began with it.
    assert sweep.after == "thread-b"
    assert (
        await settle_waiting_queues(store, owners=None, github_app=None, limit=3, sweep=sweep) == 1
    )
    assert visited == ["thread-a", "thread-b", "thread-c"]
    assert repository.after_values == [None, "thread-b"]
    # It is looked at again once the sweep has been through all of them.
    assert sweep.after is None


@pytest.mark.asyncio
async def test_queues_that_met_the_limit_leave_the_pass_its_room_for_others(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """One turn started and put the owner at the limit: the rest of its page is not work done."""
    repository = _SweepRepository(["a-1", "a-2", "a-3", "b-1", "b-2"])
    visited: list[str] = []

    async def settle(
        _store: Any, *, thread_id: str, owners: Any, app_credentials: Any
    ) -> SettleOutcome:
        del owners, app_credentials
        visited.append(thread_id)
        return SettleOutcome(over_limit=thread_id in {"a-2", "a-3"})

    monkeypatch.setattr(pending_messages, "settle_queue_with", settle)
    store = SimpleNamespace(pending_messages=repository)
    sweep = QueueSweep()

    await settle_waiting_queues(store, owners=None, github_app=None, limit=3, sweep=sweep)

    assert visited == ["a-1", "a-2", "a-3", "b-1", "b-2"]
    # The room is used up exactly at the last queue, so the next pass finds the end.
    assert sweep.after == "b-2"

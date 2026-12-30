"""The periodic sweep reaches every due chat, whatever cuts its passes short."""

from __future__ import annotations

import asyncio
from collections import Counter
from types import SimpleNamespace
from typing import Any

import pytest
from tests.support.due_chats import advance_due

from cloud_agent.application.turns import sweep
from cloud_agent.application.turns.sweep import SweepCursor, advance_due_chats
from cloud_agent.domain.queued_turns import MAX_QUEUED_TURNS_SETTING
from cloud_agent.settings import integer_setting

pytestmark = pytest.mark.asyncio


class _Chats:
    """Due chats that stay due, some of which never finish being looked at."""

    def __init__(self, monkeypatch: pytest.MonkeyPatch, *ids: str) -> None:
        self.ids = sorted(ids)
        self.hanging: set[str] = set()
        self.pages: list[str | None] = []
        self.visited: list[str] = []
        self.now = self.most_at_once = 0
        self.store: Any = SimpleNamespace(conversation_queries=self)
        monkeypatch.setattr(sweep, "advance", self._advance)

    async def chats_to_advance(
        self, *, limit: int, after: str | None, max_queued_turns_per_user: int
    ) -> list[str]:
        assert max_queued_turns_per_user == integer_setting(MAX_QUEUED_TURNS_SETTING)
        self.pages.append(after)
        return [chat for chat in self.ids if after is None or chat > after][:limit]

    async def _advance(
        self, _store: Any, *, thread_id: str, owners: Any, github_app: Any, wait_for_goal: bool
    ) -> None:
        # Or the chats at a time would not count those whose goal waits for GitHub.
        assert wait_for_goal
        del owners, github_app
        self.visited.append(thread_id)
        self.now += 1
        self.most_at_once = max(self.most_at_once, self.now)
        try:
            await (asyncio.Event().wait() if thread_id in self.hanging else asyncio.sleep(0))
        finally:
            self.now -= 1

    async def a_pass(self, cursor: SweepCursor) -> list[str]:
        """Which chats one pass looked at before it was over, or before nothing moved any more."""
        self.visited.clear()
        sweeping = asyncio.ensure_future(
            advance_due_chats(self.store, owners=None, github_app=None, cursor=cursor)
        )
        for _ in range(200):
            await asyncio.sleep(0)
        assert sweeping.done() or self.hanging
        sweeping.cancel()
        await asyncio.wait([sweeping])
        assert self.now == 0
        return list(self.visited)


async def test_a_pass_looks_at_every_chat_once_a_few_at_a_time(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setattr(sweep, "_PAGE_SIZE", 50)
    chats = _Chats(monkeypatch, *(f"{number:03}" for number in range(130)))

    assert await advance_due(chats.store, owners=None) == 130

    assert chats.visited == chats.ids
    assert chats.most_at_once == 4
    assert chats.pages == [None, "049", "099"]


async def test_chats_that_outlast_a_pass_do_not_hold_up_the_ones_after_them(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    chats = _Chats(monkeypatch, *"abcdefgh")
    chats.hanging = set("abcd")
    cursor = SweepCursor(after=None)

    assert await chats.a_pass(cursor) == list("abcd")
    assert cursor.after == "d"
    # The next pass begins after them, and comes to them last.
    assert await chats.a_pass(cursor) == list("efghabcd")


async def test_a_slow_chat_leaves_the_others_their_places(monkeypatch: pytest.MonkeyPatch) -> None:
    chats = _Chats(monkeypatch, *"abcdefgh")
    chats.hanging = {"a", "c"}

    assert await chats.a_pass(SweepCursor(after=None)) == list("abcdefgh")


async def test_a_pass_from_the_middle_goes_on_with_the_chats_before_it(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    chats = _Chats(monkeypatch, *"abcdef")
    cursor = SweepCursor(after="cc")

    assert await chats.a_pass(cursor) == list("defabc")
    # All were looked at, so the next one asks for them once.
    assert cursor.after is None
    chats.pages.clear()
    assert await chats.a_pass(cursor) == list("abcdef")
    assert chats.pages == [None]


async def test_restarts_during_an_outage_leave_no_chat_out(monkeypatch: pytest.MonkeyPatch) -> None:
    """Every pass covers only a few chats, and every process does only one pass."""
    chats = _Chats(monkeypatch, *(f"athr_{number:x}" for number in range(16)))
    chats.hanging = set(chats.ids)
    reached: Counter[str] = Counter()

    # Places as different as those that the processes draw.
    for number in range(16):
        reached.update(await chats.a_pass(SweepCursor(after=f"athr_{number * 5 % 16:x}8")))

    assert set(reached) == set(chats.ids)


async def test_a_new_process_begins_at_a_place_among_the_ids_of_chats() -> None:
    places = {SweepCursor().after for _ in range(20)}

    assert len(places) == 20
    assert all(place is not None and place.startswith("athr_") for place in places)

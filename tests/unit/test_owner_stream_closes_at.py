"""Owner streams that open together do not end together.

Every tab's streams reconnect within about a second of a deploy. With one fixed
deadline they would all end together again at every cap after it, and each end
costs every tab a reconnect and the reads that follow. So each stream ends at
its own point in the last ``OWNER_STREAM_END_SPREAD`` of ``OWNER_STREAM_MAX_S``,
drawn by ``owner_stream_closes_at``, and never past the cap.

The stream of a turn and the change stream are shown asking for that deadline
beside their cap tests; the terminal relay is shown here, driven directly.
"""

from __future__ import annotations

import asyncio
import math
import random
from collections import Counter

import pytest

from cloud_agent.api import workspace
from cloud_agent.api._owner_auth import (
    OWNER_STREAM_END_SPREAD,
    OWNER_STREAM_MAX_S,
    owner_stream_closes_at,
)

OPENED_AT = 5_000.0
#: The old fixed deadline, which no stream may pass.
LATEST = OPENED_AT + OWNER_STREAM_MAX_S
EARLIEST = OPENED_AT + OWNER_STREAM_MAX_S * (1 - OWNER_STREAM_END_SPREAD)


def test_seeded_deadlines_spread_across_the_window_and_never_pass_the_cap():
    draws = random.Random(20261204)
    ends = [
        owner_stream_closes_at(OPENED_AT, OWNER_STREAM_MAX_S, draw=draws.random)
        for _ in range(10_000)
    ]

    assert max(ends) <= LATEST, "no stream outlives the cap"
    assert min(ends) >= EARLIEST - 1e-9
    window = LATEST - EARLIEST
    tenths = Counter(min(int((end - EARLIEST) / window * 10), 9) for end in ends)
    assert sorted(tenths) == list(range(10))
    assert all(800 <= count <= 1_200 for count in tenths.values()), tenths
    assert min(ends) < EARLIEST + window / 100 and max(ends) > LATEST - window / 100


def test_the_window_runs_from_the_caps_last_share_to_the_cap_itself():
    latest = owner_stream_closes_at(OPENED_AT, OWNER_STREAM_MAX_S, draw=lambda: 0.0)
    earliest = owner_stream_closes_at(
        OPENED_AT, OWNER_STREAM_MAX_S, draw=lambda: math.nextafter(1.0, 0.0)
    )

    assert latest == LATEST, "the latest end is the cap itself"
    assert earliest == pytest.approx(EARLIEST)
    assert earliest < latest


class _Shell:
    """A terminal that never exits; its manager writes a keepalive into the quiet."""

    def __init__(self) -> None:
        self.closed = False

    async def __aiter__(self):
        while True:
            await asyncio.sleep(0.005)
            yield b": keepalive\n\n"

    async def aclose(self) -> None:
        self.closed = True


class _Request:
    async def is_disconnected(self) -> bool:
        return False


async def test_the_terminal_relay_ends_at_the_deadline_drawn_within_its_cap(monkeypatch):
    """The relay asks for its own end within this module's cap, and keeps to it.

    The cap is left long, so only the drawn deadline can end the relay in time.
    """
    asked: list[float] = []

    def closes_at(opened_at: float, cap: float) -> float:
        asked.append(cap)
        return opened_at + 0.05

    monkeypatch.setattr(workspace, "OWNER_STREAM_MAX_S", 123.0)
    monkeypatch.setattr(workspace, "owner_stream_closes_at", closes_at)
    shell = _Shell()

    async def relay() -> bytes:
        relayed = workspace._relay_terminal_stream(shell, _Request())  # type: ignore[arg-type]
        return b"".join([chunk async for chunk in relayed])

    relayed = await asyncio.wait_for(relay(), 2)

    assert asked == [123.0]
    assert relayed.endswith(b"\n\n"), "it still ends only where a frame does"
    assert shell.closed is True, "the sandbox manager's stream is released"

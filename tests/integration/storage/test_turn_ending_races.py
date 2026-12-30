"""The host's report, the reaper and the owner's Stop meet on one turn, and one of them ends it.

Each round brings one chat to the same situation, gives its attempt's lease a few milliseconds and
then runs at once: the host's report, sent twice as after a lost answer, two reapers and, in most
rounds, the owner's Stop. Exactly one report or one reaper may end the attempt, and every row of
every table must be as if the calls that counted had come one after another. A failure names its
round, whose times come from a fixed seed.
"""

from __future__ import annotations

import asyncio
import random
from typing import TYPE_CHECKING, Any

import pytest
import pytest_asyncio
from tests.integration.storage.test_turn_endings import _DELAYS_S, _RETRY_S, _Scene
from tests.support.agent_jobs import create_job
from tests.support.db import reset_agent_tables
from tests.support.row_records import Recorder, recorder
from tests.support.sandbox_restores import ARCHIVE_HOST, claim_on_host

from cloud_agent.domain.turn_endings import SettledOutcome

if TYPE_CHECKING:
    from collections.abc import AsyncIterator, Awaitable, Callable

pytestmark = [pytest.mark.dbtest, pytest.mark.asyncio]

_ROUNDS = 24
#: Within how many seconds of each other the calls of a round start: about as long as one takes.
_SPREAD_S = 0.03
#: How long a round waits for its attempt to end, before it fails.
_CLOSED_WITHIN_S = 15.0

type _Report = Callable[[_Scene], Awaitable[bool]]

#: How far the turn got, and what its host reports then. ``decided`` is a turn whose settlement
#: also said how it ends, which a reaper then applies.
_REPORTS: dict[str, _Report] = {
    "settled": lambda scene: scene.finish("succeeded", "agent completed"),
    "decided": lambda scene: scene.finish("succeeded", "agent completed"),
    "admitted": lambda scene: scene.finish("failed", "the agent failed"),
    "reserved": lambda scene: scene.release("sandbox_busy"),
}


async def _lease_ends(scene: _Scene, after_s: float) -> None:
    async with scene.pool.acquire() as conn:
        await conn.execute(
            "UPDATE agent_attempts SET lease_expires_at = clock_timestamp() "
            "+ make_interval(secs => $2) WHERE id = $1",
            scene.claim["attempt_id"],
            after_s,
        )


async def _reap_until_closed(scene: _Scene) -> list[dict[str, Any]]:
    """What a reaper took, once the attempt runs no more."""
    taken: list[dict[str, Any]] = []
    while True:
        taken += await scene.store.attempt_commands.reap_expired()
        async with scene.pool.acquire() as conn:
            if not await conn.fetchval(
                "SELECT status = 'running' FROM agent_attempts WHERE id = $1",
                scene.claim["attempt_id"],
            ):
                return taken
        await asyncio.sleep(0.01)


async def _stop(scene: _Scene) -> str | None:
    return await scene.store.attempt_commands.request_cancel(
        job_id=scene.turn["id"], user_id="user-1"
    )


def _rows(watched: Recorder) -> str:
    """Every row that changed, but for when the lease ends, which each round draws."""
    return "\n".join(line for line in watched.text.splitlines() if "lease_expires_at" not in line)


class _Rounds:
    """One situation, raced and run in order."""

    def __init__(self, pool: Any, watched: Recorder, stage: str) -> None:
        self.pool, self.watched, self.stage = pool, watched, stage
        self.report = _REPORTS[stage]
        #: What each order of the calls leaves, by who ended the attempt and when the Stop came.
        self._in_order: dict[tuple[str, str], str] = {}

    async def scene(self) -> _Scene:
        async with self.pool.acquire() as conn:
            await reset_agent_tables(conn)
        scene = _Scene(self.pool, self.watched)
        if self.stage == "decided":
            scene.decided = SettledOutcome("succeeded", "agent completed")
        await scene.later_turn("settled" if self.stage == "decided" else self.stage)
        await scene.others_wait()
        # Another turn on the same host, so that a slot given back twice shows.
        await create_job(scene.store, user_id="user-2")
        assert await claim_on_host(scene.store, scene.host, ARCHIVE_HOST)
        return scene

    async def in_order(self, ended_by: str, stop: str) -> str:
        """The rows that the same calls leave one after another."""
        if (ended_by, stop) not in self._in_order:
            scene = await self.scene()
            async with self.watched.watching():
                if stop == "before":
                    await _stop(scene)
                if ended_by == "report":
                    assert await self.report(scene)
                else:
                    await _lease_ends(scene, 0)
                    async with asyncio.timeout(_CLOSED_WITHIN_S):
                        assert len(await _reap_until_closed(scene)) == 1
                if stop == "after":
                    await _stop(scene)
            self._in_order[ended_by, stop] = _rows(self.watched)
        return self._in_order[ended_by, stop]

    async def race(self, number: int) -> str:
        """Run one round, compare what it left, and say who ended the attempt."""
        rnd = random.Random(f"{self.stage} {number}")
        # The first two of four are decided by the lease; it ends in the middle of the others.
        lease_s = (_RETRY_S, 0.0, *(rnd.uniform(0, _SPREAD_S) for _ in range(2)))[number % 4]
        scene = await self.scene()

        async def late[T](call: Callable[[_Scene], Awaitable[T]]) -> T:
            await asyncio.sleep(rnd.uniform(0, _SPREAD_S))
            return await call(scene)

        async with self.watched.watching():
            await _lease_ends(scene, lease_s)
            try:
                async with asyncio.timeout(_CLOSED_WITHIN_S), asyncio.TaskGroup() as calls:
                    reports = [calls.create_task(late(self.report)) for _ in range(2)]
                    reapers = [calls.create_task(late(_reap_until_closed)) for _ in range(2)]
                    stopping = calls.create_task(late(_stop)) if rnd.random() < 0.7 else None
                    if lease_s < _RETRY_S:
                        # The recorder refuses a time it does not know that is still to come.
                        calls.create_task(asyncio.sleep(lease_s))
            except TimeoutError:
                pytest.fail(f"round {number}: nothing ended the attempt")
        said = [report.result() for report in reports]
        taken = [action for reaper in reapers for action in reaper.result()]
        assert sum(said) + len(taken) == 1, f"round {number}: {said} reported, {taken} reaped"
        ended_by = "reaper" if taken else "report"
        stop = "never"
        if stopping is not None:
            # A Stop that finds the turn running has come before its end.
            stop = "before" if stopping.result() == "running" else "after"
        host = await scene.store.host_pool.get_host(host=scene.host)
        assert host is not None and host["slots_used"] == 1, f"round {number}: not the other's slot"
        left = _rows(self.watched)
        assert left == await self.in_order(ended_by, stop), (
            f"round {number}: ended by the {ended_by}, stopped {stop}"
        )
        return ended_by


@pytest_asyncio.fixture(name="watched")
async def _watched(job_pool) -> AsyncIterator[Recorder]:
    async with recorder(job_pool, delays_s=_DELAYS_S) as watched:
        yield watched


@pytest.mark.parametrize("stage", _REPORTS)
async def test_one_ending_wins_and_leaves_its_rows_complete(
    job_pool, watched: Recorder, stage: str
) -> None:
    rounds = _Rounds(job_pool, watched, stage)
    ended_by = [await rounds.race(number) for number in range(_ROUNDS)]
    assert set(ended_by) == {"report", "reaper"}

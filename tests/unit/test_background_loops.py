"""A background loop that crashes is started again, later each time, and is alerted."""

from __future__ import annotations

import asyncio
import logging
from pathlib import Path
from typing import TYPE_CHECKING, Any

import pytest
import yaml
from prometheus_client import CollectorRegistry
from tests.support.background_loops import end_loops, start_loop

from cloud_agent.bootstrap import background_loops as module
from cloud_agent.bootstrap.background_loops import (
    HEALTHY_AFTER_S,
    RESTART_LONGEST_S,
    BackgroundLoops,
    RunningTime,
)
from cloud_agent.bootstrap.readiness import ESSENTIAL_LOOPS, Readiness
from cloud_agent.metrics.background_loops import BackgroundLoopMetrics

if TYPE_CHECKING:
    from collections.abc import Callable

_COOLDOWN_S = 1800.0


class _Clock:
    """A clock that moves only when told, and the timers set on it."""

    def __init__(self) -> None:
        self.now = 1000.0
        self.timers: list[_Timer] = []

    def __call__(self) -> float:
        return self.now

    def call_later(self, delay: float, callback: Callable[[], None]) -> _Timer:
        timer = _Timer(self.now + delay, callback)
        self.timers.append(timer)
        return timer

    @property
    def waiting(self) -> list[float]:
        """How long each timer still has to wait."""
        return [timer.due - self.now for timer in self.timers if not timer.cancelled]

    async def advance(self, seconds: float) -> None:
        self.now += seconds
        due = [timer for timer in self.timers if timer.due <= self.now]
        self.timers = [timer for timer in self.timers if timer.due > self.now]
        for timer in due:
            if not timer.cancelled:
                timer.callback()
        await _settle()


class _Timer:
    def __init__(self, due: float, callback: Callable[[], None]) -> None:
        self.due = due
        self.callback = callback
        self.cancelled = False

    def cancel(self) -> None:
        self.cancelled = True


class _Work:
    """A loop that runs until the test ends it."""

    def __init__(self) -> None:
        self.starts = 0
        self._end: asyncio.Future[None]

    async def __call__(self) -> None:
        self.starts += 1
        self._end = asyncio.get_running_loop().create_future()
        await self._end

    async def crash(self) -> None:
        self._end.set_exception(RuntimeError("password=secret"))
        await _settle()

    async def finish(self) -> None:
        self._end.set_result(None)
        await _settle()


async def _settle() -> None:
    for _ in range(5):
        await asyncio.sleep(0)


class _Bench:
    def __init__(self) -> None:
        self.clock = _Clock()
        self.alerts: list[tuple[str, dict[str, str]]] = []
        self.delivery_error: Exception | None = None
        self.loops = BackgroundLoops(
            alert=self._deliver,
            clock=self.clock,
            call_later=self.clock.call_later,
            # Stands still: how long a loop has not succeeded is test_loop_passes.py's subject.
            running_time=RunningTime(_Clock()),
        )

    async def _deliver(self, event: str, details: dict[str, str]) -> None:
        if self.delivery_error is not None:
            raise self.delivery_error
        self.alerts.append((event, details))

    async def start(self, name: str = "reaper_task") -> _Work:
        work = _Work()
        start_loop(self.loops, name, work)
        await _settle()
        return work


@pytest.fixture
async def bench(monkeypatch: pytest.MonkeyPatch):
    monkeypatch.setattr(module, "number_setting", {"queue_alert_cooldown_s": _COOLDOWN_S}.get)
    made = _Bench()
    yield made
    await end_loops(made.loops)


async def test_a_crashing_loop_is_restarted_after_longer_and_longer_waits(bench: _Bench) -> None:
    work = await bench.start()
    waits = []
    for restarts in range(9):
        first = bench.loops.task("reaper_task")
        await work.crash()
        [state] = bench.loops.states()
        assert (state.name, state.alive, state.restarts) == ("reaper_task", False, restarts)
        [wait] = bench.clock.waiting
        waits.append(wait)
        await bench.clock.advance(wait - 0.5)
        assert work.starts == restarts + 1, "restarted before its wait was over"
        await bench.clock.advance(0.5)
        assert work.starts == restarts + 2
        assert bench.loops.task("reaper_task") is not first, "shutdown would join the dead task"
        [state] = bench.loops.states()
        assert (state.alive, state.restarts) == (True, restarts + 1)

    assert waits == [1, 2, 4, 8, 16, 32, *[RESTART_LONGEST_S] * 3]


async def test_a_loop_that_ran_healthily_starts_the_waits_again(bench: _Bench) -> None:
    work = await bench.start()
    for expected in (1, 2):
        await work.crash()
        assert bench.clock.waiting == [expected]
        await bench.clock.advance(expected)

    await bench.clock.advance(HEALTHY_AFTER_S - 1)
    await work.crash()
    assert bench.clock.waiting == [4], "one that crashes on every slow pass is not healthy"
    await bench.clock.advance(4)

    await bench.clock.advance(HEALTHY_AFTER_S)
    await work.crash()
    assert bench.clock.waiting == [1]


async def _answers() -> None:
    return None


async def _ready(bench: _Bench) -> bool:
    # These tests are about the loops; a configured deployment is the setup.
    return not await Readiness(_answers, bench.loops, unconfigured=list).failed_checks()


async def _start_essential(bench: _Bench) -> _Work:
    """Start every essential loop; the reaper's work is returned."""
    works = {name: await bench.start(name) for name in sorted(ESSENTIAL_LOOPS)}
    return works["reaper_task"]


async def test_one_crash_fails_readiness_only_until_the_restart(bench: _Bench) -> None:
    work = await _start_essential(bench)
    assert await _ready(bench)
    await work.crash()
    assert not await _ready(bench)
    await bench.clock.advance(1)
    assert await _ready(bench)

    # A later crash after a healthy run is a single one again.
    await bench.clock.advance(HEALTHY_AFTER_S)
    await work.crash()
    await bench.clock.advance(1)
    assert await _ready(bench)


async def test_a_loop_crashing_on_every_pass_stays_not_ready_until_it_runs_healthily(
    bench: _Bench,
) -> None:
    work = await _start_essential(bench)
    await work.crash()
    await bench.clock.advance(1)
    for _ in range(8):
        await bench.clock.advance(30)  # asleep before the pass that crashes
        await work.crash()
        assert not await _ready(bench)
        [wait] = bench.clock.waiting
        await bench.clock.advance(wait)
        assert not bench.loops.task("reaper_task").done()
        assert not await _ready(bench), "alive again, but it has crashed every time"

    await bench.clock.advance(HEALTHY_AFTER_S - 1)
    assert not await _ready(bench)
    await bench.clock.advance(1)
    assert await _ready(bench)


async def test_one_loop_crashing_leaves_the_others_alone(bench: _Bench) -> None:
    crashing, steady = await bench.start("reaper_task"), await bench.start("settings_task")
    await crashing.crash()
    assert [(state.name, state.alive) for state in bench.loops.states()] == [
        ("reaper_task", False),
        ("settings_task", True),
    ]
    await bench.clock.advance(1)
    assert (crashing.starts, steady.starts) == (2, 1)


@pytest.mark.parametrize("ending", ["cancelled", "returned"])
async def test_a_loop_that_was_cancelled_or_returned_is_not_restarted(
    bench: _Bench, ending: str
) -> None:
    work = await bench.start()
    if ending == "cancelled":
        bench.loops.task("reaper_task").cancel()
        await _settle()
    else:
        await work.finish()

    assert bench.clock.timers == []
    assert bench.alerts == []
    [state] = bench.loops.states()
    assert (state.alive, state.restarts) == (False, 0)


async def test_a_loop_that_raises_when_it_is_cancelled_is_not_restarted(bench: _Bench) -> None:
    async def work() -> None:
        try:
            await asyncio.Event().wait()
        except asyncio.CancelledError:
            raise RuntimeError("cannot stop") from None

    start_loop(bench.loops, "reaper_task", work)
    await _settle()

    [error] = await end_loops(bench.loops)
    await _settle()

    assert str(error) == "cannot stop"
    assert bench.clock.timers == []
    assert bench.alerts == []


async def test_a_restart_that_cannot_make_its_loop_is_another_crash(bench: _Bench) -> None:
    calls = 0

    def make() -> Any:
        nonlocal calls
        calls += 1
        if calls == 2:
            raise RuntimeError("no loop to run")
        return work()

    work = _Work()
    start_loop(bench.loops, "reaper_task", make)
    await _settle()
    await work.crash()
    await bench.clock.advance(1)
    assert bench.clock.waiting == [2]
    await bench.clock.advance(2)
    assert work.starts == 2


async def test_nothing_restarts_once_shutdown_began(bench: _Bench) -> None:
    waiting, running = await bench.start("reaper_task"), await bench.start("settings_task")
    await waiting.crash()

    bench.loops.stop()
    await running.crash()
    await bench.clock.advance(3600)

    assert (waiting.starts, running.starts) == (1, 1)
    assert bench.clock.waiting == []


async def test_the_alert_names_the_loop_and_nothing_of_the_error(bench: _Bench) -> None:
    work = await bench.start()
    await work.crash()
    assert bench.alerts == [("background_loop_failed", {"loop": "reaper_task"})]


async def test_repeated_crashes_of_a_loop_alert_once_per_reminder_interval(bench: _Bench) -> None:
    work, other = await bench.start(), await bench.start("settings_task")
    for _ in range(3):
        await work.crash()
        await bench.clock.advance(60)
    assert len(bench.alerts) == 1

    await other.crash()
    assert bench.alerts[1:] == [("background_loop_failed", {"loop": "settings_task"})]

    await bench.clock.advance(_COOLDOWN_S)
    await work.crash()
    assert bench.alerts[2:] == [("background_loop_failed", {"loop": "reaper_task"})]


async def test_a_failed_delivery_neither_stops_the_restart_nor_counts_as_sent(
    bench: _Bench, caplog: pytest.LogCaptureFixture
) -> None:
    caplog.set_level(logging.WARNING, logger="cloud_agent.app")
    bench.delivery_error = RuntimeError("https://hooks.example/secret-token")
    work = await bench.start()
    await work.crash()
    await bench.clock.advance(1)
    assert work.starts == 2
    assert "operational alert delivery failed (RuntimeError)" in caplog.text
    assert "secret-token" not in caplog.text

    bench.delivery_error = None
    await work.crash()
    assert len(bench.alerts) == 1


async def test_an_alert_in_flight_does_not_hold_the_restart(bench: _Bench) -> None:
    receiver = asyncio.Event()
    ended = asyncio.Event()

    async def hang(_event: str, _details: dict[str, str]) -> None:
        try:
            await receiver.wait()
        finally:
            ended.set()

    bench.loops._alert = hang
    work = await bench.start()
    await work.crash()
    await bench.clock.advance(1)
    assert work.starts == 2

    bench.loops.stop()
    await asyncio.wait_for(ended.wait(), 1)


# --- What a scrape says, and the sample alert on it -----------------------------


def _down_alert_wait() -> float:
    """How long the sample alert waits for a loop to come up again, in seconds."""
    rules = Path(__file__).resolve().parents[2] / "deploy/monitoring/prometheus-alerts.yml"
    [rule] = [
        rule
        for group in yaml.safe_load(rules.read_text(encoding="utf-8"))["groups"]
        for rule in group["rules"]
        if rule["alert"] == "CloudAgentBackgroundLoopDown"
    ]
    assert rule["expr"] == "cloud_agent_background_loop_up == 0"
    assert rule["for"].endswith("m")
    return int(rule["for"][:-1]) * 60.0


def _scrape(bench: _Bench) -> tuple[float | None, float | None]:
    registry = CollectorRegistry()
    BackgroundLoopMetrics(bench.loops, registry)
    labels = {"loop": "reaper_task"}
    return (
        registry.get_sample_value("cloud_agent_background_loop_up", labels),
        registry.get_sample_value("cloud_agent_background_loop_restarts_total", labels),
    )


@pytest.mark.parametrize("runs_for", [0.0, HEALTHY_AFTER_S - 1])
async def test_a_loop_that_crashes_every_time_is_down_until_the_alert_fires(
    bench: _Bench, runs_for: float
) -> None:
    """At every scrape, those between two crashes included: one of 1 would reset the alert."""
    assert _scrape(bench) == (None, None), "a loop that was not started has no series"
    work = await bench.start()
    assert _scrape(bench) == (1, 0)
    await work.crash()
    await bench.clock.advance(1)
    assert _scrape(bench) == (1, 1), "one crash is over once the loop runs again"
    await work.crash()

    began = bench.clock.now
    while bench.clock.now - began <= 2 * _down_alert_wait():
        assert _scrape(bench)[0] == 0
        [delay] = bench.clock.waiting
        await bench.clock.advance(delay)
        for _ in range(10):
            assert _scrape(bench)[0] == 0
            await bench.clock.advance(runs_for / 10)
        await work.crash()
    assert _scrape(bench)[1] == work.starts - 1 > 3


async def test_a_loop_that_recovers_from_two_quick_crashes_is_up_before_the_alert_fires(
    bench: _Bench,
) -> None:
    work = await bench.start()
    for _ in range(2):
        await work.crash()
        began = bench.clock.now
        [delay] = bench.clock.waiting
        await bench.clock.advance(delay)
    await bench.clock.advance(HEALTHY_AFTER_S)
    assert _scrape(bench) == (1, 2)
    assert bench.clock.now - began < _down_alert_wait() / 1.5


async def test_a_loop_that_returned_is_down(bench: _Bench) -> None:
    work = await bench.start()
    await work.finish()
    assert _scrape(bench) == (0, 0)

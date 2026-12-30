"""The webhook is told of a host that stays offline, and never holds up the pass that found it."""

from __future__ import annotations

import asyncio
from types import SimpleNamespace
from typing import TYPE_CHECKING, Any

import pytest
from tests.support.storage import partial_storage

from cloud_agent.workers import attempts, offline_hosts
from cloud_agent.workers.offline_hosts import OfflineHostAlerts

if TYPE_CHECKING:
    from collections.abc import Collection

_INTERVAL_S = 1800.0


class _Bench:
    """A reaper over hosts whose state the test sets, and a webhook that records what it gets."""

    def __init__(self) -> None:
        self.now = 0.0
        #: The offline hosts, and whether each is silent by plan.
        self.offline: dict[str, bool] = {}
        self.told: list[str] = []
        #: What the webhook does for a host, instead of taking the event.
        self.fails: dict[str, Exception] = {}
        self.holds: asyncio.Event | None = None
        #: The hosts whose event is on its way.
        self.sending: set[str] = set()
        self.unreadable = False
        self._found: list[str] = []
        self.alerts = OfflineHostAlerts(partial_storage(host_pool=self), clock=lambda: self.now)

    async def reap_offline_hosts(self, **_limits: Any) -> list[str]:
        found, self._found = self._found, []
        return found

    async def finish_host_removals(self) -> list[str]:
        return []

    async def offline_hosts(self, *, hosts: Collection[str]) -> dict[str, bool]:
        if self.unreadable:
            raise ConnectionError
        return {host: plan for host, plan in self.offline.items() if host in hosts}

    async def deliver(self, event: str, details: dict[str, str]) -> None:
        assert event == "host_offline"
        if self.holds is not None:
            self.sending.add(details["host"])
            await self.holds.wait()
        if error := self.fails.get(details["host"]):
            raise error
        self.told.append(details["host"])

    def goes_offline(self, *hosts: str) -> None:
        self._found.extend(hosts)
        self.offline |= dict.fromkeys(hosts, False)

    async def run_pass(self) -> None:
        await attempts._reap_offline_hosts(partial_storage(host_pool=self), self.alerts)
        for _ in range(10):
            await asyncio.sleep(0)


@pytest.fixture
def bench(monkeypatch: pytest.MonkeyPatch) -> _Bench:
    made = _Bench()
    monkeypatch.setattr(offline_hosts, "deliver_event", made.deliver)
    monkeypatch.setattr(
        offline_hosts, "number_setting", {"queue_alert_cooldown_s": _INTERVAL_S}.__getitem__
    )
    return made


async def test_a_host_is_reported_once_and_only_when_the_next_pass_finds_it_offline(
    bench: _Bench,
) -> None:
    bench.goes_offline("gone", "blinked")
    await bench.run_pass()
    assert bench.told == []

    del bench.offline["blinked"]
    await bench.run_pass()
    assert bench.told == ["gone"]

    bench.now = 10 * _INTERVAL_S
    await bench.run_pass()
    assert bench.told == ["gone"], "it went offline once"


async def test_a_host_that_comes_and_goes_is_reported_once_in_each_interval(bench: _Bench) -> None:
    for _ in range(3):
        bench.goes_offline("runner-a")
        await bench.run_pass()
        await bench.run_pass()
        bench.now += 60
    assert bench.told == ["runner-a"]

    bench.now = _INTERVAL_S - 1
    await bench.run_pass()
    assert bench.told == ["runner-a"]
    bench.now = _INTERVAL_S
    await bench.run_pass()
    assert bench.told == ["runner-a", "runner-a"], "it stayed offline since the last time"


async def test_a_host_silent_by_plan_is_reported_only_if_it_outlasts_the_plan(
    bench: _Bench,
) -> None:
    bench.goes_offline("moving", "released")
    bench.offline = {"moving": True, "released": True}
    for _ in range(3):
        await bench.run_pass()
    assert bench.told == []

    # The released one was disabled; the move ended without starting the other again.
    bench.offline = {"moving": False}
    await bench.run_pass()
    assert bench.told == ["moving"]


async def test_a_failed_delivery_is_tried_again_and_stops_no_other(
    bench: _Bench, caplog: pytest.LogCaptureFixture
) -> None:
    bench.goes_offline("a", "b")
    bench.fails["a"] = RuntimeError("https://receiver.example.org/secret")
    await bench.run_pass()
    await bench.run_pass()
    assert bench.told == ["b"]
    assert "RuntimeError" in caplog.text
    assert "secret" not in caplog.text

    bench.fails.clear()
    await bench.run_pass()
    assert bench.told == ["b", "a"]


async def test_hosts_that_cannot_be_read_are_tried_again(bench: _Bench) -> None:
    bench.goes_offline("runner-a")
    bench.unreadable = True
    await bench.run_pass()
    await bench.run_pass()
    assert bench.told == []

    bench.unreadable = False
    await bench.run_pass()
    assert bench.told == ["runner-a"]


async def test_a_webhook_that_does_not_answer_holds_up_no_pass(bench: _Bench) -> None:
    bench.holds = asyncio.Event()
    bench.goes_offline("a", "b")
    await bench.run_pass()
    async with asyncio.timeout(5):
        await bench.run_pass()
        bench.goes_offline("later")
        await bench.run_pass()
        await bench.run_pass()
    assert bench.told == []
    assert bench.sending == {"a", "b"}, "one after another, they would add up their time limits"

    bench.holds.set()
    await bench.run_pass()
    await bench.run_pass()
    assert bench.told == ["a", "b", "later"]


async def test_the_reaper_keeps_what_waits_from_one_pass_to_the_next(
    bench: _Bench, monkeypatch: pytest.MonkeyPatch
) -> None:
    async def nothing(*_args: Any) -> None:
        return None

    for step in (
        "_reap_lapsed_residencies",
        "_reap_expired_attempts",
        "_reconcile_stalled_session_forks",
        "_purge_stale_staged_uploads",
    ):
        monkeypatch.setattr(attempts, step, nothing)
    bench.goes_offline("runner-a")
    store = SimpleNamespace(host_pool=bench, residency=None)
    reaper = asyncio.create_task(attempts._run_attempt_reaper(store, interval_seconds=0.001))
    try:
        async with asyncio.timeout(5):
            while not bench.told:
                await asyncio.sleep(0.001)
    finally:
        reaper.cancel()
    assert bench.told == ["runner-a"]

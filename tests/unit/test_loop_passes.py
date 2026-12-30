"""A background loop that runs without succeeding is not taken for one that works."""

from __future__ import annotations

import asyncio
from types import SimpleNamespace
from typing import TYPE_CHECKING, Any

import pytest
from tests.support.background_loops import end_loops, start_loop
from tests.support.storage import partial_storage

from cloud_agent import settings
from cloud_agent.application.accounts.owner_termination import (
    ENFORCEMENT_DEADLINE_S,
    ENFORCEMENT_INTERVAL_S,
)
from cloud_agent.bootstrap.background_loops import BackgroundLoops, RunningTime
from cloud_agent.bootstrap.readiness import (
    BACKGROUND_LOOPS,
    ESSENTIAL_LOOPS,
    LONGEST_WITHOUT_A_SUCCESSFUL_PASS_S,
    Readiness,
)
from cloud_agent.deployment import operational_health
from cloud_agent.domain.loop_passes import PassRecord, pass_recorder
from cloud_agent.mcp import catalog, runtime
from cloud_agent.workers import (
    attempts,
    capacity_history,
    compute_resources,
    notifications,
    profiling_control,
    sandbox_deletion,
)
from cloud_agent.workers.periodic import Pass, run_every, run_now_and_every

if TYPE_CHECKING:
    from collections.abc import AsyncIterator, Awaitable, Callable, Coroutine

_REAPER_LIMIT_S = LONGEST_WITHOUT_A_SUCCESSFUL_PASS_S["reaper_task"]


class _Clock:
    """The event loop's clock, which moves only when told, and the timers set on it."""

    def __init__(self) -> None:
        self.now = 1000.0
        self._timers: list[tuple[float, Callable[[], None]]] = []

    def __call__(self) -> float:
        return self.now

    def call_later(self, delay: float, callback: Callable[[], None]) -> Any:
        self._timers.append((self.now + delay, callback))
        return SimpleNamespace(cancel=lambda: None)

    def jump(self, seconds: float) -> None:
        """Every timer due by then fires late, all of them together, as after a pause."""
        self.now += seconds
        due = [callback for at, callback in self._timers if at <= self.now]
        self._timers = [timer for timer in self._timers if timer[0] > self.now]
        for callback in due:
            callback()

    def run(self, seconds: float) -> None:
        """Every timer fires when it is due."""
        end = self.now + seconds
        while self._timers and (due := min(at for at, _ in self._timers)) <= end:
            self.jump(due - self.now)
        self.now = end


class _Store:
    """A store whose reaping statements do what ``statement`` does."""

    def __init__(self, statement: Callable[[], Awaitable[None]]) -> None:
        self._statement = statement

    def __getattr__(self, name: str) -> Any:
        if not name.startswith(("reap", "finish", "purge")):
            return self

        async def call(*_args: Any, **_kwargs: Any) -> list[Any]:
            await self._statement()
            return []

        return call


async def _broken() -> None:
    raise RuntimeError("the statement fails")


async def _works() -> None:
    return None


async def _hangs() -> None:
    await asyncio.Event().wait()


async def _succeeding() -> None:
    """An essential loop beside the one a test is about."""
    await run_now_and_every(0.001, _works, lambda _exc: None)


class _Bench:
    def __init__(self) -> None:
        self.clock = _Clock()
        self.loops = BackgroundLoops(
            clock=self.clock,
            call_later=self.clock.call_later,
            running_time=RunningTime(self.clock, self.clock.call_later),
        )
        self._readiness = Readiness(_works, self.loops, unconfigured=list)

    def start(self, name: str, make: Callable[[], Coroutine[Any, Any, Any]]) -> None:
        """Start ``name`` as given, and every other essential loop as one that succeeds."""
        for other in sorted(ESSENTIAL_LOOPS):
            work = make if other == name else _succeeding
            start_loop(self.loops, other, work)

    async def ready(self) -> bool:
        """Whether the loops pass the check, once each had many passes at this time."""
        await asyncio.sleep(0.05)
        return BACKGROUND_LOOPS not in await self._readiness.failed_checks()


@pytest.fixture
async def bench() -> AsyncIterator[_Bench]:
    made = _Bench()
    yield made
    await end_loops(made.loops)


@pytest.fixture(autouse=True)
def _helpers_beside_the_reaper_succeed(monkeypatch: pytest.MonkeyPatch) -> None:
    """Their passes are not the reaper's, so they must not hide that it fails."""
    for helper in ("_reconcile_settled_terminals", "recover_handoffs", "end_given_up_forks"):
        monkeypatch.setattr(attempts, helper, lambda *_args, **_kwargs: _works())


def _reaper(store: Any) -> Callable[[], Coroutine[Any, Any, Any]]:
    return lambda: attempts.reap_expired_attempts(store, interval_seconds=0.001, max_attempts=3)


async def test_a_reaper_whose_every_pass_fails_is_not_ready_until_one_succeeds(
    bench: _Bench, caplog: pytest.LogCaptureFixture
) -> None:
    store = _Store(_broken)
    bench.start("reaper_task", _reaper(store))
    assert await bench.ready(), "a process that has just started had no time for a pass"
    bench.clock.run(_REAPER_LIMIT_S - 1)
    assert await bench.ready()
    bench.clock.run(2)
    assert not await bench.ready()
    [record] = [r for r in caplog.records if getattr(r, "event", "") == "agent_not_ready"]
    assert (record.stopped_loops, record.failing_loops) == ([], ["reaper_task"])

    store._statement = _works
    assert await bench.ready()


async def test_one_step_of_the_reaper_that_always_fails_is_enough(
    bench: _Bench, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr(attempts, "_reap_lapsed_residencies", lambda _store: _broken())
    bench.start("reaper_task", _reaper(_Store(_works)))
    bench.clock.run(_REAPER_LIMIT_S + 1)
    assert not await bench.ready()


async def test_a_reaper_step_that_never_ends_is_cut_off_and_the_next_ones_run(
    bench: _Bench, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr(attempts, "REAP_PASS_DEADLINE_S", 0.01)
    monkeypatch.setattr(attempts, "_reap_offline_hosts", lambda *_args: _hangs())
    purged = asyncio.Event()

    async def purge(_store: Any) -> None:
        purged.set()

    monkeypatch.setattr(attempts, "_purge_stale_staged_uploads", purge)
    bench.start("reaper_task", _reaper(_Store(_works)))
    await asyncio.wait_for(purged.wait(), 5)
    bench.clock.run(_REAPER_LIMIT_S + 1)
    assert not await bench.ready(), "hosts that went away are still online"


async def test_a_slow_database_leaves_it_ready(
    bench: _Bench, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Each step takes nearly all of the time it is given, and the loop still counts as working."""
    rounds = 0
    answers: list[bool] = []

    async def slow(*_args: Any) -> None:
        bench.clock.run(attempts.REAP_PASS_DEADLINE_S - 1)
        answers.append(await bench.ready())

    async def last(*_args: Any) -> None:
        nonlocal rounds
        await slow()
        rounds += 1

    for step in (
        "_reap_offline_hosts",
        "_reap_lapsed_residencies",
        "_reap_expired_attempts",
        "_reconcile_stalled_session_forks",
    ):
        monkeypatch.setattr(attempts, step, slow)
    monkeypatch.setattr(attempts, "_purge_stale_staged_uploads", last)
    bench.start("reaper_task", _reaper(_Store(_works)))
    async with asyncio.timeout(20):
        while rounds < 3:
            await asyncio.sleep(0.01)
    assert len(answers) >= 15
    assert all(answers)


@pytest.mark.parametrize(
    ("loop", "longest_round"),
    [
        ("reaper_task", attempts.REAP_INTERVAL_S + 5 * attempts.REAP_PASS_DEADLINE_S),
        ("settings_task", 5.0 + settings.SETTINGS_READ_DEADLINE_S),
        ("account_access_task", ENFORCEMENT_INTERVAL_S + ENFORCEMENT_DEADLINE_S),
    ],
)
def test_every_limit_is_well_beyond_the_longest_round_that_succeeds(
    loop: str, longest_round: float
) -> None:
    assert LONGEST_WITHOUT_A_SUCCESSFUL_PASS_S[loop] >= 1.5 * longest_round


async def test_a_paused_machine_is_ready_when_it_goes_on(bench: _Bench) -> None:
    """The clock went on for hours in which no loop could do anything."""
    bench.start("reaper_task", _reaper(_Store(_hangs)))
    bench.clock.run(60)
    bench.clock.jump(3 * 3600)
    assert await bench.ready()
    bench.clock.run(_REAPER_LIMIT_S)
    assert not await bench.ready(), "time in which it does run still counts"


async def test_a_restart_after_a_crash_does_not_start_the_time_again(bench: _Bench) -> None:
    async def crash() -> None:
        await asyncio.sleep(0)
        raise RuntimeError("at every start")

    bench.start("reaper_task", crash)
    await asyncio.sleep(0.01)
    bench.clock.run(5)
    await asyncio.sleep(0.01)
    [state] = [state for state in bench.loops.states() if state.name == "reaper_task"]
    assert state.restarts > 0
    assert state.since_success_s == 5


# --- What each loop counts as a success -----------------------------------------


class _Counted(PassRecord):
    """A record that counts."""

    successes = -1  # a record begins as if a pass had just succeeded

    def succeeded(self) -> None:
        super().succeeded()
        self.successes += 1


async def _successes(make: Callable[[], Coroutine[Any, Any, Any]]) -> int:
    """How often the loop that ``make`` makes reports a success within a few of its passes."""
    record = _Counted(asyncio.get_running_loop().time)
    task = record.run(lambda: asyncio.create_task(make()))
    # Not asyncio.sleep, which some of the tests cut short.
    await asyncio.wait({task}, timeout=0.05)
    task.cancel()
    await asyncio.gather(task, return_exceptions=True)
    return record.successes


def _pass(operation: Callable[[], Awaitable[None]]) -> Pass:
    return Pass(operation, deadline_seconds=0.005, description="A pass", event="a_pass")


@pytest.mark.parametrize("bad", [_broken, _hangs])
async def test_a_round_succeeds_only_when_all_its_passes_did(
    bad: Callable[[], Awaitable[None]],
) -> None:
    good, failing = _pass(_works), _pass(bad)
    assert await _successes(lambda: run_every(0.001, good, good)) > 1
    assert await _successes(lambda: run_every(0.001, failing, good)) == 0
    assert await _successes(lambda: run_every(0.001, good, failing)) == 0


async def test_wakes_start_a_round_at_once_and_those_during_a_round_start_one_more() -> None:
    wake, rounds = asyncio.Event(), 0

    async def work() -> None:
        nonlocal rounds
        rounds += 1
        if rounds == 1:
            for _ in range(5):
                wake.set()

    loop = asyncio.create_task(run_every(3600, _pass(work), wake=wake))
    await asyncio.sleep(0.01)
    assert rounds == 0

    for _ in range(5):
        wake.set()
    await asyncio.sleep(0.05)

    # The one that was asked for, and one more for what the first may have looked at too early.
    assert rounds == 2
    loop.cancel()
    await asyncio.gather(loop, return_exceptions=True)


async def test_a_task_beside_the_loop_reports_only_what_the_loop_hands_it() -> None:
    async def report(succeeded: Callable[[], None]) -> None:
        succeeded()

    async def alone() -> None:
        await asyncio.create_task(run_now_and_every(3600, _works, lambda _exc: None))

    async def handed() -> None:
        await asyncio.create_task(report(pass_recorder()))

    assert await _successes(alone) == 0
    assert await _successes(handed) == 1


def _settings(work: Callable[[], Awaitable[None]]) -> Coroutine[Any, Any, None]:
    async def read(**_kwargs: Any) -> tuple[int, dict[str, Any]]:
        await work()
        return -1, {}

    repository: Any = SimpleNamespace(read_settings=read)
    return settings.synchronize_settings(repository)


def _capacity(work: Callable[[], Awaitable[None]]) -> Coroutine[Any, Any, None]:
    async def prune(**_kwargs: Any) -> int:
        await work()
        return 0

    store: Any = SimpleNamespace(host_capacity=SimpleNamespace(prune_capacity_history=prune))
    return capacity_history.prune_host_capacity_history(store, interval_seconds=0.001)


def _catalog(work: Callable[[], Awaitable[None]]) -> Coroutine[Any, Any, None]:
    loop: Any = SimpleNamespace(refresh=work, snapshot=None)
    return catalog.McpCatalog.run(loop)


def _queue_monitor(work: Callable[[], Awaitable[None]]) -> Coroutine[Any, Any, None]:
    async def health(*_args: Any, **_kwargs: Any) -> dict[str, int]:
        await work()
        return {}

    store: Any = SimpleNamespace(queue_health=health)
    return operational_health.monitor_queue(
        partial_storage(host_pool=store), interval_seconds=0.001
    )


def _profiling(work: Callable[[], Awaitable[None]]) -> Coroutine[Any, Any, None]:
    async def snapshot(**_kwargs: Any) -> dict[str, Any]:
        await work()
        return {}

    async def sweep(**_kwargs: Any) -> None:
        return None

    service: Any = SimpleNamespace(sweep=sweep, policy_snapshot=snapshot)
    return profiling_control.ProfilingPolicyWorker(service=service).run()


def _compute(
    schedule: Callable[[], Awaitable[None]], reconcile: Callable[[], Awaitable[None]]
) -> Coroutine[Any, Any, None]:
    async def claim(**_kwargs: Any) -> None:
        return None

    repository = SimpleNamespace(claim_operation=claim)
    reconciler: Any = SimpleNamespace(schedule=schedule, repository=repository)
    autoscaler: Any = SimpleNamespace(reconcile=reconcile)
    return compute_resources.ComputeResourceWorker(reconciler, autoscaler=autoscaler).run()


@pytest.mark.parametrize(
    "loop",
    [
        _settings,
        _capacity,
        _catalog,
        _queue_monitor,
        _profiling,
        lambda work: _compute(work, _works),
        lambda work: _compute(_works, work),
    ],
    ids=[
        "settings",
        "capacity history",
        "MCP catalog",
        "queue monitor",
        "profiling",
        "compute schedule",
        "compute autoscaling",
    ],
)
async def test_a_loop_with_a_clock_of_its_own_reports_a_pass_that_succeeded_and_no_other(
    loop: Callable[[Callable[[], Awaitable[None]]], Coroutine[Any, Any, None]],
    monkeypatch: pytest.MonkeyPatch,
    admin_profiling: None,
) -> None:
    sleep = asyncio.sleep
    monkeypatch.setattr(settings.asyncio, "sleep", lambda _seconds: sleep(0.001))
    assert await _successes(lambda: loop(_works)) > 0
    assert await _successes(lambda: loop(_broken)) == 0


@pytest.mark.parametrize("failing", ["nothing", "sweep", "deleting", "packing"])
async def test_the_deletion_loop_succeeds_only_when_its_three_parts_do(
    failing: str, monkeypatch: pytest.MonkeyPatch
) -> None:
    async def delete(_store: Any, *, packing: bool, claimed: object) -> bool:
        if failing == ("packing" if packing else "deleting"):
            await _broken()
        return False

    async def sweep(_store: Any) -> None:
        if failing == "sweep":
            await _broken()

    monkeypatch.setattr(sandbox_deletion, "delete_one_archived_sandbox", delete)
    monkeypatch.setattr(sandbox_deletion, "retire_deleted_session_sandboxes", sweep)
    store: Any = object()
    successes = await _successes(
        lambda: sandbox_deletion.coordinate_sandbox_deletions(
            store, interval_seconds=0.001, deleted_sessions_interval_seconds=0.001
        )
    )
    # The first sweep can end before a deletion was tried at all.
    assert successes > 1 if failing == "nothing" else successes <= 1


async def test_a_deletion_that_takes_hours_after_an_error_is_no_failure(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """The error was the last look's. This one found work, so the queue answers again."""
    looks = 0

    async def claim(*, packing: bool, **_kwargs: Any) -> dict[str, Any] | None:
        nonlocal looks
        if not packing:
            return None
        looks += 1
        if looks == 1:
            await _broken()
        return {"stage": "queued"}

    async def pack_and_send(_attempt: Any) -> None:
        await _hangs()

    attempt = SimpleNamespace(stage="queued", discarding=False, reach=lambda _stage: _works())
    monkeypatch.setattr(sandbox_deletion._Attempt, "claimed", lambda *_a, **_k: attempt)
    monkeypatch.setattr(sandbox_deletion, "_archive_and_delete", pack_and_send)
    monkeypatch.setattr(sandbox_deletion, "_record_failure", lambda *_args: _works())
    monkeypatch.setattr(
        sandbox_deletion, "retire_deleted_session_sandboxes", lambda _store: _works()
    )
    sandbox = SimpleNamespace(
        claim_due_admin_sandbox_deletion=claim,
        recover_reclaimed_admin_sandbox_discard=lambda **_kwargs: _works(),
    )
    store: Any = SimpleNamespace(sandbox=sandbox)
    successes = await _successes(
        lambda: sandbox_deletion.coordinate_sandbox_deletions(
            store, interval_seconds=0.001, deleted_sessions_interval_seconds=0.001
        )
    )
    assert looks == 2
    assert successes > 3


async def test_the_listener_succeeds_each_time_its_server_answers(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setattr(notifications, "_PING_S", 0.001)
    monkeypatch.setattr(notifications, "_PING_TIMEOUT_S", 0.005)
    answer = _works

    async def fetchval(_statement: str) -> None:
        await answer()

    connection: Any = SimpleNamespace(fetchval=fetchval)

    async def serve() -> None:
        await notifications._serve(connection, asyncio.Event(), None, pass_recorder())

    assert await _successes(serve) > 1
    answer = _hangs
    assert await _successes(serve) == 0


async def test_reaped_mcp_sessions_are_a_success(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(runtime, "HOST_MAINTENANCE_INTERVAL_S", 0.001)
    monkeypatch.setattr(runtime, "reap_host_sessions", lambda _store: _works())
    store: Any = object()
    assert await _successes(lambda: runtime.maintain_host_sessions(store)) > 1

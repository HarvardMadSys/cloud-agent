"""Each loop of the sandbox manager goes on after a failed pass, and the pass is logged."""

from __future__ import annotations

import logging
from types import SimpleNamespace
from typing import TYPE_CHECKING, Any

import pytest
from tests.support.archive_policy import hooked_supervisor
from tests.support.supervisor_stand_ins import StandInManager
from tests.unit.test_pre_task_subscription_sign_in import _FakeRunner
from tests.unit.test_shared_session_supervisor_archive_worker import _groups, _idle_groups

from cloud_agent_host import ephemeral_sign_in
from cloud_agent_host.container.sandbox import ContainerBackend
from cloud_agent_host.ephemeral_sign_in import EphemeralSignInManager
from cloud_agent_host.loops import HostLoops
from cloud_agent_host.manager_api.terminal_manager import _TerminalManager
from cloud_agent_host.observe.member_resources import MemberWindowHandle
from cloud_agent_host.observe.member_window_census import MemberWindow
from cloud_agent_host.sandbox_manager import create_app
from cloud_agent_shared.errors import SandboxError

if TYPE_CHECKING:
    from collections.abc import Callable
    from threading import Event

_SECRET = "docker said https://archive.invalid/?signature=secret"


@pytest.fixture(autouse=True)
def _info(caplog: pytest.LogCaptureFixture) -> None:
    caplog.set_level(logging.INFO, logger="cloud_agent_host.loops")


def _passes(monkeypatch: pytest.MonkeyPatch, stop: Event, count: int) -> None:
    """Have a loop that waits on ``stop`` between its passes make ``count`` of them at once."""
    left = [count]

    def wait(_timeout: float | None = None) -> bool:
        left[0] -= 1
        return left[0] < 0

    monkeypatch.setattr(stop, "wait", wait)


def _breaks(*_args: Any, **_kwargs: Any) -> Any:
    raise SandboxError(_SECRET)


def _said(caplog: pytest.LogCaptureFixture) -> list[tuple[str, str, str | None]]:
    assert "secret" not in "".join(str(vars(record)) for record in caplog.records)
    return [
        (
            record.event.removeprefix("host_loop_"),
            record.loop,
            getattr(record, "error_type", None) or getattr(record, "reason", None),
        )
        for record in caplog.records
        if str(getattr(record, "event", "")).startswith("host_loop_")
    ]


def _supervisor() -> tuple[StandInManager, HostLoops, Any]:
    manager, loops = StandInManager(), HostLoops()
    return manager, loops, hooked_supervisor(manager, loops=loops)


def test_the_loops_of_the_process_share_one_record():
    app = create_app(
        backend=ContainerBackend(image="img"),
        token="a-token",
        sandbox_archive_controller=SimpleNamespace(),  # type: ignore[arg-type]
    )
    context = app.state.context
    loops = context.supervisor._loops
    assert context.terminals._loops is loops
    assert context.ephemeral_sign_ins._loops is loops
    assert context.supervisor._runs._loops is loops
    assert context.supervisor._checkpoints._loops is loops
    assert context.loops is loops


@pytest.mark.parametrize(
    ("name", "loop", "stop", "work"),
    [
        ("idle_sweep", "_sweep_loop", "_stop", "sweep"),
        ("member_samples", "_sample_loop", "_stop", "sample_open_windows"),
        ("run_recorder", "_runs._run", "_runs._closed", "_runs.record_changed"),
        ("checkpoint_retry", "_checkpoints._run", "_checkpoints._closed", "_checkpoints.run_due"),
    ],
)
def test_a_loop_goes_on_after_a_failed_pass(monkeypatch, caplog, name, loop, stop, work):
    _manager, loops, supervisor = _supervisor()

    def part(path: str) -> Any:
        found = supervisor
        for attribute in path.split("."):
            found = getattr(found, attribute)
        return found

    works = part(work)
    asked: list[None] = []

    def breaks_once(*args: Any, **kwargs: Any) -> Any:
        asked.append(None)
        return (works if len(asked) > 1 else _breaks)(*args, **kwargs)

    owner, _, attribute = work.rpartition(".")
    monkeypatch.setattr(part(owner) if owner else supervisor, attribute, breaks_once)
    _passes(monkeypatch, part(stop), 2)

    part(loop)()

    assert len(asked) == 2
    assert _said(caplog) == [("failed", name, "SandboxError"), ("recovered", name, None)]
    assert loops.since_success(name) is not None


def test_each_sandbox_a_sweep_is_done_with_counts_as_a_success(monkeypatch):
    """One stop can take minutes, so a sweep of several can outlast any limit on the loop."""
    manager, now = StandInManager(), [100.0]
    loops = HostLoops(clock=lambda: now[0])
    supervisor = hooked_supervisor(
        manager, loops=loops, idle_timeout_s=30, clock=lambda: now[0], stopped=lambda *_args: None
    )
    _idle_groups(manager, supervisor, _groups(3))
    now[0] = 1000.0
    since_success = []

    def slow_hand_off(final: Any) -> None:
        since_success.append(loops.since_success("idle_sweep"))
        now[0] += 700
        if len(since_success) == 1:
            raise SandboxError(_SECRET)
        supervisor._finish_final(final)

    monkeypatch.setattr(supervisor._finals, "hand_off", slow_hand_off)
    _passes(monkeypatch, supervisor._stop, 1)
    supervisor._sweep_loop()
    assert since_success == [None, 0, 0]


def test_a_guard_that_raises_keeps_no_lost_turn_open(monkeypatch, caplog):
    _manager, loops, supervisor = _supervisor()
    monkeypatch.setattr(supervisor, "guard_network", _breaks)
    _passes(monkeypatch, supervisor._stop, 1)
    supervisor._guard_loop()
    assert _said(caplog) == [("failed", "network_guard", "SandboxError")]
    assert loops.since_success("network_guard") is None
    assert loops.since_success("lost_turns") is not None


def test_lost_turns_that_cannot_be_closed_do_not_count_against_the_guard(monkeypatch, caplog):
    _manager, loops, supervisor = _supervisor()
    monkeypatch.setattr(supervisor, "close_lost_turns", _breaks)
    _passes(monkeypatch, supervisor._stop, 1)
    supervisor._guard_loop()
    assert _said(caplog) == [("failed", "lost_turns", "SandboxError")]
    assert loops.since_success("network_guard") is not None


def _renewal_fails(manager: StandInManager) -> None:
    manager.host_rule_renewal_failures = 1


def _rules_unproved(manager: StandInManager) -> None:
    manager.host_rule_failures = 2
    manager.exact.run = lambda *_a, **_k: SimpleNamespace(returncode=1, stdout="")  # type: ignore[method-assign]


def _listing_fails(manager: StandInManager) -> None:
    manager.exact.run = lambda *_a, **_k: SimpleNamespace(returncode=1, stdout="")  # type: ignore[method-assign]


@pytest.mark.parametrize(
    ("fault", "unproven"),
    [
        (_renewal_fails, "host_rules"),
        (_rules_unproved, "host_rules"),
        (_listing_fails, "running_sandboxes"),
    ],
)
def test_a_guard_pass_fails_when_the_host_cannot_show_its_rules(
    monkeypatch, caplog, fault: Callable[[StandInManager], None], unproven: str
):
    manager, loops, supervisor = _supervisor()
    fault(manager)
    _passes(monkeypatch, supervisor._stop, 1)
    supervisor._guard_loop()
    assert _said(caplog) == [("failed", "network_guard", unproven)]
    assert loops.since_success("network_guard") is None


def test_the_terminal_reaper_goes_on_after_a_failed_pass(monkeypatch, caplog):
    loops = HostLoops()
    terminals = _TerminalManager(idle_ttl_s=30, hard_ttl_s=60, max_sessions=8, loops=loops)
    broken = SimpleNamespace(log_ids={}, expired=lambda **_kwargs: True, close=_dies)
    terminals._sessions = {"athr_source": {"term_1": broken}}  # type: ignore[dict-item]
    _passes(monkeypatch, terminals._stop, 2)
    terminals._reap_loop()
    assert _said(caplog) == [("failed", "terminal_reaper", "KeyError")]
    assert loops.since_success("terminal_reaper") is None


def _dies(**_kwargs: Any) -> None:
    raise KeyError(_SECRET)


def test_a_sign_in_that_cannot_be_reaped_keeps_no_leftover(monkeypatch, caplog):
    loops = HostLoops()
    sign_ins = EphemeralSignInManager(runner=_FakeRunner(), loops=loops)
    looked: list[None] = []
    monkeypatch.setattr(sign_ins, "reap", _breaks)
    monkeypatch.setattr(sign_ins, "remove_leftovers", lambda: looked.append(None))
    monkeypatch.setattr(sign_ins._stop, "wait", lambda _timeout: True)
    sign_ins._reap_loop()
    assert looked == [None]
    assert _said(caplog) == [("failed", "sign_in_reaper", "SandboxError")]


def test_a_failed_listing_of_leftovers_fails_each_pass_until_one_works(monkeypatch, caplog):
    """The listing is tried again only after some passes, which show nothing about it."""
    now = [1000.0]
    monkeypatch.setattr(ephemeral_sign_in.time, "monotonic", lambda: now[0])
    runner, loops = _FakeRunner(), HostLoops(clock=lambda: now[0])
    sign_ins = EphemeralSignInManager(runner=runner, loops=loops)
    monkeypatch.setattr(runner, "containers", _breaks, raising=False)
    passes = [0]

    def wait(timeout: float) -> bool:
        now[0] += timeout
        passes[0] += 1
        if passes[0] == 4:
            monkeypatch.setattr(runner, "containers", dict, raising=False)
        return passes[0] == 5

    monkeypatch.setattr(sign_ins._stop, "wait", wait)
    sign_ins._reap_loop()
    assert _said(caplog) == [
        ("failed", "sign_in_reaper", "SandboxError"),
        ("recovered", "sign_in_reaper", None),
    ]
    assert [r.failed_passes for r in caplog.records if hasattr(r, "failed_passes")] == [1, 4]


@pytest.mark.parametrize(
    ("answers", "succeeds"),
    [
        ((False, False), False),
        # A fault of one sandbox is logged for it, and is none of the host's.
        ((False, True), True),
        # Checkpoints are off: nothing is to be recorded.
        ((None, None), True),
    ],
)
def test_recording_runs_fails_only_when_none_can_be_recorded(
    monkeypatch, caplog, answers, succeeds
):
    manager, loops, supervisor = _supervisor()
    specs = _groups(2)
    _idle_groups(manager, supervisor, specs)
    by_sandbox = dict(zip((spec.sandbox_id for spec in specs), answers, strict=True))
    asked: list[str] = []

    def record_run(spec: Any, *_args: Any, **_kwargs: Any) -> bool | None:
        asked.append(spec.sandbox_id)
        return by_sandbox[spec.sandbox_id]

    monkeypatch.setattr(supervisor._runs, "_archive", SimpleNamespace(record_run=record_run))
    # The second pass comes while a record that could not be written still waits to be tried.
    supervisor._runs._clock = lambda: 1000.0
    for _ in range(2):
        _passes(monkeypatch, supervisor._runs._closed, 1)
        supervisor._runs._run()
        assert (loops.since_success("run_recorder") is not None) is succeeds
    assert asked.count("asbx_g0") == (2 if answers[0] is None else 1)
    assert _said(caplog) == ([] if succeeds else [("failed", "run_recorder", "runs_unrecorded")])

    # The host recovers with the first sandbox that can be recorded again.
    by_sandbox["asbx_g0"] = True
    supervisor._runs._clock = lambda: 2000.0
    _passes(monkeypatch, supervisor._runs._closed, 1)
    supervisor._runs._run()
    assert loops.since_success("run_recorder") is not None


def test_a_tick_without_a_due_census_hides_no_failed_one(monkeypatch, caplog):
    _manager, loops, supervisor = _supervisor()
    works: dict[str, bool] = {}

    def window(name: str) -> MemberWindow:
        handle = MemberWindowHandle(
            measurement_id=name,
            uid=1,
            cursor=None,
            opened_host_mono=0.0,
            open_scan_ms=0,
            baseline_taken=not name.startswith("unopened"),
        )
        sampler = SimpleNamespace(
            interval_s=1e9, sample=lambda asked, _seq: works[asked.measurement_id]
        )
        return MemberWindow(handle, sampler, None, None, journal_offset=0)  # type: ignore[arg-type]

    unopened = ("unopened", "unopened too")
    windows = {name: window(name) for name in ("one", "other", *unopened)}

    def fails(*opened: str, due: tuple[str, ...] = (), **now_works: bool) -> bool:
        """Whether one tick counts as failed while these windows are open."""
        works.update(now_works)
        for name in due:
            windows[name].next_census_mono = 0.0
        supervisor.state.groups.clear()
        for name in opened:
            member = SimpleNamespace(window=windows[name], lease_token=None)
            supervisor.state.groups[name] = SimpleNamespace(members={name: member})
        before = loops._records["member_samples"].succeeded_at
        _passes(monkeypatch, supervisor._stop, 1)
        supervisor._sample_loop()
        return loops._records["member_samples"].succeeded_at == before

    both = ("one", "other")
    assert not fails(), "nothing was to be sampled"
    assert fails(*both, due=both, one=False, other=False)
    assert fails(*both), "nothing was due, and the last samples had failed"
    assert _said(caplog) == [("failed", "member_samples", "nothing_sampled")]
    assert not fails(*both, due=("other",), other=True), "one of the sandboxes can be sampled"
    assert not fails(*both)
    assert not fails(*both, due=("one",))
    assert fails("one"), "the only one left cannot be sampled"
    assert not fails(), "its turn ended"

    # A window without a baseline is never due.
    assert fails(*unopened), "no window could be opened"
    assert fails("one", *unopened), "nor can the only other one be sampled"
    assert not fails("other", *unopened), "one of the sandboxes can be sampled"

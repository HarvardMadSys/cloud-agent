"""A failed pass of a host's loop is logged, by its type and never by its message."""

from __future__ import annotations

import logging
import threading
from typing import Any

import pytest

from cloud_agent_host import loops as host_loops
from cloud_agent_host.loops import QUIET_S, REPEAT_S, HostLoops
from cloud_agent_shared.errors import SandboxError

_SECRET = "docker said https://archive.invalid/?signature=secret"


class _Clock:
    def __init__(self) -> None:
        self.now = 5000.0

    def __call__(self) -> float:
        return self.now


@pytest.fixture
def clock() -> _Clock:
    return _Clock()


@pytest.fixture
def loops(clock: _Clock, caplog: pytest.LogCaptureFixture) -> HostLoops:
    caplog.set_level(logging.INFO, logger="cloud_agent_host.loops")
    return HostLoops(clock=clock)


def _said(caplog: pytest.LogCaptureFixture) -> list[tuple[str, str, int, str | None]]:
    """What the log says, in order: the event, the loop, its failed passes, and why."""
    return [
        (
            record.event.removeprefix("host_loop_"),
            record.loop,
            record.failed_passes,
            getattr(record, "error_type", None) or getattr(record, "reason", None),
        )
        for record in caplog.records
        if str(getattr(record, "event", "")).startswith("host_loop_")
    ]


def _fail(loops: HostLoops, error: Exception) -> None:
    with loops.run("idle_sweep"):
        raise error


def _pass(loops: HostLoops) -> None:
    with loops.run("idle_sweep"):
        pass


def _dies(error: Exception) -> None:
    raise error


def test_an_error_ends_at_its_pass_and_is_logged_without_any_message(loops, caplog):
    with loops.run("idle_sweep"):
        try:
            _dies(OSError(_SECRET))
        except OSError as exc:
            raise SandboxError(_SECRET) from exc

    [record] = caplog.records
    assert (record.levelno, record.message) == (logging.WARNING, "host_loop_failed")
    assert (record.loop, record.failed_passes) == ("idle_sweep", 1)
    assert record.error_type == "SandboxError"
    outer, cause = record.errors
    here = f"{__name__}:"
    assert outer.startswith(f"SandboxError at {here}")
    assert cause.startswith(f"OSError at {here}")
    # The line that raised comes last.
    assert cause.endswith(f":{_dies.__code__.co_firstlineno + 1} _dies")
    assert "secret" not in "".join(map(str, vars(record).values()))
    assert record.exc_info is None


def test_an_error_raised_while_another_was_handled_names_both(loops, caplog):
    with loops.run("idle_sweep"):
        try:
            _dies(OSError())
        except OSError:
            _dies(SandboxError())
    [record] = caplog.records
    assert [error.partition(" ")[0] for error in record.errors] == ["SandboxError", "OSError"]


def test_an_error_hidden_by_its_successor_is_not_named(loops, caplog):
    with loops.run("idle_sweep"):
        try:
            _dies(OSError())
        except OSError:
            raise SandboxError from None
    [record] = caplog.records
    assert [error.partition(" ")[0] for error in record.errors] == ["SandboxError"]


def test_a_long_chain_and_a_deep_stack_are_cut(loops, caplog):
    def deep(left: int) -> None:
        if left:
            deep(left - 1)
        raise SandboxError

    error: Exception | None = None
    for _ in range(host_loops.MAX_ERRORS + 5):
        try:
            raise SandboxError from error
        except SandboxError as exc:
            error = exc
    with loops.run("idle_sweep"):
        try:
            deep(host_loops.MAX_LINES + 5)
        except SandboxError as exc:
            raise exc from error
    [record] = caplog.records
    assert len(record.errors) == host_loops.MAX_ERRORS
    assert record.errors[0].count(" deep") == host_loops.MAX_LINES


def test_a_failure_that_goes_on_is_logged_every_tenth_minute_with_its_count(loops, clock, caplog):
    for _ in range(int(REPEAT_S) + 1):
        _fail(loops, SandboxError())
        clock.now += 1
    _pass(loops)
    _pass(loops)
    assert _said(caplog) == [
        ("failed", "idle_sweep", 1, "SandboxError"),
        ("failed", "idle_sweep", 601, "SandboxError"),
        ("recovered", "idle_sweep", 601, None),
    ]


def test_an_error_of_another_type_is_logged_at_once(loops, clock, caplog):
    _fail(loops, SandboxError())
    clock.now += 5
    _fail(loops, KeyError())
    # Neither is repeated while the two take turns.
    for _ in range(50):
        clock.now += 1
        _fail(loops, SandboxError())
        _fail(loops, KeyError())
    # The same error from another cause is another failure.
    with loops.run("idle_sweep"):
        raise SandboxError from OSError()
    assert _said(caplog) == [
        ("failed", "idle_sweep", 1, "SandboxError"),
        ("failed", "idle_sweep", 2, "KeyError"),
        ("failed", "idle_sweep", 103, "SandboxError"),
    ]


def test_passes_that_fail_and_succeed_in_turn_do_not_fill_the_log(loops, clock, caplog):
    for _ in range(int(QUIET_S)):
        _fail(loops, SandboxError())
        _pass(loops)
        clock.now += 1
    assert _said(caplog) == [
        ("failed", "idle_sweep", 1, "SandboxError"),
        ("recovered", "idle_sweep", 1, None),
    ]
    caplog.clear()
    _fail(loops, SandboxError())
    _pass(loops)
    assert _said(caplog) == [
        ("failed", "idle_sweep", QUIET_S, "SandboxError"),
        ("recovered", "idle_sweep", QUIET_S, None),
    ], "with the passes that failed meanwhile"
    caplog.clear()
    clock.now += QUIET_S - 1
    _fail(loops, KeyError())
    _pass(loops)
    assert _said(caplog) == [("failed", "idle_sweep", 1, "KeyError")]
    clock.now += 1
    _pass(loops)
    assert _said(caplog)[1:] == [("recovered", "idle_sweep", 1, None)], "by a later pass"


def test_a_pass_whose_work_says_so_failed(loops, caplog):
    with loops.run("network_guard") as this_pass:
        this_pass.failed("host_rules")
    assert _said(caplog) == [("failed", "network_guard", 1, "host_rules")]
    assert loops.since_success("network_guard") is None


def test_a_failure_that_still_stands_is_logged_as_what_it_was(loops, clock, caplog):
    """Its work is tried again only every ten minutes, and each pass between shows nothing."""
    for second in range(0, int(REPEAT_S) + 1, 15):
        with loops.run("sign_in_reaper") as this_pass:
            if second % int(REPEAT_S) == 0:
                raise SandboxError
            this_pass.still_failed()
        clock.now += 15
    assert _said(caplog) == [
        ("failed", "sign_in_reaper", 1, "SandboxError"),
        ("failed", "sign_in_reaper", 41, "SandboxError"),
    ]
    assert loops.since_success("sign_in_reaper") is None
    # The work is late this time, and a pass that did not try it is the one to say so.
    clock.now += REPEAT_S
    with loops.run("sign_in_reaper") as this_pass:
        this_pass.still_failed()
    assert _said(caplog)[2:] == [("failed", "sign_in_reaper", 42, "SandboxError")]
    assert caplog.records[-1].errors == caplog.records[0].errors


def test_the_time_since_the_last_success_is_kept_for_each_loop(loops, clock):
    assert loops.since_success("idle_sweep") is None, "a start is no success"
    _fail(loops, SandboxError())
    assert loops.since_success("idle_sweep") is None
    _pass(loops)
    clock.now += 40
    _fail(loops, SandboxError())
    assert loops.since_success("idle_sweep") == 40
    assert loops.since_success("lost_turns") is None


def test_what_a_long_pass_finished_counts_before_it_ends(loops, clock):
    with loops.run("checkpoint_retry") as this_pass:
        clock.now += 700
        this_pass.succeeded()
        clock.now += 700
        assert loops.since_success("checkpoint_retry") == 700
        raise SandboxError
    assert loops.since_success("checkpoint_retry") == 700


def test_what_is_no_error_of_the_work_is_neither_caught_nor_counted(loops, caplog):
    with pytest.raises(KeyboardInterrupt), loops.run("idle_sweep"):
        raise KeyboardInterrupt
    assert _said(caplog) == []
    assert loops.since_success("idle_sweep") is None


def test_passes_on_several_threads_are_all_counted(loops, caplog):
    together = threading.Barrier(8)

    def work() -> None:
        together.wait(timeout=30)
        for _ in range(500):
            _fail(loops, SandboxError())

    threads = [threading.Thread(target=work) for _ in range(8)]
    for thread in threads:
        thread.start()
    for thread in threads:
        thread.join(timeout=60)
    _pass(loops)
    assert _said(caplog) == [
        ("failed", "idle_sweep", 1, "SandboxError"),
        ("recovered", "idle_sweep", 4000, None),
    ]


def test_a_slow_log_does_not_hold_up_a_reader(loops):
    logging_now, go_on = threading.Event(), threading.Event()

    class Slow(logging.Handler):
        def emit(self, record: logging.LogRecord) -> None:
            logging_now.set()
            go_on.wait(timeout=30)

    slow: Any = Slow()
    host_loops.logger.addHandler(slow)
    failing = threading.Thread(target=_fail, args=(loops, SandboxError()))
    try:
        failing.start()
        assert logging_now.wait(timeout=30)
        reader = threading.Thread(target=loops.since_success, args=("idle_sweep",))
        reader.start()
        reader.join(timeout=30)
        assert not reader.is_alive()
    finally:
        go_on.set()
        failing.join(timeout=30)
        host_loops.logger.removeHandler(slow)

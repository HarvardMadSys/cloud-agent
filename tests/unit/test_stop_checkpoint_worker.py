"""The idle sweep's checkpoints are taken on their own worker, off the sweep's thread."""

from __future__ import annotations

import logging
import threading
import time
from dataclasses import replace

import pytest
from tests.support.archive_policy import hooked_supervisor
from tests.unit.test_shared_session_supervisor import _Manager, _members, _spec

from cloud_agent_host.container.sandbox import SandboxError
from cloud_agent_host.session_lifecycle import SessionBusy
from cloud_agent_host.supervisor.group_lifecycle_state import StopCheckpoint
from cloud_agent_host.supervisor.stop_checkpoint_worker import (
    StopCheckpointWorker,
    StopCheckpointWorkerUnavailable,
)

#: The background passes run this often here, so a test sees many at once.
_INTERVAL_S = 0.01
#: Only a guard against a hang: what a test waits for comes far sooner.
_WAIT_S = 10.0
_GUARD_THREAD = "shared-chat-sandbox-network-guard"
_WORKER_THREAD = "shared-sandbox-stop-checkpoint"
#: Why the worker could not take a stop: logged as its own event, not as a stop that failed.
_START_FAILED = "shared_chat_stop_checkpoint_worker_start_failed"
_STOP_FAILED = "shared_chat_idle_stop_failed"


def _wait_until(condition) -> bool:
    deadline = time.monotonic() + _WAIT_S
    while not condition():
        if time.monotonic() >= deadline:
            return False
        time.sleep(0.005)
    return True


def _thread_deaths(monkeypatch) -> list[tuple[str, type[BaseException]]]:
    """Record each thread an exception ends, by its name and the exception's type."""
    deaths: list[tuple[str, type[BaseException]]] = []

    def record(args: threading.ExceptHookArgs) -> None:
        deaths.append((getattr(args.thread, "name", ""), args.exc_type))

    monkeypatch.setattr(threading, "excepthook", record)
    return deaths


def _refuse_worker_start(
    monkeypatch, *, error: str = "can't start new thread"
) -> list[threading.Thread]:
    """Fail the next worker thread's start, as thread exhaustion does; later ones start."""
    start = threading.Thread.start
    refused: list[threading.Thread] = []

    def start_once(thread: threading.Thread) -> None:
        if thread.name == _WORKER_THREAD and not refused:
            refused.append(thread)
            raise RuntimeError(error)
        start(thread)

    monkeypatch.setattr(threading.Thread, "start", start_once)
    return refused


def _events(caplog: pytest.LogCaptureFixture) -> list[tuple[str, str | None]]:
    """Each logged event of the supervisor's, with the error type it carries."""
    return [
        (record.event, getattr(record, "error_type", None))
        for record in caplog.records
        if str(getattr(record, "event", "")).startswith("shared_chat_")
    ]


class _GuardedManager(_Manager):
    """Count the guard's passes: each reads the host rules back or renews them."""

    def __init__(self) -> None:
        super().__init__()
        self.guard_passes = 0

    def verify_host_rules(self, running=()):
        self.guard_passes += 1
        return super().verify_host_rules(running)

    def renew_host_rules(self) -> None:
        self.guard_passes += 1
        super().renew_host_rules()


class _StopLog(_Manager):
    """Record each Docker stop: the thread that asked, the group, and whether it released the bridge."""

    def __init__(self) -> None:
        super().__init__()
        self.stops: list[tuple[str, str, bool]] = []

    def stop(self, spec, **kwargs):
        stopped = super().stop(spec, **kwargs)
        self.stops.append(
            (threading.current_thread().name, spec.sandbox_id, kwargs.get("release_networks", True))
        )
        return stopped

    def guard_stops(self) -> list[tuple[str, bool]]:
        return [(group, released) for name, group, released in self.stops if name == _GUARD_THREAD]


class _BridgeFailure(_Manager):
    """Docker that refuses to release a bridge once, with ``detail`` in its answer."""

    def __init__(self, detail: str) -> None:
        super().__init__()
        self.detail = detail
        self.failed = False

    def stop(self, spec, **kwargs):
        if kwargs.get("release_networks", True) and not self.failed:
            self.failed = True
            raise SandboxError(f"Docker network inspect failed: {self.detail}")
        return super().stop(spec, **kwargs)


class _Uploads:
    """Checkpoints that wait for the test to release them, each recorded as stored."""

    def __init__(self) -> None:
        self.entered: list[str] = []
        self.stored: list[str] = []
        self.release = threading.Event()

    def __call__(self, spec, inspection, _members) -> None:
        assert inspection.running is False
        self.entered.append(spec.sandbox_id)
        assert self.release.wait(timeout=_WAIT_S)
        self.stored.append(spec.sandbox_id)


def _groups(count: int):
    return [
        replace(_spec(), thread_id=f"athr_g{index}", sandbox_id=f"asbx_g{index}")
        for index in range(count)
    ]


def _idle_groups(manager, supervisor, specs) -> None:
    """Register each group running, with its inactivity deadline armed at 130."""
    for spec in specs:
        container_id = f"container-{spec.sandbox_id}"
        manager.items[spec.container_name] = replace(
            manager._inspection(spec, running=True), container_id=container_id
        )
        supervisor.register_manifest(
            spec,
            [replace(_members()[0], thread_id=spec.thread_id, resident_slot_id=0)],
            expected_container_id=container_id,
        )
        token, _ = supervisor.operation_opened(spec.thread_id)
        supervisor.operation_closed(spec.thread_id, token)


def _sweeping(manager, stopped, now):
    """A supervisor whose background passes run every ``_INTERVAL_S``, taking checkpoints with ``stopped``."""
    return hooked_supervisor(
        manager,
        stopped=stopped,
        idle_timeout_s=30,
        sweep_interval_s=_INTERVAL_S,
        clock=lambda: now[0],
    )


def _uploading(manager):
    """A started supervisor whose one group's checkpoint is held until released."""
    now = [100.0]
    uploads = _Uploads()
    supervisor = _sweeping(manager, uploads, now)
    (spec,) = _groups(1)
    _idle_groups(manager, supervisor, [spec])
    supervisor.start()
    now[0] = 1000.0
    if not _wait_until(lambda: uploads.entered):
        uploads.release.set()
        supervisor.close()
        pytest.fail("the expired group's checkpoint never started uploading")
    return supervisor, uploads, spec


def test_a_handed_stop_holds_its_group_while_the_guard_and_lost_turns_keep_their_cadence(
    monkeypatch,
) -> None:
    """A checkpoint can upload for minutes; the background passes still run, and it holds its group."""
    manager = _GuardedManager()
    supervisor, uploads, spec = _uploading(manager)
    lost_turn_passes: list[None] = []
    close_lost_turns = supervisor._sessions.close_lost_turns

    def counted_close() -> None:
        lost_turn_passes.append(None)
        close_lost_turns()

    try:
        monkeypatch.setattr(supervisor, "close_lost_turns", counted_close)
        guard_passes = manager.guard_passes
        assert _wait_until(lambda: manager.guard_passes >= guard_passes + 5), (
            "the network guard waited for the checkpoint"
        )
        assert _wait_until(lambda: len(lost_turn_passes) >= 5), (
            "lost turns waited for the checkpoint"
        )
        group = supervisor.state.groups[spec.sandbox_id]
        assert group.life.stop is not None
        assert group.life.check is not None
        assert supervisor.shutdown_candidate_count() == 1
        with pytest.raises(SessionBusy, match="stop is in progress"):
            supervisor.operation_opened(spec.thread_id)
        [row] = supervisor.list(background_recovery=True)
        assert row.running is False
        assert row.group_busy is True
        assert row.lifecycle_pending is True
        assert uploads.stored == []
    finally:
        uploads.release.set()
        assert _wait_until(lambda: uploads.stored)
        supervisor.quiesce()

    assert uploads.entered == uploads.stored == [spec.sandbox_id]
    assert supervisor.shutdown_candidate_count() == 0
    [row] = supervisor.list()
    assert row.lifecycle_pending is False
    assert row.group_busy is False
    supervisor.close()


def test_groups_that_expire_together_all_stop_before_the_first_checkpoint_is_stored() -> None:
    """No group keeps its VM running while another group's checkpoint uploads."""
    manager = _Manager()
    now = [100.0]
    uploads = _Uploads()
    supervisor = _sweeping(manager, uploads, now)
    specs = _groups(3)
    sandbox_ids = [spec.sandbox_id for spec in specs]
    _idle_groups(manager, supervisor, specs)
    supervisor.start()
    now[0] = 1000.0
    assert _wait_until(lambda: uploads.entered)
    assert _wait_until(
        lambda: not any(manager.items[spec.container_name].running for spec in specs)
    ), "a group kept running behind another group's checkpoint"
    # Each stopped container keeps its bridge, the durable retry marker,
    # until its own checkpoint is stored.
    assert {manager.items[spec.container_name].networks for spec in specs} == {("agent-net",)}
    assert uploads.stored == []
    quiescing = threading.Thread(target=supervisor.quiesce)
    quiescing.start()
    try:
        quiescing.join(timeout=0.2)
        # The held upload, and the stops queued behind it, still own their groups.
        assert quiescing.is_alive()
    finally:
        uploads.release.set()
        quiescing.join(timeout=_WAIT_S)
    assert not quiescing.is_alive()
    assert uploads.entered == uploads.stored == sandbox_ids
    for spec in specs:
        group = supervisor.state.groups[spec.sandbox_id]
        assert group.life.stop is None
        assert group.life.check is None
        assert group.life.unfinished_stop is None
        assert group.lifecycle.is_quiescent()
        assert manager.items[spec.container_name].networks == ()

    # A restarted supervisor hands stops to its worker again.
    supervisor.start()
    try:
        token, _ = supervisor.operation_opened(specs[0].thread_id)
        supervisor.operation_closed(specs[0].thread_id, token)
        now[0] = 2000.0
        assert _wait_until(lambda: len(uploads.stored) == len(specs) + 1)
    finally:
        supervisor.close()
    assert uploads.stored == [*sandbox_ids, specs[0].sandbox_id]


def test_a_handed_stop_that_keeps_its_bridge_stays_unfinished_until_reconcile(
    caplog: pytest.LogCaptureFixture,
) -> None:
    unsafe = "https://docker.invalid/network?credential=bridge-secret"
    manager = _BridgeFailure(unsafe)
    now = [100.0]
    taken: list[str] = []
    supervisor = _sweeping(manager, lambda spec, *_args: taken.append(spec.sandbox_id), now)
    (spec,) = _groups(1)
    _idle_groups(manager, supervisor, [spec])
    with caplog.at_level(logging.ERROR):
        supervisor.start()
        now[0] = 1000.0
        assert _wait_until(lambda: manager.failed)
        # Quiescing drains the worker, so the stop that failed has ended.
        supervisor.quiesce()

    group = supervisor.state.groups[spec.sandbox_id]
    assert manager.items[spec.container_name].running is False
    assert manager.items[spec.container_name].networks == ("agent-net",)
    assert group.life.unfinished_stop is StopCheckpoint.DONE
    assert group.life.stop is None
    assert group.life.check is None
    assert any(
        getattr(record, "event", None) == _STOP_FAILED
        and getattr(record, "thread_id", None) == spec.thread_id
        and getattr(record, "error_type", None) == "SandboxError"
        for record in caplog.records
    )
    assert unsafe not in caplog.text
    with pytest.raises(SessionBusy, match="stop is not finished"):
        supervisor.operation_opened(spec.thread_id)

    # Reconciliation releases the bridge, and takes no second checkpoint.
    supervisor.reconcile()
    assert taken == [spec.sandbox_id]
    assert manager.items[spec.container_name].networks == ()
    assert group.life.unfinished_stop is None
    supervisor.close()


def test_the_archive_worker_runs_stops_in_order_on_a_daemon_thread() -> None:
    """In the order handed, all drained by quiesce, on the caller's thread once closed."""
    ran: list[tuple[str, str]] = []
    release = threading.Event()

    def finish(stop) -> None:
        if stop == "first":
            assert release.wait(timeout=_WAIT_S)
        ran.append((stop, threading.current_thread().name))

    worker = StopCheckpointWorker(finish)
    worker.hand_off("first")
    worker.hand_off("second")
    thread = worker._thread
    assert thread is not None
    assert thread.daemon is True
    quiescing = threading.Thread(target=worker.quiesce)
    quiescing.start()
    try:
        quiescing.join(timeout=0.2)
        # The held stop, and the one queued behind it, are still to run.
        assert quiescing.is_alive()
    finally:
        release.set()
        quiescing.join(timeout=_WAIT_S)
    assert not quiescing.is_alive()
    assert not thread.is_alive()
    assert ran == [("first", _WORKER_THREAD), ("second", _WORKER_THREAD)]

    worker.hand_off("closed")
    assert ran[-1] == ("closed", threading.current_thread().name)
    worker.start()
    worker.hand_off("restarted")
    worker.quiesce()
    assert ran[-1] == ("restarted", _WORKER_THREAD)


def test_rules_that_fail_while_stops_upload_or_wait_leave_each_stored_once() -> None:
    """The guard exact-stops a group whose stop is held; it never takes that stop's checkpoint."""
    manager = _StopLog()
    now = [100.0]
    uploads = _Uploads()
    supervisor = _sweeping(manager, uploads, now)
    specs = _groups(2)
    _idle_groups(manager, supervisor, specs)
    groups = [supervisor.state.groups[spec.sandbox_id] for spec in specs]
    supervisor.start()
    try:
        now[0] = 1000.0
        assert _wait_until(lambda: uploads.entered)
        assert _wait_until(
            lambda: all(
                group.life.stop is not None and not group.inspection.running for group in groups
            )
        )
        manager.host_rule_failures = 2
        assert _wait_until(lambda: len(manager.guard_stops()) == len(specs)), (
            "the guard did not fail-stop the groups"
        )
        assert sorted(manager.guard_stops()) == [(spec.sandbox_id, False) for spec in specs]
        assert {manager.items[spec.container_name].networks for spec in specs} == {("agent-net",)}
        assert uploads.stored == []
    finally:
        uploads.release.set()
        assert _wait_until(lambda: len(uploads.stored) == len(specs))
        supervisor.close()

    assert uploads.entered == uploads.stored == [spec.sandbox_id for spec in specs]
    for spec, group in zip(specs, groups, strict=True):
        assert manager.items[spec.container_name].running is False
        assert manager.items[spec.container_name].networks == ()
        assert group.life.unfinished_stop is None
        assert group.life.stop is None
        assert group.life.check is None


def test_rules_that_fail_during_a_sweep_stop_leave_it_one_checkpoint() -> None:
    """The guard exact-stops the container under the sweep's own stop, before that asks Docker."""
    manager = _StopLog()
    now = [100.0]
    owing, owed = threading.Event(), threading.Event()
    taken: list[str] = []

    def owe(_spec, _inspection) -> None:
        owing.set()
        assert owed.wait(timeout=_WAIT_S)

    supervisor = hooked_supervisor(
        manager,
        owe_checkpoint=owe,
        stopped=lambda spec, *_args: taken.append(spec.sandbox_id),
        idle_timeout_s=30,
        sweep_interval_s=_INTERVAL_S,
        clock=lambda: now[0],
    )
    (spec,) = _groups(1)
    _idle_groups(manager, supervisor, [spec])
    group = supervisor.state.groups[spec.sandbox_id]
    supervisor.start()
    try:
        now[0] = 1000.0
        assert owing.wait(timeout=_WAIT_S)
        assert group.life.stop is not None
        manager.host_rule_failures = 2
        assert _wait_until(lambda: manager.guard_stops() == [(spec.sandbox_id, False)]), (
            "the guard did not fail-stop the group"
        )
        assert manager.items[spec.container_name].running is False
        assert taken == []
    finally:
        owed.set()
        # Joins the sweep and the worker.
        supervisor.quiesce()

    assert taken == [spec.sandbox_id]
    assert manager.items[spec.container_name].networks == ()
    assert group.life.unfinished_stop is None
    assert group.life.stop is None
    assert group.life.check is None
    supervisor.close()


def test_a_worker_thread_that_cannot_start_leaves_nothing_behind(
    monkeypatch, caplog: pytest.LogCaptureFixture
) -> None:
    """A stop whose thread fails to start takes its own checkpoint; the next one starts a thread."""
    manager = _Manager()
    now = [100.0]
    stored: list[str] = []
    supervisor = _sweeping(manager, lambda spec, *_args: stored.append(spec.sandbox_id), now)
    first, second = _groups(2)
    _idle_groups(manager, supervisor, [first])
    refused = _refuse_worker_start(monkeypatch)
    now[0] = 1000.0
    with caplog.at_level(logging.ERROR):
        [row] = supervisor.sweep(background=True)

    group = supervisor.state.groups[first.sandbox_id]
    assert len(refused) == 1
    assert row.thread_id == first.thread_id
    assert row.running is False
    assert row.group_busy is False
    assert stored == [first.sandbox_id]
    assert manager.items[first.container_name].running is False
    assert manager.items[first.container_name].networks == ()
    assert group.life.unfinished_stop is None
    assert group.life.stop is None
    assert group.life.check is None
    assert _events(caplog) == [(_START_FAILED, "RuntimeError")]
    [record] = [
        record for record in caplog.records if getattr(record, "event", None) == _START_FAILED
    ]
    assert (record.thread_id, record.generation) == (first.thread_id, first.generation)
    assert "can't start new thread" not in caplog.text
    # Nothing was kept for quiesce to join, so it returns before any second stop.
    supervisor.quiesce()

    # The next stop starts a thread, which runs it before quiesce returns.
    # (The worker takes stops again, as the supervisor's start has it do.)
    supervisor._stops.start()
    _idle_groups(manager, supervisor, [second])
    now[0] = 2000.0
    assert [row.thread_id for row in supervisor.sweep(background=True)] == [second.thread_id]
    supervisor.quiesce()
    assert stored == [first.sandbox_id, second.sandbox_id]
    assert manager.items[second.container_name].networks == ()
    assert supervisor.state.groups[second.sandbox_id].life.stop is None
    supervisor.close()


def test_a_failed_worker_start_keeps_its_type_when_its_stop_fails_too(
    monkeypatch, caplog: pytest.LogCaptureFixture
) -> None:
    """Each failure is logged under its own event, by its type, and neither message."""
    unsafe = "https://docker.invalid/network?credential=bridge-secret"
    manager = _BridgeFailure(unsafe)
    now = [100.0]
    taken: list[str] = []
    supervisor = _sweeping(manager, lambda spec, *_args: taken.append(spec.sandbox_id), now)
    (spec,) = _groups(1)
    _idle_groups(manager, supervisor, [spec])
    _refuse_worker_start(monkeypatch, error=f"can't start new thread: {unsafe}")
    now[0] = 1000.0
    with caplog.at_level(logging.ERROR):
        assert supervisor.sweep(background=True) == []

    assert taken == [spec.sandbox_id]
    assert _events(caplog) == [(_START_FAILED, "RuntimeError"), (_STOP_FAILED, "SandboxError")]
    for record in caplog.records:
        if getattr(record, "event", None) in {_START_FAILED, _STOP_FAILED}:
            assert (record.thread_id, record.generation) == (spec.thread_id, spec.generation)
    assert unsafe not in caplog.text
    # The stop ended, unfinished with the bridge kept, for a retry.
    group = supervisor.state.groups[spec.sandbox_id]
    assert manager.items[spec.container_name].running is False
    assert manager.items[spec.container_name].networks == ("agent-net",)
    assert group.life.unfinished_stop is StopCheckpoint.DONE
    assert group.life.stop is None
    assert group.life.check is None
    supervisor.close()


def test_a_worker_thread_a_base_exception_ends_is_replaced_and_what_it_left_stored_once(
    monkeypatch,
) -> None:
    """The next hand-off starts a thread, which stores the stops the dead one left first."""
    deaths = _thread_deaths(monkeypatch)
    manager = _Manager()
    now = [100.0]
    stored: list[str] = []
    release = threading.Event()
    fatal, behind, later = _groups(3)

    def upload(spec, inspection, _members) -> None:
        assert inspection.running is False
        if spec.sandbox_id == fatal.sandbox_id:
            assert release.wait(timeout=_WAIT_S)
            raise SystemExit("a library exited during the upload")
        stored.append(spec.sandbox_id)

    supervisor = _sweeping(manager, upload, now)
    _idle_groups(manager, supervisor, [fatal, behind])
    now[0] = 1000.0
    try:
        # Both groups stop: the first one's checkpoint holds the worker, the
        # second one's waits behind it.
        stopped = supervisor.sweep(background=True)
        assert [row.thread_id for row in stopped] == [fatal.thread_id, behind.thread_id]
        killed = supervisor._stops._thread
        assert killed is not None
    finally:
        release.set()
    killed.join(timeout=_WAIT_S)
    assert not killed.is_alive()
    assert deaths == [(_WORKER_THREAD, SystemExit)]
    # The stop that ended the thread still ended its stop and check, and stays
    # unfinished with its bridge.
    killer = supervisor.state.groups[fatal.sandbox_id]
    assert killer.life.stop is None
    assert killer.life.check is None
    assert killer.life.unfinished_stop is StopCheckpoint.TAKE
    assert manager.items[fatal.container_name].networks == ("agent-net",)
    # The one behind it still holds its group, with no thread to run it.
    assert supervisor.state.groups[behind.sandbox_id].life.stop is not None
    assert stored == []

    _idle_groups(manager, supervisor, [later])
    now[0] = 2000.0
    assert [row.thread_id for row in supervisor.sweep(background=True)] == [later.thread_id]
    supervisor.quiesce()

    assert stored == [behind.sandbox_id, later.sandbox_id]
    for spec in (behind, later):
        group = supervisor.state.groups[spec.sandbox_id]
        assert group.life.stop is None
        assert group.life.check is None
        assert group.life.unfinished_stop is None
        assert manager.items[spec.container_name].networks == ()
    # Only the one thread died: its replacement ran to quiesce's end.
    assert deaths == [(_WORKER_THREAD, SystemExit)]
    supervisor.close()


def _worker_killed_with_a_stop_left(
    deaths, ran: list[tuple[str, str]], *left: str, gate: threading.Event | None = None
) -> StopCheckpointWorker:
    """A worker whose thread a ``KeyboardInterrupt`` ended mid-stop, with ``left`` queued behind."""
    release = threading.Event()

    def finish(stop) -> None:
        if stop == "fatal":
            assert release.wait(timeout=_WAIT_S)
            raise KeyboardInterrupt
        if stop == "interrupt":
            assert gate is None or gate.wait(timeout=_WAIT_S)
            raise KeyboardInterrupt
        ran.append((stop, threading.current_thread().name))

    worker = StopCheckpointWorker(finish)
    worker.hand_off("fatal")
    for stop in left or ("left",):
        worker.hand_off(stop)
    killed = worker._thread
    assert killed is not None
    release.set()
    killed.join(timeout=_WAIT_S)
    assert not killed.is_alive()
    assert deaths == [(_WORKER_THREAD, KeyboardInterrupt)]
    assert ran == []
    return worker


def test_quiesce_finishes_the_stops_a_dead_worker_thread_left(monkeypatch) -> None:
    """With no hand-off after the thread died, quiesce still finishes every stop handed."""
    deaths = _thread_deaths(monkeypatch)
    ran: list[tuple[str, str]] = []
    worker = _worker_killed_with_a_stop_left(deaths, ran)

    worker.quiesce()
    assert ran == [("left", threading.current_thread().name)]


def test_a_hand_off_whose_thread_cannot_start_finishes_the_stops_a_dead_thread_left(
    monkeypatch,
) -> None:
    """No stop a dead thread left waits for a thread that cannot start."""
    deaths = _thread_deaths(monkeypatch)
    ran: list[tuple[str, str]] = []
    worker = _worker_killed_with_a_stop_left(deaths, ran)
    refused = _refuse_worker_start(monkeypatch)
    caller = threading.current_thread().name

    with pytest.raises(StopCheckpointWorkerUnavailable) as unavailable:
        worker.hand_off("refused")
    assert unavailable.value.error_type == "RuntimeError"
    assert "can't start new thread" in str(unavailable.value.__cause__)
    assert len(refused) == 1
    assert ran == [("left", caller)]
    assert (worker._thread, worker._queue) == (None, None)

    worker.hand_off("next")
    worker.quiesce()
    assert ran == [("left", caller), ("next", _WORKER_THREAD)]
    assert deaths == [(_WORKER_THREAD, KeyboardInterrupt)]


def _drain_ended_by_a_base_exception(
    monkeypatch, ran: list[tuple[str, str]]
) -> StopCheckpointWorker:
    """A failed start whose drain of what a dead thread left a ``KeyboardInterrupt`` ended."""
    deaths = _thread_deaths(monkeypatch)
    worker = _worker_killed_with_a_stop_left(deaths, ran, "interrupt", "left")
    _refuse_worker_start(monkeypatch)
    with pytest.raises(KeyboardInterrupt):
        worker.hand_off("refused")
    assert ran == []
    assert worker._thread is None
    assert deaths == [(_WORKER_THREAD, KeyboardInterrupt)]
    return worker


def test_quiesce_finishes_the_stops_a_drain_a_base_exception_ended_gave_back(
    monkeypatch,
) -> None:
    """They wait in a queue with no thread, which quiesce drains, the refused stop last."""
    ran: list[tuple[str, str]] = []
    worker = _drain_ended_by_a_base_exception(monkeypatch, ran)

    worker.quiesce()
    caller = threading.current_thread().name
    assert ran == [("left", caller), ("refused", caller)]
    assert (worker._thread, worker._queue) == (None, None)


def test_the_next_thread_runs_the_stops_a_drain_a_base_exception_ended_gave_back_first(
    monkeypatch,
) -> None:
    """The next hand-off's thread takes over the queue they wait in, ahead of its own checkpoint."""
    ran: list[tuple[str, str]] = []
    worker = _drain_ended_by_a_base_exception(monkeypatch, ran)

    worker.hand_off("next")
    worker.quiesce()
    assert ran == [("left", _WORKER_THREAD), ("refused", _WORKER_THREAD), ("next", _WORKER_THREAD)]


def test_stops_a_drain_gives_back_join_the_thread_a_concurrent_hand_off_started(
    monkeypatch,
) -> None:
    """They queue behind that thread's own checkpoint, which still runs, and each runs exactly once."""
    deaths = _thread_deaths(monkeypatch)
    ran: list[tuple[str, str]] = []
    gate = threading.Event()
    worker = _worker_killed_with_a_stop_left(deaths, ran, "interrupt", "left", gate=gate)
    refused = _refuse_worker_start(monkeypatch)
    raised: list[type[BaseException]] = []

    def sweep() -> None:
        try:
            worker.hand_off("refused")
        except BaseException as exc:
            raised.append(type(exc))

    caller = threading.Thread(target=sweep, name="sweep")
    caller.start()
    try:
        # The failed start took what the dead thread left; its drain waits in
        # ``interrupt`` while another hand-off starts a thread of its own.
        assert _wait_until(lambda: refused and worker._queue is None)
        worker.hand_off("concurrent")
        assert _wait_until(lambda: ran == [("concurrent", _WORKER_THREAD)])
    finally:
        gate.set()
    caller.join(timeout=_WAIT_S)
    assert not caller.is_alive()
    assert raised == [KeyboardInterrupt]

    worker.quiesce()
    assert ran == [
        ("concurrent", _WORKER_THREAD),
        ("left", _WORKER_THREAD),
        ("refused", _WORKER_THREAD),
    ]
    assert deaths == [(_WORKER_THREAD, KeyboardInterrupt)]


def test_a_hand_off_that_raises_after_taking_the_stop_leaves_it_finished_once(
    monkeypatch, caplog: pytest.LogCaptureFixture
) -> None:
    """Any error but an unavailable worker leaves the stop with the worker that received it."""
    manager = _Manager()
    now = [100.0]
    stored: list[str] = []
    supervisor = _sweeping(manager, lambda spec, *_args: stored.append(spec.sandbox_id), now)
    (spec,) = _groups(1)
    _idle_groups(manager, supervisor, [spec])
    finish = supervisor._finish_stop

    def take_then_fail(stop) -> None:
        finish(stop)
        raise RuntimeError("the receiver failed after it took the stop")

    monkeypatch.setattr(supervisor._stops, "hand_off", take_then_fail)
    now[0] = 1000.0
    with caplog.at_level(logging.ERROR):
        assert supervisor.sweep(background=True) == []

    group = supervisor.state.groups[spec.sandbox_id]
    assert stored == [spec.sandbox_id]
    assert manager.items[spec.container_name].networks == ()
    assert group.life.unfinished_stop is None
    assert group.life.stop is None
    assert group.life.check is None
    assert _events(caplog) == [(_STOP_FAILED, "RuntimeError")]
    supervisor.close()


def test_a_base_exception_from_a_stop_a_closed_worker_runs_inline_stores_it_once(
    monkeypatch,
) -> None:
    """No second checkpoint is taken: a closed worker had already finished the stop."""
    manager = _Manager()
    now = [100.0]
    attempts: list[str] = []

    def upload(spec, inspection, _members) -> None:
        assert inspection.running is False
        attempts.append(spec.sandbox_id)
        raise SystemExit("a library exited during the upload")

    supervisor = _sweeping(manager, upload, now)
    (spec,) = _groups(1)
    _idle_groups(manager, supervisor, [spec])
    supervisor._stops.quiesce()
    now[0] = 1000.0
    with pytest.raises(SystemExit):
        supervisor.sweep(background=True)

    group = supervisor.state.groups[spec.sandbox_id]
    assert attempts == [spec.sandbox_id]
    assert manager.items[spec.container_name].running is False
    assert manager.items[spec.container_name].networks == ("agent-net",)
    assert group.life.unfinished_stop is StopCheckpoint.TAKE
    assert group.life.stop is None
    assert group.life.check is None
    supervisor.close()

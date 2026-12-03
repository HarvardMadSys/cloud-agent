"""The idle sweep's final archives upload on the archive worker, off the sweep's thread.

The network guard and the lost-turn pass keep their cadence while a final
uploads, groups that expire together all stop before the first final is
stored, and a handed final keeps its group stopping until it is stored, once,
whether it fails, the worker cannot take it, its thread dies, the host rules
fail meanwhile, the supervisor quiesces, or the sandbox manager restarts.
Only a worker that could not start its thread leaves a final to its stop.
"""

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
from cloud_agent_host.supervisor.final_archive_worker import (
    FinalArchiveWorker,
    FinalArchiveWorkerUnavailable,
)

#: The background passes run this often here, so a test sees many at once.
_INTERVAL_S = 0.01
#: Only a guard against a hang: what a test waits for comes far sooner.
_WAIT_S = 10.0
_GUARD_THREAD = "shared-chat-sandbox-network-guard"
_WORKER_THREAD = "shared-sandbox-final-archive"
#: Why the worker could not take a final: logged as its own event, not as a stop that failed.
_START_FAILED = "shared_chat_final_archive_worker_start_failed"
_STOP_FAILED = "shared_chat_idle_stop_failed"


def _wait_until(condition) -> bool:
    deadline = time.monotonic() + _WAIT_S
    while not condition():
        if time.monotonic() >= deadline:
            return False
        time.sleep(0.005)
    return True


def _thread_deaths(monkeypatch) -> list[tuple[str, type[BaseException]]]:
    """Record each thread an exception ends, by its name and the exception's type.

    In place of pytest's warning: a test that kills a thread on purpose checks
    which one died, and of what.
    """
    deaths: list[tuple[str, type[BaseException]]] = []

    def record(args: threading.ExceptHookArgs) -> None:
        deaths.append((getattr(args.thread, "name", ""), args.exc_type))

    monkeypatch.setattr(threading, "excepthook", record)
    return deaths


def _refuse_worker_start(
    monkeypatch, *, error: str = "can't start new thread"
) -> list[threading.Thread]:
    """Fail the next archive worker thread's start, as thread exhaustion does; later ones start."""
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


class _MarkedManager(_Manager):
    """Keep each container's final marker, as Docker keeps it in the container's own layer."""

    def __init__(self) -> None:
        super().__init__()
        self.markers: dict[str, bytes] = {}

    def read_running_final_archive_marker(self, spec, **_kwargs):
        return self.markers.get(spec.container_name)

    def read_stopped_final_archive_marker_optional(self, spec, **_kwargs):
        return self.markers.get(spec.container_name)


class _Uploads:
    """Final uploads that wait for the test to release them, each recorded as stored."""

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
    """Register each group running, with its inactivity deadline armed at 130.

    Each container has its own id, as Docker gives it: the guard tells
    workloads apart by container id.
    """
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
    """A supervisor whose background passes run every ``_INTERVAL_S``, archiving with ``stopped``."""
    return hooked_supervisor(
        manager,
        prepare_final=lambda *_args: None,
        stopped=stopped,
        idle_timeout_s=30,
        sweep_interval_s=_INTERVAL_S,
        clock=lambda: now[0],
    )


def _uploading(manager):
    """A started supervisor whose one group's final upload is held until released."""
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
        pytest.fail("the expired group's final never started uploading")
    return supervisor, uploads, spec


def test_the_network_guard_keeps_its_cadence_while_a_final_uploads() -> None:
    """A final can upload for minutes; the host rules are still read back every pass.

    The guard's pass ran on the sweep's thread, before the sweep, so a sweep
    that uploaded a final held it back for the whole upload: the rules went
    unchecked, and the next activation found their verification lapsed.
    """
    manager = _GuardedManager()
    supervisor, uploads, spec = _uploading(manager)
    try:
        passes = manager.guard_passes
        assert _wait_until(lambda: manager.guard_passes >= passes + 5), (
            "the network guard waited for the final upload"
        )
        assert uploads.stored == []
    finally:
        uploads.release.set()
        supervisor.close()
    assert uploads.stored == [spec.sandbox_id]


def test_lost_turns_are_still_closed_on_time_while_a_final_uploads(monkeypatch) -> None:
    """The pass that closes lost turns ran at the start of each sweep, so behind its uploads."""
    supervisor, uploads, spec = _uploading(_Manager())
    passes: list[None] = []
    close_lost_turns = supervisor._sessions.close_lost_turns

    def counted_close() -> None:
        passes.append(None)
        close_lost_turns()

    try:
        monkeypatch.setattr(supervisor._sessions, "close_lost_turns", counted_close)
        assert _wait_until(lambda: len(passes) >= 5), "lost turns waited for the final upload"
        assert uploads.stored == []
    finally:
        uploads.release.set()
        supervisor.close()
    assert uploads.stored == [spec.sandbox_id]


def test_groups_that_expire_together_all_stop_before_the_first_final_is_stored() -> None:
    """No group keeps its VM running while another group's final uploads.

    The sweep stored each final before it stopped the next group, so the last
    of k groups expiring together kept running for k uploads.
    """
    manager = _Manager()
    now = [100.0]
    uploads = _Uploads()
    supervisor = _sweeping(manager, uploads, now)
    specs = _groups(3)
    _idle_groups(manager, supervisor, specs)
    supervisor.start()
    try:
        now[0] = 1000.0
        assert _wait_until(lambda: uploads.entered)
        assert _wait_until(
            lambda: not any(manager.items[spec.container_name].running for spec in specs)
        ), "a group kept running behind another group's final upload"
        # Each stopped container keeps its bridge, the durable retry marker,
        # until its own final is stored.
        assert {manager.items[spec.container_name].networks for spec in specs} == {("agent-net",)}
        assert uploads.stored == []
    finally:
        uploads.release.set()
        assert _wait_until(lambda: len(uploads.stored) == len(specs))
        supervisor.close()

    sandbox_ids = [spec.sandbox_id for spec in specs]
    assert uploads.entered == uploads.stored == sandbox_ids
    for spec in specs:
        assert manager.items[spec.container_name].networks == ()
        group = supervisor.state.groups[spec.sandbox_id]
        assert group.life.final_archive_pending is False
        assert group.lifecycle.is_quiescent()


def test_a_handed_final_keeps_its_group_stopping_until_it_is_stored_once() -> None:
    """Handed to the worker, a final still holds its group as an inline upload did.

    Requests are refused as stopping, a heartbeat's listing reports the
    lifecycle pending and queues no second archive, and the final is stored
    once, however many passes the sweep makes meanwhile.
    """
    supervisor, uploads, spec = _uploading(_Manager())
    try:
        group = supervisor.state.groups[spec.sandbox_id]
        assert group.life.stop is not None
        assert group.life.check is not None
        assert supervisor.has_pending_archive_work() is True
        with pytest.raises(SessionBusy, match="stop is in progress"):
            supervisor.operation_opened(spec.thread_id)
        [row] = supervisor.list(background_recovery=True)
        assert row.running is False
        assert row.group_busy is True
        assert row.lifecycle_pending is True
    finally:
        uploads.release.set()
        assert _wait_until(lambda: uploads.stored)
        supervisor.quiesce()

    assert uploads.entered == uploads.stored == [spec.sandbox_id]
    assert supervisor.has_pending_archive_work() is False
    [row] = supervisor.list()
    assert row.lifecycle_pending is False
    assert row.group_busy is False
    supervisor.close()


def test_a_handed_final_that_fails_stays_owed_with_its_bridge_until_a_retry_stores_it(
    caplog: pytest.LogCaptureFixture,
) -> None:
    unsafe = "https://bucket.invalid/final?credential=final-secret"
    manager = _Manager()
    now = [100.0]
    attempts: list[str] = []

    def upload(spec, inspection, _members) -> None:
        assert inspection.running is False
        attempts.append(spec.sandbox_id)
        if len(attempts) == 1:
            raise RuntimeError(f"final upload failed: {unsafe}")

    supervisor = _sweeping(manager, upload, now)
    (spec,) = _groups(1)
    _idle_groups(manager, supervisor, [spec])
    with caplog.at_level(logging.ERROR):
        supervisor.start()
        now[0] = 1000.0
        assert _wait_until(lambda: attempts)
        # Quiescing drains the worker, so the failed final has ended its stop.
        supervisor.quiesce()

    group = supervisor.state.groups[spec.sandbox_id]
    assert manager.items[spec.container_name].running is False
    assert manager.items[spec.container_name].networks == ("agent-net",)
    assert group.life.final_archive_pending is True
    assert group.life.stop is None
    assert group.life.check is None
    assert any(
        getattr(record, "event", None) == "shared_chat_idle_stop_failed"
        and getattr(record, "thread_id", None) == spec.thread_id
        and getattr(record, "error_type", None) == "RuntimeError"
        for record in caplog.records
    )
    assert unsafe not in caplog.text
    with pytest.raises(SessionBusy, match="final archive retry is pending"):
        supervisor.operation_opened(spec.thread_id)

    # Reconciliation retries the same final; only then is the bridge released.
    supervisor.reconcile()
    assert attempts == [spec.sandbox_id, spec.sandbox_id]
    assert manager.items[spec.container_name].networks == ()
    assert group.life.final_archive_pending is False
    supervisor.close()


def test_quiesce_returns_only_once_every_handed_final_is_stored_and_start_resumes() -> None:
    manager = _Manager()
    now = [100.0]
    uploads = _Uploads()
    supervisor = _sweeping(manager, uploads, now)
    specs = _groups(2)
    _idle_groups(manager, supervisor, specs)
    supervisor.start()
    now[0] = 1000.0
    assert _wait_until(lambda: uploads.entered)
    assert _wait_until(
        lambda: not any(manager.items[spec.container_name].running for spec in specs)
    )
    quiescing = threading.Thread(target=supervisor.quiesce)
    quiescing.start()
    try:
        quiescing.join(timeout=0.2)
        # The held upload, and the final queued behind it, still own their groups.
        assert quiescing.is_alive()
    finally:
        uploads.release.set()
        quiescing.join(timeout=_WAIT_S)
    assert not quiescing.is_alive()
    assert uploads.stored == [spec.sandbox_id for spec in specs]
    for spec in specs:
        group = supervisor.state.groups[spec.sandbox_id]
        assert group.life.stop is None
        assert group.life.check is None
        assert group.life.final_archive_pending is False
        assert manager.items[spec.container_name].networks == ()

    # A restarted supervisor hands finals to its worker again.
    supervisor.start()
    try:
        token, _ = supervisor.operation_opened(specs[0].thread_id)
        supervisor.operation_closed(specs[0].thread_id, token)
        now[0] = 2000.0
        assert _wait_until(lambda: len(uploads.stored) == 3)
    finally:
        supervisor.close()
    assert uploads.stored == [specs[0].sandbox_id, specs[1].sandbox_id, specs[0].sandbox_id]


def test_a_final_cut_off_by_a_restart_is_stored_once_by_the_next_sandbox_manager() -> None:
    """The sweep hands a final on only once its container is stopped with its bridge kept.

    That stopped container, its bridge and its marker are what a restarted
    sandbox manager finishes the final from, so a final cut off mid-upload
    is neither lost nor stored twice.
    """
    manager = _MarkedManager()
    (spec,) = _groups(1)
    stored: list[str] = []
    upload_entered = threading.Event()
    exited = threading.Event()

    def prepare(prepared, inspection) -> None:
        assert inspection.running is True
        manager.markers[prepared.container_name] = b"pending-final-upload"

    def cut_off(_spec, _inspection, _members) -> None:
        upload_entered.set()
        assert exited.wait(timeout=_WAIT_S)
        raise RuntimeError("the sandbox manager exited mid-upload")

    def upload(uploaded, inspection, _members) -> None:
        assert inspection.running is False
        marker = manager.markers.get(uploaded.container_name)
        if marker == b"uploaded-final-receipt":
            return
        assert marker == b"pending-final-upload"
        stored.append(uploaded.sandbox_id)
        manager.markers[uploaded.container_name] = b"uploaded-final-receipt"

    now = [100.0]
    first = hooked_supervisor(
        manager,
        prepare_final=prepare,
        stopped=cut_off,
        idle_timeout_s=30,
        sweep_interval_s=_INTERVAL_S,
        clock=lambda: now[0],
    )
    _idle_groups(manager, first, [spec])
    first.start()
    try:
        now[0] = 1000.0
        assert upload_entered.wait(timeout=_WAIT_S)
        assert manager.items[spec.container_name].running is False
        assert manager.items[spec.container_name].networks == ("agent-net",)

        restarted = hooked_supervisor(manager, prepare_final=prepare, stopped=upload)
        # Startup reconciliation finishes the final before any request is admitted.
        restarted.start()
        try:
            assert stored == [spec.sandbox_id]
            assert manager.items[spec.container_name].networks == ()
            [row] = restarted.list()
            assert row.running is False
            assert row.lifecycle_pending is False
        finally:
            restarted.close()
    finally:
        exited.set()
        first.close()
    assert stored == [spec.sandbox_id]


def test_a_final_the_worker_cannot_take_is_stored_by_its_stop_which_then_ends(
    monkeypatch, caplog: pytest.LogCaptureFixture
) -> None:
    """A worker that cannot start its thread leaves the final, its stop and its check with the stop.

    The stop uploads the final itself, as one that hands nothing on does, so
    the group is not left stopping, and the sweep counts it among its stops.
    Why the worker could not take the final is logged under its own event:
    the sweep logged it as a stop that failed, although the group was stopped
    and its final stored.
    """
    manager = _Manager()
    now = [100.0]
    stored: list[str] = []
    supervisor = _sweeping(manager, lambda spec, *_args: stored.append(spec.sandbox_id), now)
    (spec,) = _groups(1)
    _idle_groups(manager, supervisor, [spec])

    def refuse(_final) -> None:
        cause = RuntimeError("cannot schedule new futures after interpreter shutdown")
        raise FinalArchiveWorkerUnavailable("RuntimeError") from cause

    monkeypatch.setattr(supervisor._finals, "hand_off", refuse)
    now[0] = 1000.0
    with caplog.at_level(logging.ERROR):
        [row] = supervisor.sweep(background=True)

    group = supervisor.state.groups[spec.sandbox_id]
    assert row.thread_id == spec.thread_id
    assert row.running is False
    assert row.group_busy is False
    assert stored == [spec.sandbox_id]
    assert manager.items[spec.container_name].running is False
    assert manager.items[spec.container_name].networks == ()
    assert group.life.final_archive_pending is False
    assert group.life.stop is None
    assert group.life.check is None
    assert _events(caplog) == [(_START_FAILED, "RuntimeError")]
    [record] = [
        record for record in caplog.records if getattr(record, "event", None) == _START_FAILED
    ]
    assert (record.thread_id, record.generation) == (spec.thread_id, spec.generation)
    assert "interpreter shutdown" not in caplog.text
    supervisor.close()


def test_the_archive_worker_runs_finals_in_order_on_a_daemon_thread() -> None:
    """In the order handed, all drained by quiesce, on the caller's thread once closed.

    Its thread is a daemon, as the sweep's is: an exit without quiesce does not
    wait for the uploads still queued, which a restart finishes from their
    markers.
    """
    ran: list[tuple[str, str]] = []
    release = threading.Event()

    def finish(final) -> None:
        if final == "first":
            assert release.wait(timeout=_WAIT_S)
        ran.append((final, threading.current_thread().name))

    worker = FinalArchiveWorker(finish)
    worker.hand_off("first")
    worker.hand_off("second")
    thread = worker._thread
    assert thread is not None
    assert thread.daemon is True
    quiescing = threading.Thread(target=worker.quiesce)
    quiescing.start()
    try:
        quiescing.join(timeout=0.2)
        # The held final, and the one queued behind it, are still to run.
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


def test_rules_that_fail_while_finals_upload_or_wait_leave_each_stored_once() -> None:
    """The guard exact-stops a group whose stop is held; it never takes that stop's final.

    One group's final is uploading and the next one's waits behind it. Both
    groups' stops are held, so the guard's fail-stop takes the exact-stop path
    for each: a stop of a container that is already stopped, keeping its
    bridge. Each final is then stored once, in order, and only then is its
    bridge released and its stop and check ended.
    """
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
        assert group.life.final_archive_pending is False
        assert group.life.stop is None
        assert group.life.check is None


def test_rules_that_fail_during_a_sweep_stop_leave_its_final_owed_with_the_bridge() -> None:
    """The guard exact-stops the container under the sweep's own stop, before its marker.

    The marker cannot be written into a stopped container, so the idle stop
    fails closed as any failed preparation does: its stop and check end, and
    the final stays owed with the bridge kept, for reconciliation to retry.
    """
    manager = _StopLog()
    now = [100.0]
    preparing, prepared = threading.Event(), threading.Event()
    stored: list[str] = []

    def prepare(spec, _inspection) -> None:
        preparing.set()
        assert prepared.wait(timeout=_WAIT_S)
        if not manager.items[spec.container_name].running:
            raise SandboxError("the container stopped before its final marker was written")

    supervisor = hooked_supervisor(
        manager,
        prepare_final=prepare,
        stopped=lambda spec, *_args: stored.append(spec.sandbox_id),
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
        assert preparing.wait(timeout=_WAIT_S)
        assert group.life.stop is not None
        manager.host_rule_failures = 2
        assert _wait_until(lambda: manager.guard_stops() == [(spec.sandbox_id, False)]), (
            "the guard did not fail-stop the group"
        )
        assert manager.items[spec.container_name].running is False
    finally:
        prepared.set()
        # Joins the sweep, and with it the failed stop's own cleanup.
        supervisor.quiesce()

    assert manager.items[spec.container_name].running is False
    assert manager.items[spec.container_name].networks == ("agent-net",)
    assert group.life.final_archive_pending is True
    assert group.life.stop is None
    assert group.life.check is None
    assert stored == []

    supervisor.reconcile()
    assert stored == [spec.sandbox_id]
    assert manager.items[spec.container_name].networks == ()
    assert group.life.final_archive_pending is False
    supervisor.close()


def test_a_worker_thread_that_cannot_start_leaves_nothing_behind(
    monkeypatch, caplog: pytest.LogCaptureFixture
) -> None:
    """The final whose thread fails to start is stored by its stop; the next one starts a thread.

    The worker kept the queue and thread it built before ``start`` raised, so
    every later final waited in a queue no thread ran, holding its group, and
    quiescing failed joining a thread that never started. The stop succeeded,
    so the sweep returns it and logs only the worker's failure, by its type.
    """
    manager = _Manager()
    now = [100.0]
    stored: list[str] = []
    supervisor = _sweeping(manager, lambda spec, *_args: stored.append(spec.sandbox_id), now)
    first, second = _groups(2)
    _idle_groups(manager, supervisor, [first])
    refused = _refuse_worker_start(monkeypatch)
    now[0] = 1000.0
    with caplog.at_level(logging.ERROR):
        assert [row.thread_id for row in supervisor.sweep(background=True)] == [first.thread_id]

    group = supervisor.state.groups[first.sandbox_id]
    assert len(refused) == 1
    assert stored == [first.sandbox_id]
    assert manager.items[first.container_name].networks == ()
    assert group.life.final_archive_pending is False
    assert group.life.stop is None
    assert group.life.check is None
    assert _events(caplog) == [(_START_FAILED, "RuntimeError")]
    # Nothing was kept for quiesce to join, so it returns before any second final.
    supervisor.quiesce()

    # The next final starts a thread, which runs it before quiesce returns.
    # (The worker takes finals again, as the supervisor's start has it do.)
    supervisor._finals.start()
    _idle_groups(manager, supervisor, [second])
    now[0] = 2000.0
    assert [row.thread_id for row in supervisor.sweep(background=True)] == [second.thread_id]
    supervisor.quiesce()
    assert stored == [first.sandbox_id, second.sandbox_id]
    assert manager.items[second.container_name].networks == ()
    assert supervisor.state.groups[second.sandbox_id].life.stop is None
    supervisor.close()


def test_a_failed_worker_start_keeps_its_type_when_the_final_its_stop_stores_fails_too(
    monkeypatch, caplog: pytest.LogCaptureFixture
) -> None:
    """Each failure is logged under its own event, by its type, and neither message.

    The upload's error replaced the start error, which then reached no log:
    only the upload's type was logged, as a stop that failed. And the upload
    ran in the start error's handler, so its own failure log, which follows
    an error's context, named the start error's type for the upload's.
    """
    unsafe = "https://bucket.invalid/final?credential=final-secret"
    manager = _Manager()
    now = [100.0]
    attempts: list[str] = []

    def upload(spec, inspection, _members) -> None:
        assert inspection.running is False
        attempts.append(spec.sandbox_id)
        raise ConnectionError(f"final upload failed: {unsafe}")

    supervisor = _sweeping(manager, upload, now)
    (spec,) = _groups(1)
    _idle_groups(manager, supervisor, [spec])
    _refuse_worker_start(monkeypatch, error=f"can't start new thread: {unsafe}")
    now[0] = 1000.0
    with caplog.at_level(logging.ERROR):
        assert supervisor.sweep(background=True) == []

    assert attempts == [spec.sandbox_id]
    assert _events(caplog) == [(_START_FAILED, "RuntimeError"), (_STOP_FAILED, "ConnectionError")]
    for record in caplog.records:
        if getattr(record, "event", None) in {_START_FAILED, _STOP_FAILED}:
            assert (record.thread_id, record.generation) == (spec.thread_id, spec.generation)
    assert [
        record.error
        for record in caplog.records
        if getattr(record, "event", None) == "sandbox_final_archive_failed"
    ] == ["ConnectionError"]
    assert unsafe not in caplog.text
    # The stop still ended, its final owed with the bridge kept, for a retry.
    group = supervisor.state.groups[spec.sandbox_id]
    assert manager.items[spec.container_name].running is False
    assert manager.items[spec.container_name].networks == ("agent-net",)
    assert group.life.final_archive_pending is True
    assert group.life.stop is None
    assert group.life.check is None
    supervisor.close()


def test_a_worker_thread_a_base_exception_ends_is_replaced_and_what_it_left_stored_once(
    monkeypatch,
) -> None:
    """The next hand-off starts a thread, which stores the finals the dead one left first.

    The thread catches only ``Exception``, so a ``SystemExit`` or
    ``KeyboardInterrupt`` that a library raised during an upload ended it with
    its queue still kept. The final queued behind, and every final handed
    after, then waited there with nothing to run it, each holding its group
    stopping, and quiesce returned without them.
    """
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
        # Both groups stop: the first one's final holds the worker, the
        # second one's waits behind it.
        stopped = supervisor.sweep(background=True)
        assert [row.thread_id for row in stopped] == [fatal.thread_id, behind.thread_id]
        killed = supervisor._finals._thread
        assert killed is not None
    finally:
        release.set()
    killed.join(timeout=_WAIT_S)
    assert not killed.is_alive()
    assert deaths == [(_WORKER_THREAD, SystemExit)]
    # The final that ended the thread still ended its stop and check, and stays
    # owed with its bridge, as a failed upload does.
    killer = supervisor.state.groups[fatal.sandbox_id]
    assert killer.life.stop is None
    assert killer.life.check is None
    assert killer.life.final_archive_pending is True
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
        assert group.life.final_archive_pending is False
        assert manager.items[spec.container_name].networks == ()
    # Only the one thread died: its replacement ran to quiesce's end.
    assert deaths == [(_WORKER_THREAD, SystemExit)]
    supervisor.close()


def _worker_killed_with_a_final_left(
    deaths, ran: list[tuple[str, str]], *left: str, gate: threading.Event | None = None
) -> FinalArchiveWorker:
    """A worker whose thread a ``KeyboardInterrupt`` ended mid-final, with ``left`` queued behind.

    Each final is recorded with the thread that ran it, but ``interrupt``,
    which raises a ``KeyboardInterrupt`` wherever it runs, once ``gate`` is set.
    """
    release = threading.Event()

    def finish(final) -> None:
        if final == "fatal":
            assert release.wait(timeout=_WAIT_S)
            raise KeyboardInterrupt
        if final == "interrupt":
            assert gate is None or gate.wait(timeout=_WAIT_S)
            raise KeyboardInterrupt
        ran.append((final, threading.current_thread().name))

    worker = FinalArchiveWorker(finish)
    worker.hand_off("fatal")
    for final in left or ("left",):
        worker.hand_off(final)
    killed = worker._thread
    assert killed is not None
    release.set()
    killed.join(timeout=_WAIT_S)
    assert not killed.is_alive()
    assert deaths == [(_WORKER_THREAD, KeyboardInterrupt)]
    assert ran == []
    return worker


def test_quiesce_finishes_the_finals_a_dead_worker_thread_left(monkeypatch) -> None:
    """With no hand-off after the thread died, quiesce still finishes every final handed.

    It joined the dead thread, which returned at once, and returned itself with
    the finals that thread never reached still queued, each holding its group.
    """
    deaths = _thread_deaths(monkeypatch)
    ran: list[tuple[str, str]] = []
    worker = _worker_killed_with_a_final_left(deaths, ran)

    worker.quiesce()
    assert ran == [("left", threading.current_thread().name)]


def test_a_hand_off_whose_thread_cannot_start_finishes_the_finals_a_dead_thread_left(
    monkeypatch,
) -> None:
    """No final a dead thread left waits for a thread that cannot start.

    The hand-off raises, so its caller finishes its own final, as under any
    failed start; the finals the dead thread left are finished on the
    caller's thread first. Nothing is kept: the next hand-off starts a thread.
    """
    deaths = _thread_deaths(monkeypatch)
    ran: list[tuple[str, str]] = []
    worker = _worker_killed_with_a_final_left(deaths, ran)
    refused = _refuse_worker_start(monkeypatch)
    caller = threading.current_thread().name

    with pytest.raises(FinalArchiveWorkerUnavailable) as unavailable:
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


def _drain_ended_by_a_base_exception(monkeypatch, ran: list[tuple[str, str]]) -> FinalArchiveWorker:
    """A failed start whose drain of what a dead thread left a ``KeyboardInterrupt`` ended.

    The drain reached ``interrupt`` first, with ``left`` behind it, so it ran
    neither ``left`` nor the hand-off's own final, ``refused``.
    """
    deaths = _thread_deaths(monkeypatch)
    worker = _worker_killed_with_a_final_left(deaths, ran, "interrupt", "left")
    _refuse_worker_start(monkeypatch)
    with pytest.raises(KeyboardInterrupt):
        worker.hand_off("refused")
    assert ran == []
    assert worker._thread is None
    assert deaths == [(_WORKER_THREAD, KeyboardInterrupt)]
    return worker


def test_quiesce_finishes_the_finals_a_drain_a_base_exception_ended_gave_back(
    monkeypatch,
) -> None:
    """They wait in a queue with no thread, which quiesce drains, the refused final last.

    The drain took them out of the worker first, so they stayed in a queue
    nothing referenced, each holding its group: quiesce returned without them.
    """
    ran: list[tuple[str, str]] = []
    worker = _drain_ended_by_a_base_exception(monkeypatch, ran)

    worker.quiesce()
    caller = threading.current_thread().name
    assert ran == [("left", caller), ("refused", caller)]
    assert (worker._thread, worker._queue) == (None, None)


def test_the_next_thread_runs_the_finals_a_drain_a_base_exception_ended_gave_back_first(
    monkeypatch,
) -> None:
    """The next hand-off's thread takes over the queue they wait in, ahead of its own final."""
    ran: list[tuple[str, str]] = []
    worker = _drain_ended_by_a_base_exception(monkeypatch, ran)

    worker.hand_off("next")
    worker.quiesce()
    assert ran == [("left", _WORKER_THREAD), ("refused", _WORKER_THREAD), ("next", _WORKER_THREAD)]


def test_finals_a_drain_gives_back_join_the_thread_a_concurrent_hand_off_started(
    monkeypatch,
) -> None:
    """They queue behind that thread's own final, which still runs, and each runs exactly once.

    Kept in place of that thread's queue, they would leave its final and every
    later one where no hand-off or quiesce reaches them, and quiesce would
    wait for an end that thread never got.
    """
    deaths = _thread_deaths(monkeypatch)
    ran: list[tuple[str, str]] = []
    gate = threading.Event()
    worker = _worker_killed_with_a_final_left(deaths, ran, "interrupt", "left", gate=gate)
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


def test_a_hand_off_that_raises_after_taking_the_final_leaves_it_stored_once(
    monkeypatch, caplog: pytest.LogCaptureFixture
) -> None:
    """Any error but an unavailable worker leaves the final with the receiver, not the stop.

    Every ``Exception`` read as a final not taken, so the stop finished again
    a final its receiver had already finished, ending its stop and check a
    second time, and the error was logged as a worker that could not start.
    """
    manager = _Manager()
    now = [100.0]
    stored: list[str] = []
    supervisor = _sweeping(manager, lambda spec, *_args: stored.append(spec.sandbox_id), now)
    (spec,) = _groups(1)
    _idle_groups(manager, supervisor, [spec])
    finish = supervisor._finish_final

    def take_then_fail(final) -> None:
        finish(final)
        raise RuntimeError("the receiver failed after it took the final")

    monkeypatch.setattr(supervisor._finals, "hand_off", take_then_fail)
    now[0] = 1000.0
    with caplog.at_level(logging.ERROR):
        assert supervisor.sweep(background=True) == []

    group = supervisor.state.groups[spec.sandbox_id]
    assert stored == [spec.sandbox_id]
    assert manager.items[spec.container_name].networks == ()
    assert group.life.final_archive_pending is False
    assert group.life.stop is None
    assert group.life.check is None
    assert _events(caplog) == [(_STOP_FAILED, "RuntimeError")]
    supervisor.close()


def test_a_base_exception_from_a_final_a_closed_worker_runs_inline_stores_it_once(
    monkeypatch,
) -> None:
    """The stop does not upload the final again: a closed worker had already run it.

    Every ``BaseException`` from the hand-off read as a final not taken, so
    the stop uploaded it a second time, in that error's handler, and ended its
    stop and check twice; the error the sweep then saw was that second end's.
    """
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
    supervisor._finals.quiesce()
    now[0] = 1000.0
    with pytest.raises(SystemExit):
        supervisor.sweep(background=True)

    group = supervisor.state.groups[spec.sandbox_id]
    assert attempts == [spec.sandbox_id]
    assert manager.items[spec.container_name].running is False
    assert manager.items[spec.container_name].networks == ("agent-net",)
    assert group.life.final_archive_pending is True
    assert group.life.stop is None
    assert group.life.check is None
    supervisor.close()

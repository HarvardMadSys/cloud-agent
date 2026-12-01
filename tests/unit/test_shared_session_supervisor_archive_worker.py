"""The idle sweep's final archives upload on the archive worker, off the sweep's thread.

The network guard and the lost-turn pass keep their cadence while a final
uploads, groups that expire together all stop before the first final is
stored, and a handed final keeps its group stopping until it is stored, once,
whether it fails, the supervisor quiesces, or the sandbox manager restarts.
"""

from __future__ import annotations

import logging
import threading
import time
from dataclasses import replace

import pytest
from tests.support.archive_policy import hooked_supervisor
from tests.unit.test_shared_session_supervisor import _Manager, _members, _spec

from cloud_agent_host.session_lifecycle import SessionBusy

#: The background passes run this often here, so a test sees many at once.
_INTERVAL_S = 0.01
#: Only a guard against a hang: what a test waits for comes far sooner.
_WAIT_S = 10.0


def _wait_until(condition) -> bool:
    deadline = time.monotonic() + _WAIT_S
    while not condition():
        if time.monotonic() >= deadline:
            return False
        time.sleep(0.005)
    return True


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
    """Register each group running, with its inactivity deadline armed at 130."""
    for spec in specs:
        manager.items[spec.container_name] = manager._inspection(spec, running=True)
        supervisor.register_manifest(
            spec,
            [replace(_members()[0], thread_id=spec.thread_id, resident_slot_id=0)],
            expected_container_id="container-shared",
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

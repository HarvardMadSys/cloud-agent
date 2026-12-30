"""A Sandbox Manager that is killed while a sandbox runs, and the checkpoint the next one takes."""

from __future__ import annotations

import errno
import logging
from dataclasses import replace
from typing import TYPE_CHECKING, Any

import pytest
from tests.unit.test_killed_manager_checkpoint import _START_SEQ, _KilledError, _Node
from tests.unit.test_shared_session_supervisor import _members
from tests.unit.test_superseded_archive_lifecycle import _POLICY, _Host, _idle_after_files, _spec

from cloud_agent_host.archive import sandbox_checkpoint_store
from cloud_agent_host.archive.sandbox_checkpoint_store import SandboxCheckpointStore
from cloud_agent_host.session_lifecycle import ActivationUnknown, SessionLeaseLost, StaleStartFence

if TYPE_CHECKING:
    from pathlib import Path

    from cloud_agent_shared.sandbox_restore import SandboxCheckpointReceipt


def _running(node: _Node) -> _Host:
    """A manager with a sandbox of two chats that runs, as the last second recorded it."""
    host = node.manager()
    _idle_after_files(host, _spec())
    host.supervisor._runs.record_changed()
    return host


def _container(node: _Node) -> Any:
    return node.docker.items[_spec().container_name]


def _covers(receipt: SandboxCheckpointReceipt | None) -> tuple[Any, ...]:
    """What the control plane compares before it moves the chats to another host."""
    assert receipt is not None
    settled = {member.thread_id: member.last_settled_job_id for member in receipt.members}
    return receipt.start_seq, settled


_BOTH = {"athr_source": "ajob_source", "athr_peer": "ajob_peer"}


def test_a_sandbox_that_ran_when_its_manager_was_killed_gets_its_checkpoint(tmp_path: Path) -> None:
    node = _Node(tmp_path)
    _running(node)
    assert _container(node).running

    host = node.restart()

    assert not _container(node).running
    assert node.state() == "skipped"
    assert (node.checkpoints(), len(node.bucket.keys("final"))) == (1, 0)
    assert _covers(host.checkpoints.latest(_spec().sandbox_id)) == (_START_SEQ, _BOTH)
    # It is owed once.
    node.restart()
    assert node.checkpoints() == 1


def test_a_run_its_manager_ended_with_is_in_the_checkpoint_but_not_named(tmp_path: Path) -> None:
    """The control plane then accepts the run before in its place, by the start fence.

    So nothing may start under that fence again: its work would be in no checkpoint.
    """
    node = _Node(tmp_path)
    host = _running(node)

    def acquire(host: _Host) -> Any:
        return host.supervisor.acquire(
            _spec(),
            thread_id="athr_source",
            owner="attempt-2",
            activation_generation=9,
            has_settled_context=True,
            manifest=_members(),
            start_seq=_START_SEQ + 1,
        )

    lease = acquire(host)
    host.supervisor._runs.record_changed()

    host = node.restart()

    with pytest.raises(ActivationUnknown):
        host.supervisor.abandon(
            "athr_source", lease.token, lost=False, interrupted_job_id="ajob_cut_short"
        )
    receipt = host.checkpoints.latest(_spec().sandbox_id)
    assert _covers(receipt) == (_START_SEQ + 1, _BOTH)
    with pytest.raises(StaleStartFence):
        acquire(host)
    assert not _container(node).running


def test_it_is_still_taken_when_the_next_manager_is_killed_too(tmp_path: Path) -> None:
    node = _Node(tmp_path)
    _running(node)
    node.bucket.kills = ["checkpoint"]
    node.restart()
    assert node.checkpoints() == 0

    host = node.restart()

    assert _covers(host.checkpoints.latest(_spec().sandbox_id)) == (_START_SEQ, _BOTH)


def test_a_sandbox_that_a_reboot_stopped_gets_its_checkpoint(tmp_path: Path) -> None:
    node = _Node(tmp_path)
    _running(node)
    node.docker.stop(_spec(), release_networks=False)

    host = node.restart()

    assert _covers(host.checkpoints.latest(_spec().sandbox_id)) == (_START_SEQ, _BOTH)


def test_a_kill_before_a_stop_recorded_its_checkpoint_leaves_what_the_run_recorded(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    node = _Node(tmp_path)
    host = _running(node)

    def killed(*_args: Any, **_kwargs: Any) -> None:
        raise _KilledError

    with monkeypatch.context() as patch, pytest.raises(_KilledError):
        patch.setattr(SandboxCheckpointStore, "owe", killed)
        host.supervisor.sweep()
    assert node.state() == "pending"

    host = node.restart()

    assert node.state() == "uploaded"
    assert _covers(host.checkpoints.latest(_spec().sandbox_id)) == (_START_SEQ, _BOTH)


def test_a_later_start_and_a_later_settled_turn_are_recorded(tmp_path: Path) -> None:
    node = _Node(tmp_path)
    host = _running(node)
    source, peer = _members()
    host.supervisor.register_manifest(
        _spec(),
        [source, replace(peer, last_settled_job_id="ajob_later")],
        expected_container_id="container-shared",
    )
    host.supervisor.operation_opened("athr_peer", start_seq=_START_SEQ + 1)
    host.supervisor._runs.record_changed()

    host = node.restart()

    assert _covers(host.checkpoints.latest(_spec().sandbox_id)) == (
        _START_SEQ + 1,
        {**_BOTH, "athr_peer": "ajob_later"},
    )


def test_a_request_from_before_the_kill_cannot_start_the_sandbox_again(tmp_path: Path) -> None:
    """The checkpoint would not hold what that start changed, but would still cover the group."""
    node = _Node(tmp_path)
    _running(node)
    host = node.restart()

    with pytest.raises(SessionLeaseLost):
        host.supervisor.operation_opened("athr_source", start_seq=_START_SEQ)
    host.supervisor.operation_opened("athr_source", start_seq=_START_SEQ + 1)


def test_a_request_without_a_start_fence_leaves_no_record(tmp_path: Path) -> None:
    node = _Node(tmp_path)
    host = _running(node)
    host.supervisor.operation_opened("athr_source")
    host.supervisor._runs.record_changed()

    node.restart()

    assert node.checkpoints() == 0


@pytest.mark.parametrize("policy", [{"checkpoints_enabled": False}, {"enabled": False}])
def test_no_run_is_recorded_while_checkpoints_are_off(
    tmp_path: Path, policy: dict[str, bool]
) -> None:
    node = _Node(tmp_path)
    node.policy = replace(_POLICY, **policy)
    host = _running(node)
    assert host.checkpoints.owed(_spec(), _container(node)) is None

    node.restart()

    assert node.checkpoints() == 0


def test_a_run_read_before_its_stop_does_not_replace_what_the_stop_recorded(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    node = _Node(tmp_path)
    host = _running(node)
    running = _container(node)
    # The stop has said what it owes, and its checkpoint waits for a retry.
    monkeypatch.setattr(SandboxCheckpointStore, "settle", lambda *_args: None)
    host.supervisor.sweep()

    assert host.controller.record_run(_spec(), running, (), start_seq=_START_SEQ)
    assert host.controller.record_run(_spec(), running, (), start_seq=None)

    owed = host.checkpoints.owed(_spec(), _container(node))
    assert owed is not None
    assert len(owed.members) == 2


class _Disk:
    """The disk under the records: how often one was written to it, and whether it is full."""

    def __init__(self, monkeypatch: pytest.MonkeyPatch) -> None:
        self.writes = 0
        self.full = False
        self._write = sandbox_checkpoint_store.atomic_replace_bytes
        monkeypatch.setattr(sandbox_checkpoint_store, "atomic_replace_bytes", self.write)

    def write(self, *args: Any, **kwargs: Any) -> None:
        self.writes += 1
        if self.full:
            raise OSError(errno.ENOSPC, "no space left on device")
        self._write(*args, **kwargs)


def test_a_turn_that_changes_nothing_on_record_writes_nothing(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    node = _Node(tmp_path)
    host = _running(node)
    disk = _Disk(monkeypatch)
    group, member = host.supervisor.state.member("athr_source")

    member.resident_state = "live"
    member.activation_generation += 1
    member.process_generation += 1
    host.supervisor._runs.record_changed()
    assert disk.writes == 0

    member.last_settled_job_id = "ajob_later"
    host.supervisor._runs.record_changed()
    assert disk.writes == 1
    assert group.inspection.running


def test_a_full_disk_is_tried_less_and_less_often_and_reported_once(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, caplog: pytest.LogCaptureFixture
) -> None:
    caplog.set_level(logging.INFO)
    node = _Node(tmp_path)
    host = node.manager()
    _idle_after_files(host, _spec())
    disk = _Disk(monkeypatch)
    disk.full = True
    now = [0.0]
    host.supervisor._runs._clock = lambda: now[0]

    for second in range(300):
        now[0] = float(second)
        host.supervisor._runs.record_changed()

    # After 2, 4, 8, 16 and 32 seconds, and then once a minute.
    assert disk.writes == 9
    # Still once a minute after thousands of failures, whose doubled wait overflows a float.
    failures = host.supervisor._runs._failures
    failures[_spec().sandbox_id] = (5000, 0.0)
    host.supervisor._runs.record_changed()
    assert failures[_spec().sandbox_id] == (5001, now[0] + 60)
    disk.full = False
    now[0] += 60
    host.supervisor._runs.record_changed()
    assert host.checkpoints.owed(_spec(), _container(node)) is not None
    said = [getattr(record, "event", None) for record in caplog.records]
    assert [event for event in said if event and "record" in event] == [
        "sandbox_run_unrecorded",
        "sandbox_run_recorded_again",
    ]


def test_a_run_is_recorded_once_checkpoints_are_turned_on(tmp_path: Path) -> None:
    node = _Node(tmp_path)
    node.policy = replace(_POLICY, checkpoints_enabled=False)
    host = _running(node)

    node.policy = replace(_POLICY, revision=_POLICY.revision + 1)
    host.controller.apply(node.policy.as_dict())
    host.supervisor._runs.record_changed()

    host = node.restart()
    assert _covers(host.checkpoints.latest(_spec().sandbox_id)) == (_START_SEQ, _BOTH)


def test_no_checkpoint_is_taken_once_they_are_turned_off(tmp_path: Path) -> None:
    node = _Node(tmp_path)
    _running(node)
    node.policy = replace(_POLICY, checkpoints_enabled=False, revision=_POLICY.revision + 1)

    node.restart()

    assert node.checkpoints() == 0


def test_a_started_manager_records_by_itself(tmp_path: Path, monkeypatch) -> None:
    monkeypatch.setattr("cloud_agent_host.supervisor.run_recorder.RUN_RECORD_POLL_S", 0.01)
    node = _Node(tmp_path)
    host = node.manager()
    host.supervisor.start()
    try:
        _idle_after_files(host, _spec())
        for _ in range(500):
            if host.checkpoints.owed(_spec(), _container(node)) is not None:
                break
            host.supervisor._runs._closed.wait(0.01)
        else:
            pytest.fail("the run was not recorded")
    finally:
        host.close()

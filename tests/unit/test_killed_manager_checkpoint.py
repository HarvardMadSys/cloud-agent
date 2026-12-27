"""A clean stop whose Sandbox Manager is killed before its checkpoint is stored."""

from __future__ import annotations

import contextlib
import json
import threading
import time
from dataclasses import replace
from typing import TYPE_CHECKING, Any

import pytest
from tests.unit.test_sandbox_checkpoints import BASE, NEW, _FakeDocker, _Image
from tests.unit.test_superseded_archive_lifecycle import (
    _POLICY,
    _Bucket,
    _BucketUploader,
    _Docker,
    _Host,
    _host,
    _idle_after_files,
    _idle_stop_after_files,
    _spec,
    _stopped_docker,
)

from cloud_agent_host.archive.sandbox_archives import ArchiveBuildTooSlow, SandboxArchiveService
from cloud_agent_host.archive.sandbox_checkpoint_store import SandboxCheckpointStore
from cloud_agent_host.container.chat_sandbox_models import ArchiveExportTooLarge
from cloud_agent_host.container.sandbox import SandboxError
from cloud_agent_host.session_lifecycle import SessionLeaseLost
from cloud_agent_host.supervisor.final_archive_worker import FinalArchiveWorker

if TYPE_CHECKING:
    from cloud_agent_host.archive.running_retry import RunningRetry
    from cloud_agent_shared.sandbox_archive_settings import SandboxArchivePolicy

_START_SEQ = 7


class _KilledError(BaseException):
    """The process has ended: it runs nothing after this, and sends Docker nothing."""


def _killed(*_args: Any, **_kwargs: Any) -> None:
    raise _KilledError


class _Images(_FakeDocker):
    """A Docker daemon, which outlives the managers that call it."""

    def __init__(self) -> None:
        super().__init__(_Image(list(BASE)), _Image([*BASE, NEW]))
        self.client_killed = False

    def run(self, argv: list[str], **kwargs: Any) -> Any:
        if self.client_killed:
            raise _KilledError
        return super().run(argv, **kwargs)


class _KillingBucket(_Bucket):
    """A bucket during whose uploads the manager is killed, or which refuses them."""

    def __init__(self, images: _Images) -> None:
        super().__init__()
        self.images = images
        #: The phase of each upload that ends the manager, in order.
        self.kills: list[str] = []
        self.refuses_checkpoints = False
        #: Cleared, each checkpoint's upload sets ``uploading`` and waits.
        self.goes_on = threading.Event()
        self.goes_on.set()
        self.uploading = threading.Event()

    def uploader(self, config: SandboxArchivePolicy) -> _BucketUploader:
        return _KillingUploader(config, self)

    def began(self, phase: str, retry: RunningRetry | None = None) -> None:
        if self.kills[:1] == [phase]:
            self.kills.pop(0)
            self.images.client_killed = True
            raise _KilledError
        if phase == "checkpoint" and self.refuses_checkpoints:
            raise SandboxError("access denied")
        if phase == "checkpoint":
            self.uploading.set()
            until = time.monotonic() + 30
            while not self.goes_on.is_set() and not (retry and retry.abandoned):
                assert time.monotonic() < until
                time.sleep(0.01)
            if retry is not None:
                retry.require()


class _KillingUploader(_BucketUploader):
    bucket: _KillingBucket

    def upload(self, **kwargs: Any) -> Any:
        self.bucket.began(kwargs["phase"])
        return super().upload(**kwargs)

    def upload_checkpoint(self, **kwargs: Any) -> Any:
        self.bucket.began("checkpoint", self.retry)
        return super().upload_checkpoint(**kwargs)


class _Node:
    """One host over the life of several Sandbox Managers."""

    def __init__(self, tmp_path: Any) -> None:
        self.tmp_path = tmp_path
        self.docker: _Docker = _stopped_docker(_spec())
        self.images = _Images()
        self.bucket = _KillingBucket(self.images)
        self.policy = _POLICY

    def started(self) -> _Host:
        """A new manager that no archive policy has reached yet."""
        self.images.client_killed = False
        return _host(self.tmp_path, self.docker, self.bucket, image_docker=self.images)

    def manager(self) -> _Host:
        host = self.started()
        host.controller.apply(self.policy.as_dict())
        return host

    def restart(self) -> _Host:
        """A new manager, after its first reconciliations or up to its own kill."""
        host = self.manager()
        for _ in range(3):
            host.supervisor.reconcile()
            with contextlib.suppress(_KilledError):
                host.drain_recovery()
            if self.images.client_killed:
                break
        return host

    def stop_killed_during(self, *phases: str) -> None:
        self.bucket.kills = list(phases)
        with pytest.raises(_KilledError):
            _idle_stop_after_files(self.manager(), _spec())

    def stop_killed_before_its_final(self, moment: str) -> None:
        """A stop whose manager is killed before anything of its archive was built."""
        host = self.manager()
        _idle_after_files(host, _spec())
        if moment == "deferred":
            # The network guard stops every container first, and then archives them.
            host.supervisor.stop_if_idle("athr_source", generation=1, defer_archive=True)
            return
        # ``queued``: the worker is still uploading the finals of other groups.
        owner: Any = FinalArchiveWorker if moment == "queued" else self.docker
        with pytest.MonkeyPatch.context() as patch, pytest.raises(_KilledError):
            patch.setattr(owner, "hand_off" if moment == "queued" else "stop", _killed)
            host.supervisor.sweep(background=True)

    def state(self) -> str:
        assert self.docker.marker is not None
        return json.loads(self.docker.marker)["state"]

    def checkpoints(self) -> int:
        return len(self.bucket.keys("checkpoint"))


@pytest.mark.parametrize("moment", ["stopping", "queued", "deferred", "final", "checkpoint"])
def test_a_restarted_manager_takes_the_checkpoint_a_killed_one_owed(tmp_path, moment: str) -> None:
    node = _Node(tmp_path)
    if moment in ("final", "checkpoint"):
        node.stop_killed_during(moment)
    else:
        node.stop_killed_before_its_final(moment)
    assert node.docker.items[_spec().container_name].running is (moment == "stopping")
    assert node.state() == ("uploaded" if moment == "checkpoint" else "pending")
    assert node.checkpoints() == 0

    host = node.restart()

    assert (node.state(), node.checkpoints()) == ("uploaded", 1)
    assert len(node.bucket.keys("final")) == 1
    receipt = host.checkpoints.latest(_spec().sandbox_id)
    assert receipt is not None
    # What the control plane compares before it moves the chats to another host.
    assert receipt.start_seq == _START_SEQ
    assert [(member.thread_id, member.last_settled_job_id) for member in receipt.members] == [
        ("athr_peer", "ajob_peer"),
        ("athr_source", "ajob_source"),
    ]
    assert node.images.images == {}

    # It is owed once.
    node.restart()
    assert node.checkpoints() == 1


def test_a_checkpoint_whose_receipt_was_stored_is_not_taken_again(tmp_path, monkeypatch) -> None:
    node = _Node(tmp_path)
    with monkeypatch.context() as patch, pytest.raises(_KilledError):
        patch.setattr(SandboxCheckpointStore, "settle", _killed)
        _idle_stop_after_files(node.manager(), _spec())
    assert node.checkpoints() == 1

    node.restart()

    assert node.checkpoints() == 1


def test_an_owed_checkpoint_does_not_hold_up_the_managers_start(tmp_path) -> None:
    node = _Node(tmp_path)
    node.stop_killed_during("checkpoint")
    host = node.manager()
    node.bucket.goes_on.clear()
    starting = threading.Thread(target=host.supervisor.start, daemon=True)
    try:
        starting.start()
        assert node.bucket.uploading.wait(timeout=10)
        starting.join(timeout=10)
        assert not starting.is_alive()
        # Not even its own chats wait for it.
        host.supervisor.operation_opened("athr_source", start_seq=_START_SEQ + 1)
        assert node.docker.items[_spec().container_name].running
    finally:
        node.bucket.goes_on.set()
    host.close()
    assert node.checkpoints() == 0
    assert node.images.images == {}


def test_a_slow_build_after_the_restart_leaves_the_checkpoint_owed(tmp_path, monkeypatch) -> None:
    """The stop is tried again, maybe by a third manager, which needs the record too."""
    node = _Node(tmp_path)
    node.stop_killed_during("final")
    host = node.manager()

    def too_slow(*_args: Any, **_kwargs: Any) -> None:
        raise ArchiveBuildTooSlow("sandbox archive was not built in time")

    with monkeypatch.context() as patch:
        patch.setattr(SandboxArchiveService, "queue_final", too_slow)
        host.supervisor.reconcile()
        host.drain_recovery()
    assert node.state() == "pending"

    receipt = node.restart().checkpoints.latest(_spec().sandbox_id)

    assert receipt is not None
    assert (node.checkpoints(), receipt.start_seq) == (1, _START_SEQ)


def test_a_request_from_before_the_owed_checkpoint_cannot_start_the_group(tmp_path) -> None:
    """The checkpoint would not hold what that start changed, but would still cover the group."""
    node = _Node(tmp_path)
    node.stop_killed_during("checkpoint")
    host = node.restart()

    with pytest.raises(SessionLeaseLost):
        host.supervisor.operation_opened("athr_source", start_seq=_START_SEQ)
    host.supervisor.operation_opened("athr_source", start_seq=_START_SEQ + 1)


def test_no_checkpoint_is_owed_once_the_container_has_started_again(tmp_path) -> None:
    node = _Node(tmp_path)
    node.stop_killed_during("checkpoint")
    node.docker.start(_spec())

    node.restart()

    assert node.docker.items[_spec().container_name].running is False
    assert node.checkpoints() == 0


def test_nothing_is_owed_while_checkpoints_are_off(tmp_path) -> None:
    node = _Node(tmp_path)
    node.policy = replace(_POLICY, checkpoints_enabled=False)
    host = node.manager()
    _idle_stop_after_files(host, _spec())

    assert node.state() == "uploaded"
    assert host.checkpoints.owed(_spec(), node.docker.items[_spec().container_name]) is None
    node.restart()
    assert node.checkpoints() == 0


def test_a_checkpoint_that_failed_is_not_owed(tmp_path) -> None:
    node = _Node(tmp_path)
    node.bucket.refuses_checkpoints = True
    _idle_stop_after_files(node.manager(), _spec())
    assert (node.state(), node.checkpoints()) == ("uploaded", 0)

    node.bucket.refuses_checkpoints = False
    node.restart()

    assert node.checkpoints() == 0


def test_a_stop_found_too_large_after_the_restart_owes_no_checkpoint(tmp_path, monkeypatch) -> None:
    node = _Node(tmp_path)
    node.stop_killed_during("final")
    stopped = node.docker.items[_spec().container_name]

    def too_large(*_args: Any, **_kwargs: Any) -> int:
        raise ArchiveExportTooLarge("chat sandbox archive exceeds its byte limit")

    monkeypatch.setattr(node.docker, "export_archive", too_large)
    host = node.restart()

    assert (node.state(), node.checkpoints()) == ("skipped", 0)
    assert host.checkpoints.owed(_spec(), stopped) is None


def test_a_checkpoint_that_keeps_ending_managers_is_given_up(tmp_path, caplog) -> None:
    node = _Node(tmp_path)
    node.stop_killed_during(*["checkpoint"] * 4)

    for _ in range(4):
        host = node.restart()

    assert node.bucket.kills == ["checkpoint"]
    assert [
        record.error_type
        for record in caplog.records
        if getattr(record, "event", None) == "sandbox_checkpoint_failed"
    ] == ["ManagerKilled"]
    assert node.checkpoints() == 0
    assert node.images.images == {}
    # The chat goes on without one.
    host.supervisor.operation_opened("athr_source", start_seq=_START_SEQ + 1)


def test_a_restarted_manager_removes_the_image_of_a_killed_checkpoint(tmp_path) -> None:
    node = _Node(tmp_path)
    node.stop_killed_during("checkpoint")
    assert len(node.images.images) == 1

    node.started()

    assert node.images.images == {}

"""A retry of a stop's checkpoint, and whoever needs the sandbox while it waits or runs."""

from __future__ import annotations

import threading
import time
from collections import Counter
from dataclasses import replace
from types import SimpleNamespace
from typing import TYPE_CHECKING, Any, cast

import pytest
from tests.unit.test_manager_shutdown_archives import (
    _START_SEQ,
    _WAIT_S,
    _KilledError,
    _Machine,
    _Storage,
    _StorageUploader,
    _wait_until,
)
from tests.unit.test_sandbox_checkpoints import BASE, NEW, _FakeDocker, _Image
from tests.unit.test_shared_session_supervisor import _members, _TransportFactory

from cloud_agent_host.archive.checkpoint_retries import CHECKPOINT_RETRY_DELAYS_S
from cloud_agent_host.archive.sandbox_archive_presigned import S3ArchiveUnreachable
from cloud_agent_host.archive.sandbox_checkpoint_store import SandboxCheckpointStore
from cloud_agent_host.session_lifecycle import SessionInTransition
from cloud_agent_host.supervisor import checkpoint_retry_worker, shared_session_state

if TYPE_CHECKING:
    from collections.abc import Iterator
    from pathlib import Path

    from tests.unit.test_superseded_archive_lifecycle import _BucketUploader, _Host

    from cloud_agent_host.archive.running_retry import RunningRetry
    from cloud_agent_host.container.chat_sandbox import ChatSandboxSpec
    from cloud_agent_shared.sandbox_archive_settings import SandboxArchivePolicy

#: How long an owner may wait for a retry to give way, and the retry to end.
_AT_ONCE_S = 2.0


class _Steps(_FakeDocker):
    """A Docker daemon that stays at one step of a checkpoint until the step may end."""

    def __init__(self) -> None:
        super().__init__(_Image(list(BASE)), _Image([*BASE, NEW]))
        self.hold: str | None = None
        self.reached = threading.Event()
        self.goes_on = threading.Event()
        #: Whether the daemon goes on with a commit whose client was killed.
        self.finishes_commits = False
        self.unfinished: list[str] = []

    def _at(self, step: str) -> bool:
        if self.hold != step:
            return False
        self.reached.set()
        return True

    def run(self, argv: list[str], **kwargs: Any) -> Any:
        if argv[1:3] == ["container", "inspect"] and self._at("size"):
            assert self.goes_on.wait(timeout=_WAIT_S)
        answer = super().run(argv, **kwargs)
        if argv[1:3] == ["image", "inspect"] and "{{.Id}}" in argv:
            answer.returncode = 0 if argv[-1] in self.images or argv[-1] == "sha256:base" else 1
        return answer

    def popen(self, argv: list[str], **kwargs: Any) -> Any:
        if argv[1:3] == ["image", "save"] and self._at("export"):
            return _SilentSave()
        return super().popen(argv, **kwargs)

    def _commit(self, argv: list[str]) -> Any:
        self.commit_returncode = None if self._at("commit") else 0
        process = super()._commit(argv)
        # A real one waits; the clock of the capture is the machine's.
        waited = process.wait

        def wait(timeout: float) -> int:
            if self.commit_returncode is None:
                time.sleep(min(timeout, 0.05))
            return waited(timeout)

        def kill() -> None:
            self.commit_returncode = -9
            if self.finishes_commits:
                self.unfinished.append(argv[-1])

        return SimpleNamespace(stdout=None, wait=wait, poll=process.poll, kill=kill)

    def finish_commits(self) -> None:
        self.images.update(dict.fromkeys(self.unfinished, self.namespace))
        self.unfinished.clear()


class _SilentSave:
    """``docker image save`` that prints nothing until its client is killed."""

    def __init__(self) -> None:
        self.killed = threading.Event()
        self.stdout = self

    def read(self, _size: int = -1) -> bytes:
        assert self.killed.wait(timeout=_WAIT_S)
        return b""

    def close(self) -> None:
        self.killed.set()

    def kill(self) -> None:
        self.killed.set()

    def poll(self) -> int | None:
        return -9 if self.killed.is_set() else None

    def wait(self, timeout: float | None = None) -> int:
        assert self.killed.wait(timeout=timeout or _WAIT_S)
        return -9


class _Uploads(_Storage):
    """A bucket whose uploads a retry can leave, and which an outage can refuse."""

    def __init__(self, machine: _Machine) -> None:
        super().__init__(machine.containers)
        self.down = False

    def uploader(self, config: SandboxArchivePolicy) -> _BucketUploader:
        return _LeavableUploader(config, self)

    def began_checkpoint(self, retry: RunningRetry | None) -> None:
        if self.down:
            raise S3ArchiveUnreachable("the connection broke off")
        if retry is None:
            self.began("checkpoint")
            return
        self.uploading.set()
        until = time.monotonic() + _WAIT_S
        while not retry.abandoned and not self.open.is_set():
            assert time.monotonic() < until
            time.sleep(0.01)
        if self.containers.client_killed:
            raise _KilledError
        retry.require()


class _LeavableUploader(_StorageUploader):
    bucket: _Uploads

    def upload_checkpoint(self, **kwargs: Any) -> Any:
        self.bucket.began_checkpoint(self.retry)
        self.bucket.checkpoints[kwargs["sandbox_id"]] += 1
        return super(_StorageUploader, self).upload_checkpoint(**kwargs)


@pytest.fixture
def machine(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Iterator[_Machine]:
    monkeypatch.setattr(checkpoint_retry_worker, "CHECKPOINT_RETRY_POLL_S", 0.01)
    machine = _Machine(tmp_path)
    machine.images = _Steps()
    machine.storage = _Uploads(machine)
    machine.transports = _TransportFactory()
    yield machine
    machine.storage.open.set()
    machine.images.goes_on.set()


def _steps(machine: _Machine) -> _Steps:
    return cast("_Steps", machine.images)


def _uploads(machine: _Machine) -> _Uploads:
    return cast("_Uploads", machine.storage)


def _open_file(host: _Host, spec: ChatSandboxSpec) -> None:
    token, _ = host.supervisor.operation_opened(spec.thread_id, start_seq=_START_SEQ + 1)
    host.supervisor.operation_closed(spec.thread_id, token)


def _open_terminal(host: _Host, spec: ChatSandboxSpec) -> None:
    token, _ = host.supervisor.terminal_opened(spec.thread_id, start_seq=_START_SEQ + 1)
    host.supervisor.terminal_closed(spec.thread_id, token)


def _begin_turn(host: _Host, spec: ChatSandboxSpec) -> None:
    lease = host.supervisor.acquire(
        spec,
        thread_id=spec.thread_id,
        owner="attempt:1",
        activation_generation=1,
        has_settled_context=True,
        manifest=[replace(_members()[0], thread_id=spec.thread_id)],
        start_seq=_START_SEQ + 1,
    )
    host.supervisor.abandon(spec.thread_id, lease.token, lost=False)


def _assert_next_stop_stores_its_own(machine: _Machine, host: _Host, spec: Any) -> None:
    """The run after the retry has the only checkpoint, taken by its own stop."""
    before = machine.storage.checkpoints[spec.sandbox_id]
    host.now[0] += 61
    host.supervisor.sweep()
    assert machine.containers.running() == set()
    assert machine.storage.checkpoints[spec.sandbox_id] == before + 1
    receipt = host.checkpoints.latest(spec.sandbox_id)
    assert receipt is not None and receipt.start_seq == _START_SEQ + 1
    assert machine.owed(host, spec) is None
    host.now[0] += sum(CHECKPOINT_RETRY_DELAYS_S)
    host.supervisor._checkpoints.run_due()
    assert machine.storage.checkpoints[spec.sandbox_id] == before + 1
    assert machine.images.images == {}


def _retry_ended(host: _Host, spec: ChatSandboxSpec) -> bool:
    group = host.supervisor.state.groups[spec.sandbox_id]
    return group.life.checkpoint_retry is None


def _at_step(machine: _Machine, step: str, monkeypatch: pytest.MonkeyPatch) -> threading.Event:
    """Have the next retry stay at ``step``, and return what says that it is there."""
    if step == "upload":
        machine.storage.open.clear()
        machine.storage.uploading.clear()
        return machine.storage.uploading
    if step == "receipt":
        save = SandboxCheckpointStore.save
        steps = _steps(machine)

        def slow_save(store: SandboxCheckpointStore, receipt: Any) -> None:
            steps.reached.set()
            assert steps.goes_on.wait(timeout=_WAIT_S)
            save(store, receipt)

        monkeypatch.setattr(SandboxCheckpointStore, "save", slow_save)
    _steps(machine).hold = step
    return _steps(machine).reached


@pytest.mark.parametrize("use", [_open_file, _open_terminal, _begin_turn])
@pytest.mark.parametrize("step", ["size", "commit", "export", "upload", "receipt"])
def test_an_owner_never_waits_for_a_running_retry(
    machine, monkeypatch, step: str, use: Any
) -> None:
    (spec,) = machine.groups("chat")
    machine.owing_checkpoints(spec)
    there = _at_step(machine, step, monkeypatch)
    host = machine.started()
    assert there.wait(timeout=_WAIT_S)
    assert not _retry_ended(host, spec)

    began = time.monotonic()
    use(host, spec)
    waited = time.monotonic() - began

    assert waited < _AT_ONCE_S
    assert machine.containers.running() == {spec.container_name}
    # These two steps cannot be cut short. They end by themselves, and nobody waits for them.
    if step in ("size", "receipt"):
        assert not _retry_ended(host, spec)
        _steps(machine).goes_on.set()
    _wait_until(lambda: _retry_ended(host, spec))
    if step != "receipt":
        assert time.monotonic() - began < _AT_ONCE_S
        assert machine.storage.checkpoints == Counter()
        assert host.checkpoints.latest(spec.sandbox_id) is None
    assert machine.images.images == {}
    monkeypatch.undo()
    _steps(machine).hold = None
    machine.storage.open.set()
    _assert_next_stop_stores_its_own(machine, host, spec)
    host.close()


def test_an_owner_ends_a_retry_that_waits_for_the_hosts_capture_slot(machine) -> None:
    (first, second) = machine.groups("first", "second")
    machine.owing_checkpoints(first)
    host = machine.started()
    host.supervisor._checkpoints.quiesce()
    # Another chat's stop has the one slot.
    machine.storage.open.clear()
    machine.storage.uploading.clear()
    machine.queued_finals(host, second)
    assert machine.storage.uploading.wait(timeout=_WAIT_S)
    current = host.controller._current
    assert current is not None
    gate = current.service._capture_slots
    host.supervisor._checkpoints.start()
    _wait_until(lambda: len(gate._waiting) == 1)

    _open_file(host, first)
    _wait_until(lambda: _retry_ended(host, first))

    assert machine.containers.running() == {first.container_name}
    machine.storage.open.set()
    host.supervisor._finals.quiesce()
    host.supervisor._finals.start()
    _assert_next_stop_stores_its_own(machine, host, first)
    host.close()


def test_after_an_outage_every_chat_that_owes_a_checkpoint_can_be_used(machine) -> None:
    specs = machine.groups("one", "two", "three", "four")
    _uploads(machine).down = True
    host = machine.started()
    machine.used(host, *specs)
    host.now[0] += 61
    host.supervisor.sweep()
    assert all(machine.owed(host, spec) is not None for spec in specs)
    _uploads(machine).down = False
    machine.storage.open.clear()
    machine.storage.uploading.clear()
    host.now[0] += CHECKPOINT_RETRY_DELAYS_S[0]
    assert machine.storage.uploading.wait(timeout=_WAIT_S)

    listed = host.supervisor.list(background_recovery=True)
    assert not any(chat.group_busy or chat.lifecycle_pending for chat in listed)
    owners = [threading.Thread(target=_open_file, args=(host, spec)) for spec in specs[:3]]
    began = time.monotonic()
    for owner in owners:
        owner.start()
    for owner in owners:
        owner.join(timeout=_WAIT_S)

    assert time.monotonic() - began < _AT_ONCE_S
    assert machine.containers.running() == {spec.container_name for spec in specs[:3]}
    # The one whose owner stayed away gets its checkpoint.
    machine.storage.open.set()
    _wait_until(lambda: machine.owed(host, specs[3]) is None)
    assert machine.storage.checkpoints == Counter([specs[3].sandbox_id])
    receipt = host.checkpoints.latest(specs[3].sandbox_id)
    assert receipt is not None and receipt.start_seq == _START_SEQ
    host.close()


def test_a_restarted_manager_keeps_no_chat_behind_the_archives_of_others(machine) -> None:
    """A chat that owes only its checkpoint is not queued behind stops whose archive is missing."""
    archiving, owing = machine.groups("archiving", "owing")
    machine.owing_checkpoints(owing)
    # A manager killed during the checkpoint had not removed the network yet either.
    stopped = machine.containers.items[owing.container_name]
    machine.containers.items[owing.container_name] = replace(stopped, networks=("agent-net",))
    host = machine.manager()
    machine.used(host, archiving)
    host.supervisor.stop_if_idle(archiving.thread_id, generation=1, defer_archive=True)
    machine.storage.open.clear()
    machine.storage.uploading.clear()

    host = machine.started()
    assert machine.storage.uploading.wait(timeout=_WAIT_S)
    began = time.monotonic()
    _open_file(host, owing)
    assert time.monotonic() - began < _AT_ONCE_S

    machine.storage.open.set()
    _wait_until(lambda: machine.storage.checkpoints == Counter([archiving.sandbox_id]))
    host.close()


def test_after_its_archive_a_restarted_managers_recovery_lets_go_of_the_chat(machine) -> None:
    (spec,) = machine.groups("chat")
    host = machine.manager()
    machine.used(host, spec)
    host.supervisor.stop_if_idle(spec.thread_id, generation=1, defer_archive=True)
    _steps(machine).hold = "commit"

    host = machine.started()
    assert _steps(machine).reached.wait(timeout=_WAIT_S)
    assert machine.state(spec) == "uploaded"
    began = time.monotonic()
    _open_file(host, spec)

    assert time.monotonic() - began < _AT_ONCE_S
    _wait_until(lambda: _retry_ended(host, spec))
    _steps(machine).hold = None
    _assert_next_stop_stores_its_own(machine, host, spec)
    host.close()


def test_after_a_failed_archive_is_stored_its_recovery_lets_go_of_the_chat(machine) -> None:
    (spec,) = machine.groups("chat")
    host = machine.started()
    machine.used(host, spec)
    machine.storage.refuses_finals = True
    host.now[0] += 61
    host.supervisor.sweep()
    assert machine.state(spec) == "pending"
    machine.storage.refuses_finals = False
    _steps(machine).hold = "commit"

    host.supervisor.list(background_recovery=True)
    assert _steps(machine).reached.wait(timeout=_WAIT_S)
    assert machine.state(spec) == "uploaded"
    began = time.monotonic()
    _open_file(host, spec)

    assert time.monotonic() - began < _AT_ONCE_S
    _wait_until(lambda: _retry_ended(host, spec))
    _steps(machine).hold = None
    _assert_next_stop_stores_its_own(machine, host, spec)
    host.close()


@pytest.mark.parametrize("killed", ["before its start", "after its start"])
def test_a_manager_killed_during_an_abandoned_retry_leaves_no_wrong_checkpoint(
    machine, monkeypatch, killed: str
) -> None:
    (spec,) = machine.groups("chat")
    machine.owing_checkpoints(spec)
    _steps(machine).hold = "size"
    host = machine.started()
    assert _steps(machine).reached.wait(timeout=_WAIT_S)
    start = machine.containers.start

    def start_and_die(*args: Any, before_stopped_start: Any = None, **kwargs: Any) -> Any:
        def before(current: Any) -> None:
            before_stopped_start(current)
            if killed == "before its start":
                machine.containers.client_killed = True
                raise _KilledError

        start(*args, before_stopped_start=before, **kwargs)
        machine.containers.client_killed = True
        raise _KilledError

    with monkeypatch.context() as patch, pytest.raises(_KilledError):
        patch.setattr(machine.containers, "start", start_and_die)
        host.supervisor.operation_opened(spec.thread_id, start_seq=_START_SEQ + 1)
    # The dead manager's thread does nothing more.
    monkeypatch.setattr(SandboxCheckpointStore, "not_begun", lambda *_args: None)
    _steps(machine).goes_on.set()
    _wait_until(lambda: _retry_ended(host, spec))
    host.supervisor._checkpoints.quiesce()
    monkeypatch.undo()
    _steps(machine).hold = None
    assert machine.storage.checkpoints == Counter()

    host = machine.manager()
    for _ in range(3):
        host.supervisor.reconcile()
        host.drain_recovery()

    receipt = host.checkpoints.latest(spec.sandbox_id)
    if killed == "before its start":
        # Nothing has run since the stop, so the checkpoint of that stop is right.
        assert receipt is not None and receipt.start_seq == _START_SEQ
    else:
        assert receipt is None or receipt.start_seq != _START_SEQ
    _open_file(host, spec)
    _assert_next_stop_stores_its_own(machine, host, spec)
    host.close()


def test_a_commit_that_docker_finishes_after_its_retry_leaves_no_image(machine) -> None:
    """Docker does not end every commit whose client is gone."""
    (spec,) = machine.groups("chat")
    machine.owing_checkpoints(spec)
    steps = _steps(machine)
    steps.hold, steps.finishes_commits = "commit", True
    host = machine.started()
    assert steps.reached.wait(timeout=_WAIT_S)
    _open_file(host, spec)
    _wait_until(lambda: _retry_ended(host, spec))
    steps.hold = None
    steps.finish_commits()
    assert len(machine.images.images) == 1

    _assert_next_stop_stores_its_own(machine, host, spec)
    host.close()


def test_a_deletion_waits_until_a_retry_has_let_go_of_the_container(machine, monkeypatch) -> None:
    (spec,) = machine.groups("chat")
    machine.owing_checkpoints(spec)
    steps = _steps(machine)
    steps.hold = "size"
    host = machine.started()
    assert steps.reached.wait(timeout=_WAIT_S)
    wanted = {
        "request_id": "areq_1",
        "generation": 1,
        "container_id": machine.containers.items[spec.container_name].container_id,
    }

    with monkeypatch.context() as patch, pytest.raises(SessionInTransition):
        patch.setattr(shared_session_state, "CHECKPOINT_RETRY_END_S", 0.05)
        host.supervisor.begin_archive(spec.thread_id, **wanted)
    steps.goes_on.set()
    archived, _ = host.supervisor.begin_archive(spec.thread_id, **wanted)

    assert archived == spec
    assert _retry_ended(host, spec)
    # The request can still be taken back, so the checkpoint stays owed, as if it was not begun.
    owed = machine.owed(host, spec)
    assert owed is not None and owed.recoveries == 0
    steps.hold = None
    host.supervisor.abort_archive(
        spec, request_id="areq_1", container_id=str(wanted["container_id"])
    )
    host.now[0] += CHECKPOINT_RETRY_DELAYS_S[0]
    _wait_until(lambda: machine.storage.checkpoints == Counter([spec.sandbox_id]))
    host.close()


def test_a_manager_that_ends_does_not_wait_for_a_retrys_upload(machine) -> None:
    (spec,) = machine.groups("chat")
    machine.owing_checkpoints(spec)
    machine.storage.open.clear()
    machine.storage.uploading.clear()
    host = machine.started()
    assert machine.storage.uploading.wait(timeout=_WAIT_S)

    began = time.monotonic()
    host.controller.leave_checkpoints()
    host.supervisor.stop_running_for_shutdown()
    host.supervisor.quiesce()

    assert time.monotonic() - began < _AT_ONCE_S
    owed = machine.owed(host, spec)
    assert owed is not None and owed.recoveries == 0
    machine.storage.open.set()
    host = machine.started()
    _wait_until(lambda: machine.owed(host, spec) is None)
    machine.assert_everything_is_stored(host, spec)
    host.close()


def test_a_second_stop_leaves_a_delayed_checkpoint_its_time_and_its_tries(machine) -> None:
    """The stop of a stopped chat neither takes the checkpoint itself nor uses up a try of it."""
    (spec,) = machine.groups("chat")
    _uploads(machine).down = True
    host = machine.manager()
    machine.used(host, spec)
    host.now[0] += 61
    host.supervisor.sweep()
    owed = machine.owed(host, spec)
    commits = len(machine.images.commands)

    host.supervisor.stop_if_idle(spec.thread_id, generation=1)
    host.supervisor._checkpoints.run_due()

    assert len(machine.images.commands) == commits
    assert machine.owed(host, spec) == owed and owed.recoveries == 0
    _uploads(machine).down = False
    host.now[0] += CHECKPOINT_RETRY_DELAYS_S[0]
    host.supervisor._checkpoints.run_due()
    machine.assert_everything_is_stored(host, spec)


def test_a_try_that_could_not_be_recorded_is_made_later(machine, monkeypatch) -> None:
    (spec,) = machine.groups("chat")
    machine.owing_checkpoints(spec)
    host = machine.manager()
    host.supervisor.reconcile()
    with monkeypatch.context() as patch:
        patch.setattr(SandboxCheckpointStore, "owe", lambda *_args, **_kwargs: False)
        host.supervisor._checkpoints.run_due()
    assert machine.storage.checkpoints == Counter()
    owed = machine.owed(host, spec)
    assert owed is not None and owed.recoveries == 0

    host.now[0] += CHECKPOINT_RETRY_DELAYS_S[0]
    host.supervisor._checkpoints.run_due()

    machine.assert_everything_is_stored(host, spec)

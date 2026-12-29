"""A retry of a stop's checkpoint, and whoever needs the sandbox while it waits or runs."""

from __future__ import annotations

import subprocess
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

from cloud_agent_host.archive.checkpoint_retries import (
    CHECKPOINT_RETRY_DELAYS_S,
    MAX_FAILED_BEGINNINGS,
)
from cloud_agent_host.archive.sandbox_archive_presigned import S3ArchiveUnreachable
from cloud_agent_host.archive.sandbox_capture_gate import CaptureGate
from cloud_agent_host.archive.sandbox_checkpoint_store import SandboxCheckpointStore
from cloud_agent_host.container.sandbox import SandboxError
from cloud_agent_host.session_lifecycle import SessionInTransition
from cloud_agent_host.supervisor import checkpoint_retry_worker, shared_session_state

if TYPE_CHECKING:
    from collections.abc import Iterator
    from pathlib import Path

    from tests.unit.test_superseded_archive_lifecycle import _BucketUploader, _Host

    from cloud_agent_host.archive.running_retry import RunningRetry
    from cloud_agent_host.container.chat_sandbox import ChatSandboxSpec
    from cloud_agent_shared.sandbox_archive_settings import SandboxArchivePolicy

_FAILED = "sandbox_checkpoint_failed"
#: How long an owner may wait for a retry to give way, and the retry to end. A loaded machine takes
#: seconds for it, and a retry that nobody ends takes ``_WAIT_S``.
_AT_ONCE_S = 20.0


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
        answer = super().run(argv, **kwargs)
        if argv[1:3] == ["image", "inspect"] and "{{.Id}}" in argv:
            answer.returncode = 0 if argv[-1] in self.images or argv[-1] == "sha256:base" else 1
        return answer

    def popen(self, argv: list[str], **kwargs: Any) -> Any:
        if argv[1:3] == ["image", "save"] and self._at("export"):
            return _SilentCommand()
        if argv[1:3] == ["container", "inspect"] and self._at("size"):
            return _SilentCommand()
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


class _SilentCommand:
    """A Docker command that prints nothing until its client is killed."""

    def __init__(self) -> None:
        self.killed = threading.Event()
        self.stdout = self

    def read(self, _size: int = -1) -> bytes:
        assert self.killed.wait(timeout=_WAIT_S)
        return b""

    def communicate(self, timeout: float) -> tuple[bytes, None]:
        if not self.killed.wait(timeout=timeout):
            raise subprocess.TimeoutExpired("docker", timeout)
        return b"", None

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
    # So that whoever waits for a retry to end by itself waits far longer than ``_AT_ONCE_S``.
    monkeypatch.setattr(shared_session_state, "CHECKPOINT_RETRY_END_S", _WAIT_S)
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
    # This step cannot be cut short. It ends by itself, and nobody waits for it.
    if step == "receipt":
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


def _stop_in_turn(host: _Host, spec: ChatSandboxSpec) -> None:
    """Stop a chat as the control plane asks for it."""
    host.supervisor.stop_in_turn(
        spec.thread_id,
        generation=1,
        activation_generation=0,
        reason="orphaned_attempt",
        member_activation_generations={spec.thread_id: 0},
    )


def _sweep(host: _Host, _spec: ChatSandboxSpec) -> None:
    host.now[0] += 61
    host.supervisor.sweep(background=True)


def _stop_directly(host: _Host, spec: ChatSandboxSpec) -> None:
    """A stop that uploads its archive itself, as a restarted manager's recovery does."""
    host.supervisor.stop_if_idle(spec.thread_id, generation=1)


@pytest.mark.parametrize("stop", [_stop_in_turn, _sweep, _stop_directly])
@pytest.mark.parametrize("step", ["size", "commit", "export", "upload"])
def test_another_chats_stop_never_waits_for_a_running_retry(
    machine, monkeypatch, step: str, stop: Any
) -> None:
    owing, other = machine.groups("owing", "other")
    machine.owing_checkpoints(owing)
    there = _at_step(machine, step, monkeypatch)
    host = machine.started()
    assert there.wait(timeout=_WAIT_S)
    machine.used(host, other)
    _steps(machine).hold = None
    host.supervisor._checkpoints._closed.set()  # What comes after this retry is not looked at.

    began = time.monotonic()
    stopping = threading.Thread(target=stop, args=(host, other))
    stopping.start()
    _wait_until(lambda: _retry_ended(host, owing))
    machine.storage.open.set()
    stopping.join(timeout=_WAIT_S)
    _wait_until(lambda: not host.supervisor._finals.busy())
    assert machine.state(other) == "uploaded"
    _open_file(host, other)

    assert time.monotonic() - began < _AT_ONCE_S
    owed = machine.owed(host, owing)
    assert owed is not None and owed.recoveries == 0
    host.supervisor._checkpoints.start()
    host.now[0] += CHECKPOINT_RETRY_DELAYS_S[0]
    _wait_until(lambda: machine.owed(host, owing) is None)
    receipt = host.checkpoints.latest(owing.sandbox_id)
    assert receipt is not None and receipt.start_seq == _START_SEQ
    host.close()


def test_a_stop_that_comes_for_its_turn_ends_a_retry_before_its_container_stops(
    machine, monkeypatch
) -> None:
    owing, other = machine.groups("owing", "other")
    machine.owing_checkpoints(owing)
    there = _at_step(machine, "upload", monkeypatch)
    host = machine.started()
    assert there.wait(timeout=_WAIT_S)
    machine.used(host, other)
    stop, ended = machine.containers.stop, []

    def slow_stop(*args: Any, **kwargs: Any) -> Any:
        _wait_until(lambda: _retry_ended(host, owing))
        ended.append(machine.containers.running())
        # None begins again while the container stops.
        host.supervisor._checkpoints.run_due()
        return stop(*args, **kwargs)

    monkeypatch.setattr(machine.containers, "stop", slow_stop)
    host.now[0] += CHECKPOINT_RETRY_DELAYS_S[0]
    began = time.monotonic()
    _stop_in_turn(host, other)

    assert time.monotonic() - began < _AT_ONCE_S
    assert ended == [{other.container_name}]
    machine.storage.open.set()
    host.close()


def test_a_retry_begins_only_after_the_finals_that_are_queued(machine) -> None:
    owing, first, second = machine.groups("owing", "first", "second")
    machine.owing_checkpoints(owing)
    host = machine.manager()
    host.supervisor.reconcile()
    machine.storage.open.clear()
    machine.storage.uploading.clear()
    machine.queued_finals(host, first, second)
    assert machine.storage.uploading.wait(timeout=_WAIT_S)
    commands = len(machine.images.commands)

    host.supervisor._checkpoints.run_due()

    assert len(machine.images.commands) == commands
    assert host.supervisor._finals.busy()
    owed = machine.owed(host, owing)
    assert owed is not None and owed.recoveries == 0
    machine.storage.open.set()
    _wait_until(lambda: not host.supervisor._finals.busy())
    # Not even its time had to pass again.
    host.supervisor._checkpoints.run_due()
    assert machine.owed(host, owing) is None
    assert set(machine.storage.checkpoints) == {spec.sandbox_id for spec in (owing, first, second)}


def test_each_checkpoint_taken_counts_as_a_success_of_the_loop(machine) -> None:
    """One can take 12 minutes, so several in one pass can outlast any limit on the loop."""
    first, second, used = machine.groups("first", "second", "used")
    machine.owing_checkpoints(first, second, used)
    host = machine.manager()
    host.supervisor.reconcile()
    _open_file(host, used)
    taken: list[int] = []
    this_pass = SimpleNamespace(
        succeeded=lambda: taken.append(sum(machine.storage.checkpoints.values()))
    )

    host.supervisor._checkpoints.run_due(this_pass)
    host.supervisor._checkpoints.run_due(this_pass)

    assert taken == [1, 2], "not the one whose sandbox runs"


def test_a_retry_that_gives_way_again_and_again_waits_longer_each_time(
    machine, monkeypatch
) -> None:
    """Each try commits and exports the sandbox again, however busy the host is."""
    (spec,) = machine.groups("chat")
    machine.owing_checkpoints(spec)
    host = machine.manager()
    host.supervisor.reconcile()
    current = host.controller._current
    assert current is not None

    def gives_way(*_args: Any, retry: Any, **_kwargs: Any) -> None:
        retry.abandon()
        raise SandboxError("the capture was abandoned")

    waits = []
    with monkeypatch.context() as patch:
        patch.setattr(current.service, "capture_checkpoint", gives_way)
        for _ in range(8):
            host.supervisor._checkpoints.run_due()
            waits.append(0)
            while not host.controller.checkpoints_due():
                host.now[0] += 60
                waits[-1] += 60

    assert waits == [60, 120, 240, 480, 960, 1920, 3600, 3600]
    owed = machine.owed(host, spec)
    assert owed is not None and owed.recoveries == 0
    host.supervisor._checkpoints.run_due()
    machine.assert_everything_is_stored(host, spec)


@pytest.mark.parametrize("room", ["for both", "for one"])
def test_a_restore_ends_a_retry_only_when_the_state_disk_has_no_room_for_both(
    machine, monkeypatch, room: str
) -> None:
    """Both spool in the host's state. The disk of the temporary files says nothing of it."""
    (spec,) = machine.groups("chat")
    machine.owing_checkpoints(spec)
    host = machine.manager()
    host.supervisor.reconcile()
    current = host.controller._current
    assert current is not None
    spool = host.controller._checkpoint_capture.spool_dir()
    needed = 2 * machine.policy.max_archive_bytes + 10
    free = needed if room == "for both" else needed - 1
    gate = CaptureGate(
        1,
        spool_budget_bytes=1 << 40,
        disk=lambda directory: (1, free) if directory == spool else (2, 1 << 40),
    )
    monkeypatch.setattr(current.service, "_capture_slots", gate)
    there = _at_step(machine, "upload", monkeypatch)
    retry = threading.Thread(target=host.supervisor._checkpoints.run_due)
    retry.start()
    assert there.wait(timeout=_WAIT_S)

    slot = gate.acquire(timeout=_WAIT_S, urgent=True, spool_bytes=10, spool_dir=spool)

    assert slot is not None and slot.beside is (room == "for both")
    machine.storage.open.set()
    retry.join(timeout=_WAIT_S)
    assert (machine.owed(host, spec) is None) is (room == "for both")
    gate.release(slot)
    host.close()


def test_a_try_that_found_the_hosts_slot_taken_is_not_counted(machine) -> None:
    """Captures that no archive worker runs take the slot too, such as a snapshot's build."""
    (spec,) = machine.groups("chat")
    machine.owing_checkpoints(spec)
    host = machine.manager()
    host.supervisor.reconcile()
    current = host.controller._current
    assert current is not None
    gate = current.service._capture_slots
    slot = gate.acquire(timeout=0)
    for _ in range(4):
        host.supervisor._checkpoints.run_due()
        host.now[0] += CHECKPOINT_RETRY_DELAYS_S[0]
    owed = machine.owed(host, spec)
    assert owed is not None and owed.recoveries == 0
    assert machine.storage.checkpoints == Counter()

    gate.release(slot)
    host.supervisor._checkpoints.run_due()
    machine.assert_everything_is_stored(host, spec)


@pytest.mark.parametrize("fault", ["container", "marker", "slot", "record"])
def test_a_checkpoint_that_can_never_be_begun_is_given_up(
    machine, monkeypatch, caplog, fault: str
) -> None:
    (spec,) = machine.groups("chat")
    machine.owing_checkpoints(spec)
    host = machine.manager()
    host.supervisor.reconcile()
    tries: list[str] = []

    def fail(*_args: Any, **_kwargs: Any) -> Any:
        tries.append(fault)
        if fault == "container":
            return None
        if fault == "record":
            return False
        raise SandboxError("it cannot be read")

    owner, name = {
        "container": (machine.containers, "inspect"),
        "marker": (host.controller, "_existing_final_marker"),
        "slot": (host.controller, "_slot_for_policy_locked"),
        "record": (SandboxCheckpointStore, "owe"),
    }[fault]
    with monkeypatch.context() as patch:
        patch.setattr(owner, name, fail)
        for _ in range(3 * MAX_FAILED_BEGINNINGS):
            host.supervisor._checkpoints.run_due()
            host.now[0] += max(CHECKPOINT_RETRY_DELAYS_S)

    assert len(tries) == MAX_FAILED_BEGINNINGS
    failed = [row for row in caplog.records if getattr(row, "event", "") == _FAILED]
    assert len(failed) == 1
    assert machine.owed(host, spec) is None
    assert machine.storage.checkpoints == Counter()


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

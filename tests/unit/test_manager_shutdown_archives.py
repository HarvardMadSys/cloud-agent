"""The end of a Sandbox Manager that has archives and checkpoints queued, and the manager after it."""

from __future__ import annotations

import asyncio
import re
import socket
import threading
import time
from collections import Counter
from concurrent.futures import ThreadPoolExecutor
from contextlib import contextmanager
from dataclasses import replace
from pathlib import Path
from types import SimpleNamespace
from typing import TYPE_CHECKING, Any

import httpx
import pytest
import uvicorn
import yaml
from tests.support.sandbox_manager_stand_ins import QuestionlessTurn, RunningTerminalProcess
from tests.unit.test_sandbox_checkpoints import BASE, NEW, _FakeDocker, _Image
from tests.unit.test_shared_session_supervisor import _launch, _members
from tests.unit.test_superseded_archive_lifecycle import (
    _POLICY,
    _TOKEN,
    _Bucket,
    _BucketUploader,
    _Docker,
    _Host,
    _host,
    _spec,
)

from cloud_agent_host import sandbox_manager
from cloud_agent_host.archive import sandbox_checkpoint_store
from cloud_agent_host.archive.sandbox_archive_runtime import (
    SandboxArchiveController,
    _FinalArchiveMarker,
)
from cloud_agent_host.cli_events.harness_event import HarnessEvent
from cloud_agent_host.container.sandbox import SandboxError
from cloud_agent_host.manager_api import terminal_manager
from cloud_agent_host.resident.resident_transport import ResidentTransport

if TYPE_CHECKING:
    from collections.abc import Callable, Iterator

    from cloud_agent_host.container.chat_sandbox import ChatSandboxSpec
    from cloud_agent_shared.sandbox_archive_settings import SandboxArchivePolicy

_START_SEQ = 7
#: Only a guard against a hang: what a test waits for comes far sooner.
_WAIT_S = 60.0


class _KilledError(BaseException):
    """The process has ended: it runs nothing after this."""


class _Containers(_Docker):
    """Several groups' containers, each with a final marker of its own."""

    def __init__(self) -> None:
        super().__init__()
        self.final_markers: dict[str, bytes] = {}
        #: Set, the manager that asks is dead: nothing it does reaches Docker.
        self.client_killed = False
        #: Kill the manager when Docker has stopped this many more containers.
        self.kill_after_stops: int | None = None
        #: How many of the next stops Docker refuses, of any container and of each.
        self.refused_stops = 0
        self.refuses: Counter[str] = Counter()
        #: How many of the next inspections of each container Docker does not answer.
        self.silent: Counter[str] = Counter()
        self.stopping: threading.Barrier | None = None

    def _asked(self) -> None:
        if self.client_killed:
            raise _KilledError

    def inspect(self, container_name: str) -> Any:
        self._asked()
        if self.silent[container_name]:
            self.silent[container_name] -= 1
            raise SandboxError("docker inspect failed")
        return super().inspect(container_name)

    def read_running_final_archive_marker(self, spec: ChatSandboxSpec, **_kwargs: Any):
        self._asked()
        return self.final_markers.get(spec.container_name)

    read_stopped_final_archive_marker_optional = read_running_final_archive_marker

    def read_final_archive_marker(self, spec: ChatSandboxSpec, **_kwargs: Any) -> bytes:
        self._asked()
        return self.final_markers[spec.container_name]

    def write_final_archive_marker(self, spec: ChatSandboxSpec, payload: bytes, **_kwargs: Any):
        self._asked()
        self.final_markers[spec.container_name] = payload

    write_stopped_final_archive_marker = write_final_archive_marker

    def clear_final_archive_marker(self, spec: ChatSandboxSpec, **_kwargs: Any) -> None:
        self._asked()
        self.final_markers.pop(spec.container_name, None)

    def stop(self, spec: ChatSandboxSpec, **kwargs: Any) -> Any:
        self._asked()
        if self.items[spec.container_name].running:
            if self.refused_stops:
                self.refused_stops -= 1
                raise SandboxError("docker stop failed")
            if self.refuses[spec.container_name]:
                self.refuses[spec.container_name] -= 1
                raise SandboxError("docker stop failed")
            if self.kill_after_stops == 0:
                self.client_killed = True
                raise _KilledError
            if self.stopping is not None:
                self.stopping.wait(timeout=_WAIT_S)
            if self.kill_after_stops is not None:
                self.kill_after_stops -= 1
        return super().stop(spec, **kwargs)

    def running(self) -> set[str]:
        return {item.name for item in self.items.values() if item.running}


class _Storage(_Bucket):
    """A bucket whose uploads wait while it is closed, and which counts them by sandbox."""

    def __init__(self, containers: _Containers) -> None:
        super().__init__()
        self.containers = containers
        self.open = threading.Event()
        self.open.set()
        self.uploading = threading.Event()
        self.finals: Counter[str] = Counter()
        self.checkpoints: Counter[str] = Counter()
        #: Kill the manager at its next upload of this phase.
        self.kill_at: str | None = None
        self.refuses_finals = False
        #: What still ran when each upload began.
        self.running_meanwhile: list[set[str]] = []

    def uploader(self, config: SandboxArchivePolicy) -> _BucketUploader:
        return _StorageUploader(config, self)

    def began(self, phase: str) -> None:
        if self.containers.client_killed or self.kill_at == phase:
            self.containers.client_killed = True
            raise _KilledError
        self.running_meanwhile.append(self.containers.running())
        self.uploading.set()
        assert self.open.wait(timeout=_WAIT_S)


class _StorageUploader(_BucketUploader):
    bucket: _Storage

    def upload(self, **kwargs: Any) -> Any:
        self.bucket.began("final")
        self.bucket.finals[kwargs["sandbox_id"]] += 1
        if self.bucket.refuses_finals:
            raise SandboxError("access denied")
        return super().upload(**kwargs)

    def upload_checkpoint(self, **kwargs: Any) -> Any:
        self.bucket.began("checkpoint")
        self.bucket.checkpoints[kwargs["sandbox_id"]] += 1
        return super().upload_checkpoint(**kwargs)


def _group(name: str) -> ChatSandboxSpec:
    return replace(_spec(), thread_id=f"athr_{name}", sandbox_id=f"asbx_{name}")


def _container_id(spec: ChatSandboxSpec) -> str:
    return f"container-{spec.sandbox_id}"


class _Machine:
    """One host, over the life of several Sandbox Managers."""

    def __init__(self, tmp_path: Path) -> None:
        self.tmp_path = tmp_path
        self.containers = _Containers()
        self.images = _FakeDocker(_Image(list(BASE)), _Image([*BASE, NEW]))
        self.storage = _Storage(self.containers)
        self.policy = _POLICY
        #: What opens the members' CLIs, for a test that runs a turn.
        self.transports: Any = None

    def groups(self, *names: str) -> list[ChatSandboxSpec]:
        """Groups of one chat each, created earlier and cleanly stopped."""
        specs = [_group(name) for name in names]
        for spec in specs:
            self.containers.items[spec.container_name] = replace(
                self.containers._inspection(spec, running=False),
                networks=(),
                container_id=_container_id(spec),
            )
        return specs

    def manager(self) -> _Host:
        self.containers.client_killed = False
        self.containers.kill_after_stops = None
        self.storage.kill_at = None
        host = _host(
            self.tmp_path,
            self.containers,
            self.storage,
            image_docker=self.images,
            transport_factory=self.transports,
        )
        host.controller.apply(self.policy.as_dict())
        return host

    def started(self) -> _Host:
        """A new manager once it serves requests; its recoveries may still run."""
        host = self.manager()
        host.app.state.context.supervisor_start()
        return host

    def taken_over(self) -> _Host:
        """A new manager that has finished what the ones before it left."""
        host = self.manager()
        # Its thread makes no passes beside the one made here. It could be taking a checkpoint that
        # this one passes over, or have put one back for a minute because it gave way.
        host.supervisor._checkpoints._run = lambda: None
        host.app.state.context.supervisor_start()
        host.drain_recovery()
        return host

    def used(self, host: _Host, *specs: ChatSandboxSpec) -> None:
        """Start each group for a request that has ended, which leaves it running and idle."""
        for spec in specs:
            member = replace(_members()[0], thread_id=spec.thread_id)
            host.supervisor.register_manifest(
                spec, [member], expected_container_id=_container_id(spec)
            )
            token, _ = host.supervisor.operation_opened(spec.thread_id, start_seq=_START_SEQ)
            host.supervisor.operation_closed(spec.thread_id, token)

    def owing_checkpoints(self, *specs: ChatSandboxSpec) -> None:
        """Stop each group under a manager killed between its final archive and its checkpoint."""
        host = self.manager()
        with pytest.MonkeyPatch.context() as patch:
            patch.setattr(SandboxArchiveController, "_capture_checkpoint", lambda *_args: None)
            self.used(host, *specs)
            host.now[0] += 61
            host.supervisor.sweep()
        assert all(self.owed(host, spec) is not None for spec in specs)

    def queued_finals(self, host: _Host, *specs: ChatSandboxSpec) -> None:
        """Let the idle sweep stop each group and queue its final archive."""
        self.used(host, *specs)
        host.now[0] += 61
        host.supervisor.sweep(background=True)

    def owed(self, host: _Host, spec: ChatSandboxSpec) -> Any:
        return host.checkpoints.owed(spec, self.containers.items[spec.container_name])

    def state(self, spec: ChatSandboxSpec) -> str:
        return _FinalArchiveMarker.decode(self.containers.final_markers[spec.container_name]).state

    def assert_everything_is_stored(self, host: _Host, *specs: ChatSandboxSpec) -> None:
        """Each group's last stop has its archive and one checkpoint, which covers its chat."""
        assert {spec.sandbox_id: self.state(spec) for spec in specs} == {
            spec.sandbox_id: "uploaded" for spec in specs
        }
        assert self.storage.checkpoints == Counter(spec.sandbox_id for spec in specs)
        for spec in specs:
            receipt = host.checkpoints.latest(spec.sandbox_id)
            assert receipt is not None
            assert (receipt.container_id, receipt.start_seq) == (_container_id(spec), _START_SEQ)
            assert [(chat.thread_id, chat.last_settled_job_id) for chat in receipt.members] == [
                (spec.thread_id, "ajob_source")
            ]
            assert self.owed(host, spec) is None
            # The chat can go on.
            token, _ = host.supervisor.operation_opened(spec.thread_id, start_seq=_START_SEQ + 1)
            host.supervisor.operation_closed(spec.thread_id, token)


@pytest.fixture
def machine(tmp_path: Path) -> Iterator[_Machine]:
    machine = _Machine(tmp_path)
    yield machine
    # Nothing may stay behind a closed bucket.
    machine.storage.open.set()


def _shut_down(host: _Host, *, terminals_started: bool = False) -> None:
    """End the manager as its app's lifespan does."""
    asyncio.run(
        sandbox_manager._shut_down(
            host.app.state.context,
            archive_started=True,
            terminals_started=terminals_started,
            resource_collector=None,
        )
    )


@contextmanager
def _shutting_down(host: _Host) -> Iterator[threading.Thread]:
    """Run the manager's end on a thread, and wait for it after the block."""
    errors: list[BaseException] = []

    def end() -> None:
        try:
            _shut_down(host)
        except BaseException as exc:
            errors.append(exc)

    ending = threading.Thread(target=end, daemon=True)
    ending.start()
    yield ending
    ending.join(timeout=_WAIT_S)
    assert not ending.is_alive()
    assert errors == []


def _refuse_marker(*_args: Any) -> None:
    raise SandboxError("the marker could not be cleared")


def _used_without_accepting_its_start(
    machine: _Machine, host: _Host, spec: ChatSandboxSpec, monkeypatch: pytest.MonkeyPatch
) -> None:
    """The container runs, and the marker its start wrote could not be cleared."""
    with monkeypatch.context() as patch:
        patch.setattr(host.controller, "complete_start", _refuse_marker)
        with pytest.raises(SandboxError, match="marker"):
            machine.used(host, spec)


def _wait_until(condition: Any) -> None:
    pause = threading.Event()
    for _ in range(int(_WAIT_S / 0.005)):
        if condition():
            return
        pause.wait(0.005)
    raise AssertionError("it did not happen in time")


def test_a_shutdown_stops_every_running_group_before_it_waits_for_an_upload(machine) -> None:
    """The time a shutdown has can end during any upload. A group still running then loses its own."""
    expired = machine.groups("expired-1", "expired-2")
    running = machine.groups("running-1", "running-2", "running-3")
    host = machine.started()
    machine.storage.open.clear()
    machine.queued_finals(host, *expired)
    machine.used(host, *running)
    assert machine.storage.uploading.wait(timeout=_WAIT_S)

    with _shutting_down(host) as ending:
        _wait_until(lambda: not machine.containers.running())
        assert ending.is_alive()
        assert machine.storage.keys("final") == []
        assert {machine.state(spec) for spec in running} == {"pending"}
        assert all(machine.owed(host, spec) is not None for spec in running)
        machine.storage.open.set()

    assert machine.storage.finals == Counter(spec.sandbox_id for spec in expired + running)


def _open_terminal(host: _Host, spec: ChatSandboxSpec, kill: Callable[[], None]) -> None:
    """Open a terminal in the chat of ``spec``; ``kill`` runs before its close can end."""

    class Terminal(RunningTerminalProcess):
        def kill(self) -> None:
            kill()
            super().kill()

    host.app.state.context.terminals.create(
        spec.thread_id,
        rows=24,
        cols=80,
        backend=SimpleNamespace(base_env=dict, spawn_terminal=lambda *_args, **_kwargs: Terminal()),
    )


def test_a_shutdown_closes_all_terminals_together_before_it_stops_their_sandbox(machine) -> None:
    """A close can take seconds. The hangup it sends lets an editor save its text."""
    (spec,) = machine.groups("chat")
    host = machine.started()
    machine.used(host, spec)
    together = threading.Barrier(3, timeout=_WAIT_S)
    running: list[set[str]] = []

    def kill() -> None:
        together.wait()
        running.append(machine.containers.running())

    for _ in range(3):
        _open_terminal(host, spec, kill)
    _shut_down(host, terminals_started=True)

    assert running == [{spec.container_name}] * 3
    assert machine.containers.running() == set()


def test_a_terminal_that_does_not_close_holds_up_no_stop(machine, monkeypatch, caplog) -> None:
    """Its program can keep the close waiting; the stop of its sandbox is what ends it."""
    monkeypatch.setattr(terminal_manager, "CLOSE_ALL_S", 0.05)
    specs = machine.groups("with-the-terminal", "without-one")
    host = machine.started()
    machine.used(host, *specs)
    stopped = threading.Event()

    def kill() -> None:
        _wait_until(lambda: not machine.containers.running())
        stopped.set()

    _open_terminal(host, specs[0], kill)
    _shut_down(host, terminals_started=True)

    assert stopped.wait(timeout=_WAIT_S)
    assert {machine.state(spec) for spec in specs} == {"uploaded"}
    events = [(getattr(row, "event", ""), getattr(row, "count", 0)) for row in caplog.records]
    assert ("workspace_terminals_left_open", 1) in events


def test_the_next_manager_takes_every_checkpoint_a_shutdown_left(machine) -> None:
    recovering = machine.groups("recovering-1", "recovering-2", "recovering-3")
    expired = machine.groups("expired-1", "expired-2")
    running = machine.groups("running-1", "running-2")
    everything = recovering + expired + running
    machine.owing_checkpoints(*recovering)
    machine.storage.open.clear()
    machine.storage.uploading.clear()
    host = machine.started()
    # The first recovery is uploading its checkpoint, and the others wait behind it.
    assert machine.storage.uploading.wait(timeout=_WAIT_S)
    machine.queued_finals(host, *expired)
    machine.used(host, *running)

    with _shutting_down(host):
        _wait_until(lambda: not machine.containers.running())
        machine.storage.open.set()

    # What had begun is finished, and so is every final archive.
    assert machine.storage.checkpoints == {recovering[0].sandbox_id: 1}
    assert machine.storage.finals == Counter(spec.sandbox_id for spec in everything)
    assert {machine.state(spec) for spec in everything} == {"uploaded"}
    left = {spec.sandbox_id: machine.owed(host, spec) for spec in everything[1:]}
    assert [owed.recoveries for owed in left.values()] == [0] * 6
    assert machine.owed(host, recovering[0]) is None

    following = machine.taken_over()

    machine.assert_everything_is_stored(following, *everything)
    assert machine.storage.finals == Counter(spec.sandbox_id for spec in everything)
    following.close()


@pytest.mark.parametrize("moment", ["final", "released"])
def test_the_next_manager_finishes_a_shutdown_killed_after_its_stops(machine, moment: str) -> None:
    """As by the deadline of a direct Compose operation."""
    running = machine.groups("running-1", "running-2", "running-3")
    host = machine.started()
    machine.used(host, *running)
    if moment == "final":
        machine.storage.kill_at = "final"
    else:
        # After the first final was uploaded and its checkpoint left, before its bridge went.
        machine.containers.release_outcomes = [_KilledError()]

    with pytest.raises(_KilledError):
        _shut_down(host)

    assert machine.containers.running() == set()
    assert sorted(machine.state(spec) for spec in running) == (
        ["pending"] * 3 if moment == "final" else ["pending", "pending", "uploaded"]
    )
    assert machine.storage.checkpoints == {}

    following = machine.taken_over()

    machine.assert_everything_is_stored(following, *running)
    assert machine.storage.finals == Counter(spec.sandbox_id for spec in running)
    following.close()


def test_a_shutdown_killed_during_its_stops_loses_nothing_of_those_it_had_prepared(
    machine, monkeypatch
) -> None:
    monkeypatch.setattr(
        "cloud_agent_host.supervisor.group_lifecycle_controller.MAX_SHUTDOWN_STOPS", 1
    )
    running = machine.groups("running-1", "running-2", "running-3")
    host = machine.started()
    machine.used(host, *running)
    # The second one has its marker and its record, and Docker never hears of its stop.
    machine.containers.kill_after_stops = 1

    with pytest.raises(_KilledError):
        _shut_down(host)

    assert machine.containers.running() == {spec.container_name for spec in running[1:]}
    assert [spec.container_name in machine.containers.final_markers for spec in running] == [
        True,
        True,
        False,
    ]

    following = machine.taken_over()

    # The third was never closed cleanly, so nothing says that its history is whole.
    assert machine.containers.running() == set()
    assert machine.state(running[2]) == "skipped"
    machine.assert_everything_is_stored(following, *running[:2])
    following.close()


def test_a_shutdown_takes_the_checkpoint_it_could_not_record(machine, monkeypatch) -> None:
    """Without a record the next manager would not know which run the checkpoint is of."""
    (recorded, unrecorded) = machine.groups("recorded", "unrecorded")
    host = machine.started()
    machine.used(host, recorded, unrecorded)
    write = sandbox_checkpoint_store.atomic_replace_bytes

    def write_all_but_one(path: Path, payload: bytes, **kwargs: Any) -> None:
        if path.name.endswith(".owed.json") and unrecorded.sandbox_id.encode() in payload:
            raise OSError(28, "No space left on device")
        write(path, payload, **kwargs)

    monkeypatch.setattr(sandbox_checkpoint_store, "atomic_replace_bytes", write_all_but_one)
    _shut_down(host)

    assert machine.storage.checkpoints == {unrecorded.sandbox_id: 1}
    receipt = host.checkpoints.latest(unrecorded.sandbox_id)
    assert receipt is not None
    assert receipt.start_seq == _START_SEQ

    monkeypatch.undo()
    following = machine.taken_over()
    machine.assert_everything_is_stored(following, recorded, unrecorded)
    following.close()


def test_a_checkpoint_that_managers_only_leave_is_never_given_up(machine) -> None:
    (spec,) = machine.groups("left")
    machine.owing_checkpoints(spec)

    for _ in range(5):
        host = machine.manager()
        # The manager ends before its recovery thread comes to this group.
        host.controller.leave_checkpoints()
        host.supervisor.start()
        _shut_down(host)
        assert machine.owed(host, spec).recoveries == 0

    following = machine.taken_over()

    machine.assert_everything_is_stored(following, spec)
    following.close()


def test_a_shutdown_stops_several_groups_at_once(machine) -> None:
    running = machine.groups("running-1", "running-2", "running-3", "running-4")
    host = machine.started()
    machine.used(host, *running)
    # Docker answers no stop until it has been asked for all of them.
    machine.containers.stopping = threading.Barrier(len(running))

    _shut_down(host)

    assert machine.containers.running() == set()
    assert machine.storage.finals == Counter(spec.sandbox_id for spec in running)


def test_a_refused_stop_is_tried_again_while_an_earlier_archive_uploads(machine) -> None:
    expired = machine.groups("expired")
    running = machine.groups("running-1", "running-2", "running-3")
    host = machine.started()
    machine.storage.open.clear()
    machine.queued_finals(host, *expired)
    machine.used(host, *running)
    assert machine.storage.uploading.wait(timeout=_WAIT_S)
    machine.containers.refused_stops = 1

    with _shutting_down(host):
        _wait_until(lambda: not machine.containers.running())
        assert machine.storage.keys("final") == []
        machine.storage.open.set()

    assert machine.storage.finals == Counter(spec.sandbox_id for spec in expired + running)
    assert {machine.state(spec) for spec in running} == {"uploaded"}


def test_a_stop_refused_twice_is_tried_again_before_the_archives_of_the_others(machine) -> None:
    running = machine.groups("running-1", "running-2", "running-3")
    host = machine.started()
    machine.used(host, *running)
    refused = running[1]
    machine.containers.refuses = Counter({refused.container_name: 2})

    _shut_down(host)

    assert machine.storage.finals == Counter(spec.sandbox_id for spec in running)
    assert {machine.state(spec) for spec in running} == {"uploaded"}
    assert machine.storage.running_meanwhile == [set()] * len(running)


def test_a_stop_whose_marker_could_not_be_written_twice_keeps_its_archive(
    machine, monkeypatch
) -> None:
    (spec,) = machine.groups("running")
    host = machine.started()
    machine.used(host, spec)
    prepare = host.controller.prepare_final
    refusals = iter([True, True])

    def refuse_twice(*args: Any, **kwargs: Any) -> None:
        if next(refusals, False):
            raise SandboxError("the marker could not be written")
        prepare(*args, **kwargs)

    monkeypatch.setattr(host.controller, "prepare_final", refuse_twice)

    _shut_down(host)

    assert next(refusals, None) is None
    assert machine.containers.running() == set()
    assert machine.state(spec) == "uploaded"
    assert machine.storage.finals == {spec.sandbox_id: 1}


def test_a_stop_that_docker_let_time_out_is_not_waited_for_again_at_once(
    machine, monkeypatch
) -> None:
    # Every failed stop counts as one that ran into a timeout.
    monkeypatch.setattr(
        "cloud_agent_host.supervisor.group_lifecycle_controller.SHUTDOWN_REFUSAL_S", 0.0
    )
    (spec,) = machine.groups("running")
    host = machine.started()
    machine.used(host, spec)
    machine.containers.refused_stops = 1

    host.supervisor.stop_running_for_shutdown()

    assert machine.containers.running() == {spec.container_name}
    assert machine.containers.refused_stops == 0

    _shut_down(host)

    assert machine.state(spec) == "uploaded"
    assert machine.storage.finals == {spec.sandbox_id: 1}


@pytest.mark.parametrize("owed_since", ["a refused stop", "its start"])
def test_a_running_group_that_owes_an_archive_is_stopped_before_it_is_uploaded(
    machine, monkeypatch, owed_since: str
) -> None:
    owing, other = machine.groups("owing", "other")
    host = machine.started()
    if owed_since == "a refused stop":
        machine.used(host, owing)
        host.now[0] += 61
        machine.containers.refused_stops = 1
        host.supervisor.sweep()
    else:
        _used_without_accepting_its_start(machine, host, owing, monkeypatch)
    machine.used(host, other)
    life = host.supervisor.state.groups[owing.sandbox_id].life
    assert (life.final_archive_pending, life.start_completion_pending) == (
        owed_since == "a refused stop",
        owed_since == "its start",
    )
    assert machine.containers.running() == {owing.container_name, other.container_name}

    host.supervisor.stop_running_for_shutdown()

    assert machine.containers.running() == set()
    assert machine.storage.finals == {}

    _shut_down(host)

    assert machine.storage.finals == {owing.sandbox_id: 1, other.sandbox_id: 1}
    assert {machine.state(spec) for spec in (owing, other)} == {"uploaded"}


def test_a_group_stopped_after_an_unaccepted_start_is_archived_after_what_still_runs(
    machine, monkeypatch
) -> None:
    started, refused = machine.groups("started", "refused")
    host = machine.started()
    _used_without_accepting_its_start(machine, host, started, monkeypatch)
    machine.used(host, refused)
    machine.containers.refuses = Counter({refused.container_name: 2})
    host.supervisor.stop_running_for_shutdown()
    assert machine.containers.running() == {refused.container_name}

    host.supervisor.stop_all_for_shutdown()

    assert set().union(*machine.storage.running_meanwhile) == set()
    assert machine.storage.finals == {started.sandbox_id: 1, refused.sandbox_id: 1}


@pytest.mark.parametrize("silent_for", [2, 3])
def test_a_group_with_an_unaccepted_start_is_stopped_first_when_docker_answers_again(
    machine, monkeypatch, silent_for: int
) -> None:
    """Docker does not say that it runs in either of the first stops, nor in one case after."""
    started, other = machine.groups("started", "other")
    host = machine.started()
    _used_without_accepting_its_start(machine, host, started, monkeypatch)
    machine.used(host, other)
    machine.containers.silent = Counter({started.container_name: silent_for})
    host.supervisor.stop_running_for_shutdown()
    assert machine.containers.running() == {started.container_name}

    host.supervisor.stop_all_for_shutdown()

    assert machine.containers.silent[started.container_name] == 0
    assert set().union(*machine.storage.running_meanwhile) == set()
    assert machine.storage.finals == {started.sandbox_id: 1, other.sandbox_id: 1}


def test_a_sweep_finishes_the_stop_of_a_container_that_had_exited_by_itself(machine) -> None:
    """Only a shutdown leaves an owed archive for later. Here the chat goes on."""
    (spec,) = machine.groups("exited")
    host = machine.started()
    machine.used(host, spec)
    # The supervisor last saw it running.
    items = machine.containers.items
    items[spec.container_name] = replace(items[spec.container_name], running=False)
    host.now[0] += 61

    host.supervisor.sweep(background=True)

    assert not host.supervisor.state.groups[spec.sandbox_id].life.final_archive_pending
    assert machine.state(spec) == "skipped"
    assert items[spec.container_name].networks == ()
    token, _ = host.supervisor.operation_opened(spec.thread_id, start_seq=_START_SEQ + 1)
    host.supervisor.operation_closed(spec.thread_id, token)
    host.close()


def test_a_shutdown_tries_the_archive_of_its_own_stop_once_and_reports_the_failure(machine) -> None:
    (spec,) = machine.groups("running")
    host = machine.started()
    machine.used(host, spec)
    machine.storage.refuses_finals = True

    with pytest.raises(RuntimeError, match="shutdown cleanup failed") as raised:
        _shut_down(host)

    assert "shared_sandbox_stop_all" in str(raised.value.__cause__)
    tries_of_one_operation = 3
    assert machine.storage.finals == {spec.sandbox_id: tries_of_one_operation}
    assert machine.state(spec) == "pending"

    machine.storage.refuses_finals = False
    following = machine.taken_over()
    machine.assert_everything_is_stored(following, spec)
    following.close()


def test_the_finals_a_killed_manager_left_do_not_hold_up_the_next_ones_start(machine) -> None:
    machine.policy = replace(_POLICY, checkpoints_enabled=False)
    running = machine.groups("running-1", "running-2")
    host = machine.started()
    machine.used(host, *running)
    machine.storage.kill_at = "final"
    with pytest.raises(_KilledError):
        _shut_down(host)
    following = machine.manager()
    machine.storage.open.clear()
    machine.storage.uploading.clear()

    starting = threading.Thread(target=following.supervisor.start, daemon=True)
    starting.start()
    assert machine.storage.uploading.wait(timeout=_WAIT_S)
    starting.join(timeout=_WAIT_S)

    assert not starting.is_alive()
    machine.storage.open.set()
    following.drain_recovery()
    assert {machine.state(spec) for spec in running} == {"uploaded"}
    following.close()


def test_a_group_left_running_does_not_wait_for_the_finals_a_killed_manager_left(machine) -> None:
    owing, running = machine.groups("owing", "running")
    host = machine.started()
    machine.used(host, owing)
    machine.storage.kill_at = "final"
    with pytest.raises(_KilledError):
        _shut_down(host)
    following = machine.manager()
    # The killed manager had started it and written nothing of a stop.
    machine.containers.start(running)
    machine.storage.open.clear()
    machine.storage.uploading.clear()

    following.supervisor.start()

    # The upload of the one goes on, and the chat of the other can too.
    assert machine.storage.uploading.wait(timeout=_WAIT_S)
    assert machine.state(owing) == "pending"
    assert machine.containers.running() == set()
    assert machine.state(running) == "skipped"
    machine.used(following, running)
    machine.storage.open.set()
    following.drain_recovery()
    assert machine.state(owing) == "uploaded"
    following.close()


class _Process:
    """A resident CLI. Two that kill it at once make each other fail, as in its container."""

    leaves_commands = False
    closed = False

    def __init__(self, stopping: Callable[[], bool]) -> None:
        self.runtime = SimpleNamespace(session_id="native-source")
        self.turn = _WorkingTurn()
        self.closing = threading.Event()
        self.closes = 0
        self._stopping = stopping
        self._killing = threading.Lock()

    def process_alive(self) -> bool:
        return not self.closing.is_set()

    def start_turn(self, _turn_input: Any) -> _WorkingTurn:
        return self.turn

    def close(self) -> None:
        if not self._killing.acquire(blocking=False):
            raise SandboxError("resident process cleanup failed")
        try:
            self.closing.set()
            _wait_until(self._stopping)
            # Time for the stop, once it has begun, to come to its own close.
            time.sleep(0.2)
            self.closes += 1
            self.turn.ended.set()
        finally:
            self._killing.release()


class _WorkingTurn(QuestionlessTurn):
    """A turn that says one thing and then works until its CLI has ended."""

    def __init__(self) -> None:
        super().__init__()
        self.ended = threading.Event()

    def lines(self) -> Iterator[Any]:
        yield HarnessEvent(event_type="message", payload={"text": "on it"}, raw_line="on it")
        assert self.ended.wait(timeout=_WAIT_S)

    def interrupt(self) -> None:
        """The CLI goes on: only its end ends this turn."""


@contextmanager
def _served(host: _Host) -> Iterator[tuple[httpx.Client, uvicorn.Server]]:
    """The manager's app behind the real server, which has ended after the block."""
    listener = socket.create_server(("127.0.0.1", 0))
    config = uvicorn.Config(host.app, log_level="critical", timeout_graceful_shutdown=1)
    server = uvicorn.Server(config)
    serving = threading.Thread(target=server.run, kwargs={"sockets": [listener]}, daemon=True)
    serving.start()
    with httpx.Client(
        base_url=f"http://127.0.0.1:{listener.getsockname()[1]}",
        headers={"X-Agent-Workspace-Token": _TOKEN},
        timeout=_WAIT_S,
    ) as client:
        yield client, server
    server.should_exit = True
    serving.join(timeout=_WAIT_S)
    assert not serving.is_alive()


@pytest.mark.parametrize("aborted_by", ["its stream", "the stop"])
def test_a_shutdown_archives_the_sandbox_of_a_turn_whose_stream_it_cuts(
    machine, monkeypatch, aborted_by: str
) -> None:
    """While another call is still in progress, the cut stream aborts its turn during the stop."""
    (spec,) = machine.groups("working")
    process = _Process(lambda: host.supervisor.state.groups[spec.sandbox_id].life.stop is not None)
    machine.transports = SimpleNamespace(
        open=lambda _spec, launch, **_kwargs: ResidentTransport(launch=launch, session=process),
        fork_native=None,
    )
    host = machine.started()
    lease = host.supervisor.acquire(
        spec,
        thread_id=spec.thread_id,
        owner="attempt:1",
        activation_generation=1,
        has_settled_context=True,
        manifest=[replace(_members()[0], thread_id=spec.thread_id)],
        start_seq=_START_SEQ,
    )
    launch = _launch(spec.thread_id, native_session_id="native-source", slot=0)
    host.supervisor.ensure_resident(spec.thread_id, lease.token, launch)
    asked = threading.Event()

    def answer_once_the_turn_is_aborted(_thread_id: str) -> None:
        asked.set()
        assert process.closing.wait(timeout=_WAIT_S)
        raise SandboxError("answered")

    monkeypatch.setattr(host.supervisor, "status", answer_once_the_turn_is_aborted)
    with (
        ThreadPoolExecutor(1) as other,
        _served(host) as (client, server),
        client.stream(
            "POST",
            f"/shared-sandboxes/{spec.thread_id}/turn",
            json={"token": lease.token, "prompt": "work", "model": "glm-5.1"},
        ) as stream,
    ):
        frames = stream.iter_lines()
        assert "on it" in next(frames)
        if aborted_by == "its stream":
            other.submit(client.get, f"/shared-sandboxes/{spec.thread_id}")
            assert asked.wait(timeout=_WAIT_S)
        server.should_exit = True
        with pytest.raises(httpx.RemoteProtocolError):
            list(frames)

    assert process.closes == 1
    assert machine.containers.running() == set()
    assert machine.state(spec) == "uploaded"

    following = machine.taken_over()
    machine.assert_everything_is_stored(following, spec)
    following.close()


def test_open_requests_leave_a_direct_compose_stop_the_time_for_its_sandboxes(monkeypatch) -> None:
    """A terminal's stream never ends by itself, and nothing is stopped while uvicorn waits for it.

    The terminals are then closed before the sandboxes stop, out of the same time.
    """
    served: list[dict[str, Any]] = []
    monkeypatch.setattr(sandbox_manager, "configure_process_logging", lambda: None)
    monkeypatch.setattr(sandbox_manager, "create_app", lambda: None)
    monkeypatch.setattr(sandbox_manager.uvicorn, "run", lambda _app, **kw: served.append(kw))
    assert sandbox_manager.main([]) == 0
    compose = Path(__file__).parents[2] / "deploy/host/docker-compose.sandbox.yml"
    declared = yaml.safe_load(compose.read_text())["services"]["sandbox-manager"]
    grace = re.fullmatch(
        r"\$\{AGENT_SANDBOX_MANAGER_STOP_GRACE:-(\d+)s\}", declared["stop_grace_period"]
    )
    assert grace is not None

    for_requests = served[0]["timeout_graceful_shutdown"]
    assert for_requests > 0
    assert for_requests + terminal_manager.CLOSE_ALL_S <= int(grace[1]) / 3

"""What a freeze stopped runs again, also when the thaw's reads fail or its execs do."""

from __future__ import annotations

import json
import subprocess
import sys
import time
from dataclasses import replace
from pathlib import Path
from types import SimpleNamespace

import pytest
from tests.unit.test_chat_sandbox import (
    _local_shared_writer_command,
    _local_shared_writer_manager,
    _shared_writer_process_state,
    _spawn_suspended_process,
    _spec,
)
from tests.unit.test_environment_idle_boot import _booted, _installed
from tests.unit.test_shared_session_supervisor import _members, _spec as _group_spec

from cloud_agent_host.container import chat_sandbox_writers as writers
from cloud_agent_host.container.chat_sandbox import (
    ChatSandboxManager,
    ChatSandboxSpec,
    ChatSandboxStatus,
)
from cloud_agent_host.container.chat_sandbox_models import MCP_RUNNER_UID_BASE, MEMBER_UID_BASE
from cloud_agent_host.container.environment_process import ACTION_UIDS, ENVIRONMENT_UIDS
from cloud_agent_host.container.sandbox import ContainerBackend, SandboxError
from cloud_agent_host.session_lifecycle import CONFLICT_WAIT_S, SessionBusy
from cloud_agent_host.supervisor.group_lifecycle_state import ExclusiveHolder
from cloud_agent_host.supervisor.unresumed_writers import finish_thaw
from cloud_agent_shared.environment import BoundEnvironment

_SPEC = ChatSandboxSpec(
    thread_id="athr_shared",
    sandbox_id="asbx_shared",
    generation=1,
    runtime_id="claude-code",
    resident_slot_capacity=8,
)
_SERVICE = ENVIRONMENT_UIDS[2]
_TIMED_OUT = "chat sandbox exec failed: timed out after 10 seconds"


class _Guest:
    """One process per identity, stopped and resumed by what the host's scripts would do."""

    def __init__(self) -> None:
        self.manager = ChatSandboxManager(ContainerBackend(image="img"))
        self.manager.commands.exec_capture = self.capture
        self.stopped = {10001: False, MEMBER_UID_BASE: False, _SERVICE: False}
        self.receipts: set[int] = set()
        self.manifest: bytes | None = None
        #: The kinds of exec that time out.
        self.failing: set[str] = set()
        self.resumed: list[int] = []

    def capture(self, _spec, argv, *, user_uid=None, input_bytes=None, **_kwargs):
        script, uid, out, status = argv[2], user_uid or 10001, b"", 0
        kind = {writers._PROCESS_OWNERS: "owners", 'cat -- "$1"': "read"}.get(script, "")
        if "committed=0" in script:
            kind = "freeze"
        elif 'exact="$1"' in script:
            kind = "resume"
        if kind in self.failing or f"{kind}:{uid}" in self.failing:
            raise SandboxError(_TIMED_OUT)
        if kind == "owners":
            out = "".join(f"{owner}\n" for owner in (0, *self.stopped)).encode()
        elif kind == "read":
            out, status = self.manifest or b"", int(self.manifest is None)
        elif kind == "freeze":
            mark = " stopped" if self.stopped[uid] else ""
            if not mark:
                self.receipts.add(uid)
            self.stopped[uid] = True
            out = f"{uid} {uid} 300{mark}\n".encode()
        elif kind == "resume":
            self.resumed.append(uid)
            if uid in self.receipts or f"{uid}:300" in argv[9:]:
                self.stopped[uid] = False
            self.receipts.discard(uid)
        elif input_bytes is not None:
            self.manifest = input_bytes
        else:
            self.manifest = None
        return subprocess.CompletedProcess(argv, status, out, b"")

    def frozen(self) -> str:
        return writers.freeze(self.manager, _SPEC, slot_ids=[0], token="a" * 32)

    def thaw(self, manifest: str) -> None:
        writers.thaw(self.manager, _SPEC, slot_ids=[0], manifest=manifest)


@pytest.mark.parametrize("failing", [("owners",), ("read",), ("owners", "read")])
def test_a_failed_read_is_raised_once_the_processes_run_again(failing):
    guest = _Guest()
    manifest = guest.frozen()
    assert all(guest.stopped.values())
    guest.failing = set(failing)

    with pytest.raises(SandboxError, match="timed out") as raised:
        guest.thaw(manifest)

    assert not isinstance(raised.value, writers.WritersStillStopped)
    assert not any(guest.stopped.values())
    assert guest.manifest is None
    # Only without both reads may any identity have been frozen.
    runners = range(MCP_RUNNER_UID_BASE, MCP_RUNNER_UID_BASE + _SPEC.resident_slot_capacity)
    every = {10001, MEMBER_UID_BASE, *ENVIRONMENT_UIDS, *ACTION_UIDS, *runners}
    assert set(guest.resumed) == (every if len(failing) == 2 else set(guest.stopped))


def test_the_owners_are_listed_again_before_every_identity_is_asked():
    guest = _Guest()
    manifest = guest.frozen()
    guest.failing = {"read"}
    capture, failures = guest.manager.exec_capture, [_TIMED_OUT]

    def fail_once(spec, argv, **kwargs):
        if argv[2] == writers._PROCESS_OWNERS and failures:
            raise SandboxError(failures.pop())
        return capture(spec, argv, **kwargs)

    guest.manager.commands.exec_capture = fail_once
    with pytest.raises(SandboxError, match="timed out"):
        guest.thaw(manifest)

    assert not any(guest.stopped.values())
    assert set(guest.resumed) == set(guest.stopped)


def test_a_caller_that_cannot_wait_ends_the_thaw_and_leaves_the_manifest():
    guest = _Guest()
    manifest = guest.frozen()
    capture, timeouts = guest.manager.exec_capture, []

    def timed(spec, argv, **kwargs):
        timeouts.append(kwargs["timeout_s"])
        return capture(spec, argv, **kwargs)

    guest.manager.commands.exec_capture = timed
    with pytest.raises(writers.WritersStillStopped, match="took too long"):
        writers.thaw(
            guest.manager, _SPEC, slot_ids=[0], manifest=manifest, until=time.monotonic() - 1
        )

    assert guest.resumed == []
    assert guest.manifest is not None
    assert max(timeouts) <= 10


def test_a_container_that_cannot_be_checked_does_not_keep_its_processes_stopped(monkeypatch):
    guest = _Guest()
    manifest = guest.frozen()

    def refuse(_spec, _container_id):
        raise SandboxError("Docker lifecycle command failed: the Engine API timed out")

    monkeypatch.setattr(guest.manager.exact, "require_exact", refuse)
    with pytest.raises(SandboxError, match="Engine API timed out"):
        writers.thaw(
            guest.manager, _SPEC, slot_ids=[0], manifest=manifest, expected_container_id="one"
        )

    assert not any(guest.stopped.values())


def test_a_resume_that_fails_once_is_repeated():
    guest = _Guest()
    manifest = guest.frozen()
    capture, failures = guest.manager.exec_capture, [_TIMED_OUT]

    def fail_once(spec, argv, **kwargs):
        if 'exact="$1"' in argv[2] and kwargs["user_uid"] == _SERVICE and failures:
            raise SandboxError(failures.pop())
        return capture(spec, argv, **kwargs)

    guest.manager.commands.exec_capture = fail_once
    guest.thaw(manifest)

    assert not any(guest.stopped.values())
    assert guest.manifest is None


@pytest.mark.parametrize("manifest_read", [True, False])
def test_a_resume_that_goes_on_failing_leaves_the_manifest_for_a_later_thaw(manifest_read):
    guest = _Guest()
    manifest = guest.frozen()
    guest.failing = {f"resume:{_SERVICE}"} | (set() if manifest_read else {"read"})

    with pytest.raises(writers.WritersStillStopped, match="timed out") as raised:
        guest.thaw(manifest)

    assert raised.value.manifest == manifest
    # Behind the read's error, the resume's own.
    notes = getattr(raised.value, "__notes__", [])
    assert notes if not manifest_read else not notes
    assert all("could not be resumed" in note for note in notes)
    assert guest.stopped == {10001: False, MEMBER_UID_BASE: False, _SERVICE: True}
    assert guest.manifest is not None
    guest.failing = set()
    guest.thaw(manifest)
    assert not any(guest.stopped.values())


def test_a_failed_freeze_that_cannot_resume_says_so_and_a_later_thaw_does():
    guest = _Guest()
    guest.failing = {f"freeze:{_SERVICE}", "resume:10001"}

    with pytest.raises(writers.WritersStillStopped, match="timed out") as raised:
        guest.frozen()

    assert guest.stopped == {10001: True, MEMBER_UID_BASE: False, _SERVICE: False}
    guest.failing = set()
    # Its manifest was never written: the receipts alone name the processes.
    with pytest.raises(SandboxError, match="manifest is unavailable"):
        guest.thaw(raised.value.manifest)
    assert not any(guest.stopped.values())


def test_no_resume_begins_once_the_budget_is_spent(monkeypatch):
    guest = _Guest()
    manifest = guest.frozen()
    monkeypatch.setattr(writers, "RESUME_BUDGET_S", 0.0)

    with pytest.raises(writers.WritersStillStopped, match="took too long"):
        guest.thaw(manifest)

    assert guest.resumed == []


# The generated scripts, confined to processes the test started.


@pytest.fixture
def owned_processes():
    processes: list[subprocess.Popen[bytes]] = []
    yield processes
    for process in processes:
        process.kill()
        process.wait(timeout=5)


def _writer(owned: list[subprocess.Popen[bytes]]) -> subprocess.Popen[bytes]:
    process = subprocess.Popen([sys.executable, "-c", "import time; time.sleep(60)"])
    owned.append(process)
    return process


@pytest.mark.skipif(sys.platform != "linux", reason="writer census uses Linux /proc")
def test_the_receipt_alone_resumes_the_frozen_writer_and_no_other(
    monkeypatch, tmp_path, owned_processes
):
    suspended = _spawn_suspended_process(owned_processes)
    writer = _writer(owned_processes)
    manager = _local_shared_writer_manager(monkeypatch, tmp_path, owned_processes)
    manifest = manager.freeze_shared_writers(_spec(), slot_ids=[], token="a" * 32)
    assert _shared_writer_process_state(writer.pid) == "T"
    (tmp_path / Path(manifest).name).unlink()

    with pytest.raises(SandboxError, match="manifest is unavailable"):
        manager.thaw_shared_writers(_spec(), slot_ids=[], manifest=manifest)

    assert _shared_writer_process_state(writer.pid) not in {"T", "t"}
    assert _shared_writer_process_state(suspended.pid) == "T"
    assert list(tmp_path.glob("snapshot-*")) == []


@pytest.mark.skipif(sys.platform != "linux", reason="writer census uses Linux /proc")
def test_a_census_that_begins_after_its_freeze_failed_stops_nothing(
    monkeypatch, tmp_path, owned_processes
):
    writer = _writer(owned_processes)
    manager = _local_shared_writer_manager(monkeypatch, tmp_path, owned_processes)
    local_exec, late = manager.exec_capture, []

    def not_begun(spec, argv, **kwargs):
        if "resume_receipt()" in argv[2]:
            late.append(argv)
            raise SandboxError(_TIMED_OUT)
        return local_exec(spec, argv, **kwargs)

    monkeypatch.setattr(manager.commands, "exec_capture", not_begun)
    with pytest.raises(SandboxError, match="timed out"):
        manager.freeze_shared_writers(_spec(), slot_ids=[], token="b" * 32)

    (argv,) = late
    census = subprocess.run(
        _local_shared_writer_command(argv, tmp_path, owned_processes),
        capture_output=True,
        timeout=10,
        check=False,
    )

    assert census.returncode != 0
    assert census.stdout == b""
    assert _shared_writer_process_state(writer.pid) not in {"T", "t"}


# The group, which must not go on beside processes that are still stopped.


class _Failing:
    """A supervisor whose thaws fail while ``stuck``, and what they were asked to resume."""

    def __init__(self, tmp_path) -> None:
        self.manager, self.supervisor, self.lease, preparer = _booted(tmp_path, _installed())
        self.stuck = True
        self.thaws: list[str] = []
        #: When the last thaw had to give up.
        self.until: float | None = None
        #: What a thaw raises once it resumed the processes.
        self.after: SandboxError | None = None

        def thaw(_spec, *, manifest, until=None, **_kwargs):
            self.thaws.append(manifest)
            self.until = until
            if self.after is not None:
                raise self.after
            if self.stuck:
                raise writers.WritersStillStopped(_TIMED_OUT, manifest=manifest)

        def run_scripts(_backend, _environment, *, cancel):
            path, _lock = preparer._receipt("container-shared")
            path.write_text(json.dumps(_installed(boot_id="boot-two")))
            return {"steps": []}

        self.manager.thaw_shared_writers = thaw
        self.preparer = SimpleNamespace(status=preparer.status, prepare=run_scripts)

    def prepare(self, owner: str | None = None):
        environment = BoundEnvironment(binding_id="bound", setup_script="i", start_script="serve")
        return self.supervisor.prepare_environment(
            "athr_source", environment, self.preparer, activation_owner=owner
        )

    def fail_the_turn(self) -> None:
        with pytest.raises(SandboxError, match="timed out"):
            self.prepare(self.lease.token)
        self.supervisor.abandon("athr_source", self.lease.token, lost=False)

    def acquire(self, **changes):
        return self.supervisor.acquire(
            _group_spec(),
            thread_id="athr_source",
            owner="attempt:2",
            activation_generation=2,
            has_settled_context=True,
            manifest=[replace(item, activation_generation=1) for item in _members()],
            **changes,
        )

    @property
    def group(self):
        return self.supervisor.state.members["athr_source"]


def test_the_next_turn_first_resumes_what_a_failed_thaw_left(tmp_path):
    chat = _Failing(tmp_path)
    chat.fail_the_turn()

    with pytest.raises(writers.WritersStillStopped):
        chat.acquire()
    assert chat.group.members["athr_source"].lease_token is None
    assert chat.group.life.exclusive is None

    chat.stuck = False
    lease = chat.acquire()
    assert len(set(chat.thaws)) == 1
    assert chat.group.unresumed_writers is None
    asked = len(chat.thaws)
    assert chat.prepare(lease.token)["ready"] is True
    assert len(chat.thaws) == asked


def test_a_preparation_that_would_answer_ready_first_resumes_them_too(tmp_path):
    chat = _Failing(tmp_path)
    chat.fail_the_turn()

    with pytest.raises(writers.WritersStillStopped):
        chat.prepare()
    chat.stuck = False
    assert chat.prepare()["ready"] is True
    assert chat.group.unresumed_writers is None


def test_a_container_that_stopped_meanwhile_owes_no_thaw(tmp_path):
    chat = _Failing(tmp_path)
    chat.fail_the_turn()
    asked = len(chat.thaws)
    name = _group_spec().container_name
    chat.manager.items[name] = replace(
        chat.manager.items[name], running=False, status=ChatSandboxStatus.STOPPED
    )

    start = chat.manager.start

    def next_boot(spec, **kwargs):
        chat.manager.items[name] = replace(chat.manager.items[name], started_at="boot-three")
        return start(spec, **kwargs)

    chat.manager.start = next_boot
    chat.acquire()

    assert len(chat.thaws) == asked
    assert chat.group.unresumed_writers is None


def test_a_failed_thaw_of_the_initial_archive_is_owed_too(tmp_path):
    chat = _Failing(tmp_path)

    with pytest.raises(writers.WritersStillStopped):
        chat.supervisor.capture_initial_archive(
            "athr_source",
            chat.lease.token,
            capture=lambda _backend, _spec, _members, _marker: {"stored": True},
        )
    assert chat.group.life.exclusive is None
    chat.supervisor.abandon("athr_source", chat.lease.token, lost=False)
    chat.stuck = False

    chat.acquire()

    assert len(chat.thaws) == 2
    assert chat.group.unresumed_writers is None


def test_an_error_after_the_resume_ends_the_debt(tmp_path):
    """The manifest of a freeze that failed was never written, which its later thaw reports."""
    chat = _Failing(tmp_path)
    chat.fail_the_turn()
    chat.after = SandboxError("shared snapshot writer manifest is unavailable: No such file")

    assert chat.acquire().token
    assert chat.group.unresumed_writers is None


def test_an_owed_thaw_does_not_begin_while_another_holds_the_workspace(tmp_path):
    chat = _Failing(tmp_path)
    chat.fail_the_turn()
    chat.stuck = False
    asked, state = len(chat.thaws), chat.supervisor.state
    with state.lock:
        hold = chat.group.life.begin_exclusive_locked(ExclusiveHolder.ENVIRONMENT)

    with pytest.raises(SessionBusy, match="snapshot capture is in progress"):
        finish_thaw(state, chat.group)

    assert len(chat.thaws) == asked
    assert chat.group.life.exclusive is hold
    assert chat.group.unresumed_writers is not None
    with state.lock:
        chat.group.life.end_exclusive_locked(hold)
    finish_thaw(state, chat.group)
    assert chat.group.unresumed_writers is None


def test_an_activation_gives_the_owed_thaw_no_longer_than_it_waits_for_a_conflict(tmp_path):
    chat = _Failing(tmp_path)
    chat.fail_the_turn()

    with pytest.raises(writers.WritersStillStopped):
        chat.acquire()
    assert chat.until is not None
    assert 0 < chat.until - time.monotonic() <= CONFLICT_WAIT_S

    wait_until = time.monotonic() + 5
    with pytest.raises(writers.WritersStillStopped):
        chat.acquire(wait_until=wait_until)
    assert chat.until == wait_until
    assert chat.group.unresumed_writers is not None

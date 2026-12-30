"""A freeze and a thaw reach a sandbox's identities side by side, and wait for all of them."""

from __future__ import annotations

import os
import signal
import subprocess
import sys
import threading
import time
from pathlib import Path

import pytest

from cloud_agent_host.container import chat_sandbox_writers as writers
from cloud_agent_host.container.chat_sandbox import ChatSandboxManager, ChatSandboxSpec
from cloud_agent_host.container.chat_sandbox_models import (
    ACTIVATION_TMPFS,
    MCP_RUNNER_UID_BASE,
    MEMBER_UID_BASE,
    SHARED_TMPFS,
)
from cloud_agent_host.container.sandbox import ContainerBackend, SandboxError

_SPEC = ChatSandboxSpec(
    thread_id="athr_shared",
    sandbox_id="asbx_shared",
    generation=1,
    runtime_id="claude-code",
    resident_slot_capacity=8,
)
_MANIFEST = f"{ACTIVATION_TMPFS}/snapshot-{'a' * 32}.pids"


class _Guest:
    """Answers each exec as a sandbox whose identities each run one process."""

    def __init__(self) -> None:
        self.manager = ChatSandboxManager(ContainerBackend(image="img"))
        self.manager.commands.exec_capture = self.capture
        self.events: list[tuple[str, int]] = []
        self.owners = f"0\n{self.manager.backend.uid}\n"
        self.frozen: dict[int, int] = {}
        #: Called inside each identity's freeze or resume.
        self.during = lambda _verb, _uid: None

    def capture(self, _spec, argv, *, user_uid=None, input_bytes=None, **_kwargs):
        script = argv[2]
        uid = user_uid or self.manager.backend.uid
        out, status = b"", 0
        if script == writers._PROCESS_OWNERS:
            verb, out = "owners", self.owners.encode()
        elif "committed=0" in script:
            verb, out = "freeze", f"{uid} {uid} 300\n".encode()
        elif 'exact="$1"' in script:
            verb = "resume"
        elif script == 'cat -- "$1"':
            verb = "read"
            out = "".join(f"{pid} {owner} 300\n" for pid, owner in self.frozen.items()).encode()
        elif script == 'rm -f -- "$1"':
            verb = "remove"
        else:
            verb = "write"
            assert input_bytes is not None
        if verb in ("freeze", "resume"):
            status = self.during(verb, uid) or 0
        self.events.append((verb, uid))
        return subprocess.CompletedProcess(argv, status, out, b"refused" if status else b"")


def _verbs(guest: _Guest) -> list[str]:
    return [verb for verb, _uid in guest.events]


def test_every_identity_is_frozen_and_resumed_beside_the_others():
    """Each waits here for the other two, which one after another never ends."""
    guest = _Guest()
    together = threading.Barrier(3, timeout=10)
    guest.during = lambda _verb, _uid: together.wait() and None

    writers.freeze(guest.manager, _SPEC, slot_ids=[0, 1], token="a" * 32)
    assert _verbs(guest) == ["owners", *["freeze"] * 3, "write"]
    guest.events.clear()
    guest.frozen = {uid: uid for uid in (10001, MEMBER_UID_BASE, MEMBER_UID_BASE + 1)}
    writers.thaw(guest.manager, _SPEC, slot_ids=[0, 1], manifest=_MANIFEST)

    # The exact census of an identity must not meet another exec running as it.
    assert sorted(_verbs(guest)[:2]) == ["owners", "read"]
    assert _verbs(guest)[2:] == [*["resume"] * 3, "remove"]


def test_a_failed_freeze_resumes_only_once_every_census_has_ended():
    guest = _Guest()

    def during(verb: str, uid: int) -> int:
        if verb == "freeze" and uid == MEMBER_UID_BASE:
            return 45
        if verb == "freeze":
            time.sleep(0.05)
        return 0

    guest.during = during

    with pytest.raises(SandboxError, match="writer freeze failed: refused"):
        writers.freeze(guest.manager, _SPEC, slot_ids=[0, 1], token="a" * 32)

    assert _verbs(guest) == ["owners", *["freeze"] * 3, *["resume"] * 3]


def test_one_identity_that_cannot_be_resumed_does_not_leave_the_others_stopped():
    guest = _Guest()
    guest.frozen = {uid: uid for uid in (10001, MEMBER_UID_BASE)}
    guest.during = lambda _verb, uid: 1 if uid == 10001 else 0

    with pytest.raises(writers.WritersStillStopped, match="could not be resumed: refused"):
        writers.thaw(guest.manager, _SPEC, slot_ids=[0], manifest=_MANIFEST)

    assert ("resume", MEMBER_UID_BASE) in guest.events
    # The refused one is tried again, and the manifest stays for a later thaw.
    assert guest.events.count(("resume", 10001)) == writers.RESUME_ATTEMPTS
    assert "remove" not in _verbs(guest)


def test_only_a_few_identities_are_reached_at_once():
    guest = _Guest()
    guard = threading.Lock()
    running = peak = 0

    def during(_verb: str, _uid: int) -> int:
        nonlocal running, peak
        with guard:
            running += 1
            peak = max(peak, running)
        time.sleep(0.01)
        with guard:
            running -= 1
        return 0

    guest.during = during
    writers.freeze(guest.manager, _SPEC, slot_ids=list(range(8)), token="a" * 32)

    assert _verbs(guest).count("freeze") == 9
    assert peak <= writers.IDENTITIES_AT_ONCE


def test_a_host_out_of_threads_still_reaches_every_identity(monkeypatch):
    guest = _Guest()

    def refuse(_thread):
        raise RuntimeError("can't start new thread")

    monkeypatch.setattr(threading.Thread, "start", refuse)
    writers.freeze(guest.manager, _SPEC, slot_ids=[0, 1], token="a" * 32)

    assert [uid for verb, uid in guest.events if verb == "freeze"] == [10001, 11001, 11002]


@pytest.mark.parametrize(
    ("owners", "found"),
    [
        ("0\n10001\n", []),
        ("0\n10001\n30001\n31005\n31005\n11001\n999\n", [30001, 31005]),
        # The runners of the sandbox's eight slots, but neither the browser nor the MCP gateway.
        ("0\n10001\n10002\n10003\n12001\n12008\n12009\n", [12001, 12008]),
    ],
)
def test_operation_identities_are_found_among_every_process_owner(owners, found):
    guest = _Guest()
    guest.owners = owners
    assert writers.operation_writer_uids(guest.manager, _SPEC) == found


@pytest.mark.parametrize("owners", ["", "0\n30001\n"])
def test_a_list_without_the_census_itself_is_refused(owners):
    """An empty answer must not read as a sandbox with nothing running."""
    guest = _Guest()
    guest.owners = owners
    with pytest.raises(SandboxError, match="could not be verified"):
        writers.operation_writer_uids(guest.manager, _SPEC)


@pytest.mark.parametrize(
    ("ending", "accepted"), [("exit 1", True), ("kill -KILL $$", False), ("exit 127", False)]
)
def test_a_list_cut_short_is_refused_and_an_ended_process_is_not(tmp_path, ending, accepted):
    """A writer missing from a cut list would go on writing during the capture."""
    stat = tmp_path / "stat"
    stat.write_text(f"#!/bin/sh\necho 10001\n{ending}\n")
    stat.chmod(0o755)
    guest = _Guest()
    guest.manager.commands.exec_capture = lambda _spec, argv, **_kwargs: subprocess.run(
        argv,
        env={"PATH": f"{tmp_path}:{os.environ['PATH']}"},
        capture_output=True,
        check=False,
        timeout=20,
    )
    if accepted:
        assert writers.operation_writer_uids(guest.manager, _SPEC) == []
    else:
        with pytest.raises(SandboxError, match="could not be verified"):
            writers.operation_writer_uids(guest.manager, _SPEC)


def test_the_owners_script_lists_this_process():
    done = subprocess.run(
        ["/bin/sh", "-c", writers._PROCESS_OWNERS], capture_output=True, check=True, timeout=20
    )
    assert os.getuid() in {int(value) for value in done.stdout.split()}


# ── a slot's sandbox MCP servers, with the scripts really run ─────────


def _state(pid: int) -> str:
    return Path(f"/proc/{pid}/stat").read_text().rsplit(") ", 1)[1].split()[0]


def _started(pid: int) -> str:
    return Path(f"/proc/{pid}/stat").read_text().rsplit(") ", 1)[1].split()[19]


class _RunnerGuest:
    """Runs the freeze's scripts here, where this test's own user is slot 0's MCP runner.

    The scripts see only the processes given here. The sandbox user's scripts see none.
    """

    def __init__(self, folder: Path, monkeypatch: pytest.MonkeyPatch) -> None:
        self.uid = os.getuid()
        monkeypatch.setattr(writers, "MCP_RUNNER_UID_BASE", self.uid)
        self.manager = ChatSandboxManager(ContainerBackend(image="img"))
        assert self.manager.backend.uid != self.uid
        self.manager.commands.exec_capture = self.capture
        self.processes: list[subprocess.Popen[bytes]] = []
        self.owners = [self.manager.backend.uid, self.uid]
        self.activation, self.shared = folder / "activation", folder / "shm"
        self.activation.mkdir()
        self.shared.mkdir()
        #: What a script is changed to before it runs.
        self.changed = lambda script: script

    def server(self) -> subprocess.Popen[bytes]:
        self.processes.append(
            subprocess.Popen([sys.executable, "-c", "import time; time.sleep(60)"])
        )
        return self.processes[-1]

    def capture(self, _spec, argv, *, user_uid=None, input_bytes=None, **_kwargs):
        if argv[2] == writers._PROCESS_OWNERS:
            owners = "".join(f"{uid}\n" for uid in self.owners).encode()
            return subprocess.CompletedProcess(argv, 0, owners, b"")
        sees = self.processes if user_uid not in (None, self.manager.backend.uid) else []
        entries = " ".join(f"/proc/{process.pid}" for process in sees) or "/proc/none"
        command = [
            part.replace(ACTIVATION_TMPFS, str(self.activation))
            .replace(SHARED_TMPFS, str(self.shared))
            # The runners' directories on the container's disk, which is full.
            .replace("/run/agent-mcp-slots", "/proc/none")
            for part in argv
        ]
        command[2] = self.changed(command[2].replace("/proc/[0-9]*", entries))
        return subprocess.run(
            command, input=input_bytes, capture_output=True, check=False, timeout=20
        )

    def receipt(self, uid: int) -> Path:
        token = "a" * 32
        return self.shared / f"snapshot-{token}-{uid}" / f"snapshot-{token}.receipt"

    def receipts(self) -> list[Path]:
        return [*self.activation.iterdir(), *self.shared.iterdir()]


@pytest.fixture
def runner(tmp_path, monkeypatch):
    guest = _RunnerGuest(tmp_path, monkeypatch)
    yield guest
    for process in guest.processes:
        process.kill()
        process.wait(timeout=5)


def test_a_freeze_stops_a_slots_mcp_servers_and_the_thaw_resumes_them(runner):
    """They run in the workspace and outlive turns, so no member's slot stands for them."""
    server = runner.server()

    manifest = writers.freeze(runner.manager, _SPEC, slot_ids=[], token="a" * 32)
    assert _state(server.pid) == "T"
    writers.thaw(runner.manager, _SPEC, slot_ids=[], manifest=manifest)

    assert _state(server.pid) not in {"T", "t"}
    assert runner.receipts() == []


def test_an_mcp_server_whose_census_was_lost_is_resumed_from_its_runners_receipt(runner):
    server = runner.server()

    def killed_once_it_stopped_one(script: str) -> str:
        stopped = 'receipt="$receipt $item"; stable=0;;'
        return script.replace(stopped, "kill -KILL $$;;")

    runner.changed = killed_once_it_stopped_one
    with pytest.raises(SandboxError, match="writer freeze failed"):
        writers.freeze(runner.manager, _SPEC, slot_ids=[], token="a" * 32)

    assert _state(server.pid) not in {"T", "t"}


def test_a_receipt_an_mcp_runner_forged_signals_no_process_of_another_user(runner):
    """Slot 1's receipt names two processes of slot 0's user: a census to kill, one to resume."""
    named_census, named_writer = runner.server(), runner.server()
    os.kill(named_writer.pid, signal.SIGSTOP)
    os.waitpid(named_writer.pid, os.WUNTRACED)
    receipt = runner.receipt(runner.uid + 1)
    receipt.parent.mkdir()
    receipt.write_text(
        "".join(f"{p.pid}:{_started(p.pid)}\n" for p in (named_census, named_writer))
    )
    runner.owners = [runner.manager.backend.uid, runner.uid + 1]

    with pytest.raises(SandboxError, match="manifest is unavailable"):
        writers.thaw(runner.manager, _SPEC, slot_ids=[], manifest=_MANIFEST)

    assert not receipt.parent.exists()
    assert named_census.poll() is None
    assert _state(named_writer.pid) == "T"


def test_no_receipt_is_kept_on_the_containers_disk():
    """A full disk must not keep an owner from the restore that frees space."""
    manager = ChatSandboxManager(ContainerBackend(image="img"))
    argv = manager.build_create_command(_SPEC)
    mounts = {argv[i + 1].split(":")[0] for i, part in enumerate(argv) if part == "--tmpfs"}
    assert not {"--ipc", "--shm-size", "--read-only"} & set(argv)

    uids = [manager.backend.uid, MEMBER_UID_BASE, *writers._slotless_uids(_SPEC)]
    for uid in uids:
        path = writers.receipt_path(manager, _SPEC, uid, "a" * 32)
        assert path.startswith(tuple(f"{mount}/" for mount in (*mounts, SHARED_TMPFS)))


@pytest.mark.parametrize("taken_by", ["file", "pipe", "link", "another user"])
def test_a_receipts_name_that_was_taken_first_stops_nothing_and_blocks_nothing(runner, taken_by):
    server = runner.server()
    receipt = runner.receipt(runner.uid)
    elsewhere = runner.shared / "elsewhere"
    elsewhere.mkdir()
    if taken_by == "file":
        receipt.parent.touch()
    elif taken_by == "pipe":
        os.mkfifo(receipt.parent)
    elif taken_by == "link":
        receipt.parent.symlink_to(elsewhere)
    else:
        if os.getuid():
            pytest.skip("needs root: only it can give a directory away")
        receipt.parent.mkdir()
        # What it names must not be taken for the running census, which is killed.
        receipt.write_text(f"{server.pid}:{_started(server.pid)}\n")
        os.chown(receipt.parent, 65534, 65534)

    with pytest.raises(SandboxError, match="the receipt has no directory") as raised:
        writers.freeze(runner.manager, _SPEC, slot_ids=[], token="a" * 32)

    assert not isinstance(raised.value, writers.WritersStillStopped)
    assert server.poll() is None
    assert _state(server.pid) not in {"T", "t"}
    assert list(elsewhere.iterdir()) == []


def test_a_receipt_is_named_only_in_a_directory_of_the_sandboxs_own_slots():
    manager = ChatSandboxManager(ContainerBackend(image="img"))
    last = MCP_RUNNER_UID_BASE + _SPEC.resident_slot_capacity - 1
    assert writers.receipt_path(manager, _SPEC, last, "a" * 32) == (
        f"{SHARED_TMPFS}/snapshot-{'a' * 32}-{last}/snapshot-{'a' * 32}.receipt"
    )
    with pytest.raises(ValueError, match="no private directory"):
        writers.receipt_path(manager, _SPEC, last + 1, "a" * 32)

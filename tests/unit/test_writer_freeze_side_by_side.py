"""A freeze and a thaw reach a sandbox's identities side by side, and wait for all of them."""

from __future__ import annotations

import os
import subprocess
import threading
import time

import pytest

from cloud_agent_host.container import chat_sandbox_writers as writers
from cloud_agent_host.container.chat_sandbox import (
    MEMBER_UID_BASE,
    ChatSandboxManager,
    ChatSandboxSpec,
)
from cloud_agent_host.container.chat_sandbox_models import ACTIVATION_TMPFS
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

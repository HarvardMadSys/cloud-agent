"""The census rides one long-lived window helper per container, and says what an exec said.

The supervisor censuses every running member once a second. Each census used
to be a fresh ``docker exec`` of the window helper; it now goes to the
container's ``serve`` helper (:mod:`cloud_agent_host.container.census_channel`).
These build the real helper from ``deploy/sandbox/member-window.c`` with the
observer's socket moved to a test path, answer it from a fake observer that
reads the sender's credentials as the real one does, and pin that:

* a census over the channel reaches the observer as the same datagram, and
  comes back as the same exit status, as the exec it replaces;
* every census then comes from one helper process, where each exec was a new
  process tree that the guest observer journals;
* a helper that died or went quiet is replaced, and no census waits on it past
  the census's own timeout; and
* a member that does not answer holds up no other container's census, and no
  later census in its own.
"""

from __future__ import annotations

import contextlib
import os
import pathlib
import re
import shutil
import signal
import socket
import struct
import subprocess
import sys
import tempfile
import threading
import time
from types import SimpleNamespace
from typing import TYPE_CHECKING, Any

import pytest
from tests.unit.test_chat_sandbox import _spec

from cloud_agent_host.container import census_channel
from cloud_agent_host.container.census_channel import CensusChannels
from cloud_agent_host.container.chat_sandbox import MEMBER_UID_BASE, ChatSandboxManager
from cloud_agent_host.container.sandbox import KATA_RUNTIME, ContainerBackend, SandboxError
from cloud_agent_host.observe.guest_observer import GuestObservation, GuestObserverCursor
from cloud_agent_host.observe.member_resources import (
    MEMBER_WINDOW_DRIVER,
    MemberWindowHandle,
    MemberWindowSampler,
)
from cloud_agent_host.observe.parallel_window_census import take_censuses

if TYPE_CHECKING:
    from collections.abc import Callable, Iterator

REPO_ROOT = pathlib.Path(__file__).resolve().parents[2]
HELPER_SOURCE = REPO_ROOT / "deploy" / "sandbox" / "member-window.c"
OBSERVER_HEADER = REPO_ROOT / "deploy" / "sandbox" / "guest-observer.h"
#: The observer's window socket, which the test helper is built to use in a temporary directory.
SOCKET_DEFINE = re.compile(r'^#define FI_WINDOW_SOCKET "[^"]*"$', re.MULTILINE)
#: ``struct fi_window_request``: version, kind, uid, sample_seq, measurement_id.
REQUEST = struct.Struct("=IIII64s")
CENSUS = ["sample", "11001", "measurement-1", "7"]

#: One-shot argument lists a census path can send, and what they test: an open
#: window, a window opened, a window the observer does not know, a window
#: closed, a probe, then three the helper refuses before sending anything.
REPRESENTATIVE = [
    CENSUS,
    ["register", "11002", "measurement-2", "0"],
    ["sample", "11003", "measurement-3", "8"],
    ["close", "11001", "measurement-1"],
    ["probe", "11001"],
    ["sample", "member", "measurement-1", "9"],
    ["sample", "11001", "short", "9"],
    ["sample", "11001", "measurement-1", "9", "extra"],
]

#: A stand-in helper for failure modes the real one never has: it exits on
#: member 11001's census and never answers member 11002's.
FAKE_HELPER = """
import sys, time
for line in sys.stdin:
    uid = line.split()[1]
    if uid == "11001":
        sys.exit(3)
    if uid == "11002":
        time.sleep(3600)
    sys.stdout.write("0\\n")
    sys.stdout.flush()
"""
FAKE_COMMAND = [sys.executable, "-c", FAKE_HELPER]


@pytest.fixture(scope="module")
def built() -> Iterator[tuple[pathlib.Path, str]]:
    """The window helper, built from its source with the observer socket moved to a test path."""
    compiler = shutil.which("cc") or shutil.which("gcc") or shutil.which("clang")
    if compiler is None:
        raise AssertionError("no C compiler is available to build the window helper")
    # Short on purpose: a socket path has 108 bytes.
    root = pathlib.Path(tempfile.mkdtemp(prefix="mw", dir="/tmp"))
    socket_path = str(root / "w.sock")
    header = OBSERVER_HEADER.read_text(encoding="utf-8")
    built, replaced = SOCKET_DEFINE.subn(
        lambda _: f'#define FI_WINDOW_SOCKET "{socket_path}"', header, count=1
    )
    assert replaced == 1
    (root / "guest-observer.h").write_text(built, encoding="utf-8")
    shutil.copy(HELPER_SOURCE, root / "member-window.c")
    binary = root / "member-window"
    compiled = subprocess.run(
        # The image's own flags (deploy/sandbox/Dockerfile.agent-sandbox).
        [
            compiler,
            "-O2",
            "-Wall",
            "-Wextra",
            "-Werror",
            "-o",
            str(binary),
            str(root / "member-window.c"),
        ],
        capture_output=True,
        text=True,
        check=False,
    )
    assert compiled.returncode == 0, compiled.stderr[-2000:]
    yield binary, socket_path
    shutil.rmtree(root, ignore_errors=True)


class FakeObserver:
    """The observer's end of the window socket: it records each request and its sender.

    It reads the sender's pid from its credentials, as the real observer does
    before trusting a request, and answers each request with ``answer``'s
    status, one at a time like the real one.
    """

    def __init__(self, path: str, answer: Callable[[tuple[Any, ...]], int]) -> None:
        self.requests: list[bytes] = []
        self.senders: list[int] = []
        self._answer = answer
        with contextlib.suppress(FileNotFoundError):
            os.unlink(path)
        self._socket = socket.socket(socket.AF_UNIX, socket.SOCK_DGRAM)
        self._socket.setsockopt(socket.SOL_SOCKET, socket.SO_PASSCRED, 1)
        self._socket.bind(path)
        self._socket.settimeout(0.05)
        self._stop = threading.Event()
        self._thread = threading.Thread(target=self._serve, daemon=True)
        self._thread.start()

    def _serve(self) -> None:
        credentials = struct.Struct("=iII")
        while not self._stop.is_set():
            try:
                payload, ancillary, _flags, sender = self._socket.recvmsg(
                    4096, socket.CMSG_SPACE(credentials.size)
                )
            except TimeoutError:
                continue
            for level, kind, data in ancillary:
                if level == socket.SOL_SOCKET and kind == socket.SCM_CREDENTIALS:
                    self.senders.append(credentials.unpack(data[: credentials.size])[0])
            self.requests.append(payload)
            status = self._answer(REQUEST.unpack(payload)) if len(payload) == REQUEST.size else 1
            self._socket.sendto(struct.pack("=I", status), sender)

    def close(self) -> None:
        self._stop.set()
        self._thread.join()
        self._socket.close()


def _unknown_11003(request: tuple[Any, ...]) -> int:
    """Every request accepted, but member 11003's window: FI_WINDOW_ERR_UNKNOWN."""
    return 2 if request[2] == 11003 else 0


@pytest.fixture
def observer_at(built: tuple[pathlib.Path, str]) -> Iterator[Callable[..., FakeObserver]]:
    observers: list[FakeObserver] = []

    def start(answer: Callable[[tuple[Any, ...]], int] = _unknown_11003) -> FakeObserver:
        observers.append(FakeObserver(built[1], answer))
        return observers[-1]

    yield start
    for observer in observers:
        observer.close()


def _exits(helper: pathlib.Path, argvs: list[list[str]]) -> list[int]:
    """Each argument list's exit status as one exec of the helper, the way a census was taken."""
    return [
        subprocess.run([str(helper), *words], capture_output=True, check=False).returncode
        for words in argvs
    ]


def _starts(monkeypatch: pytest.MonkeyPatch) -> list[list[str]]:
    """Record every helper a channel starts from here on."""
    started: list[list[str]] = []
    real = subprocess.Popen

    def popen(command: list[str], **kwargs: Any) -> subprocess.Popen[bytes]:
        started.append(list(command))
        return real(command, **kwargs)

    monkeypatch.setattr(census_channel.subprocess, "Popen", popen)
    return started


def _wait_dead(pid: int) -> None:
    """Until ``pid`` has exited: a zombie its parent has not reaped yet, or gone."""
    deadline = time.monotonic() + 10
    while time.monotonic() < deadline:
        try:
            state = pathlib.Path(f"/proc/{pid}/stat").read_text().rsplit(")", 1)[1].split()[0]
        except FileNotFoundError:
            return
        if state in {"Z", "X"}:
            return
        time.sleep(0.01)
    raise AssertionError(f"process {pid} did not exit")


# -- the helper's serve form -------------------------------------------------------


def test_a_line_served_is_answered_exactly_as_the_same_exec_exits(built, observer_at) -> None:
    helper, _ = built
    observer = observer_at()
    exits = _exits(helper, REPRESENTATIVE)
    sent, observer.requests[:] = list(observer.requests), []
    served = subprocess.run(
        [str(helper), "serve"],
        input=b"".join((" ".join(words) + "\n").encode() for words in REPRESENTATIVE),
        capture_output=True,
        check=True,
    )

    assert exits == [0, 0, 1, 0, 0, 2, 2, 2]
    assert served.stdout.split() == [str(code).encode() for code in exits]
    # Byte for byte the datagrams the execs sent, so the observer writes the
    # same records: the census's output is the journal, and it follows these.
    assert observer.requests == sent
    assert len(set(observer.senders[: len(sent)])) == len(sent)
    assert len(set(observer.senders[len(sent) :])) == 1


def test_with_the_observer_down_every_request_fails_as_the_exec_did(built) -> None:
    helper, socket_path = built
    with contextlib.suppress(FileNotFoundError):
        os.unlink(socket_path)
    exits = _exits(helper, REPRESENTATIVE)
    served = subprocess.run(
        [str(helper), "serve"],
        input=b"".join((" ".join(words) + "\n").encode() for words in REPRESENTATIVE),
        capture_output=True,
        check=True,
    )

    assert exits == [1, 1, 1, 1, 1, 2, 2, 2]
    assert served.stdout.split() == [str(code).encode() for code in exits]


def test_every_line_gets_exactly_one_answer_whatever_it_holds(built, observer_at) -> None:
    helper, _ = built
    observer = observer_at()
    lines = [
        b"sample 11001 measurement-1 1\n",
        b"serve\n",
        b"\n",
        b"sample 11001 measure\x00ment-1 2\n",
        b"sample 11001 measurement-1 " + b"9" * 300 + b"\n",
        b"sample  11001 measurement-1 3\n",
        # Cut off by the end of input.
        b"sample 11001 measurement-1 4",
    ]
    served = subprocess.run(
        [str(helper), "serve"], input=b"".join(lines), capture_output=True, check=True
    )

    assert served.stdout.split() == [b"0", b"2", b"2", b"2", b"2", b"2", b"2"]
    assert len(observer.requests) == 1


# -- the channel ---------------------------------------------------------------------


def test_censuses_on_one_channel_reach_the_observer_as_the_execs_did(
    built, observer_at, monkeypatch
) -> None:
    helper, _ = built
    observer = observer_at()
    exits = _exits(helper, REPRESENTATIVE)
    sent, observer.requests[:], observer.senders[:] = list(observer.requests), [], []
    started = _starts(monkeypatch)
    channels = CensusChannels()

    statuses = [
        channels.request("asbx_01", [str(helper), "serve"], words, timeout_s=2.0)
        for words in REPRESENTATIVE * 3
    ]

    assert statuses == exits * 3
    assert observer.requests == sent * 3
    # Twenty-four requests, one process: each exec had been a new one.
    assert started == [[str(helper), "serve"]]
    assert len(set(observer.senders)) == 1
    channel = channels.pop("asbx_01")
    assert channel is not None
    channel.close()
    _wait_dead(observer.senders[0])


def test_a_request_that_would_not_split_back_is_refused_before_any_helper_starts(
    monkeypatch,
) -> None:
    started = _starts(monkeypatch)
    channels = CensusChannels()
    for words in (["sample", "11001", "measure ment", "1"], ["sample", "", "m", "1"], []):
        with pytest.raises(SandboxError):
            channels.request("asbx_01", FAKE_COMMAND, words, timeout_s=1.0)
    assert started == []


def test_a_helper_that_died_is_replaced_by_the_next_census(built, observer_at) -> None:
    helper, _ = built
    observer = observer_at()
    channels = CensusChannels()
    command = [str(helper), "serve"]

    assert channels.request("asbx_01", command, CENSUS, timeout_s=2.0) == 0
    first = observer.senders[-1]
    os.kill(first, signal.SIGKILL)
    _wait_dead(first)
    assert channels.request("asbx_01", command, CENSUS, timeout_s=2.0) == 0

    assert observer.senders[-1] != first
    channel = channels.pop("asbx_01")
    assert channel is not None
    channel.close()


def test_a_helper_that_dies_in_a_census_fails_that_census_only(monkeypatch) -> None:
    started = _starts(monkeypatch)
    channels = CensusChannels()

    with pytest.raises(SandboxError, match="exited"):
        channels.request("asbx_01", FAKE_COMMAND, CENSUS, timeout_s=5.0)
    assert (
        channels.request("asbx_01", FAKE_COMMAND, ["sample", "11003", "m-3", "1"], timeout_s=5.0)
        == 0
    )

    assert len(started) == 2
    channel = channels.pop("asbx_01")
    assert channel is not None
    channel.close()


def test_a_helper_that_goes_quiet_is_killed_and_replaced_without_waiting_past_the_timeout(
    monkeypatch,
) -> None:
    started = _starts(monkeypatch)
    channels = CensusChannels()
    quiet = ["sample", "11002", "measurement-2", "1"]

    began = time.monotonic()
    with pytest.raises(SandboxError, match="in time"):
        channels.request("asbx_01", FAKE_COMMAND, quiet, timeout_s=0.5)
    waited = time.monotonic() - began
    assert (
        channels.request("asbx_01", FAKE_COMMAND, ["sample", "11003", "m-3", "1"], timeout_s=5.0)
        == 0
    )

    # Bounded by the census's timeout plus killing and reaping the helper: a
    # generous ceiling, since a loaded machine slows the kill, never the wait.
    assert 0.5 <= waited < 3.0
    assert len(started) == 2
    channel = channels.pop("asbx_01")
    assert channel is not None
    channel.close()


def test_a_member_that_does_not_answer_holds_up_no_other_census() -> None:
    channels = CensusChannels()
    finished: dict[int, tuple[float, int | None]] = {}

    def sampler(container: str) -> MemberWindowSampler:
        def run(argv: list[str], timeout_s: float) -> subprocess.CompletedProcess[bytes]:
            status: int | None = None
            try:
                status = channels.request(container, FAKE_COMMAND, argv[1:], timeout_s=timeout_s)
                return subprocess.CompletedProcess(argv, status)
            finally:
                finished[int(argv[2])] = (time.monotonic(), status)

        # A one-second request timeout, as at a half-second interval.
        return MemberWindowSampler(run=run, interval_s=0.5)

    def window(uid: int) -> MemberWindowHandle:
        return MemberWindowHandle(
            measurement_id="measurement-1",
            uid=uid,
            cursor=None,
            opened_host_mono=0.0,
            open_scan_ms=0,
        )

    quiet, beside = sampler("asbx_quiet"), sampler("asbx_other")
    take_censuses(
        [
            [(window(11002), quiet, 1), (window(11005), quiet, 1)],
            [(window(11003), beside, 1), (window(11004), beside, 1)],
        ]
    )

    # The other container's census finished while the quiet member was still
    # being waited for; the quiet member's failed at its timeout; and the
    # member after it in its own container was still censused, on a new helper.
    assert finished[11003][0] < finished[11002][0] and finished[11004][0] < finished[11002][0]
    assert [finished[uid][1] for uid in (11002, 11005, 11003, 11004)] == [None, 0, 0, 0]
    for name in ("asbx_quiet", "asbx_other"):
        channel = channels.pop(name)
        assert channel is not None
        channel.close()


# -- the manager ---------------------------------------------------------------------


def _fake_docker(root: pathlib.Path, helper: pathlib.Path) -> tuple[pathlib.Path, pathlib.Path]:
    """A stand-in ``docker exec`` that runs the guest command with the helper built here.

    It drops the CLI's own options and the container, then the runtime's
    ``setpriv`` and non-interactive ``/bin/sh`` wrappers, so the window helper's
    path in the image becomes this test's build. Each run is one line in the
    returned log: one Docker CLI process.
    """
    calls = root / "docker-calls"
    script = root / "docker"
    script.write_text(
        "#!/bin/sh\n"
        f"printf '%s\\n' \"$*\" >> '{calls}'\n"
        "shift\n"
        'while :; do case "$1" in --interactive|--tty) shift;; '
        "--user|--workdir|--env) shift 2;; *) break;; esac; done\n"
        "shift\n"
        '[ "$1" = /usr/bin/setpriv ] && shift 3\n'
        '[ "$1" = /bin/sh ] && shift 4\n'
        "shift\n"
        f"exec '{helper}' \"$@\"\n",
        encoding="utf-8",
    )
    script.chmod(0o755)
    return script, calls


class _Controller:
    """Opens an available observation for every begin, and finishes it."""

    def begin(
        self, *, user_uid: int, measurement_id: str | None = None, **_: Any
    ) -> GuestObserverCursor:
        return GuestObserverCursor(
            uid=user_uid, observer_pid=91, offset=0, available=True, measurement_id=measurement_id
        )

    def finish(self, _cursor: GuestObserverCursor) -> GuestObservation:
        return GuestObservation(
            source="kata-guest-ebpf-v1", complete=True, lost_events=0, truncated=False
        )


def test_the_manager_takes_every_census_on_one_exec_until_the_containers_last_window_closes(
    built, observer_at, monkeypatch, tmp_path
) -> None:
    helper, _ = built
    observer = observer_at()
    docker, calls = _fake_docker(tmp_path, helper)
    manager = ChatSandboxManager(
        ContainerBackend(image="registry/agent:1", runtime=KATA_RUNTIME, docker_binary=str(docker))
    )
    monkeypatch.setattr(
        manager.exact,
        "exec_target",
        lambda _spec, _expected=None, **_kwargs: (SimpleNamespace(container_id="c0ffee"), None),
    )
    monkeypatch.setattr(
        manager, "_guest_observer_controller", lambda _spec, **_kwargs: _Controller()
    )
    spec = _spec()
    uid = str(MEMBER_UID_BASE)

    def window(verb: str, *extra: str) -> int:
        argv = [MEMBER_WINDOW_DRIVER, verb, uid, "measurement-1", *extra]
        return manager.member_window_request(spec, argv, timeout_s=2.0).returncode

    cursor = manager.begin_guest_observation(spec, user_uid=MEMBER_UID_BASE, measurement_id="m")
    assert window("register", "0") == 0
    assert [window("sample", str(sequence)) for sequence in range(1, 31)] == [0] * 30
    assert window("close") == 0
    helpers = set(observer.senders)
    manager.finish_guest_observation(spec, cursor)
    assert window("sample", "31") == 0

    lines = calls.read_text(encoding="utf-8").splitlines()
    # One exec each for register and close, one for thirty censuses, and one
    # more for the census after the container's last window closed its helper.
    assert len(lines) == 4
    assert [line.endswith(f"{MEMBER_WINDOW_DRIVER} serve") for line in lines] == [
        False,
        True,
        False,
        True,
    ]
    assert "--interactive" in lines[1].split() and "/bin/sh" not in lines[1].split()
    assert len(helpers) == 3
    for pid in helpers:
        _wait_dead(pid)
    channel = manager._census_channels.pop(spec.container_name)
    assert channel is not None
    channel.close()

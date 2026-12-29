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
  the census's own timeout, which is never shorter than the helper's own wait
  for the observer;
* a member that does not answer holds up no other container's census, and no
  later census in its own, and neither does a channel that is slow to start;
  and
* a channel starts only while a window is open in its container: a census
  still queued when the container's last window closes starts nothing, and the
  manager's shutdown closes every channel left.
"""

from __future__ import annotations

import asyncio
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

from cloud_agent_host import sandbox_manager
from cloud_agent_host.container import census_channel
from cloud_agent_host.container.census_channel import MIN_REQUEST_TIMEOUT_S, CensusChannels
from cloud_agent_host.container.chat_sandbox import ChatSandboxManager
from cloud_agent_host.container.chat_sandbox_models import MEMBER_UID_BASE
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
#: member 11001's census, never answers member 11002's, and answers member
#: 11006's only after a pause, as the real one does for a slow observer.
FAKE_HELPER = """
import sys, time
for line in sys.stdin:
    uid = line.split()[1]
    if uid == "11001":
        sys.exit(3)
    if uid == "11002":
        time.sleep(3600)
    if uid == "11006":
        time.sleep(0.3)
    sys.stdout.write("0\\n")
    sys.stdout.flush()
"""
FAKE_COMMAND = [sys.executable, "-c", FAKE_HELPER]
#: A census floor short enough to wait out, for tests of what happens at it.
SHORT_FLOOR_S = 0.2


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


def _opened(*keys: str) -> CensusChannels:
    """Channels with a window open on each of ``keys``, as the manager opens them."""
    channels = CensusChannels()
    for key in keys:
        channels.open(key)
    return channels


class _Starts:
    """Every helper a channel starts from here on: its command and its process.

    Each start of the ``held`` command waits, once it has begun, until
    ``release`` is set; any other command starts at once.
    """

    def __init__(self, monkeypatch: pytest.MonkeyPatch, held: list[str] | None = None) -> None:
        self.commands: list[list[str]] = []
        self.processes: list[subprocess.Popen[bytes]] = []
        self.entered = threading.Event()
        self.release = threading.Event()
        real = subprocess.Popen

        def popen(command: list[str], **kwargs: Any) -> subprocess.Popen[bytes]:
            self.commands.append(list(command))
            if list(command) == held:
                self.entered.set()
                assert self.release.wait(10)
            process = real(command, **kwargs)
            self.processes.append(process)
            return process

        monkeypatch.setattr(census_channel.subprocess, "Popen", popen)


def _starts(monkeypatch: pytest.MonkeyPatch) -> list[list[str]]:
    """Record every helper a channel starts from here on."""
    return _Starts(monkeypatch).commands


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
    channels = _opened("asbx_01")

    statuses = [
        channels.request("asbx_01", [str(helper), "serve"], words, timeout_s=2.0)
        for words in REPRESENTATIVE * 3
    ]

    assert exits == [0, 0, 1, 0, 0, 2, 2, 2]
    assert statuses == exits * 3
    # Byte for byte the datagrams the execs sent, so the observer writes the
    # same records: the census's output is the journal, and it follows these.
    assert observer.requests == sent * 3
    # Twenty-four requests, one process: each exec had been a new one.
    assert started == [[str(helper), "serve"]]
    assert len(set(observer.senders)) == 1
    channels.close_all()
    _wait_dead(observer.senders[0])


def test_a_request_that_would_not_split_back_is_refused_before_any_helper_starts(
    monkeypatch,
) -> None:
    started = _starts(monkeypatch)
    channels = _opened("asbx_01")
    for words in (["sample", "11001", "measure ment", "1"], ["sample", "", "m", "1"], []):
        with pytest.raises(SandboxError):
            channels.request("asbx_01", FAKE_COMMAND, words, timeout_s=1.0)
    assert started == []


def test_a_helper_that_died_is_replaced_by_the_next_census(built, observer_at) -> None:
    helper, _ = built
    observer = observer_at()
    channels = _opened("asbx_01")
    command = [str(helper), "serve"]

    assert channels.request("asbx_01", command, CENSUS, timeout_s=2.0) == 0
    first = observer.senders[-1]
    os.kill(first, signal.SIGKILL)
    _wait_dead(first)
    assert channels.request("asbx_01", command, CENSUS, timeout_s=2.0) == 0

    assert observer.senders[-1] != first
    channels.close_all()


def test_a_helper_that_dies_in_a_census_fails_that_census_only(monkeypatch) -> None:
    started = _starts(monkeypatch)
    channels = _opened("asbx_01")

    with pytest.raises(SandboxError, match="exited"):
        channels.request("asbx_01", FAKE_COMMAND, CENSUS, timeout_s=5.0)
    assert (
        channels.request("asbx_01", FAKE_COMMAND, ["sample", "11003", "m-3", "1"], timeout_s=5.0)
        == 0
    )

    assert len(started) == 2
    channels.close_all()


def test_a_helper_that_goes_quiet_is_killed_and_replaced_without_waiting_past_the_timeout(
    monkeypatch,
) -> None:
    monkeypatch.setattr(census_channel, "MIN_REQUEST_TIMEOUT_S", SHORT_FLOOR_S)
    started = _starts(monkeypatch)
    channels = _opened("asbx_01")
    quiet = ["sample", "11002", "measurement-2", "1"]

    began = time.monotonic()
    with pytest.raises(SandboxError, match="in time"):
        channels.request("asbx_01", FAKE_COMMAND, quiet, timeout_s=SHORT_FLOOR_S)
    waited = time.monotonic() - began
    assert (
        channels.request("asbx_01", FAKE_COMMAND, ["sample", "11003", "m-3", "1"], timeout_s=5.0)
        == 0
    )

    # Bounded by the census's timeout plus killing and reaping the helper: a
    # generous ceiling, since a loaded machine slows the kill, never the wait.
    assert SHORT_FLOOR_S <= waited < SHORT_FLOOR_S + 2.5
    assert len(started) == 2
    channels.close_all()


def test_a_census_is_not_given_up_before_the_helper_has_had_its_own_wait(monkeypatch) -> None:
    """A census asked with a shorter timeout still waits out the observer's slow answer.

    Giving up first would cost the channel -- killed, so the late answer cannot
    be taken for the next request's -- and the next census a new exec.
    """
    started = _starts(monkeypatch)
    channels = _opened("asbx_01")
    slow = ["sample", "11006", "measurement-6", "1"]

    assert [channels.request("asbx_01", FAKE_COMMAND, slow, timeout_s=0.1) for _ in range(2)] == [
        0,
        0,
    ]

    assert len(started) == 1
    channels.close_all()


def test_the_shortest_census_wait_covers_the_helpers_own() -> None:
    defined = re.search(
        r"^#define REQUEST_TIMEOUT_MS (\d+)$", HELPER_SOURCE.read_text(encoding="utf-8"), re.M
    )
    assert defined is not None
    assert int(defined.group(1)) == census_channel.HELPER_ANSWER_TIMEOUT_S * 1000
    assert MIN_REQUEST_TIMEOUT_S > census_channel.HELPER_ANSWER_TIMEOUT_S


def test_a_member_that_does_not_answer_holds_up_no_other_census() -> None:
    channels = _opened("asbx_quiet", "asbx_other")
    finished: dict[int, tuple[float, int | None]] = {}

    def sampler(container: str) -> MemberWindowSampler:
        def run(argv: list[str], timeout_s: float) -> subprocess.CompletedProcess[bytes]:
            status: int | None = None
            try:
                status = channels.request(container, FAKE_COMMAND, argv[1:], timeout_s=timeout_s)
                return subprocess.CompletedProcess(argv, status)
            finally:
                finished[int(argv[2])] = (time.monotonic(), status)

        # A one-second census timeout, as at a half-second interval, which the
        # channel stretches to the helper's own wait (MIN_REQUEST_TIMEOUT_S).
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
    channels.close_all()


def test_a_container_with_no_window_open_starts_no_helper(monkeypatch) -> None:
    started = _starts(monkeypatch)
    channels = CensusChannels()
    census = ["sample", "11003", "m-3", "1"]

    with pytest.raises(SandboxError, match="no member window"):
        channels.request("asbx_01", FAKE_COMMAND, census, timeout_s=5.0)
    channels.open("asbx_01")
    assert channels.request("asbx_01", FAKE_COMMAND, census, timeout_s=5.0) == 0
    retired = channels.retire("asbx_01")
    assert retired is not None
    retired.close()
    with pytest.raises(SandboxError, match="no member window"):
        channels.request("asbx_01", FAKE_COMMAND, census, timeout_s=5.0)
    # Until a window opens there again.
    channels.open("asbx_01")
    assert channels.request("asbx_01", FAKE_COMMAND, census, timeout_s=5.0) == 0

    assert len(started) == 2
    channels.close_all()


def test_a_channel_still_starting_when_its_last_window_closes_is_closed_not_kept(
    monkeypatch,
) -> None:
    starts = _Starts(monkeypatch, held=FAKE_COMMAND)
    channels = _opened("asbx_01")
    refused: list[str] = []

    def census() -> None:
        try:
            channels.request(
                "asbx_01", FAKE_COMMAND, ["sample", "11003", "m-3", "1"], timeout_s=5.0
            )
        except SandboxError as exc:
            refused.append(str(exc))

    thread = threading.Thread(target=census)
    thread.start()
    try:
        assert starts.entered.wait(10)
        assert channels.retire("asbx_01") is None
    finally:
        starts.release.set()
    thread.join(10)

    assert refused == ["no member window is open in this container"]
    assert len(starts.processes) == 1
    # Started after its name was retired, then closed and reaped, not kept.
    assert starts.processes[0].returncode is not None
    assert channels.retire("asbx_01") is None


def test_a_channel_slow_to_start_holds_up_no_other_containers_census(monkeypatch) -> None:
    slow = [*FAKE_COMMAND, "slow"]
    starts = _Starts(monkeypatch, held=slow)
    channels = _opened("asbx_slow", "asbx_other")
    census = ["sample", "11003", "m-3", "1"]
    answers: dict[str, int] = {}

    def ask(key: str, command: list[str]) -> threading.Thread:
        def run() -> None:
            answers[key] = channels.request(key, command, census, timeout_s=5.0)

        thread = threading.Thread(target=run)
        thread.start()
        return thread

    slow_census = ask("asbx_slow", slow)
    try:
        assert starts.entered.wait(10)
        ask("asbx_other", FAKE_COMMAND).join(5)
        # Answered while the other container's helper was still starting.
        assert answers == {"asbx_other": 0}
    finally:
        starts.release.set()
    slow_census.join(10)

    assert answers == {"asbx_other": 0, "asbx_slow": 0}
    channels.close_all()


def test_a_census_waiting_on_its_own_containers_start_gives_up_at_its_deadline(
    monkeypatch,
) -> None:
    monkeypatch.setattr(census_channel, "MIN_REQUEST_TIMEOUT_S", SHORT_FLOOR_S)
    starts = _Starts(monkeypatch, held=FAKE_COMMAND)
    channels = _opened("asbx_01")
    census = ["sample", "11003", "m-3", "1"]
    answers: list[int] = []
    first = threading.Thread(
        target=lambda: answers.append(
            channels.request("asbx_01", FAKE_COMMAND, census, timeout_s=5.0)
        )
    )
    first.start()
    try:
        assert starts.entered.wait(10)
        began = time.monotonic()
        with pytest.raises(SandboxError, match="still starting"):
            channels.request("asbx_01", FAKE_COMMAND, census, timeout_s=0.1)
        waited = time.monotonic() - began
    finally:
        starts.release.set()
    first.join(10)

    assert SHORT_FLOOR_S <= waited < SHORT_FLOOR_S + 2.0
    # The start it waited on went on to answer its own census.
    assert answers == [0]
    assert len(starts.processes) == 1
    channels.close_all()


def test_a_census_that_times_out_behind_another_keeps_the_channel(monkeypatch) -> None:
    monkeypatch.setattr(census_channel, "MIN_REQUEST_TIMEOUT_S", SHORT_FLOOR_S)
    started = _starts(monkeypatch)
    channels = _opened("asbx_01")
    census = ["sample", "11003", "m-3", "1"]
    assert channels.request("asbx_01", FAKE_COMMAND, census, timeout_s=5.0) == 0
    channel = channels._channels["asbx_01"]

    # Another census holds the channel for all of this one's wait.
    with channel._lock, pytest.raises(SandboxError, match="busy"):
        channels.request("asbx_01", FAKE_COMMAND, census, timeout_s=0.1)
    # Still the container's channel: detached, it would be a live helper that
    # nothing closes.
    assert channels.request("asbx_01", FAKE_COMMAND, census, timeout_s=5.0) == 0

    assert len(started) == 1
    channels.close_all()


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


def _manager(
    tmp_path: pathlib.Path, helper: pathlib.Path, monkeypatch: pytest.MonkeyPatch
) -> tuple[ChatSandboxManager, pathlib.Path]:
    """A Kata manager whose ``docker exec`` runs the helper built here, and its call log."""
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
    return manager, calls


def _serves(calls: pathlib.Path) -> list[bool]:
    """For each Docker CLI process so far, whether it started a ``serve`` helper."""
    return [
        line.endswith(f"{MEMBER_WINDOW_DRIVER} serve")
        for line in calls.read_text(encoding="utf-8").splitlines()
    ]


def test_the_manager_takes_every_census_on_one_exec_until_the_containers_last_window_closes(
    built, observer_at, monkeypatch, tmp_path
) -> None:
    helper, _ = built
    observer = observer_at()
    manager, calls = _manager(tmp_path, helper, monkeypatch)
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
    # The container's last window closed its helper, and a census after that
    # starts no other: nothing would ever close it.
    with pytest.raises(SandboxError, match="no member window"):
        window("sample", "31")

    # One exec each for register and close, and one for thirty censuses.
    assert _serves(calls) == [False, True, False]
    lines = calls.read_text(encoding="utf-8").splitlines()
    assert "--interactive" in lines[1].split() and "/bin/sh" not in lines[1].split()
    assert len(helpers) == 3
    for pid in helpers:
        _wait_dead(pid)


def test_a_census_in_flight_when_the_containers_last_window_closes_starts_no_helper(
    built, observer_at, monkeypatch, tmp_path
) -> None:
    """The census loop took a census before the turn ended; it arrives once the window closed.

    Started then, its helper would stay beside the idle container: closing a
    container's channel is the release of its last cursor, which has happened.
    """
    helper, _ = built
    observer = observer_at()
    manager, calls = _manager(tmp_path, helper, monkeypatch)
    spec = _spec()
    sampler = MemberWindowSampler(
        run=lambda argv, timeout_s: manager.member_window_request(spec, argv, timeout_s=timeout_s)
    )
    cursor = manager.begin_guest_observation(spec, user_uid=MEMBER_UID_BASE, measurement_id="m")
    register = [MEMBER_WINDOW_DRIVER, "register", str(MEMBER_UID_BASE), "measurement-1"]
    assert manager.member_window_request(spec, register, timeout_s=2.0).returncode == 0
    handle = MemberWindowHandle(
        measurement_id="measurement-1",
        uid=MEMBER_UID_BASE,
        cursor=cursor,
        opened_host_mono=time.monotonic(),
        open_scan_ms=0,
    )
    assert sampler.sample(handle, 1)
    # The next census reaches the manager and is held there, before its
    # container's channel, while the turn closes the window and its cursor.
    reached, release = threading.Event(), threading.Event()
    channels = manager._census_channels
    request = channels.request

    def held(*args: Any, **kwargs: Any) -> int:
        reached.set()
        assert release.wait(10)
        return request(*args, **kwargs)

    monkeypatch.setattr(channels, "request", held)
    taken: list[bool] = []
    census = threading.Thread(target=lambda: taken.append(sampler.sample(handle, 2)))
    census.start()
    try:
        assert reached.wait(10)
        sampler.close(handle)
        manager.finish_guest_observation(spec, cursor)
    finally:
        release.set()
    census.join(10)

    assert taken == [False]
    # Register, the one helper, close: nothing started after the window closed.
    assert _serves(calls) == [False, True, False]
    for pid in set(observer.senders):
        _wait_dead(pid)


def test_the_managers_shutdown_closes_every_census_channel_after_the_supervisor(
    monkeypatch,
) -> None:
    starts = _Starts(monkeypatch)
    manager = ChatSandboxManager(ContainerBackend(image="registry/agent:1", runtime=KATA_RUNTIME))
    channels = manager._census_channels
    census = ["sample", "11003", "m-3", "1"]
    for key in ("asbx_01", "asbx_02"):
        channels.open(key)
        assert channels.request(key, FAKE_COMMAND, census, timeout_s=5.0) == 0
    events: list[str] = []
    close_channels = manager.close_census_channels

    def closed_channels() -> None:
        events.append("census_channels.close")
        close_channels()

    async def sealed() -> None:
        events.append("endpoint_calls.seal")

    monkeypatch.setattr(manager, "close_census_channels", closed_channels)
    context = SimpleNamespace(
        deletion_backup=SimpleNamespace(
            end_transfers=lambda: events.append("deletion_backup.end_transfers")
        ),
        endpoint_calls=SimpleNamespace(seal_and_wait=sealed),
        command_pool=SimpleNamespace(shutdown=lambda wait: None),
        owner_pool=SimpleNamespace(shutdown=lambda wait: None),
        archive_pool=SimpleNamespace(shutdown=lambda wait: None),
        preparation_pool=SimpleNamespace(shutdown=lambda wait: None),
        container_pool=SimpleNamespace(shutdown=lambda wait: None),
        stop_pool=SimpleNamespace(shutdown=lambda wait: None),
        incidents=SimpleNamespace(close=lambda: None),
        supervisor_start=SimpleNamespace(ready=True),
        supervisor=SimpleNamespace(
            refuse_waiting_stops=lambda: None,
            close=lambda: events.append("supervisor.close"),
        ),
        archive_controller=None,
        retained_manager=manager,
    )

    asyncio.run(
        sandbox_manager._shut_down(
            context,  # type: ignore[arg-type]
            archive_started=False,
            terminals_started=False,
            resource_collector=None,
        )
    )

    # A deletion's export or upload may take hours, and would hold the calls open for as long.
    assert events == [
        "deletion_backup.end_transfers",
        "endpoint_calls.seal",
        "supervisor.close",
        "census_channels.close",
    ]
    assert len(starts.processes) == 2
    assert all(process.returncode is not None for process in starts.processes)
    with pytest.raises(SandboxError, match="no member window"):
        channels.request("asbx_01", FAKE_COMMAND, census, timeout_s=5.0)

"""The one exec a member's prompt waits for in a Kata guest.

It names the member's processes, which the turn's end reaps against, fences the
observer's journal, and only then opens the member's window.
"""

from __future__ import annotations

import json
import os
import subprocess
import sys
from dataclasses import replace
from types import SimpleNamespace
from typing import TYPE_CHECKING, Any

import pytest
from tests.unit.test_chat_sandbox import _spec
from tests.unit.test_guest_observer import (
    _begun,
    _LocalObserver,
    _never_restarted,
    _snapshot,
    local_observer,  # noqa: F401 - a fixture
)
from tests.unit.test_member_process_reaper import HELPER as REAPER

from cloud_agent_host.container.chat_sandbox import ChatSandboxManager
from cloud_agent_host.container.chat_sandbox_models import MEMBER_UID_BASE
from cloud_agent_host.container.sandbox import KATA_RUNTIME, ContainerBackend, SandboxError
from cloud_agent_host.observe import guest_observer
from cloud_agent_host.observe.guest_observer import (
    GuestObserverController,
    GuestObserverStatus,
    GuestTurnStart,
    MemberCensusError,
)
from cloud_agent_host.observe.member_resources import MEMBER_WINDOW_DRIVER

if TYPE_CHECKING:
    from collections.abc import Callable
    from pathlib import Path

_MEASUREMENT = "measurement-1"
_OPENING = _snapshot(status=GuestObserverStatus(91, 20, 8, 4, 2, 100, 7, 19), journal_size=100)
_FENCE = _snapshot(status=GuestObserverStatus(91, 22, 9, 5, 2, 180, 7, 19), journal_size=180)

#: Stands in for the window helper: notes what the observer had published when it ran, and
#: journals a line of its own, as the opening census is.
_DRIVER = """#!{python}
import json, sys
status = json.load(open({status!r}))
with open({events!r}, "ab") as journal:
    before = journal.seek(0, 2)
    journal.write(b"opening census\\n")
with open({log!r}, "a") as log:
    log.write(json.dumps(dict(argv=sys.argv[1:], poll_seq=status["poll_seq"], journal=before)) + "\\n")
sys.exit({code})
"""


class _Guest:
    """The turn script run here, unmodified, on a local observer and window helper."""

    def __init__(self, observer: _LocalObserver, root: Path, *, window_exit: int = 0) -> None:
        self.observer = observer
        self.log = root / "window-requests"
        self.log.write_text("")
        self.driver = root / "member-window"
        self.driver.write_text(
            _DRIVER.format(
                python=sys.executable,
                status=str(observer.status_path),
                events=str(observer.events_path),
                log=str(self.log),
                code=window_exit,
            )
        )
        self.driver.chmod(0o755)

    def capture(self, argv: list[str], timeout_s: float) -> subprocess.CompletedProcess[bytes]:
        return self.observer.capture(
            [str(self.driver) if item == MEMBER_WINDOW_DRIVER else item for item in argv],
            timeout_s,
        )

    def requests(self) -> list[dict[str, Any]]:
        return [json.loads(line) for line in self.log.read_text().splitlines()]


def _processes(payload: bytes) -> tuple[tuple[int, int], ...]:
    """The reaper's reading of a census, for any number of processes.

    A member may have 4,096. This census counts the user who runs the tests, whose web builds and
    test runs can come to more on a machine with many cores.
    """
    lines = payload.splitlines(keepends=True)
    return tuple(
        process
        for start in range(0, len(lines), 1000)
        for process in ChatSandboxManager._parse_member_processes(
            b"".join(lines[start : start + 1000])
        )
    )


def _start(
    capture: Callable[[list[str], float], Any], *, uid: int | None = None, idle: bool = True
) -> GuestTurnStart:
    controller = GuestObserverController(capture=capture, privileged=_never_restarted)
    return controller.begin_turn(
        user_uid=os.getuid() if uid is None else uid,
        idle=idle,
        measurement_id=_MEASUREMENT,
        parse_processes=_processes,
    )


def _reply(
    *, census: str = "42 1000\n", window: dict[str, Any] | None = None, fence: Any = _FENCE
) -> SimpleNamespace:
    """The turn script's whole output, as a guest that opened the window prints it."""
    lines = [
        json.dumps({"guest_mono_ns": 1_000, "processes": census}).encode(),
        _begun(_OPENING, fence).stdout.rstrip(b"\n"),
        json.dumps(
            window or {"window_opened": True, "started_ns": 2_000, "guest_mono_ns": 3_000}
        ).encode(),
    ]
    return SimpleNamespace(returncode=0, stdout=b"\n".join([*lines, b""]), stderr=b"")


def test_one_exec_takes_the_census_the_fence_and_then_the_window(local_observer, tmp_path):  # noqa: F811
    guest = _Guest(local_observer, tmp_path)

    start = _start(guest.capture)

    assert len(local_observer.execs) == 1
    assert start.cursor.available, start.cursor.detail
    assert start.window_opened
    [request] = guest.requests()
    assert request["argv"] == ["register", str(os.getuid()), _MEASUREMENT]
    # The window opened on a fence already taken: the opening census is in its slice.
    assert request["poll_seq"] >= start.cursor.poll_seq
    assert request["journal"] >= start.cursor.offset
    census, opening, fence, window = map(json.loads, local_observer.outputs[0].splitlines())
    assert (
        census["guest_mono_ns"]
        <= opening["guest_mono_ns"]
        <= fence["guest_mono_ns"]
        <= window["started_ns"]
    )


def test_the_census_names_processes_as_the_reaper_does(local_observer, tmp_path):  # noqa: F811
    """The turn's end hands these pairs to the reaper, which kills what they do not name."""
    guest = _Guest(local_observer, tmp_path)

    start = _start(guest.capture)
    reaper = subprocess.run(
        [sys.executable, "-I", str(REAPER), "capture", str(os.getuid())],
        capture_output=True,
        check=True,
    )

    # This machine's other processes come and go; these two outlive both reads.
    lasting = {os.getpid(), local_observer.pid}
    kept = _processes(reaper.stdout)
    assert start.processes is not None
    assert {item for item in start.processes if item[0] in lasting} == {
        item for item in kept if item[0] in lasting
    }
    assert lasting <= {pid for pid, _started in start.processes}


def test_another_members_processes_are_not_in_the_census(local_observer, tmp_path):  # noqa: F811
    start = _start(_Guest(local_observer, tmp_path).capture, uid=MEMBER_UID_BASE + 77)

    assert start.processes == ()


def test_a_failed_census_asks_the_observer_for_nothing(local_observer, tmp_path, monkeypatch):  # noqa: F811
    guest = _Guest(local_observer, tmp_path)
    broken = guest_observer.TURN_SCRIPT.replace("os.listdir('/proc')", "os.listdir('/no-proc')")
    assert broken != guest_observer.TURN_SCRIPT
    monkeypatch.setattr(guest_observer, "TURN_SCRIPT", broken)

    with pytest.raises(MemberCensusError, match="no-proc"):
        _start(guest.capture)

    assert len(local_observer.execs) == 1
    assert len(local_observer.outputs[0].splitlines()) == 1
    assert guest.requests() == []


@pytest.mark.parametrize("census", ["1 5\n", "42 1000\n42 1001\n", "42\n"])
def test_a_census_the_reaper_would_refuse_is_no_baseline(census):
    execs: list[list[str]] = []

    def capture(argv, _timeout_s):
        execs.append(argv)
        return _reply(census=census)

    with pytest.raises(MemberCensusError):
        _start(capture)

    # The guest had opened the window by then, so it is closed again.
    assert execs[1:] == [[MEMBER_WINDOW_DRIVER, "close", str(os.getuid()), _MEASUREMENT]]


def test_no_window_opens_without_a_fence(local_observer, tmp_path):  # noqa: F811
    """The observer answers the first read and then stalls; the census still stands."""
    local_observer.polling.clear()
    guest = _Guest(local_observer, tmp_path)

    start = _start(guest.capture)

    assert start.cursor.available is False
    assert "did not advance" in (start.cursor.detail or "")
    assert start.processes
    assert start.window_opened is False
    assert guest.requests() == []
    assert len(local_observer.execs) == 1


def test_a_window_that_did_not_open_leaves_the_fence_usable(local_observer, tmp_path):  # noqa: F811
    start = _start(_Guest(local_observer, tmp_path, window_exit=1).capture)

    assert start.cursor.available, start.cursor.detail
    assert start.window_opened is False


def test_a_refused_exec_is_no_census_at_all():
    """Docker prints some refusals where the census would be."""
    refused = SimpleNamespace(
        returncode=126, stdout=b"OCI runtime exec failed: exec failed\n", stderr=b""
    )

    start = _start(lambda *_args: refused, idle=False)

    assert start.processes is None
    assert start.cursor.available is False


@pytest.mark.parametrize("cut", ["refused-by-the-host", "exec-cut-off"])
def test_a_window_whose_fence_is_not_usable_is_closed(cut):
    execs: list[list[str]] = []

    def capture(argv, _timeout_s):
        execs.append(argv)
        if argv[0] == MEMBER_WINDOW_DRIVER:
            return SimpleNamespace(returncode=0, stdout=b"", stderr=b"")
        if cut == "exec-cut-off":
            raise SandboxError("chat sandbox exec failed: timed out")
        # A poll too early for this host, whatever the guest made of it.
        return _reply(fence=replace(_FENCE, status=replace(_FENCE.status, poll_seq=21)))

    start = _start(capture)

    assert start.cursor.available is False
    assert start.window_opened is False
    assert execs[1:] == [[MEMBER_WINDOW_DRIVER, "close", str(os.getuid()), _MEASUREMENT]]


def test_a_helper_started_first_gets_a_census_of_its_own_exec(monkeypatch):
    """Starting it takes seconds; an older baseline would reap what the member began meanwhile."""
    missing = SimpleNamespace(
        returncode=1,
        stdout=b'{"guest_mono_ns":1,"processes":"42 1000\\n"}\n',
        stderr=b"RuntimeError: observer process is not alive",
    )
    answers = [missing, _reply(census="42 1000\n43 2000\n")]
    controller = GuestObserverController(
        capture=lambda *_args: answers.pop(0), privileged=_never_restarted
    )
    ensured: list[str] = []
    monkeypatch.setattr(controller, "ensure", lambda: ensured.append("ensure"))

    start = controller.begin_turn(
        user_uid=11003,
        idle=True,
        measurement_id=_MEASUREMENT,
        parse_processes=ChatSandboxManager._parse_member_processes,
    )

    assert ensured == ["ensure"]
    assert start.cursor.available, start.cursor.detail
    assert start.processes == ((42, 1000), (43, 2000))


def test_a_census_from_before_the_helper_was_started_is_not_kept(monkeypatch):
    """With the later exec cut off, the caller has to take a census of its own."""
    answers = [
        SimpleNamespace(
            returncode=1, stdout=b'{"guest_mono_ns":1,"processes":"42 1000\\n"}\n', stderr=b"gone"
        )
    ]

    def capture(argv, _timeout_s):
        if answers:
            return answers.pop(0)
        raise SandboxError("chat sandbox exec failed: timed out")

    controller = GuestObserverController(capture=capture, privileged=_never_restarted)
    monkeypatch.setattr(controller, "ensure", lambda: None)

    start = controller.begin_turn(
        user_uid=11003,
        idle=True,
        measurement_id=_MEASUREMENT,
        parse_processes=ChatSandboxManager._parse_member_processes,
    )

    assert start.processes is None
    assert start.cursor.available is False


def test_what_runs_around_the_fence_does_not_widen_its_clock_error():
    """The guest timed 90 of the exec's 100 ms: 40 before the fence and 50 after it."""
    offset, error = guest_observer._clock_bridge(
        10_000_000_000, 10_100_000_000, 1_000_000_000, 1_040_000_000, 1_090_000_000
    )

    assert error == 5_000_000
    assert 1_040_000_000 + offset == 10_045_000_000


# -- the manager ---------------------------------------------------------------------


def _manager(monkeypatch, capture: Callable[[list[str], float], Any]):
    """A Kata manager, and the UID and command of each of its execs."""
    manager = ChatSandboxManager(ContainerBackend(image="registry/agent:1", runtime=KATA_RUNTIME))
    execs: list[tuple[int, list[str]]] = []

    def exec_capture(_spec, argv, *, timeout_s, user_uid, **_kwargs):
        execs.append((user_uid, argv))
        return capture(argv, timeout_s)

    monkeypatch.setattr(manager.commands, "exec_capture", exec_capture)
    monkeypatch.setattr(manager, "ensure_member_process_reaper", lambda _spec: None)
    return manager, execs


def _begin(manager: ChatSandboxManager):
    return manager.begin_guest_turn(
        _spec(), slot_id=0, user_uid=MEMBER_UID_BASE, measurement_id=_MEASUREMENT
    )


def test_a_kata_turn_starts_with_one_exec_of_guest_root(monkeypatch):
    """A process of the member's own UID would be billed to its window."""
    manager, execs = _manager(monkeypatch, lambda *_args: _reply())

    processes, start = _begin(manager)

    assert [uid for uid, _argv in execs] == [0]
    assert processes == ((42, 1000),)
    assert start.cursor.available and start.window_opened
    with manager._guest_observers.container(_spec().container_name) as observers:
        assert observers.active, "the open cursor forbids a sibling's turn to restart the observer"


def test_an_exec_that_returned_no_census_is_followed_by_one_that_must(monkeypatch):
    """Observation may fail without failing the turn; the baseline may not."""
    census = [
        SimpleNamespace(returncode=0, stdout=b"42 1000\n", stderr=b""),
        SimpleNamespace(returncode=1, stdout=b"", stderr=b"cannot enumerate"),
    ]

    def capture(argv, _timeout_s):
        if "capture" in argv:
            return census.pop(0)
        if argv[0] == MEMBER_WINDOW_DRIVER:
            return SimpleNamespace(returncode=0, stdout=b"", stderr=b"")
        raise SandboxError("chat sandbox exec failed: timed out")

    manager, _execs = _manager(monkeypatch, capture)

    processes, start = _begin(manager)
    assert processes == ((42, 1000),)
    assert start.cursor.available is False

    with pytest.raises(SandboxError, match="member process census failed"):
        _begin(manager)


def test_a_census_the_guest_could_not_take_fails_the_turn(monkeypatch):
    manager, _execs = _manager(
        monkeypatch,
        lambda *_args: SimpleNamespace(
            returncode=0, stdout=b'{"guest_mono_ns":1,"error":"cannot read"}\n', stderr=b""
        ),
    )

    with pytest.raises(SandboxError, match="member process census failed: cannot read"):
        _begin(manager)

    with manager._guest_observers.container(_spec().container_name) as observers:
        assert not observers.active


def test_a_container_without_its_reaper_is_refused_before_anything_opens(monkeypatch):
    manager, execs = _manager(monkeypatch, lambda *_args: _reply())

    def refuse(_spec):
        raise SandboxError("chat sandbox has no root-owned member-process-reaper")

    monkeypatch.setattr(manager, "ensure_member_process_reaper", refuse)

    with pytest.raises(SandboxError, match="member-process-reaper"):
        _begin(manager)

    assert execs == []

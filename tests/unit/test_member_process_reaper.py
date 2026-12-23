"""The immutable in-sandbox boundary for per-turn background processes."""

from __future__ import annotations

import errno
import importlib.util
import os
import signal
import subprocess
import sys
from importlib.machinery import SourceFileLoader
from pathlib import Path

import pytest
from tests.support.named_processes import NAMES, NamedProcesses, named_processes as named_processes

needs_proc = pytest.mark.skipif(not Path("/proc/self/stat").exists(), reason="needs /proc")

REPO_ROOT = Path(__file__).resolve().parents[2]
HELPER = REPO_ROOT / "deploy" / "sandbox" / "member-process-reaper"
DOCKERFILE = REPO_ROOT / "deploy" / "sandbox" / "Dockerfile.agent-sandbox"


def _load_helper():
    loader = SourceFileLoader("member_process_reaper", str(HELPER))
    spec = importlib.util.spec_from_loader(loader.name, loader)
    assert spec is not None
    module = importlib.util.module_from_spec(spec)
    loader.exec_module(module)
    return module


def test_helper_is_root_owned_image_code_not_a_member_writable_baseline():
    dockerfile = DOCKERFILE.read_text()

    assert "COPY deploy/sandbox/member-process-reaper" in dockerfile
    assert "chmod 0555 /usr/local/bin/member-process-reaper" in dockerfile
    assert ".baseline" not in HELPER.read_text()


def test_baseline_parser_rejects_pid_aliasing_and_non_numeric_identity():
    helper = _load_helper()

    assert helper._parse_baseline(b"41 400\n42 500\n") == {(41, 400), (42, 500)}
    with pytest.raises(ValueError, match="identity fence"):
        helper._parse_baseline(b"41 400\n41 500\n")
    with pytest.raises(ValueError, match="malformed"):
        helper._parse_baseline(b"41 not-a-start-time\n")


def test_scan_to_signal_race_never_kills_a_reused_pid(monkeypatch):
    helper = _load_helper()
    killed: list[tuple[int, signal.Signals]] = []

    monkeypatch.setattr(helper, "_extras", lambda *_args: {(42, 500)})
    monkeypatch.setattr(helper, "_identity", lambda *_args: (42, 501))
    monkeypatch.setattr(helper.os, "kill", lambda pid, sig: killed.append((pid, sig)))

    assert helper._signal_extras(11001, set(), signal.SIGKILL) is False
    assert killed == []


def test_reaper_escalates_and_fails_closed_on_a_persistent_forker(monkeypatch):
    helper = _load_helper()
    signals: list[signal.Signals] = []

    def still_forking(_uid, _baseline, sig):
        signals.append(sig)
        return False

    monkeypatch.setattr(helper, "_signal_extras", still_forking)
    monkeypatch.setattr(helper, "_extras", lambda *_args: {(77, 700)})
    monkeypatch.setattr(helper.time, "sleep", lambda _seconds: None)

    with pytest.raises(RuntimeError, match="survived cleanup"):
        helper._reap(11001, set())
    assert signals.count(signal.SIGTERM) == 20
    assert signals.count(signal.SIGKILL) == 64


@needs_proc
@pytest.mark.parametrize("name", NAMES.values(), ids=NAMES.keys())
def test_the_census_names_a_process_whatever_it_calls_itself(
    named_processes: NamedProcesses, name: bytes
):
    child = named_processes.start(name)

    census = subprocess.run(
        [sys.executable, "-I", str(HELPER), "capture", str(os.getuid())],
        capture_output=True,
        text=True,
        timeout=30,
    )

    assert census.returncode == 0, census.stderr
    started = Path(f"/proc/{child.pid}/stat").read_bytes().rsplit(b") ", 1)[1].split()[19]
    assert f"{child.pid} {int(started)}" in census.stdout.splitlines()


@needs_proc
@pytest.mark.parametrize("name", NAMES.values(), ids=NAMES.keys())
def test_the_cleanup_ends_a_process_whatever_it_calls_itself(
    named_processes: NamedProcesses, monkeypatch, name: bytes
):
    helper = _load_helper()
    resident = named_processes.start(name)
    named_processes.fence(monkeypatch)
    baseline = helper._scan(os.getuid())
    leftover = named_processes.start(name)

    helper._reap(os.getuid(), baseline)

    assert leftover.poll() == -signal.SIGTERM
    assert resident.poll() is None


@needs_proc
def test_the_cleanup_ends_a_process_whose_main_thread_has_exited(
    named_processes: NamedProcesses, monkeypatch
):
    helper = _load_helper()
    child = named_processes.start(b"threads", threaded=True)
    named_processes.fence(monkeypatch)

    helper._reap(os.getuid(), set())

    assert child.poll() == -signal.SIGTERM


@needs_proc
@pytest.mark.parametrize("last_call", ["stat", "open"])
def test_a_process_that_ends_while_it_is_read_is_no_failure(
    named_processes: NamedProcesses, monkeypatch, last_call: str
):
    helper = _load_helper()
    child = named_processes.start(b"brief")
    answer = os.stat if last_call == "stat" else open

    def then_end(*args, **kwargs):
        result = answer(*args, **kwargs)
        child.kill()
        child.wait()
        return result

    owner = helper.os if last_call == "stat" else helper
    monkeypatch.setattr(owner, last_call, then_end, raising=False)

    assert helper._identity(child.pid, os.getuid()) is None
    assert child.returncode == -signal.SIGKILL
    # And once it is gone altogether.
    assert helper._identity(child.pid, os.getuid()) is None


@needs_proc
@pytest.mark.parametrize(
    "stat",
    [
        OSError(errno.ENFILE, "Too many open files in system"),
        PermissionError(errno.EACCES, "Permission denied"),
        b"",
        b"7 (short) S 1 7 7\n",
        b"7 (no start) " + b"0 " * 40,
    ],
    ids=["no file handle", "denied", "empty", "short", "no start time"],
)
@pytest.mark.parametrize("command", ["capture", "reap"])
def test_a_process_that_cannot_be_read_fails_the_run(
    named_processes: NamedProcesses, monkeypatch, capsys, tmp_path, command, stat
):
    helper = _load_helper()
    child = named_processes.start(b"unread")
    named_processes.fence(monkeypatch)
    damaged = tmp_path / "stat"

    def unreadable(_path, *args, **kwargs):
        if isinstance(stat, OSError):
            raise stat
        damaged.write_bytes(stat)
        return open(damaged, *args, **kwargs)

    no_baseline = tmp_path / "baseline"
    no_baseline.touch()
    monkeypatch.setattr(sys, "stdin", no_baseline.open())
    monkeypatch.setattr(helper, "open", unreadable, raising=False)

    assert helper.main(["member-process-reaper", command, str(os.getuid())]) == 45
    output = capsys.readouterr()
    assert output.out == ""
    assert f"process {child.pid}" in output.err

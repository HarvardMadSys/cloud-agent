"""An environment script's end: its receipt, waited for in the guest, and its output."""

from __future__ import annotations

import array
import builtins
import contextlib
import fcntl
import os
import queue
import select
import shlex
import signal
import subprocess
import sys
import termios
import threading
import time
from concurrent.futures import Future
from types import SimpleNamespace

import pytest

from cloud_agent_host.bounded_output import OUTPUT_QUEUE_ITEMS, OutputPump, TextTail
from cloud_agent_host.container import environment_process
from cloud_agent_host.container.chat_sandbox_models import RetainedChatLost, SandboxNotRunning
from cloud_agent_host.container.environment_process import EnvironmentProcess
from cloud_agent_host.container.sandbox import SandboxError, _PopenProcess
from cloud_agent_host.environment.environment_preparation import run_step

#: What a guest wait exits with when no receipt came (``environment_process._WAIT``).
NOT_YET = 3
from cloud_agent_host.environment.setup import (
    CHECK_INTERVAL_S,
    SCRIPT_OUTPUT_WAIT_S,
    _Output,
    run_setup,
)
from cloud_agent_shared.secret_redaction import SecretRedactor

#: How long a script's last output takes to arrive once its receipt is read:
#: the tens of milliseconds bytes take to cross a docker or kata exec.
_IN_FLIGHT_S = 0.03
_SECRET = "demo-secret-123456"
_SERVICE = {"chatty": b"service output\n", "flood": b"x" * 65536}


def _eventually(check, seconds=5.0):
    deadline = time.monotonic() + seconds
    while not check():
        assert time.monotonic() < deadline
        time.sleep(0.01)


class _TurnedClock:
    """A monotonic clock that moves only when the test moves it."""

    def __init__(self):
        self.now = 0.0

    def monotonic(self):
        return self.now


@pytest.fixture
def clock(monkeypatch):
    """The clock of the host's run. A run that waits on it for a limit does not end by itself."""
    turned = _TurnedClock()
    monkeypatch.setattr("cloud_agent_host.environment.setup.time", turned)
    return turned


def _pass_waits(monkeypatch, clock, silent):
    """While ``silent()``, each wait of a run for output passes on ``clock`` alone and brings nothing."""
    get = _Output.get

    def pass_wait(output, timeout):
        if not silent():
            return get(output, timeout)
        clock.now += timeout
        raise queue.Empty

    monkeypatch.setattr(_Output, "get", pass_wait)


class _Script:
    """An environment script whose receipt is read before the last of its output arrives."""

    def __init__(
        self,
        *,
        code,
        last,
        service=None,
        after=b"",
        in_flight=_IN_FLIGHT_S,
        runs_until=None,
        missing=0,
        escapes=False,
    ):
        self.code = code
        self.printed = [b"working\n"]
        pieces = last if isinstance(last, list) else [last]
        self.last = [piece.encode() if isinstance(piece, str) else piece for piece in pieces]
        self.service = service
        self.after = after
        self.escapes = escapes
        self.done = threading.Event()
        self.in_flight = in_flight
        self.runs_until = runs_until
        # The receipt counts bytes that never arrive.
        self.counted = len(self.printed[0]) + sum(map(len, self.last)) + missing
        self.reaped_first = None
        self.script_bytes = None
        self.ended = threading.Event()
        self.read = threading.Event()
        self.killed = threading.Event()
        self.service_chunks = 0
        self.kills = 0

    def byte_chunks(self):
        yield from self.printed
        if self.runs_until is not None:
            self.runs_until.wait(30)
        self.ended.set()
        self.read.wait(5)
        self.done.wait(self.in_flight)
        self.reaped_first = self.killed.is_set()
        yield from self.last[:-1]
        if self.killed.is_set() and not self.escapes:
            yield self.last[-1]
            return
        yield self.last[-1] + self.after + _SERVICE.get(self.service, b"")
        pause = {"chatty": 0.02, "flood": 0}.get(self.service, 0.5)
        ends = self.done if self.escapes else self.killed
        while self.service and not ends.wait(pause):
            if self.service != "silent":
                self.service_chunks += 1
                yield _SERVICE[self.service]

    def poll(self):
        if not self.ended.is_set():
            return None
        self.script_bytes = self.counted
        self.read.set()
        return self.code

    def wait(self):
        return self.code

    def kill(self):
        self.kills += 1
        self.killed.set()

    def stderr_text(self):
        return ""


class _ScriptBackend:
    def __init__(self, script):
        self.script = script

    def spawn_environment_script(self, *, phase, script, env):
        return self.script


@pytest.fixture
def scripts():
    made = []

    def make(**kwargs):
        made.append(_Script(**kwargs))
        return made[-1]

    yield make
    # Ends the stream of a service the test handed over, and bytes still in flight.
    for script in made:
        script.kill()
        script.done.set()


def _beside(run_it) -> Future:
    """What ``run_it`` returns, run beside the test: one that never ends fails instead of hanging."""
    finished: Future = Future()

    def run():
        try:
            finished.set_result(run_it())
        except Exception as exc:
            finished.set_exception(exc)

    threading.Thread(target=run, daemon=True).start()
    return finished


def _start(script, phase, output, *, on_output=None, timeout_s=60, cancel=None):
    """Run ``script`` as ``phase`` beside the test."""
    return _beside(
        lambda: run_setup(
            script="./script",
            backend=_ScriptBackend(script),
            timeout_s=timeout_s,
            secrets={"TOKEN": _SECRET},
            on_output=on_output or output.append,
            cancel=cancel,
            phase=phase,
        )
    )


def _run(script, phase, output, **options):
    """Run ``script`` as ``phase``; return its result."""
    return _start(script, phase, output, **options).result(timeout=10)


@pytest.mark.parametrize("service", [None, "flood"])
def test_a_start_scripts_output_ends_exactly_where_its_receipt_counts(scripts, clock, service):
    script = scripts(code=0, last=f"listening with {_SECRET}\n", service=service)
    output = []

    result = _run(script, "start", output)

    assert result.exit_code == 0
    # A secret wholly inside the count is masked; nothing past it is kept.
    assert "".join(output) == "working\nlistening with [secret:TOKEN]\n"
    # A started service keeps running, and gets its stream once the counted
    # bytes have crossed the exec, not after a second of its own output: that
    # second never passes here.
    assert not script.killed.is_set()


def test_the_split_counts_raw_bytes_before_decoding_and_masking(scripts):
    # A character cut across two reads, an invalid byte, a secret masked
    # longer than itself and a mark: the count is of bytes as read.
    last = b"\xc3\xa9 \xff " + _SECRET.encode() + b" \xe2\x9c\x93\n"
    script = scripts(code=0, last=last, service="flood")
    script.printed = [b"working h\xc3", b"\xa9llo "]
    script.counted = len(b"working h\xc3\xa9llo ") + len(last)
    output = []

    result = _run(script, "start", output)

    assert result.exit_code == 0
    assert "".join(output) == "working héllo é � [secret:TOKEN] ✓\n"


class _Environment:
    """What run_step reads of a bound environment."""

    def __init__(self, secret):
        self.secret = secret

    def values(self, _which):
        return {}

    def secrets(self):
        return {"TOKEN": self.secret}


@pytest.mark.parametrize(
    ("secret", "written", "rest"),
    [
        (_SECRET, b"demo-se", b"cret-123456@db\n"),
        # The count cuts a character inside the secret: closing it off as one
        # that could not be read would tell the redactor no secret follows.
        ("demo-secret-\u00e9123456", b"demo-secret-\xc3", b"\xa9123456@db\n"),
    ],
)
def test_a_secret_split_at_the_count_shows_no_part_of_it(scripts, secret, written, rest):
    # A block-buffered service wrote the start of a secret before the script
    # ended silently, so the count takes it in; the rest came with its next
    # flush, past the count.
    script = scripts(code=0, last=b"", service="chatty", after=rest)
    script.printed = [b"ready\n", b"service: db=postgres://app:" + written]
    script.counted = sum(map(len, script.printed))
    step = {"phase": "start", "state": "running", "output": ""}
    reported = []

    result = run_step(
        _ScriptBackend(script),
        _Environment(secret),
        step,
        script="./serve",
        values="runtime",
        timeout_s=60,
        on_output=lambda step: reported.append(step["output"]),
        cancel=None,
    )

    assert result.exit_code == 0
    # Not one character of it reaches the durable step output or a report.
    assert step["output"] == "ready\nservice: db=postgres://app:"
    assert reported
    assert all("demo" not in output for output in reported)


def test_a_character_cut_at_the_count_is_not_shown(scripts):
    # The script's last byte begins a character the service's first ends; the
    # rest of it goes with the stream to the drain.
    script = scripts(code=0, last=b"caf\xc3", service="chatty", after=b"\xa9 service\n")
    output = []

    result = _run(script, "start", output)

    assert result.exit_code == 0
    assert "".join(output) == "working\ncaf"


def test_a_rest_cut_at_the_deadline_shows_nothing_held_back(scripts, clock, monkeypatch):
    # A writer the reap did not reach began a secret and went quiet: the rest
    # is cut at the deadline, not ended, so the start of the secret stays hidden.
    script = scripts(
        code=1, last="error: it failed\n", service="silent", escapes=True, after=b"token demo-se"
    )
    monkeypatch.setattr("cloud_agent_host.environment.setup.REST_OUTPUT_S", 3600)
    output = []

    def report(text):
        output.append(text)
        if "token " in text:
            clock.now = 59.8

    result = _run(script, "setup", output, on_output=report, timeout_s=60)

    assert result.exit_code == 1
    assert "".join(output) == "working\nerror: it failed\ntoken "
    assert "demo" not in result.detail


def test_the_rest_of_a_reaped_phase_is_read_no_longer_than_its_deadline(
    scripts, clock, monkeypatch
):
    # A writer the reap did not reach keeps the stream flowing.
    script = scripts(code=1, last="error: it failed\n", service="chatty", escapes=True)
    monkeypatch.setattr("cloud_agent_host.environment.setup.REST_OUTPUT_S", 3600)
    output = []
    run = _start(script, "setup", output, timeout_s=60)
    _eventually(lambda: "error: it failed\n" in "".join(output))

    clock.now = 59.0
    shown = len(output)
    _eventually(lambda: len(output) > shown + 3)
    assert not run.done()
    clock.now = 60.0

    assert run.result(timeout=10).exit_code == 1
    assert "working\nerror: it failed\n" in "".join(output)


def test_a_start_whose_service_output_was_read_first_hands_over_at_once(scripts, clock):
    # The service wrote after the script's end, and that was read before the
    # receipt was: the stream is past the count already.
    ends = threading.Event()
    script = scripts(code=0, last=b"", service="chatty", in_flight=0, runs_until=ends)
    script.printed = [b"working\n", b"listening\n", b"service output\n"]
    script.counted = len(b"working\nlistening\n")
    output = []
    run = _start(script, "start", output)
    _eventually(lambda: "service output\n" in output)
    ends.set()

    # No time passes here, so a wait for more bytes would not end.
    result = run.result(timeout=10)

    assert result.exit_code == 0
    # What was read before the receipt stays the step's; nothing after it is.
    assert "".join(output) == "working\nlistening\nservice output\n"


def test_a_start_whose_counted_bytes_never_arrive_hands_over_after_its_wait(
    scripts, clock, monkeypatch
):
    script = scripts(code=0, last="listening\n", service="silent", missing=10)
    output = []
    _pass_waits(monkeypatch, clock, lambda: "listening\n" in "".join(output))

    result = _run(script, "start", output)

    assert result.exit_code == 0
    assert "".join(output) == "working\nlistening\n"
    assert clock.now == pytest.approx(SCRIPT_OUTPUT_WAIT_S, abs=1.5 * CHECK_INTERVAL_S)


def test_a_start_whose_stream_ends_short_of_its_count_is_finished(scripts, clock):
    # No service holds the stream, and it ends before the count: it is over,
    # so even the "[" held back for a mask marker is shown, and at once: no
    # wait for the rest of the count could end here.
    script = scripts(code=0, last="listening on [", missing=10)
    output = []
    draining = {t for t in threading.enumerate() if t.name == "environment-service-output"}

    result = _run(script, "start", output)

    assert result.exit_code == 0
    assert "".join(output) == "working\nlistening on ["
    # Nothing is left to drain an ended stream.
    started = {t for t in threading.enumerate() if t.name == "environment-service-output"}
    assert not started - draining


def test_a_slow_report_does_not_cut_a_starts_counted_bytes_short(scripts, clock):
    # Reporting the first of the counted bytes takes longer than their whole
    # wait, while the rest, and the service's output, queue behind them.
    script = scripts(code=0, last=["error: first\n", "error: second\n"], service="chatty")
    output = []

    def report(text):
        output.append(text)
        if "first" in text:
            clock.now += 2 * SCRIPT_OUTPUT_WAIT_S

    result = _run(script, "start", output, on_output=report)

    assert result.exit_code == 0
    assert "".join(output) == "working\nerror: first\nerror: second\n"


@pytest.mark.parametrize("by", ["deadline", "cancel"])
def test_the_deadline_or_a_cancel_ends_the_hand_over(scripts, clock, monkeypatch, by):
    # The counted bytes take longer to arrive than the test runs, and the wait for them is
    # longer than the time limit.
    monkeypatch.setattr("cloud_agent_host.environment.setup.SCRIPT_OUTPUT_WAIT_S", 3600)
    ends, stopped = threading.Event(), threading.Event()
    script = scripts(code=0, last="listening\n", service="chatty", in_flight=60, runs_until=ends)
    output = []
    run = _start(script, "start", output, timeout_s=60, cancel=stopped)
    _eventually(lambda: output)

    # The limit counts from the script's start, not from its end.
    clock.now = 30.0
    ends.set()
    assert script.read.wait(5)
    clock.now = 59.0
    time.sleep(0.2)
    assert not run.done()
    if by == "deadline":
        clock.now = 60.0
    else:
        stopped.set()

    # The script succeeded before either came: its result stands, and the
    # service it started keeps the stream.
    result = run.result(timeout=10)
    assert result.exit_code == 0
    assert "".join(output) == "working\n"
    assert not script.killed.is_set()


def test_a_report_that_fails_during_a_start_hand_over_leaves_the_service_drained(scripts):
    script = scripts(code=0, last="listening\n", service="chatty")

    def report(text):
        if "listening" in text:
            raise RuntimeError("control plane answered 503")

    with pytest.raises(RuntimeError, match="503"):
        _run(script, "start", [], on_output=report)

    # The service runs on, and its pipe keeps flowing: it writes more than the
    # queue holds if nothing reads it.
    written = script.service_chunks
    _eventually(lambda: script.service_chunks > written + 2 * OUTPUT_QUEUE_ITEMS)
    assert not script.killed.is_set()


def test_a_report_that_fails_after_a_failed_phase_leaves_it_reaped(scripts):
    script = scripts(code=1, last="error: the build failed\n", service="chatty")

    def report(text):
        if "error:" in text:
            raise RuntimeError("control plane answered 503")

    with pytest.raises(RuntimeError, match="503"):
        _run(script, "setup", [], on_output=report)

    assert script.killed.is_set()


@pytest.mark.parametrize(
    ("phase", "service"),
    [("setup", "silent"), ("start", "chatty")],
)
def test_a_failing_scripts_last_lines_survive_a_process_it_left_writing(scripts, phase, service):
    # The phase is reaped as soon as the receipt is read; what the script
    # wrote was already in the stream, and the leftover writes nothing more.
    script = scripts(code=1, last=f"error: {_SECRET} was refused\n[", service=service)
    output = []

    result = _run(script, phase, output)

    assert result.exit_code == 1
    # Reaped once, as soon as the receipt came and before the script's last
    # bytes had crossed; nothing of the identity is left after.
    assert script.kills == 1
    assert script.reaped_first is True
    assert "".join(output) == "working\nerror: [secret:TOKEN] was refused\n["
    assert result.detail == "working\nerror: [secret:TOKEN] was refused\n["


def test_an_idle_stream_is_looked_at_every_check_interval(clock, monkeypatch):
    cancel, killed = threading.Event(), threading.Event()
    polls = []

    class _Idle:
        """A script that prints nothing and runs until it is stopped."""

        def byte_chunks(self):
            killed.wait(5)
            yield from ()

        def poll(self):
            polls.append(clock.now)
            if clock.now >= 0.6:
                cancel.set()

        def wait(self):
            return 137

        def kill(self):
            killed.set()

        def stderr_text(self):
            return ""

    _pass_waits(monkeypatch, clock, lambda: True)

    result = _beside(
        lambda: run_setup(
            script="./script",
            backend=_ScriptBackend(_Idle()),
            cancel=cancel,
            phase="setup",
        )
    ).result(timeout=10)

    assert result.exit_code == 130
    # A receipt the guest saw waits for the loop's next look, so the loop
    # looks about as often as the guest checks, every 50 ms: at least six
    # times here, where a quarter-second tick would look three times.
    assert len(polls) >= 6


@pytest.mark.parametrize(
    ("receipt", "read"),
    [(b"0 12", (0, 12)), (b"-9 0", (-9, 0))],
)
def test_a_receipt_records_the_exit_status_and_the_scripts_byte_count(receipt, read):
    process = EnvironmentProcess.__new__(EnvironmentProcess)

    process._take(receipt)

    assert (process._code, process.script_bytes) == read


@pytest.mark.parametrize(
    "receipt",
    [
        *(b"", b"0 ", b"0 1\n", b"0 -1"),
        *(b"0 1_0", b"0 " + b"9" * 20),
    ],
)
def test_a_malformed_receipt_is_refused(receipt):
    process = EnvironmentProcess.__new__(EnvironmentProcess)

    with pytest.raises(SandboxError, match="Invalid environment completion receipt"):
        process._take(receipt)


def _fionread(fd):
    waiting = array.array("i", [0])
    fcntl.ioctl(fd, termios.FIONREAD, waiting)
    return waiting[0]


def test_the_helper_forwards_what_the_script_wrote_before_its_receipt_and_counts_it(tmp_path):
    status = tmp_path / "status"
    # More than the pipes hold, written just before the end, then a writer
    # that starts after it.
    script = (
        "head -c 307200 /dev/zero | tr '\\000' a; "
        "(sleep 0.5; while :; do printf b; sleep 0.01; done) &"
    )
    helper = subprocess.Popen(
        [sys.executable, "-I", "-u", "-c", environment_process._HELPER],
        env={
            "PATH": os.environ["PATH"],
            "AGENT_SCRIPT_STATUS": str(status),
            "AGENT_ENVIRONMENT_SCRIPT": script,
        },
        cwd=tmp_path,
        stdout=subprocess.PIPE,
        start_new_session=True,
    )
    fd = helper.stdout.fileno()
    taken = bytearray()
    lock = threading.Lock()
    done = threading.Event()

    def read_slowly():
        while not done.is_set():
            if select.select([fd], [], [], 0.05)[0]:
                with lock:
                    data = os.read(fd, 4096)
                    taken.extend(data)
                if not data:
                    return
                time.sleep(0.005)

    reader = threading.Thread(target=read_slowly, daemon=True)
    reader.start()
    try:
        _eventually(status.exists, seconds=20)
        with lock:
            forwarded = len(taken) + _fionread(fd)
        code, count = status.read_text().split()
        # Every byte the script wrote was in the stream when the receipt
        # appeared, and the receipt counts exactly those.
        assert (code, count) == ("0", "307200")
        assert forwarded >= 307200
        _eventually(lambda: len(taken) > 307200, seconds=20)
        assert bytes(taken[:307200]) == b"a" * 307200
        assert set(bytes(taken[307200:])) == {ord("b")}
    finally:
        done.set()
        os.killpg(helper.pid, signal.SIGKILL)
        reader.join(5)
        helper.wait()
        helper.stdout.close()


class _Helper:
    """The helper's exec: a stream the test feeds until the helper ends or is reaped."""

    def __init__(self):
        self._stream = queue.Queue()
        self._ended = threading.Event()
        self._lock = threading.Lock()
        self.code = None

    def say(self, text):
        self._stream.put(text)

    def end(self, code):
        with self._lock:
            if self._ended.is_set():
                return
            self.code = code
            self._ended.set()
        self._stream.put(None)

    def byte_chunks(self):
        while (chunk := self._stream.get()) is not None:
            yield chunk.encode()

    def poll(self):
        return self.code

    def wait(self):
        self._ended.wait(10)
        return self.code

    def stderr_text(self):
        return ""


class _Sandbox:
    """What an environment process needs of its backend: one helper and its identity's execs."""

    spec = None

    def __init__(self):
        self.manager = self
        self.backend = SimpleNamespace(gid=10001)
        self.helper = _Helper()
        self.calls = []
        self.started = []
        self.reaps = 0

    def base_env(self):
        return {}

    def spawn(self, _spec, _argv, **_kwargs):
        return self.helper

    def spawn_environment_script(self, *, phase, script, env):
        return EnvironmentProcess(self, phase=phase, script=script, env=env)

    def exec_capture(self, _spec, argv, **kwargs):
        if argv[3] == environment_process._PREPARE:
            return SimpleNamespace(returncode=0, stdout=b"")
        if argv[3] == environment_process._REAP:
            self.reaps += 1
            self.reap()
            return SimpleNamespace(returncode=0, stdout=b"")
        self.calls.append((argv, kwargs))
        # The clock the process schedules its waits by: a test may turn it.
        self.started.append(environment_process.time.monotonic())
        return self.guest_wait(float(argv[5]))

    def guest_wait(self, limit):
        raise NotImplementedError

    def reap(self):
        self.helper.end(-9)

    def limits(self):
        return [argv[5] for argv, _kwargs in self.calls]


class _Guest(_Sandbox):
    """The guest on this machine: each wait runs the real wait script on a receipt here."""

    def __init__(self, tmp_path):
        super().__init__()
        self.status = tmp_path / "status"
        self.ends_at_once = None
        self.running = set()
        self.most_at_once = 0
        self._lock = threading.Lock()

    def guest_wait(self, limit):
        if self.ends_at_once is not None:
            return SimpleNamespace(returncode=self.ends_at_once, stdout=b"")
        wait = subprocess.Popen(
            [sys.executable, "-I", "-c", environment_process._WAIT, str(self.status), str(limit)],
            stdout=subprocess.PIPE,
        )
        with self._lock:
            self.running.add(wait)
            self.most_at_once = max(self.most_at_once, len(self.running))
        try:
            stdout, _stderr = wait.communicate(timeout=limit + 10)
        finally:
            with self._lock:
                self.running.discard(wait)
        return SimpleNamespace(returncode=wait.returncode, stdout=stdout)

    def reap(self):
        with self._lock:
            running = list(self.running)
        for wait in running:
            wait.kill()
        super().reap()

    def write_receipt(self, receipt):
        temporary = self.status.with_name("status.tmp")
        temporary.write_text(receipt)
        os.replace(temporary, self.status)


class _Local(_Guest):
    """The guest on this machine running the real helper, its script as this user."""

    def __init__(self, tmp_path):
        super().__init__(tmp_path)
        self.workdir = tmp_path
        self.popen = None

    def base_env(self):
        return {"PATH": os.environ["PATH"]}

    def spawn(self, _spec, argv, *, env, **_kwargs):
        self.popen = subprocess.Popen(
            [sys.executable, *argv[1:]],
            env={**env, "AGENT_SCRIPT_STATUS": str(self.status)},
            cwd=self.workdir,
            stdin=subprocess.DEVNULL,
            stdout=subprocess.PIPE,
            stderr=subprocess.PIPE,
            text=True,
            start_new_session=True,
        )
        return _PopenProcess(self.popen)

    def reap(self):
        if self.popen is not None:
            with contextlib.suppress(ProcessLookupError):
                os.killpg(self.popen.pid, signal.SIGKILL)
        with self._lock:
            running = list(self.running)
        for wait in running:
            wait.kill()


@pytest.fixture
def guest(tmp_path):
    made = _Guest(tmp_path)
    yield made
    made.reap()


@pytest.fixture
def local(tmp_path):
    made = _Local(tmp_path)
    yield made
    made.reap()


def test_a_start_with_the_real_helper_hands_over_at_its_last_line(
    local, tmp_path, clock, monkeypatch
):
    taken = tmp_path / "taken"
    poll = EnvironmentProcess.poll

    def poll_and_mark(process):
        code = poll(process)
        if code is not None:
            taken.touch()
        return code

    # Marks when the host has taken the script's end from its receipt.
    monkeypatch.setattr(EnvironmentProcess, "poll", poll_and_mark)
    stop, stopped, took = (
        shlex.quote(str(path)) for path in (tmp_path / "stop", tmp_path / "stopped", taken)
    )
    # A service that prints every 20 ms while the script runs, is silent from
    # just before the script's last line until the host has taken the receipt,
    # then prints on. What arrives before the host takes the receipt is shown
    # with the script's output, so a service printing through that wait would
    # put lines after the last one, more the later a busy machine ran the
    # guest wait (20 were seen under `make check`).
    service = (
        f"while [ ! -e {stop} ]; do echo svc; sleep 0.02; done; touch {stopped}; "
        f"while [ ! -e {took} ]; do sleep 0.01; done; "
        "while :; do echo svc; sleep 0.02; done"
    )
    script = (
        f"({service}) & sleep 0.3; touch {stop}; "
        f"while [ ! -e {stopped} ]; do sleep 0.01; done; echo last-line"
    )
    output = []

    # No time passes for the host, so it can hand over by the count alone.
    result = _beside(
        lambda: run_setup(
            script=script,
            backend=local,
            timeout_s=30,
            on_output=output.append,
            phase="start",
        )
    ).result(timeout=30)

    assert result.exit_code == 0
    # The host took the end through EnvironmentProcess.poll. If it ever took it
    # some other way, the service would stay silent and the count of lines
    # after the last one would pass without testing anything.
    assert taken.exists()
    shown = "".join(output)
    # The service's lines written while the script ran are counted with it;
    # what it writes once the host has the receipt is drained. Reading on
    # until the stream went quiet would show those too.
    assert "svc\n" in shown.split("last-line\n", 1)[0]
    assert "last-line\n" in shown
    assert shown.split("last-line\n", 1)[1].count("svc\n") == 0


def test_a_failing_scripts_error_survives_a_chatty_leftover_with_the_real_helper(local):
    script = (
        '(while :; do echo "server: GET /healthz 200 0.4ms from 127.0.0.1"; sleep 0.05; done) & '
        "sleep 0.3; echo error: build failed; exit 1"
    )
    output = []

    result = run_setup(
        script=script,
        backend=local,
        timeout_s=30,
        on_output=output.append,
        phase="setup",
    )

    assert result.exit_code == 1
    assert "error: build failed" in result.detail


def test_a_guest_wait_runs_isolated_as_the_phase_identity_with_only_its_receipt(guest):
    process = guest.spawn_environment_script(phase="verify", script="make check", env={})

    assert process.poll() is None
    _eventually(lambda: guest.calls)

    ((argv, kwargs),) = guest.calls
    assert argv == [
        "python3",
        "-I",
        "-c",
        environment_process._WAIT,
        "/run/agent-environments/30002/status",
        "30",
    ]
    assert (kwargs["user_uid"], kwargs["user_gid"], kwargs["workdir"]) == (30002, 10001, "/")
    # The wait's limit, and the runner's start beside it.
    assert kwargs["timeout_s"] == 40


def test_completion_is_noticed_by_the_guest_wait_that_runs(guest, monkeypatch):
    # The end of the wait is the news: the host waits for nothing after it.
    monkeypatch.setattr(environment_process, "_RETRY_S", 3600)
    process = guest.spawn_environment_script(phase="start", script="./serve &", env={})
    assert process.poll() is None
    time.sleep(0.3)

    guest.write_receipt("0 42")
    _eventually(lambda: process.poll() is not None)

    assert (process.poll(), process.script_bytes) == (0, 42)
    assert guest.limits() == ["30"]


def test_a_guest_wait_looks_for_the_receipt_every_50_ms(tmp_path, monkeypatch, capfdbinary):
    status = tmp_path / "status"
    clock = _TurnedClock()
    looked = []

    def sleep(seconds):
        looked.append(clock.now)
        clock.now += seconds
        if clock.now >= 0.6:
            status.write_text("0 42")

    clock.sleep = sleep

    def imported(name, *options):
        return clock if name == "time" else __import__(name, *options)

    monkeypatch.setattr(sys, "argv", ["-c", str(status), "30"])

    with pytest.raises(SystemExit) as ended:
        exec(
            environment_process._WAIT, {"__builtins__": {**vars(builtins), "__import__": imported}}
        )

    assert (ended.value.code, capfdbinary.readouterr().out) == (0, b"0 42")
    # It ends at the first look after the receipt.
    assert clock.now < 0.7
    assert len(looked) >= 12


def test_a_guest_wait_that_runs_out_is_followed_by_the_next(guest, monkeypatch):
    monkeypatch.setattr(environment_process, "_WAIT_S", 0.2)
    monkeypatch.setattr(environment_process, "_RETRY_S", 0.05)
    process = guest.spawn_environment_script(phase="start", script="./serve &", env={})
    waited = time.monotonic() + 2.0
    while time.monotonic() < waited:
        assert process.poll() is None
        time.sleep(0.01)

    guest.write_receipt("3 0")
    _eventually(lambda: process.poll() is not None)

    assert process.poll() == 3
    # Each started as the one before ran out, one at a time.
    assert 4 <= len(guest.calls) <= 12
    assert set(guest.limits()) == {"0.2"}
    assert guest.most_at_once == 1


@pytest.mark.parametrize("ending", [137, NOT_YET])
def test_guest_waits_that_end_at_once_start_no_closer_than_the_floor(guest, ending, monkeypatch):
    # As when the script's own processes kill each wait, or one finds a clock
    # that makes it exit at once.
    #
    # On the process's own clock, turned by the test in steps of 10 ms: on the
    # wall clock, a wait's thread that started late on a loaded machine made two
    # starts look closer than the floor the process kept (0.846 s, CI job
    # 132299160328).
    clock = _TurnedClock()
    monkeypatch.setattr(environment_process, "time", clock)
    guest.ends_at_once = ending
    process = guest.spawn_environment_script(phase="setup", script="./install", env={})
    for tick in range(250):
        clock.now = tick / 100
        assert process.poll() is None
        # Each wait ends before the clock moves on, so a wait starts at the
        # first tick its floor allows, never later.
        _eventually(lambda: process._guest_wait is None or process._guest_wait.done())

    # At most an exec a second: at 0, 1 and 2 s, and no sooner.
    assert guest.started == [0.0, environment_process._RETRY_S, 2 * environment_process._RETRY_S]


@pytest.mark.parametrize(
    ("trouble", "error"),
    [
        (RetainedChatLost("chat sandbox container identity changed"), "identity changed"),
        (SandboxNotRunning("chat sandbox is missing"), "is missing"),
        (None, "Invalid environment completion receipt"),
    ],
)
def test_a_guest_wait_that_lost_its_container_or_read_no_receipt_raises(guest, trouble, error):
    if trouble is not None:
        guest.guest_wait = _refusing(trouble)
    else:
        guest.write_receipt("0")
    process = guest.spawn_environment_script(phase="start", script="./serve &", env={})

    with pytest.raises(SandboxError, match=error):
        _eventually(lambda: process.poll() is not None, seconds=2)

    assert len(guest.calls) == 1


class _EndClock:
    """The time of the reads after a script's end, which passes only as they and the pauses do."""

    def __init__(self, monkeypatch):
        self.now = 0.0
        monkeypatch.setattr(
            environment_process,
            "time",
            SimpleNamespace(monotonic=lambda: self.now, sleep=self.sleep),
        )

    def sleep(self, seconds):
        self.now += seconds


def _refusing(error, *, first=None, then=None, takes=lambda: None):
    """A guest wait that ``takes`` its time and fails: always, or ``first`` times.

    After those, ``then`` answers.
    """
    asked = []

    def wait(limit):
        asked.append(limit)
        if first is not None and len(asked) > first:
            return then(limit)
        takes()
        raise error

    return wait


_TOO_SLOW = SandboxError("chat sandbox exec failed: timed out after 40 seconds")


def test_a_script_goes_on_while_a_few_guest_waits_fail(local, monkeypatch):
    # The waits, and then the read once the stream has ended.
    monkeypatch.setattr(environment_process, "_RETRY_S", 0.05)
    local.guest_wait = _refusing(_TOO_SLOW, first=3, then=local.guest_wait)

    result = run_setup(
        script="echo installing; sleep 1; echo installed",
        backend=local,
        timeout_s=30,
        phase="setup",
    )

    assert (result.exit_code, result.detail) == (0, "setup completed")


def test_an_ended_scripts_receipt_is_read_again_after_a_failed_read(guest, monkeypatch):
    monkeypatch.setattr(environment_process, "_RETRY_S", 0.05)
    process = guest.spawn_environment_script(phase="setup", script="./install", env={})
    guest.write_receipt("0 12")
    guest.helper.end(0)
    guest.guest_wait = _refusing(_TOO_SLOW, first=2, then=guest.guest_wait)

    assert process.wait() == 0
    assert guest.limits() == ["0", "0", "0"]


@pytest.mark.parametrize(
    ("read_s", "reads", "gives_up_at"),
    # A read that fails at once, one that runs into its own limit of 10 s, and one that also
    # waits for Docker to look the container up.
    [(0, 6, 5), (10, 3, 32), (40, 1, 40)],
)
def test_an_ended_scripts_receipt_nobody_can_read_is_given_up(
    guest, monkeypatch, read_s, reads, gives_up_at
):
    clock = _EndClock(monkeypatch)
    process = guest.spawn_environment_script(phase="setup", script="./install", env={})
    guest.helper.end(0)
    guest.guest_wait = _refusing(_TOO_SLOW, takes=lambda: clock.sleep(read_s))

    with pytest.raises(SandboxError, match="timed out"):
        process.wait()

    assert (len(guest.calls), clock.now) == (reads, gives_up_at)


def test_an_ended_scripts_receipt_is_read_again_after_a_read_that_ran_out_of_time(
    guest, monkeypatch
):
    clock = _EndClock(monkeypatch)
    process = guest.spawn_environment_script(phase="setup", script="./install", env={})
    guest.write_receipt("0 12")
    guest.helper.end(0)
    guest.guest_wait = _refusing(
        _TOO_SLOW, first=2, then=guest.guest_wait, takes=lambda: clock.sleep(10)
    )

    assert process.wait() == 0


def test_the_receipt_of_a_killed_script_is_read_once(guest):
    process = guest.spawn_environment_script(phase="setup", script="./install", env={})
    guest.guest_wait = _refusing(_TOO_SLOW)
    process.kill()

    with pytest.raises(SandboxError, match="timed out"):
        process.wait()

    assert len(guest.calls) == 1


def test_waits_that_all_fail_give_the_script_up(guest, monkeypatch):
    monkeypatch.setattr(environment_process, "_RETRY_S", 0.01)
    guest.guest_wait = _refusing(_TOO_SLOW)
    process = guest.spawn_environment_script(phase="setup", script="./install", env={})

    with pytest.raises(SandboxError, match="timed out"):
        _eventually(lambda: process.poll() is not None)

    assert len(guest.calls) == environment_process._WAIT_FAILURES


def test_only_waits_that_fail_in_a_row_count(guest, monkeypatch):
    monkeypatch.setattr(environment_process, "_RETRY_S", 0)
    answers = guest.guest_wait
    asked = []

    def every_other(limit):
        asked.append(limit)
        if len(asked) % 2:
            raise _TOO_SLOW
        return SimpleNamespace(returncode=NOT_YET, stdout=b"")

    guest.guest_wait = every_other
    process = guest.spawn_environment_script(phase="setup", script="./install", env={})
    while len(asked) < 3 * environment_process._WAIT_FAILURES:
        assert process.poll() is None
    guest.guest_wait = answers
    guest.write_receipt("0 12")

    _eventually(lambda: process.poll() == 0)


@pytest.mark.parametrize("ending", ["stop", "time"])
def test_a_script_ends_at_a_stop_or_its_time_while_its_waits_fail(guest, monkeypatch, ending):
    monkeypatch.setattr(environment_process, "_WAIT_FAILURES", 10_000)
    monkeypatch.setattr(environment_process, "_RETRY_S", 0.05)
    answers = guest.guest_wait
    guest.guest_wait = lambda limit: answers(limit) if limit == 0 else _refusing(_TOO_SLOW)(limit)
    cancel = threading.Event()
    if ending == "stop":
        threading.Timer(0.3, cancel.set).start()

    result = run_setup(
        script="npm ci",
        backend=guest,
        cancel=cancel,
        timeout_s=0.3 if ending == "time" else 60,
        phase="setup",
    )

    assert (result.exit_code, result.timed_out) == (
        (130, False) if ending == "stop" else (124, True)
    )
    assert guest.reaps == 1


def test_a_cancel_ends_a_script_while_its_guest_wait_is_in_flight(guest):
    guest.helper.say("installing\n")
    cancel = threading.Event()

    def cancel_in_flight():
        # A busy machine can take longer than any fixed pause to start the wait.
        _eventually(lambda: guest.running)
        cancel.set()

    threading.Thread(target=cancel_in_flight, daemon=True).start()
    started = time.monotonic()

    result = run_setup(
        script="npm ci",
        backend=guest,
        cancel=cancel,
        phase="setup",
    )

    assert (result.exit_code, result.detail) == (130, "setup was stopped")
    # Not the 30 s the guest wait could still have taken.
    assert time.monotonic() - started < 3
    # The phase's reap ended the wait too, as the same identity; wait() then read once.
    assert guest.reaps == 1
    assert guest.limits() == ["30", "0"]
    _eventually(lambda: not guest.running)


def test_a_helper_that_ended_without_a_receipt_reports_its_own_failure(guest):
    guest.helper.say("partial output\n")
    threading.Timer(0.3, guest.helper.end, args=(139,)).start()

    result = run_setup(script="./install", backend=guest, timeout_s=60, phase="setup")

    assert result.exit_code == 139
    assert "partial output" in result.detail
    # Its guest wait was still waiting for a receipt that never came; the reap ended it.
    assert guest.reaps == 1
    _eventually(lambda: not guest.running)


def test_a_helper_that_exited_cleanly_without_a_receipt_never_reports_success(guest):
    threading.Timer(0.3, guest.helper.end, args=(0,)).start()

    with pytest.raises(SandboxError, match="receipt is missing"):
        run_setup(script="./install", backend=guest, timeout_s=60, phase="setup")


def _wait_script(status, limit):
    return subprocess.run(
        [sys.executable, "-I", "-c", environment_process._WAIT, str(status), str(limit)],
        capture_output=True,
        timeout=10,
    )


def test_the_guest_wait_reads_once_and_no_more_than_a_receipt(tmp_path):
    status = tmp_path / "status"
    started = time.monotonic()
    absent = _wait_script(status, 0)
    assert (absent.returncode, absent.stdout) == (NOT_YET, b"")
    assert time.monotonic() - started < 5

    status.write_text("7 12")
    found = _wait_script(status, 0)
    assert (found.returncode, found.stdout) == (0, b"7 12")

    # A receipt the script's own processes replaced is read only as far as one.
    status.write_text("1" * 100_000)
    assert _wait_script(status, 0).stdout == b"1" * 64
    status.unlink()
    elsewhere = tmp_path / "elsewhere"
    elsewhere.write_text("0 0")
    status.symlink_to(elsewhere)
    linked = _wait_script(status, 0)
    assert linked.returncode not in (0, NOT_YET)
    assert linked.stdout == b""


@pytest.mark.parametrize("missed", [0, 1], ids=["running", "reaped-before-it-started"])
@pytest.mark.parametrize(
    "thread",
    ["retained-setup-output", "environment-receipt-wait", "environment-service-output"],
)
def test_a_phase_nothing_can_watch_is_reaped(local, monkeypatch, thread, missed):
    """A host out of threads leaves no script or service running, and says why."""
    error = RuntimeError("can't start new thread")
    start = threading.Thread.start
    reap = local.reap
    reaps = []

    def refuse(starting):
        if starting.name == thread:
            raise error
        start(starting)

    def late():
        reaps.append(None)
        if len(reaps) > missed:
            reap()

    monkeypatch.setattr(threading.Thread, "start", refuse)
    monkeypatch.setattr(local, "reap", late)
    monkeypatch.setattr(environment_process, "_ABANDON_WAIT_S", 0.5)

    with pytest.raises(RuntimeError) as raised:
        run_setup(
            script="sleep 60 & echo started",
            backend=local,
            timeout_s=30,
            phase="start",
        )

    assert raised.value is error
    # The helper ends only once nothing holds its pipe: the service has ended too.
    assert local.popen.returncode == -signal.SIGKILL
    assert len(reaps) == missed + 1


def test_a_phase_whose_reap_never_works_still_ends_its_client(local, monkeypatch):
    monkeypatch.setattr(environment_process, "_ABANDON_WAIT_S", 0.05)

    def refuse():
        raise SandboxError("the container does not answer")

    process = local.spawn_environment_script(phase="setup", script="sleep 60", env={})
    with monkeypatch.context() as patched:
        patched.setattr(local, "reap", refuse)
        process.abandon()
    assert local.popen.returncode is not None


@pytest.mark.parametrize("over", [None, "reaped", "handed_over", "ended"])
def test_only_a_script_still_running_is_abandoned(over):
    """A report that fails once the script is over stops no service it started."""
    process = SimpleNamespace(abandoned=0)
    process.abandon = lambda: setattr(process, "abandoned", process.abandoned + 1)
    output = _Output(OutputPump(iter(()), name="output"), SecretRedactor({}), TextTail(), None)
    if over is not None:
        setattr(output, over, True)
    output.abandon(process)
    assert process.abandoned == (over is None)

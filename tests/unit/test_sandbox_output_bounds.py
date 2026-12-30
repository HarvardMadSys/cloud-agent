"""Output a sandbox writes is read in bounded pieces by the trusted host."""

from __future__ import annotations

import os
import shlex
import signal
import subprocess
import sys
import time
import tracemalloc
from types import SimpleNamespace

import pytest
from tests.support.process_backend import ProcessBackend

from cloud_agent_host import source_preparation
from cloud_agent_host.bounded_output import (
    OUTPUT_CHUNK_BYTES,
    OVERFLOW_TAIL_BYTES,
    STDERR_TAIL_BYTES,
    OutputLimitExceeded,
    capture_bounded,
)
from cloud_agent_host.container import chat_sandbox as chat_sandbox_mod
from cloud_agent_host.container.chat_sandbox import (
    ChatSandboxInspection,
    ChatSandboxManager,
    ChatSandboxSpec,
    ChatSandboxStatus,
)
from cloud_agent_host.container.chat_sandbox_models import MEMBER_UID_BASE
from cloud_agent_host.container.sandbox import ContainerBackend, SandboxError, SandboxSpec
from cloud_agent_host.container.sandbox_commands import EXEC_CAPTURE_LIMIT_BYTES
from cloud_agent_host.drivers import DriverError
from cloud_agent_host.environment.setup import run_setup
from cloud_agent_host.observe.guest_observer import (
    GUEST_OBSERVER_EVENTS,
    MAX_OBSERVATION_BYTES,
    GuestObserverCursor,
)
from cloud_agent_host.observe.guest_observer_scripts import WINDOW_DELTA_SCRIPT
from cloud_agent_host.resident.resident_transport import (
    FORK_JOURNAL_MAX_BYTES,
    PLATFORM_STATE_DIR,
    ResidentTransportFactory,
)

#: Larger than every bound involved, the retained stderr tail included.
_FLOOD_CHARS = 16 * 1024 * 1024
#: Half the flood, and far above the stderr tail's own bound: reading a line
#: whole holds all of it at once, bounded reading never comes close.
_PEAK_BYTES = 8 * 1024 * 1024


def _flood(*, stdout: str = "x", stderr: str = "", exit_code: int = 0) -> str:
    """Python source that writes ``_FLOOD_CHARS`` with no newline and exits."""
    writes = [f"sys.stdout.write({stdout!r} * 65536)"]
    if stderr:
        writes.append(f"sys.stderr.write({stderr!r} * 65536)")
    loop = "; ".join(writes)
    return (
        "import sys\n"
        f"for _ in range({_FLOOD_CHARS // 65536}):\n"
        f"    {loop}\n"
        "sys.stdout.flush(); sys.stderr.flush()\n"
        f"raise SystemExit({exit_code})\n"
    )


def _peak_while(call):
    """Run ``call`` and return its result and the peak traced allocation."""
    tracemalloc.start()
    try:
        result = call()
        _current, peak = tracemalloc.get_traced_memory()
    finally:
        tracemalloc.stop()
    return result, peak


class _ProcessBackend(ProcessBackend):
    def __init__(self) -> None:
        super().__init__(acknowledged_unsafe=True)
        self.processes = []

    def spawn(self, spec):
        process = super().spawn(spec)
        self.processes.append(process)
        return process

    def spawn_environment_script(self, *, phase, script, env):
        return self.spawn(SandboxSpec(argv=["/bin/sh", "-c", script], workdir="/", env=env))


def test_a_setup_flood_with_no_newline_is_never_held_whole():
    backend = _ProcessBackend()
    script = f"{sys.executable} -c {shlex.quote(_flood(stderr='y', exit_code=7))}"

    result, peak = _peak_while(lambda: run_setup(script=script, backend=backend, phase="setup"))

    assert result.exit_code == 7
    # The failure detail is the tail of what setup printed, stderr last.
    assert result.detail == "y" * 500
    assert peak < _PEAK_BYTES
    # The stderr drain kept a byte-bounded tail, not one endless line.
    assert len(backend.processes[0].stderr_text().encode()) <= STDERR_TAIL_BYTES


def test_the_git_reader_cap_holds_before_anything_is_buffered(tmp_path):
    process = ProcessBackend(acknowledged_unsafe=True).spawn(
        SandboxSpec(argv=[sys.executable, "-c", _flood()], workdir=str(tmp_path))
    )

    def read():
        # The refusal names the read it stopped, not a patch nobody built.
        with pytest.raises(
            source_preparation.WorktreeError,
            match=r"^reading the workspace's HEAD exceeded 65536 bytes of output",
        ):
            source_preparation._read_bounded(
                process, what="reading the workspace's HEAD", deadline_s=60, max_bytes=65536
            )

    _result, peak = _peak_while(read)
    process.wait()

    assert peak < _PEAK_BYTES


def _running(monkeypatch) -> tuple[ChatSandboxManager, ChatSandboxSpec]:
    """A manager whose one chat sandbox is running, and that chat."""
    spec = ChatSandboxSpec(
        thread_id="athr_01",
        sandbox_id="asbx_01",
        generation=3,
        runtime_id="claude-code",
    )
    manager = ChatSandboxManager(ContainerBackend(image="img"))
    running = ChatSandboxInspection(
        container_id="sha256:container-one",
        name=spec.container_name,
        status=ChatSandboxStatus.RUNNING,
        running=True,
        image="img",
        labels=spec.docker_labels(),
        mounts=(),
        networks=("agent-net",),
    )
    monkeypatch.setattr(manager.exact, "require", lambda _spec: running)
    return manager, spec


def test_the_retained_exec_reads_both_streams_in_bounded_pieces(monkeypatch, tmp_path):
    manager, spec = _running(monkeypatch)
    real_popen = subprocess.Popen

    def flood(_argv, **kwargs):
        return real_popen([sys.executable, "-c", _flood(stderr="y")], **kwargs)

    monkeypatch.setattr(chat_sandbox_mod.subprocess, "Popen", flood)
    process = manager.spawn(spec, ["git", "diff"])

    sizes = [len(chunk.encode()) for chunk in process.chunks()]

    assert process.wait() == 0
    assert sum(sizes) == _FLOOD_CHARS
    assert max(sizes) <= OUTPUT_CHUNK_BYTES
    assert len(process.stderr_text().encode()) <= STDERR_TAIL_BYTES


def _endless(stream: str) -> str:
    """Python source that writes to ``stream`` until it is stopped."""
    return (
        f"import sys\nwhile True:\n    sys.{stream}.write('y' * 65536)\n    sys.{stream}.flush()\n"
    )


def _exec_runs(monkeypatch, source: str | None = None) -> list[subprocess.Popen[bytes]]:
    """Have every ``docker exec`` client run ``source`` here instead; the processes started.

    Without a ``source``, each runs the one that is its command's last argument.
    """
    real_popen = subprocess.Popen
    started: list[subprocess.Popen[bytes]] = []

    def local(argv, **kwargs):
        started.append(real_popen([sys.executable, "-c", source or argv[-1]], **kwargs))
        return started[-1]

    monkeypatch.setattr(chat_sandbox_mod.subprocess, "Popen", local)
    return started


@pytest.mark.parametrize("stream", ["stdout", "stderr"])
def test_a_bounded_exec_that_floods_is_stopped_and_keeps_only_its_tail(monkeypatch, stream):
    manager, spec = _running(monkeypatch)
    started = _exec_runs(monkeypatch, _endless(stream))

    def flood() -> OutputLimitExceeded:
        with pytest.raises(OutputLimitExceeded) as stopped:
            manager.exec_capture(spec, ["find", "/workspace"], timeout_s=30)
        return stopped.value

    stopped, peak = _peak_while(flood)

    assert f"more than {EXEC_CAPTURE_LIMIT_BYTES} bytes to {stream} " in str(stopped)
    # Stopped at its bound, long before its timeout, and reaped.
    assert started[0].returncode == -signal.SIGKILL
    assert peak < _PEAK_BYTES
    # Only an error stream is quoted: stdout is what the command read.
    assert str(stopped).endswith("y" * 300) is (stream == "stderr")


def test_a_caller_whose_honest_reply_is_larger_names_its_own_bound(monkeypatch):
    manager, spec = _running(monkeypatch)
    size = EXEC_CAPTURE_LIMIT_BYTES + OUTPUT_CHUNK_BYTES
    _exec_runs(monkeypatch, f"import sys; sys.stdout.write('x' * {size})")

    with pytest.raises(OutputLimitExceeded):
        manager.exec_capture(spec, ["cat", "reply"])
    result = manager.exec_capture(spec, ["cat", "reply"], max_stdout_bytes=size)

    assert (result.returncode, result.stdout) == (0, b"x" * size)


def _member_pipe(manager, spec, source: str, target: str, *, timeout_s: float = 60):
    """Pipe one member's Python source into another's."""
    return manager.pipe_member_exec(
        spec,
        source_argv=["python3", "-c", source],
        source_uid=MEMBER_UID_BASE,
        target_argv=["python3", "-c", target],
        target_uid=MEMBER_UID_BASE + 1,
        user_gid=manager.backend.gid,
        timeout_s=timeout_s,
    )


def _warns(last: str, *, exit_code: int) -> str:
    """Python source with 2 MiB of warnings, which may write no file larger than 64 KiB.

    It passes a MiB on only after them, so a pair is done only if both sides' errors are read.
    """
    return (
        "import resource, sys\n"
        "resource.setrlimit(resource.RLIMIT_FSIZE, (65536, 65536))\n"
        "sys.stderr.write('file changed as we read it\\n' * 80000)\n"
        "sys.stdin.read()\n"
        "sys.stdout.write('x' * 1048576)\n"
        f"sys.stderr.write({last!r})\n"
        f"sys.exit({exit_code})\n"
    )


@pytest.mark.parametrize("exit_codes", [(0, 0), (0, 3), (2, 0)])
def test_a_member_pipe_keeps_the_tail_of_each_sides_errors_and_no_file(monkeypatch, exit_codes):
    manager, spec = _running(monkeypatch)
    _exec_runs(monkeypatch)

    source, target = _member_pipe(
        manager,
        spec,
        _warns("the source's last line\n", exit_code=exit_codes[0]),
        _warns("the target's last line\n", exit_code=exit_codes[1]),
    )

    assert (source.returncode, target.returncode) == exit_codes
    assert source.stderr.endswith(b"\nthe source's last line\n")
    assert target.stderr.endswith(b"\nthe target's last line\n")
    assert len(source.stderr) == len(target.stderr) == OVERFLOW_TAIL_BYTES


def test_a_member_pipe_past_its_timeout_ends_both_sides(monkeypatch):
    manager, spec = _running(monkeypatch)
    started = _exec_runs(monkeypatch)
    waits = "import time; time.sleep(60)"

    with pytest.raises(SandboxError, match="member pipe failed"):
        _member_pipe(manager, spec, "print('x', flush=True); " + waits, waits, timeout_s=2)

    assert [process.returncode for process in started] == [-signal.SIGKILL] * 2


def test_a_member_pipe_whose_source_never_writes_ends_it_at_the_timeout(monkeypatch):
    manager, spec = _running(monkeypatch)
    started = _exec_runs(monkeypatch)
    waits = "import time; time.sleep(60)"

    with pytest.raises(SandboxError, match="member pipe failed"):
        _member_pipe(manager, spec, waits, waits, timeout_s=0.1)

    assert [process.returncode for process in started] == [-signal.SIGKILL]


def test_a_capture_writes_its_input_while_it_reads_the_output():
    # Far past what a pipe buffers: writing it all first would never finish.
    payload = os.urandom(4 * 1024 * 1024)

    result = capture_bounded(
        ["cat"],
        env=None,
        timeout=30,
        max_stdout_bytes=len(payload),
        max_stderr_bytes=0,
        input=payload,
    )

    assert (result.returncode, result.stdout, result.stderr) == (0, payload, b"")


def test_a_capture_hands_a_file_over_as_input_and_closes_empty_input(tmp_path):
    bundle = tmp_path / "bundle"
    bundle.write_bytes(b"bundle bytes")

    with bundle.open("rb") as handle:
        handed = capture_bounded(
            ["cat"], env=None, timeout=30, max_stdout_bytes=12, max_stderr_bytes=0, stdin=handle
        )
    # Empty input is an end of input, not a command left waiting for one.
    empty = capture_bounded(
        ["cat"], env=None, timeout=30, max_stdout_bytes=0, max_stderr_bytes=0, input=b""
    )

    assert (handed.returncode, handed.stdout) == (0, b"bundle bytes")
    assert (empty.returncode, empty.stdout) == (0, b"")


def test_a_capture_past_its_timeout_is_killed():
    started = time.monotonic()

    with pytest.raises(subprocess.TimeoutExpired):
        capture_bounded(
            [sys.executable, "-c", "import time; time.sleep(60)"],
            env=None,
            timeout=0.1,
            max_stdout_bytes=1,
            max_stderr_bytes=1,
        )

    assert time.monotonic() - started < 30


def test_a_stream_that_ends_at_its_bound_is_kept_whole():
    result = capture_bounded(
        [sys.executable, "-c", "import sys; sys.stdout.write('z' * 70000); sys.exit(3)"],
        env=None,
        timeout=30,
        max_stdout_bytes=70000,
        max_stderr_bytes=0,
    )

    assert (result.returncode, result.stdout) == (3, b"z" * 70000)


def _journals(tmp_path) -> ResidentTransportFactory:
    """A transport factory whose journal execs run here, with its state root under ``tmp_path``."""

    class _Manager:
        backend = SimpleNamespace(uid=os.getuid(), gid=os.getgid())

        def exec_capture(
            self,
            _spec,
            argv,
            *,
            timeout_s,
            input_bytes=None,
            max_stdout_bytes=EXEC_CAPTURE_LIMIT_BYTES,
            **_options,
        ):
            local = [part.replace(PLATFORM_STATE_DIR, str(tmp_path)) for part in argv]
            return capture_bounded(
                local,
                env=None,
                timeout=timeout_s,
                max_stdout_bytes=max_stdout_bytes,
                max_stderr_bytes=EXEC_CAPTURE_LIMIT_BYTES,
                input=input_bytes,
            )

    return ResidentTransportFactory(_Manager())  # type: ignore[arg-type]


def _journal_path(tmp_path, factory: ResidentTransportFactory, operation_id: str):
    path = tmp_path / "session-forks" / f"{factory._journal_key(operation_id)}.json"
    path.parent.mkdir(exist_ok=True)
    return path


def test_a_fork_journal_is_written_and_read_back(tmp_path):
    factory = _journals(tmp_path)
    spec = ChatSandboxSpec(
        thread_id="athr_01", sandbox_id="asbx_01", generation=3, runtime_id="codex"
    )

    assert factory._read_fork_journal(spec, "fork-one") is None
    factory._write_fork_journal(spec, "fork-one", {"state": "preparing"})

    assert factory._read_fork_journal(spec, "fork-one") == {"state": "preparing"}


@pytest.mark.parametrize("planted", ["device", "fifo"])
def test_a_fork_journal_that_is_not_a_regular_file_is_refused_unread(tmp_path, planted):
    factory = _journals(tmp_path)
    path = _journal_path(tmp_path, factory, "fork-one")
    if planted == "device":
        # Read through, it never ends.
        path.symlink_to("/dev/zero")
    else:
        # Read through, it never answers.
        os.mkfifo(path)
    spec = ChatSandboxSpec(
        thread_id="athr_01", sandbox_id="asbx_01", generation=3, runtime_id="codex"
    )

    with pytest.raises(DriverError, match="not a regular file"):
        factory._read_fork_journal(spec, "fork-one")


def test_a_fork_journal_past_its_bound_is_refused_after_one_byte_more(tmp_path):
    factory = _journals(tmp_path)
    path = _journal_path(tmp_path, factory, "fork-one")
    path.write_bytes(b" " * (2 * FORK_JOURNAL_MAX_BYTES))
    spec = ChatSandboxSpec(
        thread_id="athr_01", sandbox_id="asbx_01", generation=3, runtime_id="codex"
    )

    with pytest.raises(DriverError, match="larger than a journal can be"):
        factory._read_fork_journal(spec, "fork-one")
    with pytest.raises(DriverError, match="larger than a journal can be"):
        factory._write_fork_journal(spec, "fork-two", {"padding": "x" * FORK_JOURNAL_MAX_BYTES})


def _window_read(journal, offset: int, limit: int) -> bytes:
    """Run the window delta script over ``journal`` from ``offset``, as the guest does."""
    info = journal.stat()
    return subprocess.run(
        [
            sys.executable,
            "-I",
            "-c",
            WINDOW_DELTA_SCRIPT,
            str(journal),
            str(offset),
            str(info.st_dev),
            str(info.st_ino),
            str(limit),
        ],
        capture_output=True,
        check=True,
    ).stdout


def test_a_window_reads_a_long_backlog_a_bounded_slice_at_a_time(tmp_path):
    journal = tmp_path / "events.jsonl"
    journal.write_bytes(bytes(range(256)) * 10)

    slices, offset = [], 0
    while chunk := _window_read(journal, offset, 1000):
        slices.append(chunk)
        offset += len(chunk)

    assert [len(chunk) for chunk in slices] == [1000, 1000, 560]
    assert b"".join(slices) == journal.read_bytes()


def test_a_window_journal_read_holds_no_more_than_one_observation(monkeypatch, tmp_path):
    manager, spec = _running(monkeypatch)
    journal = tmp_path / "events.jsonl"
    journal.write_bytes(b"x" * (MAX_OBSERVATION_BYTES + OUTPUT_CHUNK_BYTES))
    info = journal.stat()
    real_popen = subprocess.Popen

    def guest(argv, **kwargs):
        # The exec's own command, run here against this journal.
        command = argv[argv.index("python3") :]
        command[0] = sys.executable
        command[command.index(GUEST_OBSERVER_EVENTS)] = str(journal)
        return real_popen(command, **kwargs)

    monkeypatch.setattr(chat_sandbox_mod.subprocess, "Popen", guest)
    cursor = GuestObserverCursor(
        uid=31000, offset=0, journal_dev=info.st_dev, journal_ino=info.st_ino, available=True
    )

    payload, offset = manager.member_window_journal_delta(spec, cursor)

    # The rest of the backlog is the next read's, from where this one ended.
    assert (len(payload), offset) == (MAX_OBSERVATION_BYTES, MAX_OBSERVATION_BYTES)


def test_a_failed_git_read_names_the_read_and_keeps_its_stderr_tail(tmp_path):
    process = ProcessBackend(acknowledged_unsafe=True).spawn(
        SandboxSpec(
            argv=[sys.executable, "-c", "import sys; sys.stderr.write('bad object'); sys.exit(3)"],
            workdir=str(tmp_path),
        )
    )

    with pytest.raises(
        source_preparation.WorktreeError,
        match=r"^checking the pinned base commit failed \(exit 3\): bad object$",
    ):
        source_preparation._read_bounded(
            process, what="checking the pinned base commit", deadline_s=60, max_bytes=65536
        )

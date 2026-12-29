"""Host memory bounds and shared-container command cleanup regressions."""

from __future__ import annotations

import json
import os
import subprocess
import sys
import threading
import time
import tracemalloc
from types import SimpleNamespace

import pytest
from fastapi import HTTPException
from tests.support.process_backend import ProcessBackend

from cloud_agent_host import bounded_output
from cloud_agent_host.bounded_output import (
    OUTPUT_CHUNK_BYTES,
    OUTPUT_QUEUE_ITEMS,
    STDERR_TAIL_BYTES,
    OutputPump,
    protocol_lines,
    text_chunks,
)
from cloud_agent_host.container import (
    chat_sandbox_members,
    retained_backend,
    sandbox,
)
from cloud_agent_host.container.chat_sandbox import (
    ChatSandboxManager,
    ChatSandboxSpec,
)
from cloud_agent_host.container.chat_sandbox_models import MemberProcessReceiptMissing
from cloud_agent_host.container.retained_backend import RetainedChatBackend
from cloud_agent_host.container.sandbox import ContainerBackend, SandboxError, SandboxSpec
from cloud_agent_host.manager_api.workspace_commands import _run_sandbox


@pytest.mark.parametrize("failure", ["timeout", "output"])
def test_bounded_command_cleanup_preserves_a_running_sibling(monkeypatch, tmp_path, failure):
    """Run the actual fenced wrapper/reaper locally, with no Docker operation."""
    monkeypatch.setattr(retained_backend, "ACTIVATION_TMPFS", str(tmp_path))
    monkeypatch.setattr(chat_sandbox_members, "ACTIVATION_TMPFS", str(tmp_path))
    spec = ChatSandboxSpec(
        thread_id="athr_test", sandbox_id="asbx_test", generation=1, runtime_id="codex"
    )
    manager = ChatSandboxManager(ContainerBackend(image="test", uid=os.getuid(), gid=os.getgid()))
    monkeypatch.setattr(
        manager.exact, "require", lambda _spec: SimpleNamespace(running=True, container_id="test")
    )
    monkeypatch.setattr(manager, "require_network", lambda *_args, **_kw: None)
    monkeypatch.setattr(manager.commands, "build_exec_command", lambda _spec, argv, **_kw: argv)
    monkeypatch.setattr(
        manager.commands,
        "exec_capture",
        lambda _spec, argv, **kw: subprocess.run(
            argv, capture_output=True, timeout=kw["timeout_s"], check=False
        ),
    )
    stopped = []
    monkeypatch.setattr(manager, "stop", lambda _spec: stopped.append(_spec))
    sibling = subprocess.Popen([sys.executable, "-c", "import time; time.sleep(20)"])
    script = "sleep 20" if failure == "timeout" else "yes output"
    try:
        with pytest.raises(HTTPException) as caught:
            _run_sandbox(
                RetainedChatBackend(manager, spec),
                workdir="/workspace",
                script=script,
                env={},
                timeout_s=0.2 if failure == "timeout" else 5,
                max_output_bytes=1024,
            )
        assert caught.value.status_code == (408 if failure == "timeout" else 413)
        assert stopped == []
        assert sibling.poll() is None
        assert list(tmp_path.glob("command-*.pid")) == []
    finally:
        sibling.kill()
        sibling.wait()


def test_newline_free_stdout_is_read_in_bounded_chunks():
    process = ProcessBackend(acknowledged_unsafe=True).spawn(
        SandboxSpec(
            argv=[sys.executable, "-c", 'import sys; sys.stdout.write("x" * (5 * 1024 * 1024))'],
            workdir="/tmp",
        )
    )
    sizes = [len(chunk.encode()) for chunk in process.chunks()]
    assert sum(sizes) == 5 * 1024 * 1024
    assert max(sizes) <= OUTPUT_CHUNK_BYTES
    assert process.wait() == 0


def _local_receipt_manager(monkeypatch, tmp_path):
    """A manager that runs the real launcher and reaper here, with no Docker operation."""
    monkeypatch.setattr(chat_sandbox_members, "ACTIVATION_TMPFS", str(tmp_path))
    spec = ChatSandboxSpec(
        thread_id="athr_test", sandbox_id="asbx_test", generation=1, runtime_id="codex"
    )
    manager = ChatSandboxManager(ContainerBackend(image="test", uid=os.getuid(), gid=os.getgid()))
    monkeypatch.setattr(
        manager.exact, "require", lambda _spec: SimpleNamespace(running=True, container_id="test")
    )
    monkeypatch.setattr(manager.commands, "build_exec_command", lambda _spec, argv, **_kw: argv)
    monkeypatch.setattr(
        manager.commands,
        "exec_capture",
        lambda _spec, argv, **kw: subprocess.run(
            argv, capture_output=True, timeout=kw["timeout_s"], check=False
        ),
    )
    # Each caller's receipt is gone before its kill, so the reaper's two-second
    # wait for one to appear proves nothing a single look does not.
    receipt_wait = 'while [ "$attempt" -lt 40 ]; do '
    script = chat_sandbox_members._MEMBER_REAPER_SCRIPT
    assert receipt_wait in script
    monkeypatch.setattr(
        chat_sandbox_members,
        "_MEMBER_REAPER_SCRIPT",
        script.replace(receipt_wait, receipt_wait.replace("40", "1"), 1),
    )
    return manager, spec


def _wait_for(condition, seconds: float = 10) -> None:
    deadline = time.monotonic() + seconds
    while not condition():
        assert time.monotonic() < deadline, "the condition never held"
        time.sleep(0.02)


def test_a_resident_that_exited_on_end_of_input_closes_without_a_failed_kill(monkeypatch, tmp_path):
    """Closing a resident sends EOF, then kills; a CLI may already have exited."""
    manager, spec = _local_receipt_manager(monkeypatch, tmp_path)
    pidfile = tmp_path / f"command-{'a' * 32}.pid"
    process = manager.spawn(
        spec,
        ["cat"],
        live_input=True,
        user_uid=os.getuid(),
        user_gid=os.getgid(),
        process_pidfile=str(pidfile),
    )
    _wait_for(pidfile.exists)
    process.close_stdin()
    _wait_for(lambda: not pidfile.exists())

    process.kill()

    assert process.wait() == 0


def test_a_missing_receipt_while_the_command_still_runs_is_a_failed_kill(monkeypatch, tmp_path):
    """Without a receipt nothing may be signalled, so a live command is a failure."""
    manager, spec = _local_receipt_manager(monkeypatch, tmp_path)
    monkeypatch.setattr(chat_sandbox_members, "_RECEIPT_EXIT_GRACE_S", 0.2)
    pidfile = tmp_path / f"command-{'b' * 32}.pid"
    process = manager.spawn(
        spec,
        ["sleep", "20"],
        live_input=True,
        user_uid=os.getuid(),
        user_gid=os.getgid(),
        process_pidfile=str(pidfile),
    )
    _wait_for(pidfile.exists)
    command_pid = int(pidfile.read_text().split()[0])
    pidfile.unlink()
    try:
        with pytest.raises(MemberProcessReceiptMissing):
            process.kill()
        # The Docker client is killed all the same.
        assert process.wait() is not None
    finally:
        os.killpg(command_pid, 9)


def test_only_the_reapers_silent_exit_means_the_receipt_is_missing():
    missing = chat_sandbox_members._member_kill_failure(125, "")
    assert isinstance(missing, MemberProcessReceiptMissing)
    # Docker's own failures share the code and always explain themselves.
    explained = chat_sandbox_members._member_kill_failure(125, "Error response from daemon: gone")
    assert not isinstance(explained, MemberProcessReceiptMissing)
    assert "Error response from daemon" in str(explained)
    stale = chat_sandbox_members._member_kill_failure(126, "")
    assert not isinstance(stale, MemberProcessReceiptMissing)


def test_command_reaper_refuses_a_stale_start_receipt(tmp_path):
    """A PID reused by a different process is a cleanup failure, never a kill target."""
    sibling = subprocess.Popen(
        [sys.executable, "-c", "import time; time.sleep(20)"], start_new_session=True
    )
    pidfile = tmp_path / "command-stale.pid"
    pidfile.write_text(f"{sibling.pid} 0\n")
    try:
        result = subprocess.run(
            [
                "/bin/sh",
                "-c",
                chat_sandbox_members._MEMBER_REAPER_SCRIPT,
                "sh",
                str(os.getuid()),
                str(pidfile),
            ],
            capture_output=True,
            timeout=5,
            check=False,
        )
        assert result.returncode == 126
        assert sibling.poll() is None
        assert not pidfile.exists()
    finally:
        sibling.kill()
        sibling.wait()


def test_newline_free_stderr_retains_only_a_byte_bounded_tail():
    process = ProcessBackend(acknowledged_unsafe=True).spawn(
        SandboxSpec(
            argv=[
                sys.executable,
                "-c",
                'import sys; sys.stderr.write("x" * (5 * 1024 * 1024) + "TAIL")',
            ],
            workdir="/tmp",
        )
    )
    assert process.wait() == 0
    tail = process.stderr_text()
    assert len(tail.encode()) <= STDERR_TAIL_BYTES
    assert tail.endswith("TAIL")


@pytest.mark.parametrize("wrapper", ["process", "retained"])
def test_a_live_process_stderr_is_read_without_waiting_for_its_exit(wrapper):
    """A resident CLI keeps stderr open, so its tail cannot wait for EOF."""
    argv = [
        sys.executable,
        "-c",
        "import sys, time; sys.stderr.write('warming up\\n'); sys.stderr.flush(); time.sleep(30)",
    ]
    popen = subprocess.Popen(
        argv,
        stdin=subprocess.DEVNULL,
        stdout=subprocess.PIPE,
        stderr=subprocess.PIPE,
        text=True,
    )
    process = (
        sandbox._PopenProcess(popen)
        if wrapper == "process"
        else chat_sandbox_members._RetainedExecProcess(
            popen,
            manager=SimpleNamespace(),
            spec=SimpleNamespace(container_name="test"),
            process_pidfile=None,
            user_uid=None,
            user_gid=None,
        )
    )
    try:
        deadline = time.monotonic() + 10
        while "warming up" not in process.stderr_text():
            assert time.monotonic() < deadline, "the drain never collected the first line"
            time.sleep(0.01)
        started = time.monotonic()
        assert process.stderr_text() == "warming up\n"
        assert time.monotonic() - started < 1
        assert process.poll() is None
    finally:
        popen.kill()
        popen.wait()
    # Once the process has exited, its tail is still read to the end.
    assert process.stderr_text() == "warming up\n"


def test_oversized_native_protocol_record_is_refused_before_full_accumulation():
    with pytest.raises(SandboxError, match="output record"):
        list(protocol_lines(iter(["x" * 512] * 10), max_bytes=1024))


def _short(start: str) -> str | None:
    return "short" if start.startswith("repeats,") else None


@pytest.mark.parametrize("size", [1, 7, 700, 100_000])
def test_a_line_past_the_limit_that_repeats_others_is_read_as_a_short_one(size):
    text = "first\n" + "repeats," + "x" * 5000 + "\nrepeats, short enough\nlast\n"
    chunks = [text[at : at + size] for at in range(0, len(text), size)]
    assert list(protocol_lines(iter(chunks), max_bytes=1024, shorten=_short)) == [
        "first\n",
        "short\n",
        "repeats, short enough\n",
        "last\n",
    ]


@pytest.mark.parametrize("size", [7, 700, 100_000])
def test_any_other_line_past_the_limit_is_refused(size):
    text = "first\nnew, repeats," + "x" * 5000 + "\nlast\n"
    lines = protocol_lines(
        iter([text[at : at + size] for at in range(0, len(text), size)]),
        max_bytes=1024,
        shorten=_short,
    )
    assert next(lines) == "first\n"
    with pytest.raises(SandboxError, match="exceeds the byte limit"):
        next(lines)


def test_a_shortened_line_is_never_held_past_the_limit():
    limit = 1024 * 1024

    def chunks():
        yield "repeats,"
        for _ in range(64):
            yield "x" * (limit // 2)
        yield "\n"

    tracemalloc.start()
    try:
        assert list(protocol_lines(chunks(), max_bytes=limit, shorten=_short)) == ["short\n"]
        _now, peak = tracemalloc.get_traced_memory()
    finally:
        tracemalloc.stop()
    assert peak < 3 * limit


def test_a_shortened_line_that_never_ended_is_no_line():
    assert (
        list(protocol_lines(iter(["repeats,", "x" * 5000]), max_bytes=1024, shorten=_short)) == []
    )


def test_fast_producer_backpressures_and_can_be_abandoned():
    produced = 0
    reached_capacity = threading.Event()

    def values():
        nonlocal produced
        for _ in range(1_000_000):
            produced += 1
            if produced == OUTPUT_QUEUE_ITEMS + 1:
                reached_capacity.set()
            yield "x" * OUTPUT_CHUNK_BYTES

    pump = OutputPump(values(), name="test-backpressure")
    try:
        assert reached_capacity.wait(30)
        assert pump.queue.qsize() == OUTPUT_QUEUE_ITEMS
        assert produced == OUTPUT_QUEUE_ITEMS + 1
    finally:
        pump.close()
        pump.thread.join(timeout=1)
    assert not pump.thread.is_alive()


def test_protocol_crlf_split_across_chunks_does_not_create_a_blank_record():
    assert list(protocol_lines(iter(['{"a":1}\r', '\n{"b":2}\r', "\n"]))) == [
        '{"a":1}\n',
        '{"b":2}\n',
    ]


def test_unicode_separators_inside_native_json_keep_one_record():
    record = json.dumps({"text": "before\u2028middle\u2029after"}, ensure_ascii=False) + "\n"
    lines = list(protocol_lines(iter([record[:15], record[15:]])))
    assert lines == [record]
    assert json.loads(lines[0])["text"] == "before\u2028middle\u2029after"
    assert list(protocol_lines(iter(["a\vb\fc\r", "d\n"]))) == ["a\vb\fc\rd\n"]


def test_pipe_decoder_preserves_a_utf8_character_split_across_reads(monkeypatch):
    reads = iter([b"start \xe2", b"\x82", b"\xac end", b""])
    monkeypatch.setattr(bounded_output.os, "read", lambda *_args: next(reads))
    assert "".join(text_chunks(SimpleNamespace(fileno=lambda: 42))) == "start \u20ac end"


def test_output_overflow_keeps_draining_during_scoped_cleanup():
    """Daemon attachment progress must not block the exec that reaps a command."""
    cleanup_started = threading.Event()
    discarded = threading.Event()

    class Process:
        @staticmethod
        def chunks():
            yield "x" * OUTPUT_CHUNK_BYTES
            assert cleanup_started.wait(1)
            for _ in range(OUTPUT_QUEUE_ITEMS + 1):
                yield "x" * OUTPUT_CHUNK_BYTES
            discarded.set()

        lines = chunks

        @staticmethod
        def kill():
            cleanup_started.set()
            assert discarded.wait(1), "cleanup cannot progress while its stdout attach is blocked"

        @staticmethod
        def wait():
            return -15

    backend = SimpleNamespace(base_env=lambda: {}, spawn=lambda _spec: Process())
    with pytest.raises(HTTPException) as caught:
        _run_sandbox(
            backend, workdir="/workspace", script="", env={}, timeout_s=5, max_output_bytes=1024
        )
    assert caught.value.status_code == 413

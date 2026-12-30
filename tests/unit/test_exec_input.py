"""Input and output of the host's commands in a Kata sandbox (``container/exec_input.py``)."""

from __future__ import annotations

import ast
import json
import subprocess
import sys
import tempfile
from pathlib import Path
from types import SimpleNamespace

import pytest
from tests.support.kata_docker import kata_docker

from cloud_agent_host.bounded_output import capture_bounded
from cloud_agent_host.container.chat_sandbox import ChatSandboxManager, ChatSandboxSpec
from cloud_agent_host.container.chat_sandbox_models import MEMBER_UID_BASE
from cloud_agent_host.container.exec_input import WHOLE_INPUT_BYTES, with_counted_input
from cloud_agent_host.container.sandbox import KATA_RUNTIME, ContainerBackend
from cloud_agent_host.sandbox_incidents import DRAIN_REPLY_MAX_BYTES, DRAIN_SCRIPT, MAX_DRAIN_BYTES
from cloud_agent_shared.errors import SandboxError

_HOST = Path(__file__).parents[2] / "apps/backend/cloud_agent_host"
_MIB = 1024 * 1024
_SPEC = ChatSandboxSpec(
    thread_id="athr_01",
    sandbox_id="asbx_01",
    generation=3,
    runtime_id="claude-code",
    runtime_version="2.1.220",
    sandbox_image_digest="sha256:image-pinned",
)
_SIZES = [1, 100_000, WHOLE_INPUT_BYTES, WHOLE_INPUT_BYTES + 1, 5 * _MIB]


@pytest.fixture
def run(monkeypatch, tmp_path):
    """``exec_capture`` in a Kata sandbox, for Python source."""
    manager, spec = _kata(monkeypatch, tmp_path)

    def capture(source: str, **options) -> subprocess.CompletedProcess[bytes]:
        argv = options.pop("argv", [sys.executable, "-c", source])
        return manager.exec_capture(spec, argv, **{"timeout_s": 30, "workdir": "/", **options})

    return capture


def _kata(monkeypatch, tmp_path) -> tuple[ChatSandboxManager, ChatSandboxSpec]:
    manager = ChatSandboxManager(
        ContainerBackend(image="img", runtime=KATA_RUNTIME, docker_binary=kata_docker(tmp_path))
    )
    found = SimpleNamespace(container_id="container-one")
    monkeypatch.setattr(manager.exact, "exec_target", lambda *_args, **_kwargs: (found, None))
    return manager, _SPEC


_TEN_LINES = (
    "import os, sys, time\n"
    "sys.stdin.buffer.read()\n"
    "for number in range(10):\n"
    "    os.write({fd}, b'line %d\\n' % number)\n"
    "    time.sleep(0.02)\n"
    "sys.exit(7)\n"
)
_LINES = b"".join(b"line %d\n" % number for number in range(10))


def test_the_stand_in_loses_what_kata_loses(tmp_path):
    command = [kata_docker(tmp_path), "exec", "--interactive", "container", sys.executable, "-c"]

    result = capture_bounded(
        [*command, _TEN_LINES.format(fd=1)],
        env=None,
        timeout=30,
        max_stdout_bytes=_MIB,
        max_stderr_bytes=_MIB,
        input=b"x",
    )

    assert (result.returncode, result.stdout) == (7, b"line 0\n")


@pytest.mark.parametrize("fd", [1, 2])
def test_all_a_command_writes_after_its_input_arrives(run, fd):
    result = run(_TEN_LINES.format(fd=fd), input_bytes=b"request")

    assert result.returncode == 7
    assert (result.stdout, result.stderr) == ((_LINES, b"") if fd == 1 else (b"", _LINES))


def test_a_large_answer_to_input_arrives_on_both_streams(run):
    size = 3 * _MIB
    result = run(
        "import sys\n"
        "count = int(sys.stdin.read())\n"
        "sys.stderr.write('e' * (count // 4)); sys.stdout.write('o' * count)\n",
        input_bytes=str(size).encode(),
        max_stdout_bytes=size,
    )

    assert (result.returncode, len(result.stdout), len(result.stderr)) == (0, size, size // 4)


@pytest.mark.parametrize("size", _SIZES)
@pytest.mark.parametrize("as_file", [False, True])
def test_a_command_reads_its_input_whole_and_then_its_end(run, size, as_file):
    data = bytes(range(251)) * (size // 251 + 1)
    data = data[:size]
    if not as_file:
        result = run("", argv=["cat"], input_bytes=data, max_stdout_bytes=size)
    else:
        with tempfile.TemporaryFile() as file:
            file.write(b"read before" + data)
            file.seek(len(b"read before"))
            result = run("", argv=["cat"], stdin=file, max_stdout_bytes=size)

    assert (result.returncode, result.stdout == data) == (0, True)


@pytest.mark.parametrize("size", [1, WHOLE_INPUT_BYTES + 1])
def test_a_command_may_leave_its_input_unread(run, size):
    assert run("print('done')", input_bytes=b"x" * size).stdout == b"done\n"


@pytest.mark.parametrize("empty", ["bytes", "file"])
def test_empty_input_is_never_attached(run, tmp_path, empty):
    """Input that ends empty can leave a Kata sandbox that nobody can enter or remove."""
    (tmp_path / "empty").touch()
    with (tmp_path / "empty").open("rb") as file:
        given = {"input_bytes": b""} if empty == "bytes" else {"stdin": file}
        result = run("import sys; print(repr(sys.stdin.read()))", **given)

    assert (result.returncode, result.stdout) == (0, b"''\n")


@pytest.mark.parametrize("size", [1, WHOLE_INPUT_BYTES + 1])
def test_a_command_with_input_has_no_process_beside_it(run, size):
    """The reap at a turn's end would end a launcher that stayed as the command's parent."""
    result = run(
        "import os, pathlib, sys\n"
        "parent = pathlib.Path(f'/proc/{os.getppid()}/cmdline').read_bytes()\n"
        "children = pathlib.Path('/proc/thread-self/children').read_text()\n"
        "print('kata-docker' in str(parent), repr(children))\n",
        input_bytes=b"x" * size,
    )

    assert result.stdout == b"True ''\n"


def test_a_command_with_input_starts_as_it_would_without(run, monkeypatch):
    monkeypatch.delenv("LC_CTYPE", raising=False)
    for name in ("LANG", "LC_ALL"):
        monkeypatch.setenv(name, "C")
    source = 'grep -E "^Sig(Ign|Blk|Cgt)" /proc/self/status; env | grep LC_; ls /proc/self/fd'
    argv = ["/bin/sh", "-c", source]

    assert run("", argv=argv, input_bytes=b"x").stdout == run("", argv=argv).stdout


def test_a_command_that_is_not_there_ends_as_in_a_shell(run):
    result = run("", argv=["/no/such/command"], input_bytes=b"x")

    assert (result.returncode, result.stderr) == (
        127,
        b"/no/such/command: No such file or directory\n",
    )


def test_a_command_never_starts_on_part_of_its_input(tmp_path):
    """The host's side can go away in between: a save must not go through with half a file."""
    started = tmp_path / "started"

    result = subprocess.run(
        with_counted_input(["touch", str(started)], 10), input=b"half", capture_output=True
    )

    assert result.returncode == 1 and b"did not arrive whole" in result.stderr
    assert not started.exists()


def test_every_waiting_incident_reaches_the_host_in_one_drain(run, tmp_path):
    """Its answer is larger than one read of the shim, and was lost whole."""
    journal = tmp_path / "events.jsonl"
    entries = [{"journal": "run", "seq": seq, "text": "x" * 400} for seq in range(800)]
    journal.write_text("".join(json.dumps(entry) + "\n" for entry in entries))
    request = {"journals": {str(journal): ["", -1]}, "known": {}, "budget": MAX_DRAIN_BYTES}

    result = run(
        DRAIN_SCRIPT,
        input_bytes=json.dumps(request).encode(),
        max_stdout_bytes=DRAIN_REPLY_MAX_BYTES,
    )

    lines = json.loads(result.stdout)[str(journal)]
    assert [json.loads(line)["seq"] for line in lines] == list(range(800))


def test_a_member_pipe_with_nothing_to_copy_starts_no_target(monkeypatch, tmp_path):
    manager, spec = _kata(monkeypatch, tmp_path)
    started = tmp_path / "started"

    with pytest.raises(SandboxError, match=r"nothing to copy \(exit 3\): no such folder"):
        manager.pipe_member_exec(
            spec,
            source_argv=["/bin/sh", "-c", "echo no such folder >&2; exit 3"],
            source_uid=MEMBER_UID_BASE,
            target_argv=["/bin/sh", "-c", 'touch "$1"; cat', "sh", str(started)],
            target_uid=MEMBER_UID_BASE + 1,
            user_gid=10001,
            timeout_s=20,
        )

    assert not started.exists()


def test_only_known_places_attach_a_live_input():
    """Everything else goes through ``exec_capture``, which keeps the outputs of a Kata exec."""
    attaching = {
        path.relative_to(_HOST).as_posix()
        for path in _HOST.rglob("*.py")
        for node in ast.walk(ast.parse(path.read_text(encoding="utf-8")))
        if (isinstance(node, ast.Constant) and node.value == "--interactive")
        or (
            isinstance(node, ast.keyword)
            and node.arg == "interactive"
            and not (isinstance(node.value, ast.Constant) and node.value.value is False)
        )
    }

    assert attaching == {
        # The residents.
        "container/chat_sandbox_members.py",
        # exec_capture itself and pipe_member_exec.
        "container/sandbox_commands.py",
        # The census helper: a line in and a line out, until it is closed.
        "container/chat_sandbox_observation.py",
        # The owner's Terminal.
        "container/sandbox_terminals.py",
        # These never run on Kata.
        "network/network_guard.py",
        "cli_versions/runtime_probe.py",
    }

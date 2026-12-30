"""Exercise the production normalizer, reaper and CLI wrapper with real Linux UIDs and processes.

Set AGENT_PERMISSION_TEST_IMAGE to a locally available Python image. Containers
have no network or mounts, and both programs run without Linux capabilities.
"""

from __future__ import annotations

import json
import os
import select
import subprocess
import time
import uuid
from types import SimpleNamespace
from typing import TYPE_CHECKING, Any

import pytest

from cloud_agent_host.container import chat_sandbox_members, sandbox_terminals
from cloud_agent_host.container.chat_sandbox import ChatSandboxManager, ChatSandboxSpec
from cloud_agent_host.container.chat_sandbox_models import (
    ACTIVATION_TMPFS,
    BROWSER_SERVICE_UID,
    MCP_RUNNER_UID_BASE,
    MEMBER_TMPFS_ROOT,
    MEMBER_UID_BASE,
)
from cloud_agent_host.container.environment_process import ACTION_UIDS
from cloud_agent_host.container.process_headroom import SANDBOX_PIDS_LIMIT
from cloud_agent_host.container.sandbox import ContainerBackend
from cloud_agent_host.member_setup.member_homes import (
    close_member_home_step,
    member_home,
    member_tmpdir,
)
from cloud_agent_host.resident.resident_transport import MEMBER_CLI_UMASK
from cloud_agent_host.turn.sandbox_room import sandbox_room

if TYPE_CHECKING:
    from collections.abc import Iterator

pytestmark = pytest.mark.external


_LINUX_CHECK = r"""
import json
import os
from pathlib import Path
import stat
import subprocess
import sys

payload = json.load(sys.stdin)
owner = payload["owner_uid"]
member = payload["member_uid"]
gid = payload["gid"]
registry = Path("/agent-state/claude/sessions")
history = Path("/agent-state/claude/projects/project")
workspace = Path("/workspace/repo")
directories = [workspace, registry, history, Path("/agent-state/.platform")]
for directory in directories:
    directory.mkdir(parents=True, exist_ok=True)
(registry / "123.json").write_text('{"pid":123,"sessionId":"process-only"}')
(history / "child.jsonl").write_text('native conversation stays unchanged\n')
(workspace / "result.txt").write_text('shared workspace output\n')
if payload["deny_history"]:
    blocked = history / "inaccessible-native-history"
    blocked.mkdir()
    (blocked / "parent.jsonl").write_text('must not silently skip real history\n')
    os.chown(blocked / "parent.jsonl", owner, gid)
    os.chown(blocked, owner, gid)
    blocked.chmod(0o700)
for root in [Path("/workspace"), workspace, Path("/agent-state"),
             Path("/agent-state/claude"), history.parent]:
    os.chown(root, owner, gid)
    root.chmod(0o2770)
for path in [history / "child.jsonl", workspace / "result.txt", history]:
    os.chown(path, member, gid)
    path.chmod(0o700 if path.is_dir() else 0o600)
os.chown(registry / "123.json", owner, gid)
(registry / "123.json").chmod(0o600)
os.chown(registry, owner, gid)
registry.chmod(0o700)  # Claude repeats this on each process start/resume.
platform = Path("/agent-state/.platform")
os.chown(platform, owner, gid)
platform.chmod(0o700)

def as_uid(uid, command):
    return subprocess.run(command, user=uid, group=gid, extra_groups=[],
                          capture_output=True, text=True, timeout=20)

capabilities = as_uid(member, ["python3", "-c",
    "from pathlib import Path; print(next(x for x in Path('/proc/self/status').read_text().splitlines() if x.startswith('CapEff:')))"])
assert capabilities.returncode == 0, capabilities.stderr
assert capabilities.stdout.split()[-1] == "0000000000000000", capabilities.stdout
result = as_uid(member, payload["command"])
registry_read = as_uid(owner, ["python3", "-c",
    "from pathlib import Path; print(Path('/agent-state/claude/sessions/123.json').read_text())"])
assert registry_read.returncode == 0, registry_read.stderr
history_read = as_uid(member, ["python3", "-c",
    "from pathlib import Path; print(Path('/agent-state/claude/projects/project/child.jsonl').read_text(), end='')"])
print(json.dumps({
    "returncode": result.returncode,
    "stderr": result.stderr,
    "registry_mode": stat.S_IMODE(registry.stat().st_mode),
    "registry_content": registry_read.stdout.strip(),
    "history_mode": stat.S_IMODE((history / "child.jsonl").stat().st_mode),
    "workspace_mode": stat.S_IMODE((workspace / "result.txt").stat().st_mode),
    "history_content": history_read.stdout,
}))
"""


@pytest.mark.parametrize("slot_id,deny_history", [(1, False), (0, False), (1, True)])
def test_claude_process_registry_does_not_break_member_settlement(
    monkeypatch: pytest.MonkeyPatch, slot_id: int, deny_history: bool
) -> None:
    image = os.environ.get("AGENT_PERMISSION_TEST_IMAGE")
    if not image:
        pytest.skip("set AGENT_PERMISSION_TEST_IMAGE to enable the Linux UID regression")
    manager = ChatSandboxManager(ContainerBackend(image="unused"))
    spec = ChatSandboxSpec(
        thread_id="athr_permissions",
        sandbox_id="asbx_permissions",
        generation=1,
        runtime_id="claude-code",
        resident_slot_capacity=2,
    )
    commands: list[list[str]] = []

    def capture(_spec, command, **_kwargs):
        commands.append(command)
        return SimpleNamespace(returncode=0, stdout=b"", stderr=b"")

    monkeypatch.setattr(manager.commands, "exec_capture", capture)
    manager.files.normalize_member_files(
        spec,
        slot_id=slot_id,
        user_uid=MEMBER_UID_BASE + slot_id,
        user_gid=manager.backend.gid,
    )
    assert len(commands) == 1
    payload = {
        "command": commands[0],
        "owner_uid": MEMBER_UID_BASE,
        "member_uid": MEMBER_UID_BASE + slot_id,
        "gid": manager.backend.gid,
        "deny_history": deny_history,
    }
    result = subprocess.run(
        [
            "docker",
            "run",
            "--rm",
            "--pull=never",
            "-i",
            "--network=none",
            "--user=0:0",
            f"--group-add={manager.backend.gid}",
            "--cap-drop=ALL",
            "--cap-add=CHOWN",
            "--cap-add=FOWNER",
            "--cap-add=SETUID",
            "--cap-add=SETGID",
            "--security-opt=no-new-privileges",
            "--entrypoint=python3",
            image,
            "-c",
            _LINUX_CHECK,
        ],
        input=json.dumps(payload),
        text=True,
        capture_output=True,
        timeout=60,
        check=False,
    )
    assert result.returncode == 0, result.stderr
    observed = json.loads(result.stdout)
    assert observed["registry_mode"] == 0o700, observed
    assert json.loads(observed["registry_content"]) == {"pid": 123, "sessionId": "process-only"}
    assert observed["history_content"] == "native conversation stays unchanged\n", observed
    assert observed["workspace_mode"] & 0o060 == 0o060, observed
    if deny_history:
        # A sibling's history the member cannot search fails the pass, not
        # skipped as a sibling's directory is in the workspace. The
        # message names the root, not the entry, so a hostile tree cannot make it long.
        assert observed["returncode"] != 0, observed
        assert observed["stderr"] == (
            "files under /agent-state/claude/projects could not be opened to the group\n"
        ), observed
    else:
        assert observed["returncode"] == 0, observed
        assert observed["history_mode"] & 0o060 == 0o060, observed


#: Stands in for Claude Code: a command in the background is its child, in a session of its own.
#: One of the two ignores SIGTERM, and a third process was detached by a call that has ended.
_CLI = r"""
import json, subprocess, sys, time

def command(script):
    child = subprocess.Popen(["sh", "-c", script], stdout=subprocess.PIPE, text=True,
                             start_new_session=True)
    return child.pid, int(child.stdout.readline())

polite, polite_child = command("sleep 600 & echo $!; wait")
stubborn, stubborn_child = command("trap '' TERM; sleep 600 & echo $!; while :; do wait; done")
call = subprocess.run(["sh", "-c", "setsid sleep 600 >/dev/null 2>&1 & echo $!"],
                      stdout=subprocess.PIPE, text=True, start_new_session=True)
print(json.dumps({"commands": [polite, polite_child, stubborn, stubborn_child],
                  "detached": [int(call.stdout)]}), flush=True)
time.sleep(600)
"""

#: Stands in for a sign-in in the owner's Terminal, which the host runs as the member.
_SIGN_IN = "sleep 600 & echo $! $$; wait"

#: Every live process of the caller's UID but the caller: its PID, start time, parent and terminal.
_CENSUS = r"""
import json, os
from pathlib import Path

found = []
for entry in Path("/proc").iterdir():
    if entry.name.isdigit() and int(entry.name) != os.getpid():
        try:
            fields = (entry / "stat").read_bytes().rsplit(b") ", 1)[1].split()
            if entry.stat().st_uid == os.getuid() and fields[0] not in (b"Z", b"X"):
                found.append([int(entry.name), int(fields[19]), int(fields[1]), int(fields[4])])
        except (OSError, IndexError):
            pass
print(json.dumps(found))
"""


def test_a_closed_clis_commands_end_and_the_owners_sign_in_does_not(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """The reaper's rules rest on what the kernel records of an exec, a command and an orphan.

    So does the end of a turn, which spares a sign-in opened while it ran by its terminal.
    """
    image = os.environ.get("AGENT_PERMISSION_TEST_IMAGE")
    if not image:
        pytest.skip("set AGENT_PERMISSION_TEST_IMAGE to enable the Linux process regression")
    manager = ChatSandboxManager(ContainerBackend(image="unused"))
    spec = ChatSandboxSpec(
        thread_id="athr_commands",
        sandbox_id="asbx_commands",
        generation=1,
        runtime_id="claude-code",
        resident_slot_capacity=2,
    )
    container = f"left-commands-test-{uuid.uuid4().hex}"
    who: dict[str, Any] = {
        "slot_id": 1,
        "user_uid": MEMBER_UID_BASE + 1,
        "user_gid": manager.backend.gid,
    }
    member = ["docker", "exec", "--interactive", f"--user={who['user_uid']}:{who['user_gid']}"]
    execs: list[subprocess.Popen[Any]] = []
    terminals: list[int] = []

    def start(*argv: str) -> str:
        """Run ``argv`` as the member for the rest of the test; its first line."""
        process = subprocess.Popen(
            [*member, container, *argv], stdin=subprocess.PIPE, stdout=subprocess.PIPE, text=True
        )
        execs.append(process)
        assert process.stdout is not None
        return process.stdout.readline()

    def run(argv: list[str], input_bytes: bytes = b"") -> subprocess.CompletedProcess[bytes]:
        return subprocess.run(
            [*member, container, *argv],
            input=input_bytes,
            capture_output=True,
            timeout=60,
            check=False,
        )

    def sign_in_terminal() -> list[int]:
        """Open a sign-in as the host does, on a terminal that stays outside the sandbox."""
        ours, theirs = os.openpty()
        terminals.append(ours)
        try:
            execs.append(
                subprocess.Popen(
                    [*member, "--tty", container, "sh", "-c", _SIGN_IN],
                    stdin=theirs,
                    stdout=theirs,
                    stderr=theirs,
                    start_new_session=True,
                )
            )
        finally:
            os.close(theirs)
        line = b""
        while not line.endswith(b"\n"):
            assert select.select([ours], [], [], 60)[0], "the sign-in printed nothing"
            line += os.read(ours, 1)
        return [int(pid) for pid in line.split()]

    def census() -> dict[int, tuple[int, int, int]]:
        answer = run(["python3", "-I", "-c", _CENSUS])
        assert answer.returncode == 0, answer.stderr
        return {pid: (*of_it,) for pid, *of_it in json.loads(answer.stdout)}

    monkeypatch.setattr(
        manager.commands,
        "exec_capture",
        lambda _spec, argv, *, input_bytes=b"", **_kwargs: run(list(argv), input_bytes),
    )
    subprocess.run(
        [
            *("docker", "run", "--detach", "--rm", "--init", "--pull=never", f"--name={container}"),
            *("--network=none", "--cap-drop=ALL", "--security-opt=no-new-privileges"),
            *("--entrypoint=sleep", image, "300"),
        ],
        check=True,
        capture_output=True,
        timeout=60,
    )
    try:
        sign_in = sign_in_terminal()
        before = census()
        # As the host starts a CLI: a session leader under the exec's own shell.
        started = json.loads(
            start("sh", "-c", 'setsid --fork --wait "$@"; :', "sh", "python3", "-c", _CLI)
        )
        cli_exec = execs[-1]
        during = sign_in_terminal()
        table = census()
        assert table[sign_in[1]][1] == 0, "an exec of the host's has a parent in the sandbox"
        (cli,) = {table[pid][1] for pid in started["commands"][::2]}
        assert table[started["detached"][0]][1] == 1
        assert {pid for pid, process in table.items() if process[2]} == {*sign_in, *during}
        resident = {cli, table[cli][1], table[table[cli][1]][1]} - {0}

        def identities(pids: set[int]) -> tuple[tuple[int, int], ...]:
            return tuple((pid, table[pid][0]) for pid in sorted(pids))

        manager.reap_member_processes_leaving_commands(
            spec,
            **who,
            resident=identities(resident),
            baseline=identities(resident | set(before)),
            started_too=True,
        )
        assert set(census()) == {*resident, *started["commands"], *sign_in, *during}

        run(["sh", "-c", f"kill -KILL -{cli}"])
        cli_exec.wait(timeout=30)
        left = census()
        assert set(left) == {*started["commands"], *sign_in, *during}, (
            "a killed CLI's commands go on"
        )

        manager.reap_after_member_cli(spec, **who)
        assert set(census()) == {*sign_in, *during}

        # The turn of a CLI that leaves no command in the background.
        run(["sh", "-c", "setsid sleep 600 >/dev/null 2>&1 &"])
        assert len(census()) == len(sign_in) + len(during) + 1
        manager.reap_member_processes_except(
            spec, **who, baseline=identities(set(sign_in)), resident=()
        )
        assert set(census()) == {*sign_in, *during}
    finally:
        subprocess.run(
            ["docker", "rm", "--force", "--volumes", container],
            capture_output=True,
            timeout=60,
            check=False,
        )
        for process in execs:
            process.communicate(timeout=30)
        for terminal in terminals:
            os.close(terminal)


#: Stands in for a CLI: it writes to the workspace, its home and its temporary directory, and says
#: what its PID file's mode was.
_WRITING_CLI = r"""
import os, sys, tempfile
from pathlib import Path

Path("src").mkdir()
Path("src/main.py").write_text("print()\n")
Path.home().joinpath("login.json").write_text("login")
Path(tempfile.gettempdir(), "output.log").write_text("output")
print(oct(os.stat(sys.argv[1]).st_mode & 0o777), tempfile.gettempdir())
"""

#: Runs as each of the group's other users: uses the workspace, then tries what is the member's own.
_NEIGHBOUR = r"""
import os, sys
from pathlib import Path

workspace, *private = map(Path, sys.argv[1:])
assert (workspace / "src/main.py").read_text().startswith("print()")
with (workspace / "src/main.py").open("a") as edited:
    edited.write(f"# {os.getuid()}\n")
(workspace / f"src/{os.getuid()}.txt").touch()
for path in private:
    try:
        path.read_bytes()
    except PermissionError:
        continue
    raise SystemExit(f"{os.getuid()} read {path}")
"""


def test_the_group_uses_a_running_clis_files_and_reads_nothing_private(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """The home starts as ``useradd`` leaves it: open to the group."""
    image = os.environ.get("AGENT_PERMISSION_TEST_IMAGE")
    if not image:
        pytest.skip("set AGENT_PERMISSION_TEST_IMAGE to enable the Linux umask regression")
    manager = ChatSandboxManager(ContainerBackend(image="unused"))
    spec = ChatSandboxSpec(
        thread_id="athr_umask",
        sandbox_id="asbx_umask",
        generation=1,
        runtime_id="pi",
        resident_slot_capacity=2,
    )
    gid = manager.backend.gid
    member = MEMBER_UID_BASE + 1
    home, temporary = member_home(1), member_tmpdir(1)
    tmpfs = f"{MEMBER_TMPFS_ROOT}/1"
    container = f"member-umask-test-{uuid.uuid4().hex}"
    monkeypatch.setattr(
        chat_sandbox_members,
        "spawn_target",
        lambda _manager, _spec, env, **_kwargs: (SimpleNamespace(container_id=container), env),
    )

    def run(uid: int, *argv: str) -> str:
        answer = subprocess.run(
            ["docker", "exec", f"--user={uid}:{gid}", container, *argv],
            capture_output=True,
            text=True,
            timeout=60,
            check=False,
        )
        assert answer.returncode == 0, answer.stderr
        return answer.stdout

    subprocess.run(
        [
            *("docker", "run", "--detach", "--rm", "--init", "--pull=never", f"--name={container}"),
            *("--network=none", "--cap-drop=ALL", "--cap-add=CHOWN", "--cap-add=FOWNER"),
            *("--security-opt=no-new-privileges", "--entrypoint=sleep", image, "300"),
        ],
        check=True,
        capture_output=True,
        timeout=60,
    )
    try:
        prepared = (
            f"mkdir -p /workspace {home} {tmpfs} && chmod 2770 /workspace && chmod 0755 {home} "
            f"&& chmod 0700 {tmpfs} && chown {manager.backend.uid}:{gid} /workspace "
            f"&& chown {member}:{gid} {home} {tmpfs}"
        )
        run(0, "sh", "-c", prepared)
        run(member, *close_member_home_step(1).argv)
        pidfile = f"{tmpfs}/resident-{'0' * 32}.pid"
        process = manager.spawn(
            spec,
            ["python3", "-c", _WRITING_CLI, pidfile],
            env={"HOME": home, "TMPDIR": temporary},
            user_uid=member,
            user_gid=gid,
            process_pidfile=pidfile,
            umask=MEMBER_CLI_UMASK,
        )
        said = "".join(process.lines())
        assert process.wait() == 0, process.stderr_text()
        assert said.split() == ["0o600", temporary]

        neighbours = {
            "terminal and views": manager.backend.uid,
            "sibling": MEMBER_UID_BASE,
            "browser": BROWSER_SERVICE_UID,
            "MCP server": MCP_RUNNER_UID_BASE + 1,
            "environment action": ACTION_UIDS[0],
        }
        for uid in neighbours.values():
            run(
                uid,
                *("python3", "-c", _NEIGHBOUR, "/workspace"),
                *(f"{home}/login.json", f"{temporary}/output.log"),
            )
    finally:
        subprocess.run(
            ["docker", "rm", "--force", "--volumes", container],
            capture_output=True,
            timeout=60,
            check=False,
        )


#: Leaves detached processes in the background, as a call that has ended, until none is left.
#: Fills the sandbox; with an argument it takes every place that gets free after that, too.
_FILL = r"""
import os, sys, time

keeps_starting = len(sys.argv) > 1
if keeps_starting and os.fork():
    os._exit(0)
try:
    while os.fork():
        pass
except OSError:
    if not keeps_starting:
        os._exit(0)
    os.setsid()
    os.closerange(0, 3)
    while True:
        try:
            if not os.fork():
                break
        except OSError:
            time.sleep(0.01)
    time.sleep(600)
os.setsid()
os.closerange(0, 3)
time.sleep(600)
"""


class _Sandbox:
    """A container with a sandbox's own limit of processes, reached as the host reaches one."""

    def __init__(self, monkeypatch: pytest.MonkeyPatch, container: str) -> None:
        self.container = container
        self.manager = ChatSandboxManager(ContainerBackend(image="unused"))
        self.spec = ChatSandboxSpec(
            thread_id="athr_full",
            sandbox_id="asbx_full",
            generation=1,
            runtime_id="claude-code",
            resident_slot_capacity=2,
        )
        self.member: dict[str, Any] = {
            "user_uid": MEMBER_UID_BASE + 1,
            "user_gid": self.manager.backend.gid,
        }
        self.current = SimpleNamespace(container_id=container, running=True)
        exact = self.manager.exact
        monkeypatch.setattr(exact, "exec_target", lambda *_args, **_kwargs: (self.current, None))
        monkeypatch.setattr(exact, "require", lambda _spec: self.current)
        for module in (chat_sandbox_members, sandbox_terminals):
            monkeypatch.setattr(
                module, "spawn_target", lambda _manager, _spec, env, **_kwargs: (self.current, env)
            )

    def docker(self, *argv: str) -> str:
        return subprocess.run(
            ["docker", *argv, self.container],
            check=True,
            capture_output=True,
            text=True,
            timeout=60,
        ).stdout.strip()

    def limit(self) -> int:
        return int(self.docker("inspect", "--format={{.HostConfig.PidsLimit}}"))

    def has_room(self) -> bool:
        return sandbox_room(self.manager, self.spec).processes

    def fill(self, *keeps_starting: str) -> None:
        argv = ["python3", "-I", "-c", _FILL, *keeps_starting]
        filled = self.manager.exec_capture(self.spec, argv, workdir="/", **self.member)
        assert filled.returncode == 0, filled.stderr

    def command(self) -> int:
        """Run a command as the host starts one in the sandbox, under its process receipt."""
        process = self.manager.spawn(
            self.spec,
            ["true"],
            env={},
            process_pidfile=f"{MEMBER_TMPFS_ROOT}/1/resident-{'0' * 32}.pid",
            **self.member,
        )
        return process.wait()


@pytest.fixture
def sandbox(monkeypatch: pytest.MonkeyPatch) -> Iterator[_Sandbox]:
    image = os.environ.get("AGENT_PERMISSION_TEST_IMAGE")
    if not image:
        pytest.skip("set AGENT_PERMISSION_TEST_IMAGE to enable the Linux process limit regression")
    container = f"full-sandbox-test-{uuid.uuid4().hex}"
    subprocess.run(
        [
            *("docker", "run", "--detach", "--init", "--pull=never", f"--name={container}"),
            *("--network=none", "--cap-drop=ALL", "--security-opt=no-new-privileges"),
            *(f"--pids-limit={SANDBOX_PIDS_LIMIT}", f"--tmpfs={ACTIVATION_TMPFS}:mode=0777"),
            f"--tmpfs={MEMBER_TMPFS_ROOT}/1:mode=0777",
            "--tmpfs=/workspace:mode=0777",
            *("--entrypoint=sleep", image, "300"),
        ],
        check=True,
        capture_output=True,
        timeout=60,
    )
    try:
        yield _Sandbox(monkeypatch, container)
    finally:
        subprocess.run(
            ["docker", "rm", "--force", "--volumes", container],
            capture_output=True,
            timeout=60,
            check=False,
        )


def test_a_sandbox_without_a_process_left_is_recognised_and_given_room(sandbox: _Sandbox) -> None:
    """At the limit Docker starts no command, so the host's own get room for a moment.

    That is enough to pause and close a terminal and to end the commands a member's CLI left.
    """
    assert sandbox.command() == 0
    assert sandbox.has_room()
    terminal = sandbox.manager.terminals.spawn(sandbox.spec, workdir="/", rows=24, cols=80)
    terminal.suspend()
    terminal.resume()
    sandbox.fill()

    assert sandbox.command() != 0
    assert not sandbox.has_room()
    terminal.suspend()
    # What the sandbox runs may take that room, and keeps it when the limit is lowered again.
    sandbox.docker("update", f"--pids-limit={SANDBOX_PIDS_LIMIT + 128}")
    sandbox.fill()
    sandbox.docker("update", f"--pids-limit={SANDBOX_PIDS_LIMIT}")
    assert (sandbox.manager.process_count(sandbox.spec) or 0) > SANDBOX_PIDS_LIMIT + 100
    terminal.resume()
    terminal.kill()
    assert sandbox.limit() == SANDBOX_PIDS_LIMIT
    assert not sandbox.has_room()

    sandbox.manager.reap_after_member_cli(sandbox.spec, slot_id=1, **sandbox.member)
    assert sandbox.has_room()
    assert sandbox.command() == 0


def test_a_sandbox_that_keeps_starting_processes_stops_with_its_final_archive_marked(
    sandbox: _Sandbox,
) -> None:
    """No room lasts there, so the stop needs no program of its own in the sandbox."""
    manager, spec = sandbox.manager, sandbox.spec
    expected = {"expected_container_id": sandbox.container}
    assert manager.markers.read_running_final_archive_marker(spec, **expected) is None
    manager.markers.write_final_archive_marker(spec, b"earlier", **expected)
    sandbox.fill("keeps starting")
    deadline = time.monotonic() + 30
    while sandbox.has_room():
        assert time.monotonic() < deadline

    assert sandbox.command() != 0
    assert manager.markers.read_running_final_archive_marker(spec, **expected) == b"earlier"
    manager.markers.write_final_archive_marker(spec, b"this stop", **expected)
    assert manager.markers.read_running_final_archive_marker(spec, **expected) == b"this stop"
    sandbox.docker("stop", "--time=1")

    sandbox.current.running = False
    assert manager.markers.read_final_archive_marker(spec, **expected) == b"this stop"

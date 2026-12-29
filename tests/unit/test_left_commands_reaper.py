"""The end of a turn leaves the agent's background commands running, and nothing else.

The reaper ends every process of its UID that it does not keep, so no test here lets it send a
signal: a run under this user's own UID would end the user's other programs.
"""

from __future__ import annotations

import io
import json
import os
import pty
import signal
import subprocess
import sys
from types import SimpleNamespace

import pytest

from cloud_agent_host.container import left_commands_reaper as reaper
from cloud_agent_host.container.chat_sandbox import ChatSandboxManager
from cloud_agent_host.container.chat_sandbox_members import (
    MemberExecMixin,
    left_commands_reaper_source,
)
from cloud_agent_host.container.chat_sandbox_models import (
    BROWSER_SERVICE_UID,
    MCP_RUNNER_UID_BASE,
    MCP_SERVICE_UID,
    MEMBER_UID_BASE,
    SIGN_IN_ENV,
    ChatSandboxSpec,
)
from cloud_agent_host.container.left_commands_reaper import Process
from cloud_agent_host.container.sandbox import SANDBOX_UID, ContainerBackend, SandboxError
from cloud_agent_host.environment_process import ACTION_UIDS, ENVIRONMENT_UIDS
from cloud_agent_host.member_setup import member_preparation
from cloud_agent_host.subscription_sign_in import member_login_dir
from cloud_agent_shared.host_settings import MAX_RESIDENT_SLOTS

_INIT = 1
#: What the kernel shows as the parent of an exec of the host's.
_OUTSIDE = 0
#: The device of a terminal, `/dev/pts/0`.
_TERMINAL = 34816
#: The cleanup itself, as one.
_HOSTS_EXEC = Process(910, _OUTSIDE, 91)
_WRAPPER, _CLI, _METER = 40, 41, 42
#: The CLI leads a session of its own under the exec that started it.
_RESIDENT = {
    _WRAPPER: Process(400, _OUTSIDE, _WRAPPER),
    _CLI: Process(410, _WRAPPER, _CLI),
    _METER: Process(420, _CLI, _CLI),
}


@pytest.fixture(autouse=True)
def signals(monkeypatch) -> list[tuple[int, signal.Signals]]:
    """What the reaper would have signalled; nothing is."""
    sent: list[tuple[int, signal.Signals]] = []
    monkeypatch.setattr(
        reaper,
        "os",
        SimpleNamespace(
            kill=lambda pid, sig: sent.append((pid, sig)),
            getpid=os.getpid,
            getppid=lambda: _RUNNER,
            getuid=lambda: 11001,
            listdir=lambda _path: [],
            stat=os.stat,
        ),
    )
    monkeypatch.setattr(reaper.time, "sleep", lambda _seconds: None)
    return sent


def _identities(processes: dict[int, Process]) -> set[tuple[int, int]]:
    return {(pid, process.started) for pid, process in processes.items()}


def _kept(processes, *, baseline=None, started_too=True) -> set[int]:
    """What stays besides the CLI and what it runs on."""
    left = reaper.kept(
        {**_RESIDENT, **processes},
        resident=_identities(_RESIDENT),
        baseline=_identities({**_RESIDENT, **(baseline or {})}),
        started_too=started_too,
    )
    assert set(_RESIDENT) <= left
    return left - set(_RESIDENT)


def test_a_commands_whole_tree_is_kept_and_what_a_tool_call_detached_is_not():
    command = {
        50: Process(500, _CLI, 50),  # npm run dev, as Claude starts it
        51: Process(510, 50, 50),  # its server
        52: Process(520, 51, 52),  # a worker the server gave a session of its own
        53: Process(530, 52, 52),
    }
    detached = {
        60: Process(600, _INIT, 59),  # `server &` in a tool call that has ended
        61: Process(610, _INIT, 61),  # `setsid server` in another
        62: Process(620, 61, 61),
    }
    beside_the_cli = {70: Process(700, _CLI, _CLI)}  # a hook of the CLI's still running

    assert _kept({**command, **detached, **beside_the_cli}) == set(command)


def test_a_stopped_turn_keeps_only_the_commands_from_before_it():
    earlier = {50: Process(500, _CLI, 50)}
    forked_since = {51: Process(900, 50, 50)}
    started_by_the_turn = {80: Process(800, _CLI, 80), 81: Process(810, 80, 80)}
    processes = {**earlier, **forked_since, **started_by_the_turn}

    assert _kept(processes, baseline=earlier, started_too=False) == {50, 51}
    assert _kept(processes, baseline=earlier) == set(processes)


def test_a_pid_given_to_a_later_process_is_not_the_command_that_had_it():
    earlier = {50: Process(500, _CLI, 50)}

    assert _kept({50: Process(900, _CLI, 50)}, baseline=earlier, started_too=False) == set()


def test_what_an_ended_command_leaves_behind_goes_at_the_end_of_the_next_turn():
    """The census before a turn names the orphan too, which is no reason to keep it."""
    orphan = {51: Process(510, _INIT, 50)}
    restarted_tool_server = {70: Process(700, _CLI, _CLI)}
    sign_in = {30: Process(300, _OUTSIDE, 30), 31: Process(310, 30, 30)}
    before = {**orphan, **restarted_tool_server, **sign_in}

    assert _kept(before, baseline=before) == {70, *sign_in}


def test_a_sign_in_opened_during_the_turn_is_told_by_the_hosts_terminal():
    sign_in = {
        30: Process(300, _OUTSIDE, 30, _TERMINAL),
        31: Process(310, 30, 30, _TERMINAL),
        32: Process(320, 31, 32),  # a helper of the login's, off the terminal
    }
    others = {
        35: Process(350, _OUTSIDE, 35),  # a file the host reads for the turn
        50: Process(500, _CLI, 50),
        55: Process(550, _CLI, _CLI, _TERMINAL + 1),  # `script` in a tool call
        56: Process(560, 55, 56, _TERMINAL + 1),
        60: Process(600, _INIT, 60, _TERMINAL + 2),  # one that a tool call detached
    }
    resident = _identities(_RESIDENT)
    # Not even a CLI that takes a terminal is a sign-in.
    on_terminals = {
        pid: process._replace(terminal=_TERMINAL + 3) for pid, process in _RESIDENT.items()
    }
    for own in (_RESIDENT, on_terminals):
        processes = {**own, **sign_in, **others}
        assert reaper.open_sign_ins(processes, resident=resident) == set(sign_in)
    # A later process given the PID of the CLI's wrapper is not the wrapper.
    later = {_WRAPPER: Process(990, _OUTSIDE, _WRAPPER, _TERMINAL)}
    assert reaper.open_sign_ins(later, resident=resident) == set(later)


def test_the_kernel_records_the_terminal_of_a_process():
    """A terminal that a process of the sandbox opens has its parent inside, so it is no sign-in."""
    pid, terminal = pty.fork()
    if pid == 0:
        os.execv("/bin/sh", ["sh", "-c", "echo; exec sleep 60"])
    try:
        os.read(terminal, 1)  # It has its terminal by then.
        on_terminal = reaper.read_process(pid, os.getuid())
    finally:
        os.kill(pid, signal.SIGKILL)
        os.close(terminal)
        os.waitpid(pid, 0)
    plain = subprocess.Popen(["sleep", "60"], start_new_session=True)
    try:
        without = reaper.read_process(plain.pid, os.getuid())
    finally:
        plain.kill()
        plain.wait()

    assert on_terminal is not None and without is not None
    assert (on_terminal.parent, on_terminal.session) == (os.getpid(), pid)
    assert on_terminal.terminal != 0
    assert without.terminal == 0
    assert reaper.open_sign_ins({pid: on_terminal}, resident=set()) == set()


def test_a_closed_clis_commands_are_ended_and_what_the_host_runs_is_not():
    sign_in = {
        30: Process(300, _OUTSIDE, 30),  # `claude auth login` in the owner's Terminal
        31: Process(310, 30, 30),
    }
    newer_cli = {
        90: Process(900, _OUTSIDE, 90),
        91: Process(910, 90, 91),
        92: Process(920, 91, 92),  # and a command of its agent's
    }
    left = {
        50: Process(500, _INIT, 50),  # `npm run dev`, whose CLI was killed
        51: Process(510, 50, 50),
        52: Process(520, 51, 52),
        60: Process(600, _INIT, 59),  # what an ended command left
    }

    assert reaper.under_the_host({**sign_in, **newer_cli, **left}) == {*sign_in, *newer_cli}


def test_the_kernel_records_a_command_as_the_reaper_expects():
    """Started as Claude Code 2.1.337 starts one: a child that leads a session of its own."""
    command = subprocess.Popen(
        ["/bin/bash", "-c", "sleep 60 & echo $!; wait"],
        stdout=subprocess.PIPE,
        text=True,
        start_new_session=True,
    )
    try:
        assert command.stdout is not None
        child = int(command.stdout.readline())
        found = {
            pid: reaper.read_process(pid, os.getuid()) for pid in (os.getpid(), command.pid, child)
        }
    finally:
        os.killpg(command.pid, signal.SIGKILL)
        command.communicate()

    cli = found.pop(os.getpid())
    assert cli is not None
    table = {pid: process for pid, process in found.items() if process is not None}
    assert set(table) == {command.pid, child}
    left = reaper.kept(
        {os.getpid(): cli, **table},
        resident={(os.getpid(), cli.started)},
        baseline=set(),
        started_too=True,
    )
    assert left == {os.getpid(), command.pid, child}
    assert reaper.read_process(command.pid, os.getuid()) is None


#: Its main thread exits, and its second one says when the kernel shows that.
_THREADED = """
import ctypes, threading, time
def outlive():
    for _ in range(1000):
        if open("/proc/self/stat", "rb").read().rsplit(b") ", 1)[1].startswith(b"Z"):
            print("alone", flush=True)
            time.sleep(60)
        time.sleep(0.01)
threading.Thread(target=outlive).start()
ctypes.CDLL(None).pthread_exit(None)
"""


def test_a_process_is_read_until_its_last_thread_has_ended():
    """The state the kernel gives is the main thread's, which another thread can outlive."""
    command = subprocess.Popen(
        [sys.executable, "-I", "-c", _THREADED], stdout=subprocess.PIPE, start_new_session=True
    )
    try:
        assert command.stdout is not None
        assert command.stdout.readline() == b"alone\n"
        running = reaper.read_process(command.pid, os.getuid())
        command.kill()
        # Ended, and not collected yet: it is still in /proc.
        os.waitid(os.P_PID, command.pid, os.WEXITED | os.WNOWAIT)
        ended = reaper.read_process(command.pid, os.getuid())
    finally:
        command.kill()
        command.communicate()

    assert running is not None
    assert (running.parent, running.session) == (os.getpid(), command.pid)
    assert ended is None


@pytest.mark.parametrize(
    ("read", "error"),
    [
        (PermissionError("denied"), "cannot read member process"),
        (b"41 (cut short", "cannot parse the state of member process"),
        (b"41 (sh) S one 41 41", "cannot parse the state of member process"),
    ],
)
def test_a_process_that_cannot_be_read_fails_the_cleanup(monkeypatch, read, error):
    """Taken for ended, it would go on with nobody told."""

    def opened(_path: str, _mode: str) -> io.BytesIO:
        if isinstance(read, OSError):
            raise read
        return io.BytesIO(read)

    monkeypatch.setattr(reaper, "open", opened, raising=False)
    with pytest.raises(RuntimeError, match=error):
        reaper.read_process(os.getpid(), os.getuid())


@pytest.mark.parametrize("gone", [FileNotFoundError(), ProcessLookupError()])
def test_a_process_that_ends_while_it_is_read_has_ended(monkeypatch, gone):
    def opened(_path: str, _mode: str) -> io.BytesIO:
        raise gone

    monkeypatch.setattr(reaper, "open", opened, raising=False)
    assert reaper.read_process(os.getpid(), os.getuid()) is None


def _reaper() -> reaper.Reaper:
    return reaper.Reaper(
        11001,
        lambda processes: reaper.kept(
            processes, resident=_identities(_RESIDENT), baseline=set(), started_too=True
        ),
    )


def test_only_what_is_not_kept_is_signalled(monkeypatch, signals):
    table = {
        **_RESIDENT,
        50: Process(500, _CLI, 50),
        51: Process(510, 50, 50),
        60: Process(600, _INIT, 59),
    }
    monkeypatch.setattr(reaper, "read_process", lambda pid, _uid: table.get(pid))

    def scan(_uid):
        if signals:
            table.pop(60, None)  # It ended on the first signal.
            table[52] = Process(900, 50, 50)  # The command started another process meanwhile.
        return dict(table)

    monkeypatch.setattr(reaper, "read_processes", scan)

    _reaper().reap()

    assert signals == [(60, signal.SIGTERM)]
    assert set(table) == {*_RESIDENT, 50, 51, 52}


def test_the_reaper_fails_when_something_survives_its_kill(monkeypatch, signals):
    stubborn = {77: Process(770, _INIT, 77)}
    monkeypatch.setattr(reaper, "read_processes", lambda _uid: dict(stubborn))
    monkeypatch.setattr(reaper, "read_process", lambda pid, _uid: stubborn[pid])

    with pytest.raises(RuntimeError, match="survived cleanup: 77:770"):
        _reaper().reap()
    assert signals.count((77, signal.SIGTERM)) == 20
    assert signals.count((77, signal.SIGKILL)) == 64


def test_a_pid_reused_between_the_census_and_the_signal_is_not_signalled(monkeypatch, signals):
    census = iter([{77: Process(500, _INIT, 77)}, {}])
    monkeypatch.setattr(reaper, "read_processes", lambda _uid: next(census))
    monkeypatch.setattr(reaper, "read_process", lambda *_args: Process(501, _INIT, 77))

    _reaper().reap()

    assert signals == []


@pytest.mark.parametrize("uid", ["11002", "0", "root"])
def test_the_program_reaps_no_uid_but_its_own(monkeypatch, uid):
    monkeypatch.setattr(reaper, "Reaper", lambda *_a, **_k: pytest.fail("it began to reap"))

    assert reaper.main(["-c", uid]) == 64


@pytest.mark.parametrize(
    "request_body",
    [b"{}", b"no json", b'{"resident": [[41]]}', b'{"cli_closed": false, "resident": [[41]]}'],
)
def test_the_program_reaps_nothing_on_a_request_it_cannot_read(monkeypatch, request_body):
    monkeypatch.setattr(reaper, "Reaper", lambda *_a, **_k: pytest.fail("it began to reap"))
    monkeypatch.setattr(
        reaper.sys, "stdin", SimpleNamespace(buffer=io.BytesIO(request_body)), raising=True
    )

    assert reaper.main(["-c", "11001"]) == 45


def test_a_process_tells_the_environment_it_was_started_with():
    with subprocess.Popen(
        # Wait on stdin, with no exec: mid-exec, /proc/<pid>/environ reads as empty.
        ["/bin/sh", "-c", "echo; read _"],
        env={"PATH": os.environ["PATH"], "SIGN_IN": "/logins/one"},
        stdin=subprocess.PIPE,
        stdout=subprocess.PIPE,
    ) as process:
        try:
            assert process.stdout is not None and process.stdout.readline()
            assert reaper.has_environment(process.pid, "SIGN_IN=/logins/one")
            assert not reaper.has_environment(process.pid, "SIGN_IN=/logins")
        finally:
            process.kill()
    assert not reaper.has_environment(process.pid, "SIGN_IN=/logins/one"), "it has ended"


@pytest.mark.parametrize(
    ("reads", "found"),
    [
        ([b"", b"", b"PATH=/bin\0SIGN_IN=/logins/one\0"], True),
        ([b"", b"PATH=/bin\0SIGN_IN=/logins/two\0"], False),
        ([b""] * reaper.ENVIRONMENT_READS, False),
    ],
)
def test_an_environment_that_an_exec_hides_is_read_again(monkeypatch, reads, found):
    """A sign-in whose program is just starting would otherwise end as an earlier chat's."""
    left = list(reads)
    pauses: list[float] = []
    monkeypatch.setattr(reaper.time, "sleep", pauses.append)
    monkeypatch.setattr(reaper, "open", lambda _path, _mode: io.BytesIO(left.pop(0)), raising=False)
    assert reaper.has_environment(30, "SIGN_IN=/logins/one") is found
    assert left == []
    assert pauses == [0.01] * (len(reads) - 1), "reads in a row could all fall in one exec"


def test_before_a_new_cli_only_an_open_sign_in_and_the_launch_itself_stay(monkeypatch):
    """The steps of a launch run in one exec: this program ends neither them nor the sign-in."""
    left = {50: Process(500, _CLI, 50), 60: Process(600, _INIT, 60)}
    sign_in = {30: Process(300, _OUTSIDE, 30, _TERMINAL), 31: Process(310, 30, 30, _TERMINAL)}
    runner = {_RUNNER: Process(900, _OUTSIDE, _RUNNER)}
    # A terminal the agent opened is none of the owner's.
    agents_terminal = {70: Process(700, _INIT, 70, _TERMINAL)}
    # One for a chat that was deleted while it signed in, and that held the slot before.
    earlier_chats = {20: Process(200, _OUTSIDE, 20, _TERMINAL), 21: Process(210, 20, 20, _TERMINAL)}
    table = {**_RESIDENT, **left, **sign_in, **runner, **agents_terminal, **earlier_chats}
    environments: dict[str, list[bytes]] = {}
    monkeypatch.setattr(
        reaper, "open", lambda path, _mode: io.BytesIO(environments[path].pop(0)), raising=False
    )
    kept: list[set[int]] = []
    monkeypatch.setattr(
        reaper,
        "Reaper",
        lambda _uid, keep: SimpleNamespace(reap=lambda: kept.append(keep(dict(table)))),
    )
    body = b'{"cli_closed": false, "cli_starts": true, "sign_in": "SIGN_IN=/logins/this"}'
    # In an exec of its own the program's parent is outside the sandbox.
    for parent in (runner[_RUNNER], None):
        # Only what has a terminal is read. This chat's sign-in is in an exec at first.
        environments |= {
            "/proc/30/environ": [b"", b"SIGN_IN=/logins/this\0"],
            "/proc/20/environ": [b"SIGN_IN=/logins/earlier\0"],
        }
        monkeypatch.setattr(reaper, "read_process", lambda _pid, _uid, found=parent: found)
        monkeypatch.setattr(reaper.sys, "stdin", SimpleNamespace(buffer=io.BytesIO(body)))
        assert reaper.main(["-c", "11001"]) == 0

    assert kept == [{*sign_in, _RUNNER}, {*sign_in}]


def test_the_program_ends_a_turn_or_what_a_closed_cli_left(monkeypatch):
    """One request names what the turn may leave; the other says that the CLI is gone."""
    command = {50: Process(500, _CLI, 50)}
    orphan = {60: Process(600, _INIT, 60)}
    sign_in = {30: Process(300, _OUTSIDE, 30, _TERMINAL)}
    table = {**_RESIDENT, **command, **orphan, **sign_in}
    kept: list[set[int]] = []
    monkeypatch.setattr(
        reaper,
        "Reaper",
        lambda _uid, keep: SimpleNamespace(reap=lambda: kept.append(keep(dict(table)))),
    )
    monkeypatch.setattr(reaper, "read_process", lambda _pid, _uid: _HOSTS_EXEC)
    turn = {
        "cli_closed": False,
        "resident": sorted(_identities(_RESIDENT)),
        "baseline": [],
        "leaves_commands": True,
        "started_too": False,
    }
    census = {
        **turn,
        "leaves_commands": False,
        "baseline": sorted(_identities(_RESIDENT | orphan)),
    }

    cli_ended = {**census, "resident": [], "baseline": []}

    for request in (
        turn,
        {**turn, "started_too": True},
        census,
        cli_ended,
        {"cli_closed": True},
    ):
        body = io.BytesIO(json.dumps(request).encode())
        monkeypatch.setattr(reaper.sys, "stdin", SimpleNamespace(buffer=body))
        assert reaper.main(["-c", "11001"]) == 0

    assert kept == [
        {*_RESIDENT, *sign_in},
        {*_RESIDENT, *command, *sign_in},
        {*_RESIDENT, *orphan, *sign_in},
        {*sign_in},
        {*_RESIDENT, *command, *sign_in},
    ]


_RUNNER = 90


@pytest.mark.parametrize(
    ("own", "chain", "sure"),
    [
        pytest.param(_HOSTS_EXEC, {}, True, id="an exec of its own"),
        pytest.param(
            Process(910, _RUNNER, _RUNNER),
            {_RUNNER: Process(900, _OUTSIDE, _RUNNER)},
            True,
            id="under the host's step runner",
        ),
        pytest.param(Process(910, _INIT, 91), {}, False, id="under the sandbox's init"),
        pytest.param(
            Process(910, _RUNNER, _RUNNER),
            {_RUNNER: Process(900, _INIT, _RUNNER)},
            False,
            id="a runner under the sandbox's init",
        ),
        pytest.param(Process(910, 7, 91), {}, False, id="under another user's process"),
        pytest.param(None, {}, False, id="it cannot read itself"),
    ],
)
def test_nothing_is_ended_where_the_hosts_processes_cannot_be_told(
    monkeypatch, capsys, signals, own, chain, sure
):
    """The host started this program, so it must find itself among what the host runs."""
    newer_cli = {70: Process(700, _INIT, 70)}  # What such a sandbox would show of one.
    table = {**chain, **newer_cli}
    monkeypatch.setattr(
        reaper, "read_process", lambda pid, _uid: own if pid == os.getpid() else table.get(pid)
    )

    def scan(_uid):
        if signals:
            table.pop(70, None)
        return dict(table)

    monkeypatch.setattr(reaper, "read_processes", scan)
    body = io.BytesIO(b'{"cli_closed": true}')
    monkeypatch.setattr(reaper.sys, "stdin", SimpleNamespace(buffer=body))

    assert reaper.main(["-c", "11001"]) == (0 if sure else 45)
    assert signals == ([(70, signal.SIGTERM)] if sure else [])
    assert ("cannot tell the host's own processes" in capsys.readouterr().err) is not sure


def test_the_host_sends_the_reaper_to_an_isolated_interpreter(monkeypatch):
    spec = ChatSandboxSpec(
        thread_id="athr_shared",
        sandbox_id="asbx_shared",
        generation=1,
        runtime_id="claude-code",
        resident_slot_capacity=2,
    )
    manager = ChatSandboxManager(ContainerBackend(image="img"))
    calls: list[tuple[list[str], dict]] = []
    answer = SimpleNamespace(returncode=0, stdout=b"", stderr=b"")

    def exec_capture(_spec, argv, **kwargs):
        calls.append((list(argv), kwargs))
        return answer

    monkeypatch.setattr(manager.commands, "exec_capture", exec_capture)

    def reap() -> None:
        manager.reap_member_processes_leaving_commands(
            spec,
            slot_id=1,
            user_uid=MEMBER_UID_BASE + 1,
            user_gid=manager.backend.gid,
            resident=((41, 410),),
            baseline=((50, 500), (41, 410)),
            started_too=False,
        )

    reap()
    for resident in (((41, 410),), None):
        manager.reap_member_processes_except(
            spec,
            slot_id=1,
            user_uid=MEMBER_UID_BASE + 1,
            user_gid=manager.backend.gid,
            baseline=((50, 500), (41, 410)),
            resident=resident,
        )
    manager.reap_after_member_cli(
        spec, slot_id=1, user_uid=MEMBER_UID_BASE + 1, user_gid=manager.backend.gid
    )
    for argv, kwargs in calls:
        assert argv[:3] == ["python3", "-I", "-c"]
        assert argv[3:] == [left_commands_reaper_source(), str(MEMBER_UID_BASE + 1)]
        assert kwargs["user_uid"] == MEMBER_UID_BASE + 1
    assert [json.loads(kwargs["input_bytes"]) for _argv, kwargs in calls] == [
        {
            "cli_closed": False,
            "resident": [[41, 410]],
            "baseline": [[41, 410], [50, 500]],
            "leaves_commands": True,
            "started_too": False,
        },
        {
            "cli_closed": False,
            "resident": [[41, 410]],
            "baseline": [[41, 410], [50, 500]],
            "leaves_commands": False,
        },
        {
            "cli_closed": False,
            "resident": [[41, 410], [50, 500]],  # This turn is the CLI's first.
            "baseline": [[41, 410], [50, 500]],
            "leaves_commands": False,
        },
        {"cli_closed": True},
    ]

    answer.returncode, answer.stderr = 45, b"member processes survived cleanup: 77:770"
    with pytest.raises(SandboxError, match="77:770"):
        reap()


@pytest.mark.parametrize("only_look", [False, True])
def test_a_lost_member_keeps_only_its_open_sign_in(monkeypatch, only_look):
    """Its CLI may have outlived its close, and is then an exec of the host's like any other."""
    sent: list[dict] = []

    class Manager(MemberExecMixin):
        def __init__(self) -> None:
            pass

    monkeypatch.setattr(
        member_preparation,
        "run_member_steps",
        lambda _manager, _spec, step, **who: sent.append({**who, **json.loads(step.input_bytes)}),
    )
    login = member_login_dir(2, "athr_lost")
    uid = MEMBER_UID_BASE + 2
    Manager().reap_lost_member(
        SimpleNamespace(resident_slot_capacity=4),
        slot_id=2,
        user_uid=uid,
        user_gid=10001,
        login_dir=login,
        only_look=only_look,
    )
    [request] = sent
    assert (request.pop("user_uid"), request.pop("user_gid")) == (uid, 10001)

    survivor = {10: Process(100, _OUTSIDE, 10), 11: Process(110, 10, 11)}
    left = {50: Process(500, _INIT, 50)}
    sign_in = {30: Process(300, _OUTSIDE, 30, _TERMINAL), 31: Process(310, 30, 30, _TERMINAL)}
    kept: list[tuple[str, set[int]]] = []
    monkeypatch.setattr(
        reaper,
        "Reaper",
        lambda _uid, keep: SimpleNamespace(
            reap=lambda: kept.append(("reap", keep({**survivor, **left, **sign_in}))),
            look=lambda: kept.append(("look", keep({**survivor, **left, **sign_in}))),
        ),
    )
    monkeypatch.setattr(reaper, "read_process", lambda _pid, _uid: None)
    monkeypatch.setattr(
        reaper,
        "open",
        lambda _path, _mode: io.BytesIO(f"{SIGN_IN_ENV}={login}\0".encode()),
        raising=False,
    )
    body = io.BytesIO(json.dumps(request).encode())
    monkeypatch.setattr(reaper.sys, "stdin", SimpleNamespace(buffer=body))
    assert reaper.main(["-c", "11001"]) == 0
    assert kept == [("look" if only_look else "reap", {*sign_in})]


def test_no_other_chat_and_no_terminal_runs_as_a_member():
    """The reaper sees one UID, so ending all of a member's processes reaches no one else's."""
    members = [MEMBER_UID_BASE + slot for slot in range(MAX_RESIDENT_SLOTS)]
    assert len({*members}) == MAX_RESIDENT_SLOTS
    # A terminal is the sandbox's user, or with an environment one of its or an action's.
    others = {
        SANDBOX_UID,
        BROWSER_SERVICE_UID,
        MCP_SERVICE_UID,
        *(MCP_RUNNER_UID_BASE + slot for slot in range(MAX_RESIDENT_SLOTS)),
        *ENVIRONMENT_UIDS,
        *ACTION_UIDS,
    }
    assert others.isdisjoint(members)

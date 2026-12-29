"""End what a turn started but its background commands, or what a closed CLI left running.

Runs in the sandbox as the member's own UID: the host sends this file to an isolated interpreter,
so a container made from an older image runs the same code. The image's ``member-process-reaper``
keeps only processes a census named, and a command in the background goes on starting new ones.
This one also keeps each such command's whole tree, read again from ``/proc`` before every signal.

The CLI starts a command as a child of its own that leads a session of its own, and the kernel
records both. A process cannot join another session, and one whose parent ended goes to the
container's init. So what a command detached (``&`` or ``nohup`` in one that has ended) is under
no child of the CLI, and ends with the turn. A program can still make itself look like a command:
``clone(CLONE_PARENT)`` in a child of the CLI, then ``setsid``. That gives it what a command in the
background has anyway: it runs as the same member, and ends with the CLI.

A sign-in that the owner has open in the Terminal stays too, whenever it was opened. The host starts
it on a terminal, and starts nothing else as a member that way (:func:`open_sign_ins`).

Before a new CLI starts the program can end all that runs in its slot but a sign-in for its chat.
A restore of the files does the same to a chat whose session is lost, and then has the program look
once more (``only_look``) without ending anything.

A command outlives a CLI that is killed. Once the CLI has closed, the same program ends whatever it
left: every process of the member that is not under an exec of the host's.
"""

from __future__ import annotations

import functools
import json
import os
import signal
import sys
import time
from typing import TYPE_CHECKING, NamedTuple

if TYPE_CHECKING:
    from collections.abc import Callable

MAX_PROCESSES = 4096
MAX_REQUEST_BYTES = 2_000_000
#: How often an empty environment is read, 10 ms apart, before it counts as one.
ENVIRONMENT_READS = 20

#: A process: its PID and start time, which a later process given the same PID does not share.
Identity = tuple[int, int]


class Process(NamedTuple):
    """What the kernel records of one process."""

    started: int
    parent: int
    session: int
    #: The device of its controlling terminal; 0 without one.
    terminal: int = 0
    #: Whether a signal stopped it. It acts on a SIGTERM only once it goes on.
    stopped: bool = False


def read_process(pid: int, uid: int) -> Process | None:
    """One live process of ``uid``; ``None`` for another's, or one that has ended.

    Raises for one that cannot be read, which would otherwise go on unnoticed.
    """
    try:
        if os.stat(f"/proc/{pid}").st_uid != uid:
            return None
        with open(f"/proc/{pid}/stat", "rb") as handle:
            raw = handle.read()
    except (FileNotFoundError, ProcessLookupError):
        return None
    except OSError as exc:
        raise RuntimeError(f"cannot read member process {pid}: {exc}") from exc
    try:
        # The command name is in parentheses, and may hold any byte but NUL.
        fields = raw.rsplit(b") ", 1)[1].split()
        # The state is the main thread's, which other threads can outlive: field 20 counts them all.
        if fields[0] in {b"Z", b"X"} and int(fields[17]) <= 1:
            return None
        return Process(
            started=int(fields[19]),
            parent=int(fields[1]),
            session=int(fields[3]),
            terminal=int(fields[4]),
            stopped=fields[0] == b"T",
        )
    except (IndexError, ValueError) as exc:
        raise RuntimeError(f"cannot parse the state of member process {pid}") from exc


def read_processes(uid: int) -> dict[int, Process]:
    """Every live process of ``uid`` but this one."""
    found: dict[int, Process] = {}
    for name in os.listdir("/proc"):
        if not (name.isascii() and name.isdigit()) or int(name) == os.getpid():
            continue
        process = read_process(int(name), uid)
        if process is not None:
            found[int(name)] = process
            if len(found) > MAX_PROCESSES:
                raise RuntimeError("member process census exceeds its identity fence")
    return found


def under_the_host(processes: dict[int, Process]) -> set[int]:
    """The PIDs of what the host itself runs as this member, which a CLI's end leaves running.

    That is a sign-in in the Terminal, a file read, or a newer CLI. The parent of an exec of the
    host's is outside the sandbox, where the kernel shows it as 0.
    """
    return _with_descendants(
        processes, {pid for pid, process in processes.items() if process.parent == 0}
    )


def _with_descendants(processes: dict[int, Process], roots: set[int]) -> set[int]:
    found = set(roots)
    while more := {
        pid for pid, process in processes.items() if pid not in found and process.parent in found
    }:
        found |= more
    return found


def open_sign_ins(processes: dict[int, Process], *, resident: set[Identity]) -> set[int]:
    """The PIDs of the sign-ins in the owner's Terminal, and of what runs in them.

    The kernel tells them by a parent outside the sandbox and a controlling terminal. A terminal
    that the agent opens has its parent inside, and the CLI is in ``resident``, so it is none even
    if it takes a terminal.
    """
    return _with_descendants(
        processes,
        {
            pid
            for pid, process in processes.items()
            if process.parent == 0
            and process.terminal != 0
            and (pid, process.started) not in resident
        },
    )


def has_environment(pid: int, entry: str) -> bool:
    """Whether process ``pid`` was started with ``entry`` (``NAME=value``) in its environment.

    The kernel shows an empty environment while a process is in an exec, so an empty one is read
    again. One that stays empty has no entry.
    """
    for read in range(ENVIRONMENT_READS):
        if read:
            time.sleep(0.01)
        try:
            with open(f"/proc/{pid}/environ", "rb") as handle:
                environment = handle.read()
        except OSError:
            return False
        if environment:
            return entry.encode() in environment.split(b"\0")
    return False


def kept_by_census(processes: dict[int, Process], *, baseline: set[Identity]) -> set[int]:
    """The PIDs a turn's end that leaves no command leaves running: what ran before the turn."""
    return {pid for pid, process in processes.items() if (pid, process.started) in baseline}


def require_under_the_host(uid: int) -> None:
    """Fail unless this program, which the host started, looks to :func:`under_the_host` like it.

    In a sandbox that showed the host's processes otherwise, a newer CLI and a sign-in would look
    like what the closed CLI left.
    """
    pid = os.getpid()
    own = read_process(pid, uid)
    if own is None or pid not in under_the_host({**read_processes(uid), pid: own}):
        raise RuntimeError("cannot tell the host's own processes from the agent's")


def kept(
    processes: dict[int, Process],
    *,
    resident: set[Identity],
    baseline: set[Identity],
    started_too: bool,
) -> set[int]:
    """The PIDs a turn's end leaves running.

    ``resident`` is the CLI and what it runs on, alive before its first prompt; ``baseline`` is
    every process alive before this turn. A command the turn itself started is kept only with
    ``started_too``.
    """
    alive = {pid for pid, process in processes.items() if (pid, process.started) in resident}
    commands = {
        pid
        for pid, process in processes.items()
        if pid not in alive
        and process.session == pid
        and process.parent in alive
        and (started_too or (pid, process.started) in baseline)
    }
    tree = set(commands)
    while more := {
        pid
        for pid, process in processes.items()
        if pid not in alive
        and pid not in tree
        and (process.session in commands or process.parent in tree)
    }:
        tree |= more
    # What ran before this turn and is no command's leftover: what the CLI itself started since,
    # such as a tool server it restarted between turns, and a sign-in the owner has open.
    sessions = {processes[pid].session for pid in alive}
    hosts = under_the_host(processes)
    return (
        alive
        | tree
        | {
            pid
            for pid, process in processes.items()
            if (pid, process.started) in baseline and (process.session in sessions or pid in hosts)
        }
    )


class Reaper:
    """Ends every process of one UID that ``keep`` does not name among those it is given."""

    def __init__(self, uid: int, keep: Callable[[dict[int, Process]], set[int]]) -> None:
        self._uid = uid
        self._keep = keep

    def leftovers(self) -> dict[int, Process]:
        """The processes still to end."""
        processes = read_processes(self._uid)
        keep = self._keep(processes)
        return {pid: process for pid, process in processes.items() if pid not in keep}

    def _signal(self, sig: signal.Signals) -> bool:
        """Signal the leftovers; whether there were none."""
        leftovers = self.leftovers()
        for pid, process in leftovers.items():
            now = read_process(pid, self._uid)
            if now is None or now.started != process.started:
                continue  # Never a later process given the same PID.
            try:
                os.kill(pid, sig)
                if now.stopped and sig == signal.SIGTERM:
                    os.kill(pid, signal.SIGCONT)
            except ProcessLookupError:
                continue
        return not leftovers

    def reap(self) -> None:
        """TERM, then KILL, until nothing is left over; raise if something stays."""
        for sig, rounds in ((signal.SIGTERM, 20), (signal.SIGKILL, 64)):
            for _ in range(rounds):
                if self._signal(sig):
                    return
                time.sleep(0.05)
        self.look()

    def look(self) -> None:
        """Raise if something is left over."""
        leftovers = self.leftovers()
        if leftovers:
            sample = ", ".join(f"{pid}:{leftovers[pid].started}" for pid in sorted(leftovers)[:8])
            raise RuntimeError(f"member processes survived cleanup: {sample}")


def main(argv: list[str]) -> int:
    """Reap the UID ``argv`` names by the request on stdin."""
    if len(argv) != 2 or argv[1] != str(os.getuid()) or os.getuid() == 0:
        print("member uid does not match the reaper process", file=sys.stderr)
        return 64
    try:
        payload = sys.stdin.buffer.read(MAX_REQUEST_BYTES + 1)
        if len(payload) > MAX_REQUEST_BYTES:
            raise ValueError("the request is too large")
        request = json.loads(payload)
        if request["cli_closed"] is True:
            require_under_the_host(os.getuid())
            keep = under_the_host
        elif request.get("cli_starts") is True:
            # The steps that prepare the member run in one exec, this program among them.
            own = read_process(os.getppid(), os.getuid())
            runner = {os.getppid()} if own is not None else set()
            sign_in = str(request["sign_in"])

            def keep(processes: dict[int, Process]) -> set[int]:
                # A sign-in for a chat that held the slot before has another login dir.
                others = {
                    (pid, process.started)
                    for pid, process in processes.items()
                    if process.parent == 0
                    and process.terminal != 0
                    and not has_environment(pid, sign_in)
                }
                return runner | open_sign_ins(processes, resident=others)

        else:
            baseline = {(int(pid), int(started)) for pid, started in request["baseline"]}
            resident = {(int(pid), int(started)) for pid, started in request["resident"]}
            if request["leaves_commands"] is True:
                left = functools.partial(
                    kept,
                    resident=resident,
                    baseline=baseline,
                    started_too=request["started_too"] is True,
                )
            else:
                left = functools.partial(kept_by_census, baseline=baseline)

            def keep(processes: dict[int, Process]) -> set[int]:
                return left(processes) | open_sign_ins(processes, resident=resident)

        reaper = Reaper(os.getuid(), keep)
        if request.get("only_look") is True:
            reaper.look()
        else:
            reaper.reap()
    except (KeyError, OSError, RuntimeError, TypeError, ValueError) as exc:
        print(f"member process reaper failed: {exc}", file=sys.stderr)
        return 45
    return 0


if __name__ == "__main__":
    raise SystemExit(main(sys.argv))

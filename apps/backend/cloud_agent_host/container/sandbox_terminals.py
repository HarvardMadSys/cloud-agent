"""The interactive PTY a retained chat terminal runs in."""

from __future__ import annotations

import contextlib
import errno
import fcntl
import os
import secrets
import select
import shlex
import signal
import struct
import subprocess
import termios
import threading
import time
import tty
from typing import TYPE_CHECKING, Protocol

from cloud_agent_host.container.chat_sandbox_exec import spawn_target
from cloud_agent_host.container.chat_sandbox_models import (
    ACTIVATION_TMPFS,
    CHAT_WORKDIR,
    MEMBER_TMPFS_ROOT,
    MEMBER_UID_BASE,
)
from cloud_agent_host.container.sandbox import SandboxError, TerminalProcess

if TYPE_CHECKING:
    from collections.abc import Iterator

    from cloud_agent_host.container.chat_sandbox_models import ChatSandboxSpec
    from cloud_agent_host.container.sandbox_commands import SandboxCommands


#: How long input may wait for a program that takes none of it, and one input in all. The next turn
#: pauses the terminal sooner (``hurry_input``).
_INPUT_WAIT_S = 10.0
_INPUT_LIMIT_S = 60.0
#: How often waiting input looks whether the terminal is ending or has to be paused.
_INPUT_TICK_S = 0.2
_GONE = select.POLLHUP | select.POLLERR | select.POLLNVAL
_CUT = "Part of what you typed or pasted was already sent. The rest was not."
_NOT_SENT = "What you typed or pasted was not sent."
#: How long a program has after the hangup before it is killed.
_HANGUP_GRACE_S = 3.0
#: Ends a terminal that was typed into, together with the input no program has read. Such input stays
#: pending inside a Kata sandbox: ending the shell then ends neither its exec nor that input, and the
#: sandbox starts no other command until Kata gives the input up, about a minute later.
#:
#: A program that is still reading must not go on with a part of its input, such as a pasted command
#: that lost its end. So every process that can read the terminal is stopped first, whatever its
#: process group: those of the shell's session, and those outside it that have the terminal as their
#: standard input, output or error. When that cannot be made certain, they all go on and the input is
#: left alone (``_NOT_STOPPED``).
#:
#: Input that follows the first that was thrown away is the rest of a paste. The shell, and what
#: reads the terminal in its session, has read a part of it and is killed without running again. The
#: others go on when the shell is gone, which closes the terminal for them.
#:
#: argv is the pidfile, the most seconds it may take, and the signal for the shell's group, or
#: nothing for a caller that ends the terminal itself.
_END_WITH_INPUT = r"""
import fcntl, os, signal, stat, struct, sys, termios, time

pidfile, limit, signal_name = sys.argv[1:]
deadline = time.monotonic() + float(limit)
with open(pidfile) as handle:
    shell = int(handle.read())
terminal = os.open("/proc/%d/fd/0" % shell, os.O_RDWR | os.O_NOCTTY | os.O_NONBLOCK)
device = os.fstat(terminal)
# What /dev/tty is, whichever terminal it stands for.
OWN_TERMINAL = os.makedev(5, 0)
stopped = set()

def status(path):
    # The state and the session of a process.
    with open(path + "/stat") as handle:
        fields = handle.read().rsplit(")", 1)[1].split()
    return fields[0], fields[3]

def has(pid, number):
    # The number of a terminal is unique only within its own file system.
    try:
        return os.path.samestat(os.stat("/proc/%d/fd/%d" % (pid, number)), device)
    except OSError:
        return False

def reads(pid):
    try:
        info = os.stat("/proc/%d/fd/0" % pid)
    except OSError:
        return False
    return has(pid, 0) or stat.S_ISCHR(info.st_mode) and info.st_rdev == OWN_TERMINAL

def processes():
    for name in os.listdir("/proc"):
        if not name.isdigit() or int(name) == os.getpid():
            continue
        try:
            state, session = status("/proc/" + name)
        except (OSError, IndexError):
            continue
        if state not in "ZX":
            yield int(name), session == home

def readers():
    # Any program of the session can open /dev/tty. Others got the terminal from the one that
    # started them. Bash leaves more descriptors of it in its jobs, which none of them reads.
    return [
        pid
        for pid, at_home in processes()
        if at_home or any(has(pid, number) for number in range(3))
    ]

def is_stopped(pid):
    # Each thread stops by itself.
    try:
        tasks = os.listdir("/proc/%d/task" % pid)
        return all(status("/proc/%d/task/%s" % (pid, task))[0] in "TtZX" for task in tasks)
    except OSError:
        return False

def send(pid, number):
    try:
        os.kill(pid, number)
    except ProcessLookupError:
        pass

def stop_all(patience):
    # A process started during one look is found by the next: its parent ran, and is seen to.
    asked = {}
    quiet = 0
    while quiet < 2:
        now = time.monotonic()
        running = [pid for pid in readers() if not is_stopped(pid)]
        quiet = 0 if running else quiet + 1
        for pid in running:
            # One in the middle of vfork stops only after its child, which is stopped, went on.
            if now >= deadline or now - asked.setdefault(pid, now) > patience:
                return False
            send(pid, signal.SIGSTOP)
            stopped.add(pid)
        time.sleep(0.002)
    return True

def go_on():
    while stopped:
        send(stopped.pop(), signal.SIGCONT)

def end_group():
    try:
        if signal_name:
            os.killpg(shell, getattr(signal, "SIG" + signal_name))
    except ProcessLookupError:
        pass

def end_what_was_cut():
    for pid, at_home in list(processes()):
        if at_home and pid != shell and reads(pid):
            send(pid, signal.SIGKILL)
    end_group()
    send(shell, signal.SIGKILL)
    while time.monotonic() < deadline + 1:
        try:
            if status("/proc/%d" % shell)[0] in "ZX":
                return
        except OSError:
            return
        time.sleep(0.002)

def discard():
    # Whether a part of what was typed is lost, and the program may have read another.
    before = termios.tcgetattr(terminal)
    every_byte = list(before)
    # In canonical mode the count below leaves out a line without its end.
    every_byte[3] &= ~termios.ICANON
    termios.tcsetattr(terminal, termios.TCSANOW, every_byte)
    thrown = []
    quiet = 0
    try:
        while quiet < 4:
            if time.monotonic() >= deadline:
                return True
            unread = struct.unpack("i", fcntl.ioctl(terminal, termios.FIONREAD, b"\0" * 4))[0]
            if unread:
                thrown.append(unread)
                termios.tcflush(terminal, termios.TCIFLUSH)
            quiet = 0 if unread else quiet + 1
            # More follows at once while a paste is pending.
            time.sleep(0.001 if unread else 0.02)
        termios.tcsetattr(terminal, termios.TCSANOW, before)
    except (OSError, termios.error):
        return bool(thrown)
    # A terminal holds 4 KB. One that was not nearly full had taken all there was.
    return len(thrown) > 1 or sum(thrown) >= 2048

try:
    home = status("/proc/%d" % shell)[1]
    patience = 0.05
    while not stop_all(patience):
        go_on()
        # A busy machine takes longer to stop them.
        patience *= 2
        if time.monotonic() >= deadline:
            raise SystemExit(NOT_STOPPED)
        time.sleep(0.02)
    cut = discard()
    if cut:
        end_what_was_cut()
    else:
        end_group()
finally:
    go_on()
if cut:
    try:
        # Its shell would have removed it.
        os.unlink(pidfile)
    except OSError:
        pass
"""
#: Lets everything go on that the program above can have stopped, for when it was itself ended.
#: Builtins only: a sandbox without memory or processes to spare may be what ended it.
_LET_GO_ON = """
read -r shell < "$1" || exit 0
stopped=
for process in /proc/[0-9]*; do
  { read -r line < "$process/stat"; } 2>/dev/null || continue
  set -- ${line##*) }
  if [ "$4" = "$shell" ] || [ "$process/fd/0" -ef "/proc/$shell/fd/0" ] ||
    [ "$process/fd/1" -ef "/proc/$shell/fd/0" ] || [ "$process/fd/2" -ef "/proc/$shell/fd/0" ]; then
    stopped="$stopped ${process#/proc/}"
  fi
done
# The shell may end as soon as it goes on, and with it what the others are known by.
for pid in $stopped; do kill -CONT "$pid" 2>/dev/null; done
exit 0
"""
#: The most the program above may take, and how long its exec may take to start and end.
_END_INPUT_S = 3
_EXEC_S = 5
_NOT_STOPPED = 7
#: What a signal's script exits with when the shell left no pidfile, or its process group is gone.
_NO_PIDFILE, _NO_GROUP = 3, 5
#: What a terminal puts around a paste for a program that asked for it.
_PASTE_START = b"\x1b[200~"
_PASTE_END = b"\x1b[201~"


def _wait_until_ready(fd: int, event: int, timeout_s: float | None = None) -> int:
    poll = select.poll()
    poll.register(fd, event)
    ready = poll.poll(None if timeout_s is None else timeout_s * 1000)
    return ready[0][1] if ready else 0


class _TypedInput:
    """Follows the input a program was sent, to end properly what is cut short."""

    def __init__(self) -> None:
        self.pasting = False
        # A marker can be split between two inputs.
        self._last = b""

    def sent(self, data: bytes) -> None:
        seen = self._last + data
        start, end = seen.rfind(_PASTE_START), seen.rfind(_PASTE_END)
        if start != end:
            self.pasting = start > end
        self._last = seen[1 - len(_PASTE_END) :]

    def cut(self, data: bytes, sent: int) -> bytes:
        """Only ``sent`` bytes of ``data`` went out; return what has to follow them.

        That is the rest of a character or of a paste's marker, and the end of a paste.
        """
        stop = sent
        while sent > 0 and stop < min(len(data), sent + 3) and data[stop] & 0xC0 == 0x80:
            stop += 1
        around, at = self._last + data, len(self._last) + sent
        for begun in range(1, min(at, len(_PASTE_END) - 1) + 1):
            if around[at - begun :].startswith((_PASTE_START, _PASTE_END)):
                stop = sent + len(_PASTE_END) - begun
        self.sent(data[:stop])
        ending = data[sent:stop]
        if self.pasting:
            self.sent(_PASTE_END)
            ending += _PASTE_END
        return ending


def _set_pty_size(fd: int, rows: int, cols: int) -> None:
    fcntl.ioctl(fd, termios.TIOCSWINSZ, struct.pack("HHHH", rows, cols, 0, 0))


def _terminal_rcfile(pidfile: str) -> str:
    """Name the bash startup file that belongs to one terminal's pidfile."""
    return pidfile.removesuffix(".pid") + ".bashrc"


def _terminal_bashrc(pidfile: str, rcfile: str) -> str:
    """The startup file of a terminal's interactive bash.

    It deletes itself, since bash has read it whole by then; its path stays in bash's argv, which is
    what marks the process as this terminal's.
    """
    lines = (
        f"rm -f -- {shlex.quote(rcfile)}",
        "[ -r ~/.bashrc ] && . ~/.bashrc",
        # bash turns job control back on after its startup files, which would give each command its
        # own process group. Off before every prompt, commands stay in the group that is suspended
        # and signalled.
        'PROMPT_COMMAND="set +m${PROMPT_COMMAND:+;$PROMPT_COMMAND}"',
        f"trap {shlex.quote('rm -f -- ' + shlex.quote(pidfile))} EXIT",
    )
    return "\n".join(lines) + "\n"


class TerminalUser(Protocol):
    """A user that runs one terminal's command, and has no other process in the container."""

    @property
    def uid(self) -> int:
        """Its UID."""

    def prepare(self, env: dict[str, str]) -> tuple[str, dict[str, str]]:
        """Make it ready; return its private directory, and its environment with ``env`` in it."""

    def reap(self) -> None:
        """End every process it has, or raise :class:`SandboxError`."""


class _RetainedTerminalProcess(TerminalProcess):
    """One Docker-exec PTY whose lifecycle never removes the chat container."""

    # What the platform's image always has; the wrapper falls back to ``sh`` without it.
    shell = "bash"

    def __init__(
        self,
        process: subprocess.Popen[bytes],
        *,
        commands: SandboxCommands,
        spec: ChatSandboxSpec,
        pidfile: str,
        input_fd: int,
        user: TerminalUser | None = None,
        member_uid: int | None = None,
    ) -> None:
        self._process = process
        self._commands = commands
        self._spec = spec
        self._pidfile = pidfile
        self._user = user
        # Only the member's UID can signal its sign-in terminal's process group.
        self._member_uid = member_uid
        # A blocking write would wait for good on a program that never reads its input.
        os.set_blocking(input_fd, False)
        self._input_fd: int | None = input_fd
        self._state_lock = threading.Lock()
        # Held while input is written, which can take long; a pause waits for it.
        self._write_lock = threading.Lock()
        self._fd_lock = threading.Lock()
        self._typed = _TypedInput()
        #: What has to go out before any further input.
        self._owed = b""
        self._input_by: float | None = None
        self._ending = False
        self._killed = False
        self._suspended = False
        self._was_typed_into = False
        self._left_stopped = False

    def chunks(self) -> Iterator[bytes]:
        # A descriptor of its own, so closing the input side can neither cut off buffered output nor
        # hand this read a reused descriptor number.
        with self._fd_lock:
            if self._input_fd is None:
                return
            output_fd = os.dup(self._input_fd)
        try:
            while True:
                try:
                    chunk = os.read(output_fd, 64 * 1024)
                except BlockingIOError:
                    _wait_until_ready(output_fd, select.POLLIN)
                    continue
                except OSError as exc:
                    # EIO: the Docker client closed the last descriptor for the PTY's other end.
                    if exc.errno == errno.EIO:
                        return
                    raise
                if not chunk:
                    return
                yield chunk
        finally:
            os.close(output_fd)

    def hurry_input(self, by: float | None) -> None:
        self._input_by = by

    def write(self, data: bytes) -> None:
        with self._write_lock:
            fd = self._open_terminal()
            self._was_typed_into = True
            try:
                self._write(fd, data)
            except OSError as exc:
                raise SandboxError("terminal is closed") from exc
            finally:
                os.close(fd)

    def _open_terminal(self) -> int:
        """A descriptor of the caller's own, so nothing that closes the terminal waits for it."""
        with self._fd_lock:
            if self._input_fd is None or self._ending or self._process.poll() is not None:
                raise SandboxError("terminal is closed")
            return os.dup(self._input_fd)

    def _write(self, fd: int, data: bytes) -> None:
        owed = self._owed
        taken, refusal = self._put(fd, owed + data)
        self._owed = owed[taken:]
        sent = max(0, taken - len(owed))
        if refusal is None:
            self._typed.sent(data)
            return
        partly = sent > 0 or self._typed.pasting
        if not self._owed:
            ending = self._typed.cut(data, sent)
            with contextlib.suppress(BlockingIOError):
                ending = ending[os.write(fd, ending) if ending else 0 :]
            self._owed = ending
        raise SandboxError(f"{refusal} {_CUT if partly else _NOT_SENT}")

    def _put(self, fd: int, data: bytes) -> tuple[int, str | None]:
        """Write ``data``; return how much the terminal took, and why it was not all."""
        taken = 0
        began = progressed = time.monotonic()
        blocked = False
        while taken < len(data):
            if self._ending or self._process.poll() is not None:
                raise SandboxError("terminal is closed")
            try:
                written = os.write(fd, memoryview(data)[taken:])
            except BlockingIOError:
                now = time.monotonic()
                by = self._input_by
                if by is not None and now >= by:
                    return taken, "The chat's next turn paused the terminal."
                if now - progressed >= _INPUT_WAIT_S:
                    return taken, "The program in the terminal is not reading its input."
                if now - began >= _INPUT_LIMIT_S:
                    return taken, "The program in the terminal reads its input too slowly."
                if blocked:
                    # Said to be ready, and it was not.
                    time.sleep(0.01)
                if _wait_until_ready(fd, select.POLLOUT, _INPUT_TICK_S) & _GONE:
                    raise SandboxError("terminal is closed") from None
                blocked = True
                continue
            if written == 0:
                raise OSError("terminal input closed")
            taken += written
            progressed = time.monotonic()
            blocked = False
        return taken, None

    def resize(self, rows: int, cols: int) -> None:
        fd = self._open_terminal()
        try:
            _set_pty_size(fd, rows, cols)
            # Docker CLI forwards its TTY's new dimensions to the exec on SIGWINCH.
            os.kill(self._process.pid, signal.SIGWINCH)
        except OSError as exc:
            raise SandboxError("terminal cannot be resized") from exc
        finally:
            os.close(fd)

    def _exec_beside(self, argv: list[str], *, timeout_s: float) -> int:
        """Run ``argv`` in the sandbox as the terminal's own user; its exit status."""
        signal_uid = self._user.uid if self._user is not None else self._member_uid
        return self._commands.exec_capture(
            self._spec,
            argv,
            timeout_s=timeout_s,
            user_uid=signal_uid,
            user_gid=self._commands.backend.gid if signal_uid is not None else None,
        ).returncode

    def _signal_tree(self, signal_name: str, *, hung_up: bool = False) -> None:
        """Signal the shell's process group; one that is gone needs no signal that ends it."""
        script = (
            # The shell creates the file before it writes the line, so an empty one is waited for.
            'attempt=0; while ! { read -r pid < "$1"; } 2>/dev/null; do '
            f'attempt=$((attempt + 1)); test "$attempt" -lt "$2" || exit {_NO_PIDFILE}; '
            # Builtins only: in a sandbox at its limit of processes the shell can start none.
            "sleep 0.05; done; "
            'case "$pid" in ""|*[!0-9]*) exit 2;; esac; '
            # The sandbox image has no /bin/kill; the shell builtin takes a process group.
            f'kill -{signal_name} -"$pid" 2>/dev/null || exit {_NO_GROUP}'
        )
        # A shell that hung up may have removed its pidfile: there is none to wait for.
        attempts = "1" if hung_up else "100"
        status = self._exec_beside(
            ["/bin/sh", "-c", script, "sh", self._pidfile, attempts], timeout_s=15
        )
        if status == _NO_GROUP and signal_name in ("HUP", "KILL"):
            return
        if status == _NO_PIDFILE and hung_up:
            return
        # A natural exit can win this race and is the requested end state. A live client without a
        # confirmed signal fails closed, so a protected workspace phase cannot overlap it.
        if status != 0 and self._process.poll() is None:
            raise SandboxError(f"terminal cannot receive {signal_name}")

    def _end_with_input(self, signal_name: str) -> bool:
        """End a terminal that was typed into with what its program has not read.

        ``signal_name`` goes to the shell's process group. False when there is nothing to do or it
        could not be done: the close goes on without it, and calls ``_let_go_on``.
        """
        if not self._was_typed_into or self._process.poll() is not None:
            return False
        program = _END_WITH_INPUT.replace("NOT_STOPPED", str(_NOT_STOPPED))
        argv = ["python3", "-I", "-c", program, self._pidfile, str(_END_INPUT_S), signal_name]
        try:
            status = self._exec_beside(argv, timeout_s=_END_INPUT_S + _EXEC_S)
        except SandboxError:
            status = -1
        self._left_stopped = status not in (0, _NOT_STOPPED)
        return status == 0

    def _let_go_on(self) -> None:
        """Resume what an unfinished ``_end_with_input`` left stopped.

        Called after the signal that ends the terminal, which a stopped program meets first.
        """
        if self._left_stopped:
            self._left_stopped = False
            with contextlib.suppress(SandboxError):
                self._exec_beside(
                    ["/bin/sh", "-c", _LET_GO_ON, "sh", self._pidfile], timeout_s=_EXEC_S
                )

    def _set_suspended(self, suspended: bool) -> None:
        with self._state_lock, self._write_lock:
            if self._killed or self._process.poll() is not None:
                return
            if self._suspended is suspended:
                return
            self._signal_tree("STOP" if suspended else "CONT")
            self._suspended = suspended

    def suspend(self) -> None:
        self._set_suspended(True)

    def resume(self) -> None:
        self._set_suspended(False)

    def _close_input(self) -> None:
        with self._fd_lock:
            input_fd = self._input_fd
            self._input_fd = None
            if input_fd is not None:
                with contextlib.suppress(OSError):
                    os.close(input_fd)

    def kill(self) -> None:
        self._ending = True
        with self._state_lock:
            if self._killed:
                return
            if self._user is not None:
                # The reap below asks every process of the user to end, and then ends it.
                self._end_with_input("")
                self._let_go_on()
                try:
                    self._user.reap()
                except SandboxError:
                    # It runs in the container, and one that has stopped has nothing left to end.
                    current = self._commands.exact.inspect(self._spec.container_name)
                    if current is not None and current.running:
                        raise
                self._close_input()
                if self._process.poll() is None:
                    self._process.kill()
                self._process.wait(timeout=5)
                self._killed = True
                return
            # A paused terminal acts on no hangup, so waiting for one would always run out.
            hung_up = self._end_with_input("KILL" if self._suspended else "HUP")
            if self._process.poll() is None and not self._suspended:
                # An interactive shell ignores SIGTERM, but not a hangup.
                if not hung_up:
                    self._signal_tree("HUP")
                hung_up = True
                self._let_go_on()
                deadline = time.monotonic() + _HANGUP_GRACE_S
                while self._process.poll() is None and time.monotonic() < deadline:
                    time.sleep(0.05)
            if self._process.poll() is None:
                self._signal_tree("KILL", hung_up=hung_up)
            self._let_go_on()
            if self._process.poll() is None:
                with contextlib.suppress(ProcessLookupError, OSError):
                    os.killpg(self._process.pid, signal.SIGKILL)
            try:
                self._process.wait(timeout=5)
            except subprocess.TimeoutExpired as exc:
                raise SandboxError("terminal Docker exec could not be stopped") from exc
            self._close_input()
            self._killed = True

    def wait(self) -> int:
        try:
            return self._process.wait()
        finally:
            self._close_input()


class SandboxTerminals:
    """Open terminals in a chat's running container."""

    def __init__(self, commands: SandboxCommands) -> None:
        self.commands = commands

    def spawn(
        self,
        spec: ChatSandboxSpec,
        *,
        env: dict[str, str] | None = None,
        workdir: str = CHAT_WORKDIR,
        rows: int,
        cols: int,
        argv: list[str] | None = None,
        user: TerminalUser | None = None,
        member_slot: int | None = None,
    ) -> TerminalProcess:
        """Attach a PTY to one shell without creating or killing a container.

        ``user`` runs ``argv`` as a user of its own. ``member_slot`` runs it as that member instead,
        with only the environment given: a member's sign-in, which writes its login into the
        member's private home.
        """
        current, env = spawn_target(
            self.commands,
            spec,
            env,
            not_running="chat sandbox must be started before terminal exec",
        )
        token = secrets.token_hex(16)
        member_uid: int | None = None
        if member_slot is not None:
            if user is not None or not argv:
                raise SandboxError("a member terminal runs one command as that member only")
            if not 0 <= member_slot < spec.resident_slot_capacity:
                raise SandboxError("member terminal slot is outside sandbox capacity")
            member_uid = MEMBER_UID_BASE + member_slot
            pidfile = f"{MEMBER_TMPFS_ROOT}/{member_slot}/terminal-{token}.pid"
        elif user is not None:
            directory, env = user.prepare(env or {})
            pidfile = f"{directory}/terminal-{token}.pid"
        else:
            pidfile = f"{ACTIVATION_TMPFS}/terminal-{token}.pid"
        uid = user.uid if user is not None else member_uid
        rcfile = _terminal_rcfile(pidfile)
        # Docker's TTY exec starts this wrapper as the foreground process-group leader, and the
        # pidfile names that group, which suspend and kill signal. Every shell command has to stay
        # in it. bash always turns job control on and leads its own group, so it replaces the
        # wrapper instead of running under it, and its rcfile turns job control off before every
        # prompt. Nothing in the group can resume a stopped job, so SIGTSTP is ignored. The ``sh``
        # fallback outlives Ctrl-C and Ctrl-\ to remove its pidfile.
        script = (
            'pidfile="$1"; rcfile="$2"; '
            'printf "%s\\n" "$$" > "$pidfile" || exit 126; '
            "umask 0002; "
            "trap '' TSTP TTIN TTOU; "
            'if [ "$#" -gt 3 ]; then shift 3; exec "$@"; fi; '
            "if command -v bash >/dev/null 2>&1; then "
            'if printf "%s" "$3" > "$rcfile"; then '
            "SHELL=$(command -v bash); export SHELL; "
            'exec bash --rcfile "$rcfile" -i; fi; fi; '
            'rm -f "$rcfile"; '
            'cleanup() { rm -f "$pidfile"; }; '
            "trap 'cleanup' EXIT; "
            "trap : INT QUIT; "
            '/bin/sh +m -i; status=$?; exit "$status"'
        )
        command = self.commands.build_exec_command(
            spec,
            [
                "/bin/sh",
                "-c",
                script,
                "sh",
                pidfile,
                rcfile,
                _terminal_bashrc(pidfile, rcfile),
                *(argv or []),
            ],
            env=env,
            workdir=workdir,
            interactive=True,
            tty=True,
            user_uid=uid,
            user_gid=self.commands.backend.gid if uid is not None else None,
            container_id=current.container_id,
        )
        master_fd, slave_fd = os.openpty()
        try:
            _set_pty_size(slave_fd, rows, cols)
            tty.setraw(slave_fd)
            # The Docker CLI reads the window size from its *stdout*: with a pipe there it drops
            # every SIGWINCH and the shell never learns the browser's dimensions.
            process = subprocess.Popen(
                command,
                env=self.commands.exec_client_env(env),
                stdin=slave_fd,
                stdout=slave_fd,
                stderr=slave_fd,
                bufsize=0,
                start_new_session=True,
            )
        except Exception:
            with contextlib.suppress(OSError):
                os.close(master_fd)
            raise
        finally:
            with contextlib.suppress(OSError):
                os.close(slave_fd)
        return _RetainedTerminalProcess(
            process,
            commands=self.commands,
            spec=spec,
            pidfile=pidfile,
            input_fd=master_fd,
            user=user,
            member_uid=member_uid,
        )

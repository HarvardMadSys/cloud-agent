"""The interactive PTY a retained chat terminal runs in."""

from __future__ import annotations

import contextlib
import errno
import fcntl
import os
import select
import shlex
import signal
import struct
import subprocess
import termios
import threading
import time
from typing import TYPE_CHECKING

from cloud_agent_host.container.retained_backend import RetainedChatBackend
from cloud_agent_host.container.sandbox import SandboxError, TerminalProcess

if TYPE_CHECKING:
    from collections.abc import Iterator

    from cloud_agent_host.container.chat_sandbox import ChatSandboxManager
    from cloud_agent_host.container.chat_sandbox_models import ChatSandboxSpec


#: How long input may wait for a program that takes none of it, and one input in all. The next turn
#: pauses the terminal sooner (``hurry_input``).
_INPUT_WAIT_S = 10.0
_INPUT_LIMIT_S = 60.0
#: How often waiting input looks whether the terminal is ending or has to be paused.
_INPUT_TICK_S = 0.2
_GONE = select.POLLHUP | select.POLLERR | select.POLLNVAL
_CUT = "Part of what you typed or pasted was already sent. The rest was not."
_NOT_SENT = "What you typed or pasted was not sent."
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


class _RetainedTerminalProcess(TerminalProcess):
    """One Docker-exec PTY whose lifecycle never removes the chat container."""

    # What the platform's image always has; the wrapper falls back to ``sh`` without it.
    shell = "bash"

    def __init__(
        self,
        process: subprocess.Popen[bytes],
        *,
        manager: ChatSandboxManager,
        spec: ChatSandboxSpec,
        pidfile: str,
        input_fd: int,
        operation_uid: int | None = None,
        member_uid: int | None = None,
    ) -> None:
        self._process = process
        self._manager = manager
        self._spec = spec
        self._pidfile = pidfile
        self._operation_uid = operation_uid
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

    def _signal_tree(self, signal_name: str) -> None:
        script = (
            'attempt=0; while [ ! -r "$1" ]; do '
            'attempt=$((attempt + 1)); test "$attempt" -lt 100 || exit 3; '
            # Builtins only: in a sandbox at its limit of processes the shell can start none.
            'sleep 0.05; done; read -r pid < "$1" || exit 4; '
            'case "$pid" in ""|*[!0-9]*) exit 2;; esac; '
            # The sandbox image has no /bin/kill; the shell builtin takes a process group.
            f'kill -{signal_name} -"$pid" 2>/dev/null'
        )
        signal_uid = self._operation_uid if self._operation_uid is not None else self._member_uid
        result = self._manager.exec_capture(
            self._spec,
            ["/bin/sh", "-c", script, "sh", self._pidfile],
            timeout_s=15,
            user_uid=signal_uid,
            user_gid=self._manager.backend.gid if signal_uid is not None else None,
        )
        # A natural exit can win this race and is the requested end state. A live client without a
        # confirmed signal fails closed, so a protected workspace phase cannot overlap it.
        if result.returncode != 0 and self._process.poll() is None:
            raise SandboxError(f"terminal cannot receive {signal_name}")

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
            if self._operation_uid is not None:
                from cloud_agent_host.environment_process import kill_identity

                try:
                    kill_identity(
                        RetainedChatBackend(self._manager, self._spec), self._operation_uid
                    )
                except SandboxError:
                    # It runs in the container, and one that has stopped has nothing left to end.
                    current = self._manager.inspect(self._spec.container_name)
                    if current is not None and current.running:
                        raise
                self._close_input()
                if self._process.poll() is None:
                    self._process.kill()
                self._process.wait(timeout=5)
                self._killed = True
                return
            if self._process.poll() is None and not self._suspended:
                # An interactive shell ignores SIGTERM, but not a hangup. A paused one acts on
                # neither, so the wait below would always run out.
                self._signal_tree("HUP")
                deadline = time.monotonic() + 3
                while self._process.poll() is None and time.monotonic() < deadline:
                    time.sleep(0.05)
            if self._process.poll() is None:
                self._signal_tree("KILL")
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

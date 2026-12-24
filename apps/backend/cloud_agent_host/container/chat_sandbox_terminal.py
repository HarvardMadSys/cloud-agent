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


#: How long one input may wait for the program to read it. The next turn cannot pause the terminal
#: meanwhile.
_INPUT_WAIT_S = 10.0


def _wait_until_ready(fd: int, event: int, timeout_s: float | None = None) -> None:
    poll = select.poll()
    poll.register(fd, event)
    poll.poll(None if timeout_s is None else timeout_s * 1000)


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
        self._write_lock = threading.Lock()
        self._killed = False
        self._suspended = False

    def chunks(self) -> Iterator[bytes]:
        # A descriptor of its own, so closing the input side can neither cut off buffered output nor
        # hand this read a reused descriptor number.
        with self._write_lock:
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

    def write(self, data: bytes) -> None:
        with self._write_lock:
            if self._process.poll() is not None or self._input_fd is None:
                raise SandboxError("terminal is closed")
            deadline = time.monotonic() + _INPUT_WAIT_S
            try:
                remaining = memoryview(data)
                while remaining:
                    try:
                        written = os.write(self._input_fd, remaining)
                    except BlockingIOError:
                        left = deadline - time.monotonic()
                        if left <= 0:
                            raise SandboxError(
                                "The program in the terminal is not reading its input. "
                                "The rest of what you typed or pasted was not sent."
                            ) from None
                        _wait_until_ready(self._input_fd, select.POLLOUT, left)
                        continue
                    if written == 0:
                        raise OSError("terminal input closed")
                    remaining = remaining[written:]
            except OSError as exc:
                raise SandboxError("terminal is closed") from exc

    def resize(self, rows: int, cols: int) -> None:
        with self._write_lock:
            if self._input_fd is None or self._process.poll() is not None:
                raise SandboxError("terminal is closed")
            try:
                _set_pty_size(self._input_fd, rows, cols)
                # Docker CLI forwards its TTY's new dimensions to the exec on SIGWINCH.
                os.kill(self._process.pid, signal.SIGWINCH)
            except OSError as exc:
                raise SandboxError("terminal cannot be resized") from exc

    def _signal_tree(self, signal_name: str) -> None:
        script = (
            'attempt=0; while [ ! -r "$1" ]; do '
            'attempt=$((attempt + 1)); test "$attempt" -lt 100 || exit 3; '
            'sleep 0.05; done; pid=$(cat "$1") || exit 4; '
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
        with self._write_lock:
            input_fd = self._input_fd
            self._input_fd = None
            if input_fd is not None:
                with contextlib.suppress(OSError):
                    os.close(input_fd)

    def kill(self) -> None:
        with self._state_lock:
            if self._killed:
                return
            if self._operation_uid is not None:
                from cloud_agent_host.environment_process import kill_identity

                kill_identity(RetainedChatBackend(self._manager, self._spec), self._operation_uid)
                self._close_input()
                if self._process.poll() is None:
                    self._process.kill()
                self._process.wait(timeout=5)
                self._killed = True
                return
            if self._process.poll() is None:
                # An interactive shell ignores SIGTERM, but not a hangup.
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

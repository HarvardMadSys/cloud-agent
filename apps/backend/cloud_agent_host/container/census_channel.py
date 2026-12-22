"""One long-lived window helper per container, for its members' census.

The supervisor censuses every running member once a second. A ``docker exec`` for each would cost
the host a Docker CLI process and the guest a process tree that the observer journals too. The
helper's ``serve`` form answers the same requests, one per line, on a single exec: a line carries
the one-shot form's arguments and is answered with its exit status.

A request that is not answered in time fails that one census, and the next starts another channel. A
helper that went quiet is killed rather than read later: its late answer would be taken for the next
request's.

A channel exists only while a window is open in its container, so a census still queued for a closed
window never starts a helper that nothing would close.
"""

from __future__ import annotations

import contextlib
import math
import os
import re
import select
import subprocess
import threading
import time
from typing import TYPE_CHECKING

from cloud_agent_host.container.sandbox import SandboxError

if TYPE_CHECKING:
    from collections.abc import Mapping, Sequence

#: How long a closing helper gets to exit on the end of its input before it is killed.
CLOSE_GRACE_S = 0.5
#: How long the helper waits for the observer before it answers 1 (``REQUEST_TIMEOUT_MS`` in
#: ``deploy/sandbox/member-window.c``).
HELPER_ANSWER_TIMEOUT_S = 1.5
#: Never shorter than the helper's own wait, plus a margin for the exec: a request abandoned earlier
#: costs the whole channel.
MIN_REQUEST_TIMEOUT_S = HELPER_ANSWER_TIMEOUT_S + 0.5
#: Every word of a request: a verb, a decimal number or a measurement identifier.
_WORD = re.compile(r"[A-Za-z0-9_-]+")
#: Every answer is one exit status digit and a newline.
_ANSWERS = {b"0\n": 0, b"1\n": 1, b"2\n": 2}
_ANSWER_BYTES = 2


def request_line(words: Sequence[str]) -> bytes:
    """The one-shot form's arguments as one ``serve`` request line.

    A word that would not split back into the same argument is refused.
    """
    if not words or not all(_WORD.fullmatch(word) for word in words):
        raise SandboxError("window request does not fit one serve line")
    return (" ".join(words) + "\n").encode("ascii")


class CensusChannel:
    """One ``serve`` helper process: a request line in, exactly one status line out."""

    def __init__(self, command: Sequence[str], env: Mapping[str, str] | None = None) -> None:
        self.command = tuple(command)
        try:
            self._process = subprocess.Popen(
                self.command,
                env=None if env is None else dict(env),
                stdin=subprocess.PIPE,
                stdout=subprocess.PIPE,
                stderr=subprocess.DEVNULL,
                bufsize=0,
            )
        except OSError as exc:
            raise SandboxError(f"chat sandbox exec failed: {exc}") from exc
        assert self._process.stdin is not None and self._process.stdout is not None
        self._stdin = self._process.stdin
        self._stdout = self._process.stdout
        self._lock = threading.Lock()
        self._ended = False
        try:
            # Only one short request is ever outstanding, so a write that would block means the
            # helper stopped reading, which fails the request.
            os.set_blocking(self._stdin.fileno(), False)
        except BaseException:
            self._end(grace_s=0.0)
            raise

    def alive(self) -> bool:
        """Whether the helper may still answer: not ended here, and not exited."""
        return not self._ended and self._process.poll() is None

    def request(self, line: bytes, timeout_s: float) -> int:
        """Send one request line and return the exit status it is answered with.

        Raises :class:`SandboxError`, after killing the helper, when it does not answer within
        ``timeout_s``, has exited, or answers outside its protocol.
        """
        deadline = time.monotonic() + timeout_s
        if not self._lock.acquire(timeout=max(0.0, timeout_s)):
            raise SandboxError("census channel is busy")
        try:
            if self._ended:
                raise SandboxError("census channel is closed")
            try:
                return self._exchange(line, deadline)
            except (OSError, SandboxError) as exc:
                self._end(grace_s=0.0)
                if isinstance(exc, SandboxError):
                    raise
                raise SandboxError(f"census channel failed: {exc}") from exc
        finally:
            self._lock.release()

    def close(self) -> None:
        """End the helper: its input first, so that it exits on its own; killed if not."""
        with self._lock:
            self._end(grace_s=CLOSE_GRACE_S)

    def _exchange(self, line: bytes, deadline: float) -> int:
        if os.write(self._stdin.fileno(), line) != len(line):
            raise SandboxError("census channel took part of a request")
        poller = select.poll()
        poller.register(self._stdout.fileno(), select.POLLIN)
        answer = b""
        while len(answer) < _ANSWER_BYTES:
            remaining_ms = math.ceil((deadline - time.monotonic()) * 1000)
            if remaining_ms <= 0 or not poller.poll(remaining_ms):
                raise SandboxError("census channel did not answer in time")
            chunk = os.read(self._stdout.fileno(), _ANSWER_BYTES - len(answer))
            if not chunk:
                raise SandboxError("census helper exited")
            answer += chunk
        status = _ANSWERS.get(answer)
        if status is None:
            raise SandboxError("census helper answered outside its protocol")
        return status

    def _end(self, *, grace_s: float) -> None:
        """Stop the helper and reap it; the caller holds the channel's lock."""
        if self._ended:
            return
        self._ended = True
        process = self._process
        with contextlib.suppress(OSError):
            self._stdin.close()
        if grace_s > 0:
            with contextlib.suppress(subprocess.TimeoutExpired):
                process.wait(timeout=grace_s)
        if process.poll() is None:
            with contextlib.suppress(OSError):
                process.kill()
            with contextlib.suppress(subprocess.TimeoutExpired):
                process.wait(timeout=CLOSE_GRACE_S)
        with contextlib.suppress(OSError):
            self._stdout.close()


class CensusChannels:
    """Each open container's census channel, by container name, started on first use."""

    def __init__(self) -> None:
        self._guard = threading.Condition(threading.Lock())
        self._channels: dict[str, CensusChannel] = {}
        #: The names with a window open.
        self._open: set[str] = set()
        #: Names whose channel a request is starting, outside the guard.
        self._starting: set[str] = set()

    def open(self, key: str) -> None:
        """Let ``key`` take censuses: a window is open there."""
        with self._guard:
            self._open.add(key)

    def retire(self, key: str) -> CensusChannel | None:
        """Refuse every request on ``key`` until it opens again, and detach its channel.

        The caller closes the returned channel outside its own locks: closing waits for a request
        still in flight.
        """
        with self._guard:
            self._open.discard(key)
            return self._channels.pop(key, None)

    def close_all(self) -> None:
        """Retire every name and close every channel: the manager is stopping."""
        with self._guard:
            self._open.clear()
            channels = list(self._channels.values())
            self._channels.clear()
        for channel in channels:
            channel.close()

    def request(
        self,
        key: str,
        command: Sequence[str],
        words: Sequence[str],
        *,
        timeout_s: float,
        env: Mapping[str, str] | None = None,
    ) -> int:
        """Answer one window request on ``key``'s channel, starting one when it has none.

        ``command`` starts the helper in the container the request is for. A channel another command
        started, as in another container under the same name, is never used. Raises
        :class:`SandboxError` for a request no channel answered.
        """
        line = request_line(words)
        deadline = time.monotonic() + max(timeout_s, MIN_REQUEST_TIMEOUT_S)
        channel = self._channel(key, tuple(command), env, deadline)
        try:
            return channel.request(line, deadline - time.monotonic())
        except SandboxError:
            # One that was merely busy is still the container's: dropping it would leave a live
            # helper that nothing closes.
            with self._guard:
                if self._channels.get(key) is channel and not channel.alive():
                    del self._channels[key]
            raise

    def _channel(
        self,
        key: str,
        command: tuple[str, ...],
        env: Mapping[str, str] | None,
        deadline: float,
    ) -> CensusChannel:
        with self._guard:
            while True:
                if key not in self._open:
                    raise SandboxError("no member window is open in this container")
                current = self._channels.get(key)
                if current is not None and current.command == command and current.alive():
                    return current
                if key not in self._starting:
                    break
                remaining = deadline - time.monotonic()
                if remaining <= 0:
                    raise SandboxError("census channel is still starting")
                self._guard.wait(remaining)
            self._starting.add(key)
            # Reap every helper that exited with nobody asking it since, too.
            retired = [
                self._channels.pop(name)
                for name in [
                    name
                    for name, other in self._channels.items()
                    if name == key or not other.alive()
                ]
            ]
        # Outside the guard, so a slow fork holds up this container's census alone.
        try:
            started = CensusChannel(command, env)
        except BaseException:
            self._settle(key, None, retired)
            raise
        if not self._settle(key, started, retired):
            started.close()
            raise SandboxError("no member window is open in this container")
        return started

    def _settle(
        self, key: str, started: CensusChannel | None, retired: list[CensusChannel]
    ) -> bool:
        """End ``key``'s start, keeping ``started`` only while the name is still open."""
        with self._guard:
            self._starting.discard(key)
            self._guard.notify_all()
            kept = started if key in self._open else None
            if kept is not None:
                self._channels[key] = kept
        for old in retired:
            old.close()
        return kept is not None

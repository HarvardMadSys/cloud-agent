"""One long-lived window helper per container, for its members' census.

The supervisor censuses every running member once a second
(:mod:`cloud_agent_host.observe.parallel_window_census`). Taking each census
with a fresh ``docker exec`` of the window helper cost the host a Docker CLI
process per member per second, and the guest a process tree -- the runtime's
wrapper, then the helper -- whose every fork, exec and exit the guest observer
journals beside the census record itself. The helper's ``serve`` form answers
the same requests one per line on a single exec instead. A line carries exactly
the one-shot form's arguments and is answered with exactly its exit status, so
a census taken either way reaches the observer as the same datagram from the
same trusted binary, and its caller learns the same thing from it.

A channel is never something to wait on. A request it cannot answer within the
census's own timeout, or a helper that has exited, fails that one census as a
failed exec did, and the next census starts another channel. A helper that went
quiet is killed rather than read later: its late answer would be taken for the
next request's.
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

#: How long a closing helper gets to see the end of its input and exit before
#: it is killed.
CLOSE_GRACE_S = 0.5
#: Every word of a request: a verb, a decimal number or a measurement identifier.
_WORD = re.compile(r"[A-Za-z0-9_-]+")
#: Every answer is one exit status digit and a newline.
_ANSWERS = {b"0\n": 0, b"1\n": 1, b"2\n": 2}
_ANSWER_BYTES = 2


def request_line(words: Sequence[str]) -> bytes:
    """The one-shot form's arguments as one ``serve`` request line.

    A word that would not split back into the same argument is refused, so a
    line can never mean anything the same exec could not.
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
        # A request is a few dozen bytes and only one is ever outstanding, so the
        # pipe cannot fill: a write that would block means the helper stopped
        # reading, which fails the request rather than waiting on it.
        os.set_blocking(self._stdin.fileno(), False)
        self._lock = threading.Lock()
        self._ended = False

    def alive(self) -> bool:
        """Whether the helper may still answer: not ended here, and not exited."""
        return not self._ended and self._process.poll() is None

    def request(self, line: bytes, timeout_s: float) -> int:
        """Send one request line and return the exit status it is answered with.

        Raises :class:`SandboxError` when the helper does not answer within
        ``timeout_s`` (a wait for another request on this channel included),
        has exited, or answers outside its protocol. It is killed first.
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
        """End the helper: the end of its input first, so it exits on its own; killed if not."""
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
    """Each container's census channel, by container name, started on first use."""

    def __init__(self) -> None:
        self._guard = threading.Lock()
        self._channels: dict[str, CensusChannel] = {}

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

        ``command`` starts the helper's ``serve`` form in the container the
        request is for. A channel another command started, in another container
        under the same name for one, is never used. Raises :class:`SandboxError`
        for a request no channel answered; the next request starts a new one.
        """
        line = request_line(words)
        channel = self._channel(key, tuple(command), env)
        try:
            return channel.request(line, timeout_s)
        except SandboxError:
            with self._guard:
                if self._channels.get(key) is channel:
                    del self._channels[key]
            raise

    def pop(self, key: str) -> CensusChannel | None:
        """Detach ``key``'s channel, for its caller to close once nothing there takes a census."""
        with self._guard:
            return self._channels.pop(key, None)

    def _channel(
        self, key: str, command: tuple[str, ...], env: Mapping[str, str] | None
    ) -> CensusChannel:
        retired: list[CensusChannel] = []
        try:
            with self._guard:
                current = self._channels.get(key)
                if current is not None and current.command == command and current.alive():
                    return current
                # Whichever census starts a channel also reaps every helper that
                # exited with nobody asking it since -- its container stopped --
                # so no finished helper is left behind.
                for name in [
                    name
                    for name, other in self._channels.items()
                    if name == key or not other.alive()
                ]:
                    retired.append(self._channels.pop(name))
                started = self._channels[key] = CensusChannel(command, env)
                return started
        finally:
            for old in retired:
                old.close()


__all__ = ["CLOSE_GRACE_S", "CensusChannel", "CensusChannels", "request_line"]

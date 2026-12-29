"""The turns this host runs at once, and the handover that gives each to its child.

The number of turns is a limit, not a population: raising it lets the next poll
claim more; lowering it stops claiming and the turns already running finish.

A claimed turn holds a database slot and a lease, so the child says once, on a
pipe of its own, whether it took the turn:

* no process was created, or the child answered ``declined``: it provably never
  began, so the claim goes back to the queue and no attempt is spent;
* the child answered ``accepted``: it owns the turn, and only the lease and the
  retained-session recovery rules decide what follows;
* end-of-file, silence, an unexpected answer or a failure is ambiguous, and
  ambiguity is not proof: the turn stays claimed and the child stays counted.
"""

from __future__ import annotations

import contextlib
import errno
import json
import os
import select
import threading
import time
from dataclasses import dataclass
from typing import TYPE_CHECKING, Any, Protocol

from cloud_agent_host.logging_utils import get_logger
from cloud_agent_shared.shared_protocol import (
    HOST_CONCURRENCY_MAX_SLOTS,
    HOST_CONCURRENCY_MIN_SLOTS,
)

if TYPE_CHECKING:
    from collections.abc import Callable, Mapping

logger = get_logger(__name__)

ENV_DEFAULT_SLOTS = "AGENT_HOST_SLOTS"
DEFAULT_SLOTS = 3
MIN_SLOTS = HOST_CONCURRENCY_MIN_SLOTS
MAX_SLOTS = HOST_CONCURRENCY_MAX_SLOTS

#: The point of no return: after it, this host never hands the turn back.
HANDOVER_ACCEPTED = "accepted"
#: The child received no turn it could run: nothing happened.
HANDOVER_DECLINED = "declined"

#: A deadline only a wedged child reaches.
HANDOVER_TIMEOUT_S = 60.0

LAUNCH_STARTED = "started"
#: The child provably never began: the claim may be handed back.
LAUNCH_NOT_STARTED = "not_started"
#: The child may or may not have begun. Never handed back; the lease decides.
LAUNCH_UNCERTAIN = "uncertain"

#: Consecutive launch failures before this host stops claiming, so a broken
#: image does not take the whole queue apart one claim at a time.
LAUNCH_FAILURES_BEFORE_PAUSE = 3
LAUNCH_BACKOFF_S = 5.0
LAUNCH_BACKOFF_CAP_S = 300.0


def default_slots(environ: Mapping[str, str] | None = None) -> int:
    """How many turns this host runs at once until an operator says otherwise.

    Raises ``ValueError`` outside the protocol's bounds, so a misconfigured host
    fails at startup.
    """
    raw = ((environ if environ is not None else os.environ).get(ENV_DEFAULT_SLOTS) or "").strip()
    if not raw:
        return DEFAULT_SLOTS
    try:
        value = int(raw)
    except ValueError:
        value = -1
    if not MIN_SLOTS <= value <= MAX_SLOTS:
        raise ValueError(
            f"{ENV_DEFAULT_SLOTS} must be an integer from {MIN_SLOTS} through {MAX_SLOTS} "
            f"(got {raw!r})"
        )
    return value


def requested_slots(value: object) -> int | None:
    """The operator's number, or ``None`` for one this host may not honour."""
    if isinstance(value, bool) or not isinstance(value, int):
        return None
    return value if MIN_SLOTS <= value <= MAX_SLOTS else None


def write_handover(fd: int, line: str) -> None:
    """Send the child's one-line answer and close the descriptor; never raises.

    Standard output is not closed: the deployment check points the handover
    there to read the answer from ``docker exec``.
    """
    with contextlib.suppress(OSError):
        os.write(fd, f"{line}\n".encode())
    if fd > 2:
        with contextlib.suppress(OSError):
            os.close(fd)


def read_handover(
    fd: int,
    *,
    timeout_s: float = HANDOVER_TIMEOUT_S,
    clock: Callable[[], float] = time.monotonic,
) -> str | None:
    """Read the child's answer; ``None`` when the deadline passes first.

    An empty string means the child closed the descriptor without answering,
    which is no proof that it never accepted the turn. A transport error
    propagates. The descriptor is always closed.
    """
    deadline = clock() + timeout_s
    chunks: list[bytes] = []
    try:
        while True:
            remaining = deadline - clock()
            if remaining <= 0:
                return None
            try:
                ready, _, _ = select.select([fd], [], [], remaining)
            except OSError as exc:
                if exc.errno == errno.EINTR:
                    continue
                raise
            if not ready:
                return None
            try:
                chunk = os.read(fd, 256)
            except OSError as exc:
                if exc.errno == errno.EINTR:
                    continue
                raise
            if not chunk:
                # Exiting closes the child's end too.
                return b"".join(chunks).decode(errors="replace").strip()
            chunks.append(chunk)
            if b"\n" in chunk:
                return b"".join(chunks).decode(errors="replace").split("\n", 1)[0].strip()
            if sum(len(part) for part in chunks) > 4096:
                # Not an answer; bounded, since the writer has proved nothing yet.
                return ""
    finally:
        with contextlib.suppress(OSError):
            os.close(fd)


class TurnHandle(Protocol):
    """What this module needs of a child process: ``subprocess.Popen``'s shape."""

    def poll(self) -> int | None:
        """Return the exit status, or ``None`` while the child runs."""
        ...

    def kill(self) -> None:
        """Stop the child now (SIGKILL)."""
        ...


@dataclass(frozen=True)
class LaunchResult:
    """A launch's outcome, and the handle to track when there is one."""

    outcome: str
    handle: TurnHandle | None = None
    detail: str = ""


@dataclass(frozen=True)
class RunningTurn:
    """One turn this host handed to a child."""

    job_id: str
    attempt_id: int
    thread_id: str
    handle: TurnHandle


@dataclass(frozen=True)
class FinishedTurn:
    """A child that has exited, and the status it exited with."""

    job_id: str
    attempt_id: int
    thread_id: str
    exit_code: int


class TurnPool:
    """The turns this host is running, and the rule for taking another."""

    def __init__(
        self,
        *,
        launch: Callable[[dict[str, Any]], LaunchResult],
        clock: Callable[[], float] = time.monotonic,
        failures_before_pause: int = LAUNCH_FAILURES_BEFORE_PAUSE,
        backoff_s: float = LAUNCH_BACKOFF_S,
        backoff_cap_s: float = LAUNCH_BACKOFF_CAP_S,
    ) -> None:
        self._launch = launch
        self._clock = clock
        self._failures_before_pause = failures_before_pause
        self._backoff_s = backoff_s
        self._backoff_cap_s = backoff_cap_s
        self._turns: list[RunningTurn] = []
        self._launch_failures = 0
        self._claim_not_before = 0.0
        self._launch_error = ""
        self._stopping = False
        #: Set from any thread when a slot may have come free.
        self._freed = threading.Event()

    @property
    def launch_error(self) -> str:
        """Why this host is not claiming, reported on the heartbeat; ``""`` when it is healthy."""
        return self._launch_error

    def running(self) -> int:
        """Turns in flight, counting one whose child is still starting up."""
        return len(self._turns)

    def may_claim(self, limit: int) -> bool:
        """Whether this host may take one more turn right now."""
        if self._stopping:
            return False
        if len(self._turns) >= limit:
            return False
        return self._clock() >= self._claim_not_before

    def slot_freed(self) -> None:
        """End a :meth:`wait_for_slot` now, from any thread: an outside holder let go of a slot."""
        self._freed.set()

    def wait_for_slot(self, timeout: float) -> bool:
        """Wait ``timeout`` seconds, or less once a slot comes free; whether one did.

        During a launch backoff no freed slot may be claimed, so the wait runs
        to its end.
        """
        if self._clock() < self._claim_not_before:
            time.sleep(timeout)
            return False
        freed = self._freed.wait(timeout)
        # Cleared after the wait: one freed later sets it again.
        self._freed.clear()
        return freed

    def reap(self) -> list[FinishedTurn]:
        """Forget children that have exited, and say which they were."""
        finished: list[FinishedTurn] = []
        for turn in list(self._turns):
            code = turn.handle.poll()
            if code is None:
                continue
            self._turns.remove(turn)
            finished.append(FinishedTurn(turn.job_id, turn.attempt_id, turn.thread_id, code))
        return finished

    def launch(self, job: dict[str, Any]) -> LaunchResult:
        """Hand one claimed turn to a child, and say whether it began.

        Only ``LAUNCH_NOT_STARTED`` lets the caller hand the claim back.
        """
        job_id = str(job.get("job_id") or "")
        attempt_id = int(job.get("attempt_id") or 0)
        thread_id = str(job.get("thread_id") or "")
        result = self._launch(job)
        if result.handle is not None:
            self._turns.append(RunningTurn(job_id, attempt_id, thread_id, result.handle))
            self._watch(result.handle, job_id=job_id)
        if result.outcome == LAUNCH_STARTED:
            self._launch_succeeded()
        else:
            self._launch_failed(job_id=job_id, result=result)
        return result

    def shutdown(
        self,
        *,
        immediate: bool = False,
        wait: Callable[[float], None] = time.sleep,
    ) -> list[FinishedTurn]:
        """Stop claiming and wait for every child, or kill them now.

        A child is one turn and exits when that finishes, so it is not signalled:
        a signal during interpreter startup would beat its handler.
        """
        self._stopping = True
        finished: list[FinishedTurn] = []
        if immediate:
            for turn in self._turns:
                turn.handle.kill()
        while True:
            finished.extend(self.reap())
            if not self._turns:
                return finished
            wait(0.5)

    def _watch(self, handle: TurnHandle, *, job_id: str) -> None:
        """Set the freed flag as soon as ``handle``'s child exits, without collecting it.

        With ``WNOWAIT`` the child stays a zombie until :meth:`reap` polls it.
        ``Popen.wait`` would hold Popen's lock through the wait, so a ``kill``
        just after the exit could signal a reused PID. An unwatched exit is found
        when the caller's wait runs out.
        """
        pid = getattr(handle, "pid", None)
        if not isinstance(pid, int) or not hasattr(os, "waitid"):
            return

        def watch() -> None:
            try:
                os.waitid(os.P_PID, pid, os.WEXITED | os.WNOWAIT)
            except OSError:
                # Collected already.
                pass
            finally:
                self._freed.set()

        try:
            threading.Thread(target=watch, name=f"turn-exit-{pid}", daemon=True).start()
        except RuntimeError:
            logger.warning(
                "agent_turn_exit_unwatched",
                extra={"event": "agent_turn_exit_unwatched", "job_id": job_id},
            )

    def _launch_succeeded(self) -> None:
        self._launch_failures = 0
        self._claim_not_before = 0.0
        self._launch_error = ""

    def _launch_failed(self, *, job_id: str, result: LaunchResult) -> None:
        self._launch_failures += 1
        logger.warning(
            "agent_turn_launch_failed",
            extra={
                "event": "agent_turn_launch_failed",
                "job_id": job_id,
                "outcome": result.outcome,
                "detail": result.detail,
                "consecutive": self._launch_failures,
            },
        )
        if self._launch_failures < self._failures_before_pause:
            return
        delay = min(
            self._backoff_s * 2 ** (self._launch_failures - self._failures_before_pause),
            self._backoff_cap_s,
        )
        self._claim_not_before = self._clock() + delay
        self._launch_error = (
            f"{self._launch_failures} turns in a row could not be started "
            f"({result.detail or result.outcome}); this host is not claiming for {delay:.0f}s"
        )


def encode_turn(job: Mapping[str, Any]) -> bytes:
    """Serialize a claimed turn for delivery on a child's standard input.

    It carries the turn's credentials, and a process's arguments and
    environment are readable by anyone who can see it.
    """
    return (json.dumps(dict(job), separators=(",", ":")) + "\n").encode()


def decode_turn(raw: str) -> dict[str, Any] | None:
    """Read a delivered turn; ``None``, which declines it, for anything that is not one."""
    text = raw.strip()
    if not text:
        return None
    try:
        payload = json.loads(text)
    except ValueError:
        return None
    if not isinstance(payload, dict) or not payload.get("job_id"):
        return None
    return payload

"""How a claimed turn reaches its child: a cold start, or a spare started ahead.

A cold child pays for its interpreter and the runner's imports, about 0.3 s,
while its host waits. A spare, started with ``--spare`` before the claim it will
serve, has imported everything and blocks reading its standard input. Its command
line holds only this host's configuration; everything that differs per turn
travels in the turn. Until then it holds no turn and no credential, so retiring
one is always safe: at end-of-file it exits without running anything.

Once a live child's standard input is being written, any failure is ambiguous,
for a spare exactly as for a cold child.
"""

from __future__ import annotations

import contextlib
import functools
import os
import select
import subprocess
import sys
from dataclasses import dataclass
from typing import TYPE_CHECKING, Any

import httpx

from cloud_agent_host.logging_utils import get_logger
from cloud_agent_host.service.host_runtime import (
    HANDOVER_ACCEPTED,
    HANDOVER_DECLINED,
    HANDOVER_TIMEOUT_S,
    LAUNCH_NOT_STARTED,
    LAUNCH_STARTED,
    LAUNCH_UNCERTAIN,
    LaunchResult,
    encode_turn,
    read_handover,
)
from cloud_agent_host.service.runner_stop import STOPPING

if TYPE_CHECKING:
    from collections.abc import Callable, Mapping

    from cloud_agent_host.runtime_qualification import HostQualification

logger = get_logger(__name__)

#: The parent's additions a turn's child reads; every other underscore key of a
#: claim is stripped, so a claim can supply none.
CHILD_HANDOFF_KEYS = frozenset({"_profiling", "_host_settings"})

#: The lease owner name the turn runs under, added after the strip.
WORKER_ID_KEY = "_worker_id"

#: Enough to finish its imports.
SPARE_RETIRE_WAIT_S = 5.0


def child_turn_payload(payload: Mapping[str, Any]) -> dict[str, Any]:
    """The claim without its underscore keys but the profiling and settings handoff."""
    return {
        key: value
        for key, value in payload.items()
        if not key.startswith("_") or key in CHILD_HANDOFF_KEYS
    }


def handed_worker_id(payload: Mapping[str, Any], fallback: str) -> str:
    """The lease owner name the host handed with this turn, else the command line's."""
    value = payload.get(WORKER_ID_KEY)
    return value if isinstance(value, str) and value.strip() else fallback


def turn_argv(
    handover_fd: int,
    *,
    base_url: str,
    worker_id: str,
    lease_ttl: float,
    agent_timeout_s: float,
    host: str,
    spare: bool = False,
) -> list[str]:
    """A turn child's command line: never anything the turn carries."""
    argv = [
        sys.executable,
        "-m",
        "cloud_agent_host.runner",
        "--turn",
        "--handover-fd",
        str(handover_fd),
        "--base-url",
        base_url,
        "--worker-id",
        worker_id,
        "--host",
        host,
        "--lease-ttl",
        str(lease_ttl),
        "--agent-timeout",
        str(agent_timeout_s),
    ]
    return [*argv, "--spare"] if spare else argv


def read_turn_input(*, spare: bool) -> str | None:
    """Read the turn from standard input, or ``None`` for a spare retired without one."""
    if spare:
        _warm_http_stack()
    raw = sys.stdin.read()
    if spare and not raw:
        return None
    return raw


def _warm_http_stack() -> None:
    # The first HTTP client in a process imports httpx's transport stack (about 25 ms).
    with contextlib.suppress(Exception):
        httpx.Client().close()


class _NotStarted(Exception):
    """No child process exists, so nothing can hold the turn."""


@dataclass(frozen=True)
class _Child:
    """A started turn child, and the read end of its handover descriptor."""

    process: subprocess.Popen[bytes]
    answers: int


def _start_child(argv: Callable[[int], list[str]]) -> tuple[_Child, int]:
    """Start a turn child on a new handover pipe; return it and the pipe's write end.

    Raises :class:`_NotStarted`, holding nothing open, when no process was created.
    """
    try:
        read_fd, write_fd = os.pipe()
    except OSError as exc:
        raise _NotStarted(f"could not create the turn handover pipe: {exc}") from exc
    try:
        process = subprocess.Popen(argv(write_fd), stdin=subprocess.PIPE, pass_fds=(write_fd,))
    except OSError as exc:
        os.close(read_fd)
        os.close(write_fd)
        raise _NotStarted(f"could not start a turn process: {exc}") from exc
    return _Child(process, read_fd), write_fd


def _abandon(child: _Child, open_fds: list[int]) -> None:
    """Close what this process still holds of a handover it is giving up on."""
    for fd in open_fds:
        with contextlib.suppress(OSError):
            os.close(fd)
    if child.process.stdin is not None:
        with contextlib.suppress(OSError, ValueError):
            child.process.stdin.close()


def _hand_over(child: _Child, encoded: bytes, *, write_fd: int | None = None) -> LaunchResult:
    """Write the turn to a started child's standard input and read its one answer.

    ``write_fd`` is this process's copy of a cold child's handover descriptor.
    """
    open_fds = [child.answers] if write_fd is None else [child.answers, write_fd]
    try:
        if write_fd is not None:
            # Closed so the child's exit reads as end-of-file. Dropped from the
            # list first: a close that fails has still released the number.
            open_fds.remove(write_fd)
            os.close(write_fd)
        assert child.process.stdin is not None
        child.process.stdin.write(encoded)
        child.process.stdin.close()
        # read_handover always closes this descriptor, so its number may be reused.
        open_fds.remove(child.answers)
        answer = read_handover(child.answers)
    except KeyboardInterrupt:
        # This child is not in TurnPool until the launch returns.
        _abandon(child, open_fds)
        with contextlib.suppress(OSError):
            child.process.kill()
        with contextlib.suppress(OSError, subprocess.TimeoutExpired):
            child.process.wait(timeout=10)
        raise
    except Exception as exc:
        # The process exists and may already have accepted the turn.
        _abandon(child, open_fds)
        return LaunchResult(
            outcome=LAUNCH_UNCERTAIN,
            handle=child.process,
            detail=(
                f"handover failed ({type(exc).__name__}); the turn stays claimed "
                "because the spawned child may already own it"
            ),
        )
    return _answered(child.process, answer)


def _answered(process: subprocess.Popen[bytes], answer: str | None) -> LaunchResult:
    """What a child's one answer proves about whether it took its turn."""
    prefix = answer.split(" ", 1)[0] if answer else ""
    if prefix == HANDOVER_ACCEPTED:
        return LaunchResult(outcome=LAUNCH_STARTED, handle=process)
    if prefix == HANDOVER_DECLINED:
        _reap_unstarted(process)
        return LaunchResult(outcome=LAUNCH_NOT_STARTED, detail=answer or HANDOVER_DECLINED)
    if answer is None:
        detail = f"no answer within {HANDOVER_TIMEOUT_S:.0f}s"
    elif not answer:
        detail = "the handover closed without a trustworthy answer"
    else:
        detail = f"the child returned an unexpected handover answer: {answer!r}"
    return LaunchResult(
        outcome=LAUNCH_UNCERTAIN,
        handle=process,
        detail=f"{detail}; the turn stays claimed because silence is not proof it did not start",
    )


def _reap_unstarted(process: subprocess.Popen[bytes]) -> None:
    """Collect a child that declined its turn, killing one that does not exit."""
    try:
        process.wait(timeout=10)
    except subprocess.TimeoutExpired:
        process.kill()
        with contextlib.suppress(subprocess.TimeoutExpired):
            process.wait(timeout=10)


def _has_written(fd: int) -> bool:
    readable, _, _ = select.select([fd], [], [], 0)
    return bool(readable)


def _retire(spare: _Child, *, immediate: bool) -> None:
    """Stop a spare that was never handed a turn, and collect it; never raises an ``Exception``."""
    process = spare.process
    try:
        with contextlib.suppress(OSError, ValueError):
            if process.stdin is not None:
                process.stdin.close()
        if immediate:
            process.kill()
        try:
            process.wait(timeout=SPARE_RETIRE_WAIT_S)
        except subprocess.TimeoutExpired:
            process.kill()
            process.wait(timeout=SPARE_RETIRE_WAIT_S)
    except Exception:
        logger.warning(
            "agent_turn_spare_not_collected",
            exc_info=True,
            extra={"event": "agent_turn_spare_not_collected", "pid": process.pid},
        )
    finally:
        with contextlib.suppress(OSError):
            os.close(spare.answers)


class TurnSpare:
    """The one turn child this host starts ahead of the claim it will serve.

    Used from the claim loop's thread only. Nothing here raises an ``Exception``:
    a host that cannot keep a spare starts a cold child for every turn.
    """

    def __init__(
        self,
        *,
        base_url: str,
        worker_id: str,
        lease_ttl: float,
        agent_timeout_s: float,
        host: str,
    ) -> None:
        self._argv = functools.partial(
            turn_argv,
            base_url=base_url,
            worker_id=worker_id,
            lease_ttl=lease_ttl,
            agent_timeout_s=agent_timeout_s,
            host=host,
            spare=True,
        )
        self._waiting: _Child | None = None
        self._closed = False

    def take(self) -> _Child | None:
        """The waiting spare, now the caller's, if it can still be handed a turn.

        One that has exited, or written before it was handed anything, is only collected.
        """
        spare, self._waiting = self._waiting, None
        if spare is None:
            return None
        try:
            usable = spare.process.poll() is None and not _has_written(spare.answers)
        except Exception:
            usable = False
        if usable:
            return spare
        logger.warning(
            "agent_turn_spare_lost",
            extra={
                "event": "agent_turn_spare_lost",
                "pid": spare.process.pid,
                "exit_code": spare.process.returncode,
            },
        )
        _retire(spare, immediate=True)
        return None

    def replenish(self) -> None:
        """Start the next spare, unless one is waiting or this host is stopping."""
        if self._closed or self._waiting is not None or STOPPING.is_set():
            return
        try:
            spare, write_fd = _start_child(self._argv)
        except Exception as exc:
            logger.warning(
                "agent_turn_spare_unstarted",
                extra={"event": "agent_turn_spare_unstarted", "detail": str(exc)},
            )
            return
        try:
            # Closed so the spare's exit reads as end-of-file on its descriptor.
            os.close(write_fd)
        except OSError:
            _retire(spare, immediate=True)
            return
        self._waiting = spare

    def close(self, *, immediate: bool = False) -> None:
        """Retire the waiting spare and start no other: this host is shutting down."""
        self._closed = True
        spare, self._waiting = self._waiting, None
        if spare is not None:
            _retire(spare, immediate=immediate)


def spawn_turn(
    payload: Mapping[str, Any],
    *,
    base_url: str,
    worker_id: str,
    lease_ttl: float,
    agent_timeout_s: float,
    host: str,
    qualification: HostQualification | None = None,
    spare: TurnSpare | None = None,
) -> LaunchResult:
    """Hand one claimed turn to the waiting spare or a cold child; whether it took it.

    ``LAUNCH_NOT_STARTED`` proves the child never had the turn: no process was
    created or the child declined it.
    """
    child = child_turn_payload(payload)
    if qualification is not None:
        # Only this host, which proved the runtime and the network rules, can
        # spare the child its own proof of them.
        child.update(qualification.handover())
    child[WORKER_ID_KEY] = worker_id
    try:
        encoded = encode_turn(child)
    except (TypeError, ValueError) as exc:
        return LaunchResult(
            outcome=LAUNCH_NOT_STARTED,
            detail=f"the turn payload could not be encoded: {type(exc).__name__}: {exc}",
        )
    waiting = spare.take() if spare is not None else None
    if waiting is not None:
        result = _hand_over(waiting, encoded)
    else:
        try:
            cold, write_fd = _start_child(
                functools.partial(
                    turn_argv,
                    base_url=base_url,
                    worker_id=worker_id,
                    lease_ttl=lease_ttl,
                    agent_timeout_s=agent_timeout_s,
                    host=host,
                )
            )
        except _NotStarted as exc:
            result = LaunchResult(outcome=LAUNCH_NOT_STARTED, detail=str(exc))
        else:
            result = _hand_over(cold, encoded, write_fd=write_fd)
    if spare is not None:
        try:
            spare.replenish()
        except KeyboardInterrupt:
            # The child that has this turn is not in TurnPool until this returns.
            if result.handle is not None:
                with contextlib.suppress(OSError):
                    result.handle.kill()
            raise
    return result

"""How an attempt asks again for its group after a momentary conflict.

The sandbox manager names each conflict it refuses an acquire with
(:data:`~cloud_agent_host.session_lifecycle.CONFLICT_HEADER`). An operation in
progress, or a group that moved on during the request, is over in a moment,
and the same request made again takes up the group from wherever the refused
one left it. Anything else goes back to the queue at once, as every conflict
did before.
"""

from __future__ import annotations

import time
from typing import TYPE_CHECKING, Any

from cloud_agent_host.logging_utils import get_logger
from cloud_agent_host.sandbox_manager_client import SandboxManagerError
from cloud_agent_host.session_lifecycle import CONFLICT_CHANGED, CONFLICT_TRANSITION

if TYPE_CHECKING:
    from collections.abc import Callable

# The runner's records keep the name they had while all of this was runner.py.
logger = get_logger("cloud_agent_host.runner")


#: How long, counted from the first conflict, an attempt keeps asking for its
#: group after a conflict the sandbox manager calls momentary. Past it the turn
#: goes back to the queue, as every conflict did before: handing back costs the
#: control plane's retry delay and stops the container the attempt created.
ACQUIRE_RETRY_BUDGET_S = 10.0
#: The pause before the first repeat; each later one doubles.
_ACQUIRE_RETRY_FIRST_DELAY_S = 0.5
#: How often a pause looks for a Stop or a lost lease.
_ACQUIRE_RETRY_POLL_S = 0.1
#: The conflicts worth asking again for: an operation in progress that ends by
#: itself, and a group that moved on during the request. A conflict that lasts
#: is not, nor a stale lease: a newer activation owns the member, and only the
#: control plane can say what next.
_RETRIED_CONFLICTS = frozenset({CONFLICT_TRANSITION, CONFLICT_CHANGED})


def acquire_container_action(refused: list[str | None], answered: str) -> str:
    """What the acquire stage did to the container, over every request it made.

    A repeat finds the container a refused request created, or started, and
    reports only what was left to do; the turn still waited for that work, so
    the stage is reported by the most it did: ``create``, then ``start``, as
    within one request (``SandboxActionFacts.note``).
    """
    actions = [*refused, answered]
    if "create" in actions:
        return "create"
    if "start" in actions:
        return "start"
    return answered


def _log_acquire_conflict(
    job_id: str,
    exc: SandboxManagerError,
    *,
    retrying: bool,
    stopped: bool,
    elapsed_s: float,
) -> None:
    """Say which kind of conflict stopped the acquire, and whether it is asked again.

    Logged once the pause before a repeat is over, so ``retrying`` is what
    happened: ``stopped`` says a Stop or a lost lease cut the pause short.
    Like every runner failure record, it leaves the response's words out: the
    sandbox manager's ``shared_acquire_conflict`` record names the refusal.
    """
    logger.warning(
        "supervisor_acquire_conflict job_id=%s conflict=%s retrying=%s stopped=%s elapsed_s=%.2f",
        job_id,
        exc.conflict or "unknown",
        retrying,
        stopped,
        elapsed_s,
    )


def _pause_unless_stopped(seconds: float, stopped: Callable[[], bool]) -> bool:
    """Sleep ``seconds``, or less if ``stopped`` turns true; whether it stayed false."""
    deadline = time.monotonic() + seconds
    while not stopped():
        remaining = deadline - time.monotonic()
        if remaining <= 0:
            return True
        time.sleep(min(remaining, _ACQUIRE_RETRY_POLL_S))
    return False


class AcquireStopped(Exception):
    """A Stop or a lost lease ended the acquire while it waited to ask again."""

    def __init__(self, refusal: SandboxManagerError) -> None:
        super().__init__(str(refusal))
        #: The conflict the acquire was about to ask again after.
        self.refusal = refusal


def acquire_retrying_conflicts(
    acquire: Callable[[float | None], dict[str, Any]],
    *,
    job_id: str,
    stopped: Callable[[], bool],
    refusals: list[SandboxManagerError],
) -> dict[str, Any]:
    """Make the acquire, asking again a few times while it meets a momentary conflict.

    Nothing has reached the CLI yet, and a repeat is the same request, for the
    same owner and activation: the sandbox manager takes it up from wherever
    the refused one left the group, a container that one created included.
    Handing the turn back instead kept a new chat's first message waiting more
    than half a minute for a conflict that was over in a second. Any other
    refusal, and a conflict past the budget, raise the last refusal for the
    caller to handle as before; a repeat that fails with a 503 (the sandbox
    manager unreachable, or the request failing there) raises the conflict it
    repeats, which alone would have sent the turn back. A Stop or a lost lease during a pause
    raises :class:`AcquireStopped`.

    The budget is counted from the first conflict: the first request's own
    work, a container created and booted or a snapshot loaded, is not what a
    repeat waits for. A first request that already waited at a conflict is
    refused ``busy``, which is never asked again. ``acquire`` takes how long
    the sandbox manager may wait at conflicts: the first request leaves it to
    the sandbox manager, and a repeat is given what is left of the budget, so
    no wait inside it can outlast the budget either. Each refusal asked again
    is added to ``refusals``.
    """
    started = time.monotonic()
    first_refused: float | None = None
    delay = _ACQUIRE_RETRY_FIRST_DELAY_S
    conflict_wait_s: float | None = None
    while True:
        try:
            return acquire(conflict_wait_s)
        except SandboxManagerError as exc:
            refused_at = time.monotonic()
            if exc.status_code != 409:
                if refusals and exc.status_code == 503:
                    logger.warning(
                        "supervisor_acquire_repeat_failed job_id=%s status_code=%s elapsed_s=%.2f",
                        job_id,
                        exc.status_code,
                        refused_at - started,
                    )
                    raise refusals[-1] from exc
                raise
            if first_refused is None:
                first_refused = refused_at
            retryable = (
                exc.conflict in _RETRIED_CONFLICTS
                and refused_at - first_refused + delay <= ACQUIRE_RETRY_BUDGET_S
            )
            cut_short = retryable and not _pause_unless_stopped(delay, stopped)
            _log_acquire_conflict(
                job_id,
                exc,
                retrying=retryable and not cut_short,
                stopped=cut_short,
                elapsed_s=refused_at - started,
            )
            if cut_short:
                raise AcquireStopped(exc) from exc
            if not retryable:
                raise
            refusals.append(exc)
            delay *= 2
            conflict_wait_s = max(0.0, ACQUIRE_RETRY_BUDGET_S - (time.monotonic() - first_refused))


__all__ = [
    "ACQUIRE_RETRY_BUDGET_S",
    "AcquireStopped",
    "acquire_container_action",
    "acquire_retrying_conflicts",
]

"""How an attempt asks again for its group after a momentary conflict."""

from __future__ import annotations

import time
from typing import TYPE_CHECKING, Any

from cloud_agent_host.logging_utils import get_logger
from cloud_agent_host.sandbox_manager_client import SandboxManagerError
from cloud_agent_host.session_lifecycle import CONFLICT_CHANGED, CONFLICT_TRANSITION

if TYPE_CHECKING:
    from collections.abc import Callable

logger = get_logger("cloud_agent_host.runner")

#: Counted from the first conflict. Past it the turn goes back to the queue,
#: which costs the control plane's retry delay and the container just created.
ACQUIRE_RETRY_BUDGET_S = 10.0
#: The pause before the first repeat; each later one doubles.
_ACQUIRE_RETRY_FIRST_DELAY_S = 0.5
#: How often a pause looks for a Stop or a lost lease.
_ACQUIRE_RETRY_POLL_S = 0.1
#: An operation in progress, and a group that moved on during the request. Never
#: a stale lease: a newer activation owns the member.
_RETRIED_CONFLICTS = frozenset({CONFLICT_TRANSITION, CONFLICT_CHANGED})


def acquire_container_action(refused: list[str | None], answered: str) -> str:
    """The most the acquire stage did to the container, over every request it made.

    A repeat finds the container a refused request created and reports only what was left.
    """
    actions = [*refused, answered]
    if "create" in actions:
        return "create"
    if "start" in actions:
        return "start"
    return answered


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
        self.refusal = refusal


def acquire_retrying_conflicts(
    acquire: Callable[[float | None], dict[str, Any]],
    *,
    job_id: str,
    stopped: Callable[[], bool],
    refusals: list[SandboxManagerError],
) -> dict[str, Any]:
    """Make the acquire, asking again while it meets a momentary conflict.

    Any other refusal, and a conflict past the budget, raise. A repeat that
    fails with a 503 raises the conflict it repeats, which sends the turn back
    to the queue instead of failing it. A Stop or a lost lease during a pause
    raises :class:`AcquireStopped`. ``acquire`` takes how long the sandbox
    manager itself may wait at conflicts, so no wait inside it outlasts the
    budget. Each refusal asked again is added to ``refusals``.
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
            # The refusal's words stay out, as in every runner failure record.
            logger.warning(
                "supervisor_acquire_conflict job_id=%s conflict=%s retrying=%s stopped=%s "
                "elapsed_s=%.2f",
                job_id,
                exc.conflict or "unknown",
                retryable and not cut_short,
                cut_short,
                refused_at - started,
            )
            if cut_short:
                raise AcquireStopped(exc) from exc
            if not retryable:
                raise
            refusals.append(exc)
            delay *= 2
            conflict_wait_s = max(0.0, ACQUIRE_RETRY_BUDGET_S - (time.monotonic() - first_refused))

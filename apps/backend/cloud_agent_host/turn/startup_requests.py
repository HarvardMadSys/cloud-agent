"""The control-plane requests of a turn that has not sent its prompt.

Each is safe to repeat, so it is repeated while the lease holds, and a control plane that
restarts meanwhile costs the turn a wait. A turn whose request is never answered goes back
to the queue: nothing has run.
"""

from __future__ import annotations

import contextlib
from dataclasses import dataclass
from typing import TYPE_CHECKING

import httpx

from cloud_agent_host.claimed_job import LeaseLost
from cloud_agent_host.control_plane_client import _log_control_failure
from cloud_agent_host.owner_errors import control_plane_failure, owner_text
from cloud_agent_host.sandbox_manager_client import SandboxManagerError
from cloud_agent_host.service.attempt_lease import (
    _RECEIPT_RETRY_STATUSES,
    _retry_control_receipt,
    send_failure,
)
from cloud_agent_host.turn import earlier_retry_rules
from cloud_agent_host.turn.run_failure import SANDBOX_NOT_PREPARED, SERVER_AWAY, with_reason
from cloud_agent_shared.shared_protocol import (
    CONTROL_PLANE_UNAVAILABLE,
    SANDBOX_MANAGER_UNAVAILABLE,
)

if TYPE_CHECKING:
    from collections.abc import Callable, Iterator

    from cloud_agent_host.claimed_job import ClaimedJob
    from cloud_agent_host.control_plane_client import ControlPlane
    from cloud_agent_host.sandbox_manager_client import SandboxManagerClient
    from cloud_agent_host.service.attempt_lease import Heartbeater


class HandBack(Exception):
    """The turn could not start here, and nothing has run.

    ``reason`` is the code by which the control plane decides whether the turn goes back to the
    queue. ``detail`` is written for the chat's owner, who reads it if the turn fails after all, or
    ``if_it_fails`` where that says more.
    """

    def __init__(self, reason: str, detail: str, *, if_it_fails: str | None = None) -> None:
        super().__init__(detail)
        self.reason = reason
        self.if_it_fails = if_it_fails or detail


def unserved(exc: Exception, supervisor: SandboxManagerClient | None) -> HandBack | None:
    """The hand-back of a turn that failed before its prompt because its sandbox manager was away.

    ``None`` for a failure of its own. One that does not say which it is, such as a timeout or an
    error of Docker, counts as the manager's if that gives no answer now. A manager that restarted
    since the turn's acquire answers, but knows nothing of its activation.
    """
    if (isinstance(exc, SandboxManagerError) and (exc.not_served or exc.activation_unknown)) or (
        isinstance(exc, httpx.TransportError) and not isinstance(exc, httpx.TimeoutException)
    ):
        away = True
    else:
        away = supervisor is not None and owner_text(exc) is None and not supervisor.ready()
    if not away:
        return None
    back = HandBack(SANDBOX_MANAGER_UNAVAILABLE, SANDBOX_NOT_PREPARED, if_it_fails=SERVER_AWAY)
    back.__cause__ = exc
    return back


@dataclass(frozen=True, slots=True)
class NextTry:
    """What the control plane decided of a turn that could not start for ``reason``."""

    reason: str
    #: Whether it goes back to the queue. Otherwise it fails.
    goes_back: bool
    #: What the release asks for, to a control plane of the release before.
    wait_s: float | None = None


def ask_next_try(
    control: ControlPlane, job: ClaimedJob, reason: str, *, heart: Heartbeater
) -> NextTry:
    """Say why the turn did not start, and hear whether it is tried again.

    Without a decision the rules of the release before decide: its control plane does not know the
    request, and one that gives no answer will hardly hear what follows either.

    Raises:
        LeaseLost: The turn is no longer this attempt's to hand back or to fail.
    """
    try:
        goes_back = _retry_control_receipt(
            "start_failed_retry",
            job.job_id,
            lambda: control.start_failed(reason),
            heart=heart,
            ends_on_stop=True,
        )
    except LeaseLost:
        raise
    except Exception as exc:
        _log_control_failure("start_failed", job.job_id, exc)
        rules = earlier_retry_rules
        return NextTry(reason, rules.goes_back(reason, job), rules.wait_s(reason, job))
    return NextTry(reason, goes_back)


def release_to_queue(
    control: ControlPlane, job: ClaimedJob, next_try: NextTry, *, heart: Heartbeater
) -> bool:
    """Release the turn to the queue, asking again while the lease holds; whether it was taken.

    A reservation nobody releases costs the chat its context once the lease expires. After
    ``False`` the lease decides: a repeat is also refused when the first request was carried out.
    """
    wait = {} if next_try.wait_s is None else {"retry_after_s": next_try.wait_s}
    try:
        _retry_control_receipt(
            "release_retry",
            job.job_id,
            lambda: control.release_turn(next_try.reason, **wait),
            heart=heart,
        )
    except Exception as exc:
        _log_control_failure("release", job.job_id, exc)
        return False
    return True


def end_unreserved(
    control: ControlPlane,
    job: ClaimedJob,
    back: HandBack,
    finish: Callable[[str, str], None],
    *,
    heart: Heartbeater,
) -> int:
    """End an attempt that did not get a sandbox; its exit status."""
    try:
        next_try = ask_next_try(control, job, back.reason, heart=heart)
    except LeaseLost:
        return 3
    if not (next_try.goes_back or heart.cancel_requested):
        send_failure(job.job_id, finish, back.if_it_fails, heart=heart)
        return 2
    # The release takes back a reservation whose answer was lost, and ends a stopped turn as
    # cancelled.
    return 0 if release_to_queue(control, job, next_try, heart=heart) else 2


@contextlib.contextmanager
def unanswered_goes_back(failure: str) -> Iterator[None]:
    """Hand the turn back when a request inside is left without an answer.

    An answer that no repeat can change is raised as it came. ``failure`` introduces the
    reason the owner reads if the turn fails after all.
    """
    try:
        yield
    except (httpx.TransportError, httpx.HTTPStatusError) as exc:
        if (
            isinstance(exc, httpx.HTTPStatusError)
            and exc.response.status_code not in _RECEIPT_RETRY_STATUSES
        ):
            raise
        raise HandBack(
            CONTROL_PLANE_UNAVAILABLE, with_reason(failure, control_plane_failure(exc))
        ) from exc


def ask_control_plane[Answer](
    operation: str,
    job: ClaimedJob,
    call: Callable[[], Answer],
    *,
    heart: Heartbeater,
    failure: str,
) -> Answer:
    """Make one startup request, repeated through a control-plane restart.

    A Stop ends the wait between two tries; the caller of :class:`HandBack` looks for it.
    """
    with unanswered_goes_back(failure):
        return _retry_control_receipt(operation, job.job_id, call, heart=heart, ends_on_stop=True)

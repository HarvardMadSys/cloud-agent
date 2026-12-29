"""The control-plane requests of a turn that has not sent its prompt.

Each is safe to repeat, so it is repeated while the lease holds, and a control plane that
restarts meanwhile costs the turn a wait. A turn whose request is never answered goes back
to the queue: nothing has run.
"""

from __future__ import annotations

import contextlib
from typing import TYPE_CHECKING

import httpx

from cloud_agent_host.control_plane_client import _log_control_failure
from cloud_agent_host.sandbox_manager_client import SandboxManagerError
from cloud_agent_host.service.attempt_lease import (
    _RECEIPT_RETRY_STATUSES,
    _retry_control_receipt,
    send_failure,
)
from cloud_agent_host.turn.run_failure import (
    SANDBOX_NOT_PREPARED,
    SERVER_AWAY,
    control_plane_failure,
    owner_text,
    with_reason,
)
from cloud_agent_shared.shared_protocol import SANDBOX_MANAGER_UNAVAILABLE

if TYPE_CHECKING:
    from collections.abc import Callable, Iterator

    from cloud_agent_host.claimed_job import ClaimedJob
    from cloud_agent_host.control_plane_client import ControlPlane
    from cloud_agent_host.sandbox_manager_client import SandboxManagerClient
    from cloud_agent_host.service.attempt_lease import Heartbeater

#: The release reason of a turn whose request the control plane never answered.
CONTROL_PLANE_UNAVAILABLE = "control_plane_unavailable"
#: The release reason of a turn whose installation snapshot was asked for and never answered.
SNAPSHOT_LOAD_UNANSWERED = "sandbox_manager_timeout"
#: The release reason of a turn whose sandbox had no process left. The hand-back makes room.
SANDBOX_OUT_OF_PROCESSES = "sandbox_out_of_processes"
#: The release reason of a turn whose sandbox did not start, or ended before the prompt was sent.
SANDBOX_STOPPED = "sandbox_stopped"
#: The attempt that fails a turn released for one of these reasons instead. A hand-back spends no
#: attempt, so without this a turn that can never start would return to the queue for ever. A
#: claim does not say how earlier attempts ended, so all but the unserved ones count.
LAST_UNANSWERED_ATTEMPT = 3
#: Higher for a full sandbox: attempts that ended for another reason may have come first, and the
#: room it was given is worth another one.
LAST_FULL_SANDBOX_ATTEMPT = LAST_UNANSWERED_ATTEMPT + 2
#: How long after its first hand-back for this reason a turn may still go back. A reboot of the
#: server ends sooner, and a host claims nothing while its sandbox manager is away, so a turn
#: seldom goes back more than once.
UNSERVED_LIMIT_S = 900.0
#: The wait after the first of these hand-backs, which doubles with each, and the longest one.
_UNSERVED_WAIT_S, _LONGEST_UNSERVED_WAIT_S = 30.0, 240.0
_LAST_ATTEMPT = {
    CONTROL_PLANE_UNAVAILABLE: LAST_UNANSWERED_ATTEMPT,
    SNAPSHOT_LOAD_UNANSWERED: LAST_UNANSWERED_ATTEMPT,
    SANDBOX_OUT_OF_PROCESSES: LAST_FULL_SANDBOX_ATTEMPT,
    SANDBOX_STOPPED: LAST_UNANSWERED_ATTEMPT,
}


class HandBack(Exception):
    """The turn goes back to the queue: it could not start here, and nothing has run.

    ``reason`` is the release reason the control plane records. ``detail`` is written for the
    chat's owner, who reads it if the turn fails after all.
    """

    def __init__(self, reason: str, detail: str) -> None:
        super().__init__(detail)
        self.reason = reason


def fails_instead(job: ClaimedJob, handed_back: HandBack) -> bool:
    """Whether this hand-back would be one too many, so the turn fails with its reason."""
    if handed_back.reason == SANDBOX_MANAGER_UNAVAILABLE:
        return job.unserved_s >= UNSERVED_LIMIT_S
    last = _LAST_ATTEMPT.get(handed_back.reason)
    return last is not None and job.attempt_no - job.unserved_attempts >= last


def unserved(
    exc: Exception, job: ClaimedJob, supervisor: SandboxManagerClient | None
) -> HandBack | None:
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
    detail = SERVER_AWAY if job.unserved_s >= UNSERVED_LIMIT_S else SANDBOX_NOT_PREPARED
    back = HandBack(SANDBOX_MANAGER_UNAVAILABLE, detail)
    back.__cause__ = exc
    return back


def release_to_queue(
    control: ControlPlane, job: ClaimedJob, reason: str, *, heart: Heartbeater
) -> bool:
    """Release the turn to the queue, asking again while the lease holds; whether it was taken.

    A reservation nobody releases costs the chat its context once the lease expires. After
    ``False`` the lease decides: a repeat is also refused when the first request was carried out.
    """
    wait: dict[str, float] = {}
    if reason == SANDBOX_MANAGER_UNAVAILABLE:
        doubled = _UNSERVED_WAIT_S * 2 ** min(job.unserved_attempts, 8)
        wait = {"retry_after_s": min(doubled, _LONGEST_UNSERVED_WAIT_S)}
    try:
        _retry_control_receipt(
            "release_retry", job.job_id, lambda: control.release_turn(reason, **wait), heart=heart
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
    if fails_instead(job, back) and not heart.cancel_requested:
        send_failure(job.job_id, finish, str(back), heart=heart)
        return 2
    # The release takes back a reservation whose answer was lost, and ends a stopped turn as
    # cancelled.
    return 0 if release_to_queue(control, job, back.reason, heart=heart) else 2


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

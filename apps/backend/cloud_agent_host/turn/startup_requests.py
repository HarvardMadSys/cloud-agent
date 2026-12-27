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
from cloud_agent_host.service.attempt_lease import _RECEIPT_RETRY_STATUSES, _retry_control_receipt
from cloud_agent_host.turn.run_failure import control_plane_failure, with_reason

if TYPE_CHECKING:
    from collections.abc import Callable, Iterator

    from cloud_agent_host.claimed_job import ClaimedJob
    from cloud_agent_host.control_plane_client import ControlPlane
    from cloud_agent_host.service.attempt_lease import Heartbeater

#: The release reason of a turn whose request the control plane never answered.
CONTROL_PLANE_UNAVAILABLE = "control_plane_unavailable"
#: The release reason of a turn whose installation snapshot was asked for and never answered.
SNAPSHOT_LOAD_UNANSWERED = "sandbox_manager_timeout"
#: The release reason of a turn whose sandbox had no process left. The hand-back makes room.
SANDBOX_OUT_OF_PROCESSES = "sandbox_out_of_processes"
#: The attempt that fails a turn released for one of these reasons instead. A hand-back spends no
#: attempt, so without this a turn that can never start would return to the queue for ever. A
#: claim does not say how earlier attempts ended, so all of them count.
LAST_UNANSWERED_ATTEMPT = 3
#: Higher for a full sandbox: attempts that ended for another reason may have come first, and the
#: room it was given is worth another one.
LAST_FULL_SANDBOX_ATTEMPT = LAST_UNANSWERED_ATTEMPT + 2
_LAST_ATTEMPT = {
    CONTROL_PLANE_UNAVAILABLE: LAST_UNANSWERED_ATTEMPT,
    SNAPSHOT_LOAD_UNANSWERED: LAST_UNANSWERED_ATTEMPT,
    SANDBOX_OUT_OF_PROCESSES: LAST_FULL_SANDBOX_ATTEMPT,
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
    last = _LAST_ATTEMPT.get(handed_back.reason)
    return last is not None and job.attempt_no >= last


def release_to_queue(
    control: ControlPlane, job: ClaimedJob, reason: str, *, heart: Heartbeater
) -> bool:
    """Release the turn to the queue, asking again while the lease holds; whether it was taken.

    A reservation nobody releases costs the chat its context once the lease expires. After
    ``False`` the lease decides: a repeat is also refused when the first request was carried out.
    """
    try:
        _retry_control_receipt(
            "release_retry", job.job_id, lambda: control.release_turn(reason), heart=heart
        )
    except Exception as exc:
        _log_control_failure("release", job.job_id, exc)
        return False
    return True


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

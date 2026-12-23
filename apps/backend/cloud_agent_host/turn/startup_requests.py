"""The control-plane requests of a turn that has not sent its prompt.

Each is safe to repeat, so it is repeated while the lease holds, and a control plane that
restarts meanwhile costs the turn a wait. A turn whose request is never answered goes back
to the queue: nothing has run.
"""

from __future__ import annotations

import contextlib
from typing import TYPE_CHECKING

import httpx

from cloud_agent_host.service.attempt_lease import _RECEIPT_RETRY_STATUSES, _retry_control_receipt

if TYPE_CHECKING:
    from collections.abc import Callable, Iterator

    from cloud_agent_host.claimed_job import ClaimedJob
    from cloud_agent_host.service.attempt_lease import Heartbeater

#: The release reason of a turn whose request the control plane never answered.
CONTROL_PLANE_UNAVAILABLE = "control_plane_unavailable"
#: The attempt that fails such a turn instead. A hand-back spends no attempt, so without this
#: a request that can never be answered would return its turn to the queue for ever.
LAST_UNANSWERED_ATTEMPT = 3


def owner_visible_error(exc: Exception) -> str:
    """Describe a failure for the chat's owner.

    Httpx names the URL it called in every status error, which is this
    deployment's internal control-plane address.
    """
    if isinstance(exc, httpx.HTTPStatusError):
        return f"the control plane answered HTTP {exc.response.status_code}"
    return str(exc)


class HandBack(Exception):
    """The turn goes back to the queue: it could not start here, and nothing has run.

    ``reason`` is the release reason the control plane records.
    """

    def __init__(self, reason: str, detail: str) -> None:
        super().__init__(detail)
        self.reason = reason


def fails_instead(job: ClaimedJob, handed_back: HandBack) -> bool:
    """Whether this hand-back would be one too many, so the turn fails with its reason."""
    return (
        handed_back.reason == CONTROL_PLANE_UNAVAILABLE
        and job.attempt_no >= LAST_UNANSWERED_ATTEMPT
    )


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
        raise HandBack(CONTROL_PLANE_UNAVAILABLE, f"{failure}: {owner_visible_error(exc)}") from exc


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

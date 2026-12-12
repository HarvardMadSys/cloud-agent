"""The host service's own control-plane calls, and the client they keep alive.

A claim, the wait between claims and a turn handed back are the host's calls,
made from its claim loop under the enrolled host's credential or the turn's
own token before any child runs the turn. The attempt-scoped calls a turn makes
are :mod:`cloud_agent_host.control_plane_client`'s.

Each of these used to open a connection, and build an SSL context, for itself:
the claim, the wait and the environment-test claim made three in every idle
cycle. The claim loop now holds one keep-alive client for them, and the
environment-test worker one of its own. A turn's own client is built the same
way, so :func:`~cloud_agent_host.control_plane_client.keepalive_client` and its
limits are defined in :mod:`cloud_agent_host.control_plane_client`.
"""

from __future__ import annotations

import math
from typing import Any, NamedTuple

import httpx

from cloud_agent_host.claimed_job import ClaimUnreachable
from cloud_agent_host.control_plane_client import _log_control_failure
from cloud_agent_host.logging_utils import get_logger

logger = get_logger(__name__)

#: Added to a wait's own timeout for the client's, so the control plane always
#: answers first.
_WORK_WAIT_GRACE_S = 10.0


#: The longest a refused claim waits before the next. A refusal that persists
#: (a control plane missing its sandbox manager credential, a database down)
#: is one an operator has to fix; asking every tick until then only fills the
#: control plane's access log, and once a minute still notices the fix soon.
CLAIM_REFUSAL_BACKOFF_CAP_S = 60.0


class ClaimRefusals:
    """How long to wait after each refused claim, and what to report about it.

    A claim the control plane answers with an error status, a 503 above all,
    is not "nothing to do": the queue may hold work that no host can take
    until the cause is fixed. The loop used to print the bare HTTP status and
    ask again after one tick, so a control plane that refused every claim for
    a day answered thousands of them while the host's log never said why. This
    keeps the reason the control plane gave, reports it once each time it
    changes, and doubles the wait from one tick up to
    :data:`CLAIM_REFUSAL_BACKOFF_CAP_S`, or waits as long as its
    ``Retry-After`` asks, within the same cap. Any answer that is not a refusal
    resets it.
    """

    def __init__(self, tick_s: float, *, cap_s: float = CLAIM_REFUSAL_BACKOFF_CAP_S) -> None:
        self._tick_s = tick_s
        self._cap_s = max(cap_s, tick_s)
        self._count = 0
        self._reported = ""

    def refused(self, response: httpx.Response) -> tuple[float, str | None]:
        """Count one refusal; return the wait before the next claim and any new report."""
        self._count += 1
        reason = claim_refusal_reason(response)
        retry_after = _retry_after_seconds(response)
        if retry_after is not None:
            delay = retry_after
        else:
            delay = self._tick_s * 2 ** min(self._count - 1, 16)
        delay = min(max(delay, self._tick_s), self._cap_s)
        report = None
        if reason != self._reported:
            self._reported = reason
            report = reason
        return delay, report

    def answered(self) -> str | None:
        """Note an answer that was not a refusal; return a report if claims had been refused."""
        recovered = self._count
        self._count = 0
        self._reported = ""
        if not recovered:
            return None
        return f"claims accepted again after {recovered} refused"


def claim_refusal_reason(response: httpx.Response) -> str:
    """The status and the control plane's own reason for a refused claim.

    The API answers ``{"detail": {"error": {"type", "message"}}}`` or a plain
    ``{"detail": "..."}``; anything else is reported by its status alone.
    """
    status = f"{response.status_code} {response.reason_phrase}".strip()
    try:
        detail = response.json().get("detail")
    except (ValueError, AttributeError):
        return status
    if isinstance(detail, dict) and isinstance(detail.get("error"), dict):
        error = detail["error"]
        kind = str(error.get("type") or "").strip()
        message = str(error.get("message") or "").strip()
        return " ".join(part for part in (status, kind and f"({kind})", message) if part)
    if isinstance(detail, str) and detail.strip():
        return f"{status} {detail.strip()}"
    return status


def _retry_after_seconds(response: httpx.Response) -> float | None:
    """A ``Retry-After`` given in seconds; the HTTP-date form is not used here."""
    raw = (response.headers.get("Retry-After") or "").strip()
    try:
        seconds = float(raw)
    except ValueError:
        return None
    return seconds if math.isfinite(seconds) and seconds >= 0 else None


class WorkWait(NamedTuple):
    """A wait's answer: the token for the next wait, and what it said of environment runs."""

    token: str
    #: The newest environment run announced that no claim has taken, as the
    #: control plane's token for it; ``None`` when none waits.
    environment: str | None = None


def _post(client: httpx.Client | None, url: str, **kwargs: Any) -> httpx.Response:
    """POST on ``client``, or on a connection opened for this request alone."""
    if client is None:
        return httpx.post(url, **kwargs)
    return client.post(url, **kwargs)


def claim_payload(
    *,
    base_url: str,
    host_credential: str,
    worker_id: str,
    lease_ttl: float,
    attestation: dict[str, Any] | None = None,
    client: httpx.Client | None = None,
) -> dict[str, Any] | None:
    """Claim the next queued job and return the control plane's raw answer.

    The host service hands this document to the child that will run the turn,
    unread beyond the few fields it needs to account for the claim. Parsing it
    into a :class:`ClaimedJob` is the child's job, in the process that will
    actually use the credentials it carries.

    ``client`` is the host service's keep-alive client; without one the claim
    opens a connection for itself.
    """
    payload: dict[str, Any] = {"worker_id": worker_id, "lease_ttl_seconds": lease_ttl}
    if attestation:
        payload["attestation"] = attestation
    try:
        response = _post(
            client,
            f"{base_url.rstrip('/')}/v1/agent/worker/claim",
            json=payload,
            headers={"Authorization": f"Bearer {host_credential}"},
            timeout=30.0,
        )
    except httpx.TransportError as exc:
        # Tagged at the one place where "the gateway is unreachable" also means
        # "no job was claimed". The same error from a later call — an event, an
        # group snapshot, a terminal transition — happens with an attempt already
        # running, and reporting *that* as an unreached gateway would hide the
        # job an operator has to go look at.
        raise ClaimUnreachable(str(exc)) from exc
    response.raise_for_status()
    body = response.json()
    return body if body else None


def wait_for_work(
    *,
    base_url: str,
    host_credential: str,
    since: str | None,
    timeout_s: float,
    client: httpx.Client | None = None,
) -> WorkWait:
    """Wait until the control plane says there may be work, and return its answer.

    Answers at once when ``since`` is stale and at the latest after
    ``timeout_s``; the host claims after either. ``client`` is the one the
    claims use, so the claim after a wait goes out on the connection the wait
    held open.
    """
    try:
        response = _post(
            client,
            f"{base_url.rstrip('/')}/v1/agent/worker/wait",
            json={"since": since, "timeout_seconds": timeout_s},
            headers={"Authorization": f"Bearer {host_credential}"},
            timeout=timeout_s + _WORK_WAIT_GRACE_S,
        )
    except httpx.TransportError as exc:
        raise ClaimUnreachable(str(exc)) from exc
    response.raise_for_status()
    body = response.json()
    environment = body.get("environment")
    return WorkWait(
        token=str(body["token"]), environment=environment if isinstance(environment, str) else None
    )


def release_turn(
    *,
    base_url: str,
    worker_token: str,
    job_id: str,
    reason: str,
    client: httpx.Client | None = None,
) -> bool:
    """Hand a claimed turn back to the queue, having proved it never began.

    Called only where this host can show the turn was not started — the child
    could not be spawned, or exited without taking delivery. The control plane
    checks the same thing from its own side and refuses otherwise, so a host
    that is wrong about it cannot requeue work that ran.

    Returns whether the turn went back. ``False`` is not an error path worth
    retrying: the lease is the backstop it always was, and a turn this call
    could not release is one the control plane has already decided about.
    ``client`` is the host service's keep-alive client, which sends this
    turn's own token with this request alone.
    """
    try:
        response = _post(
            client,
            f"{base_url.rstrip('/')}/v1/agent/worker/jobs/{job_id}/release",
            json={"reason": reason},
            headers={"Authorization": f"Bearer {worker_token}"},
            timeout=30.0,
        )
    except httpx.HTTPError as exc:
        _log_control_failure("release", job_id, exc)
        return False
    if response.status_code >= 400:
        logger.warning(
            "agent_turn_release_refused",
            extra={
                "event": "agent_turn_release_refused",
                "job_id": job_id,
                "status": response.status_code,
            },
        )
        return False
    return True

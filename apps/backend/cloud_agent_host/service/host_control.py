"""The host service's own control-plane calls: a claim, the wait between claims, a hand-back."""

from __future__ import annotations

import math
from typing import Any, NamedTuple

import httpx

from cloud_agent_host.claimed_job import ClaimUnreachable
from cloud_agent_host.control_plane_client import _log_control_failure
from cloud_agent_host.logging_utils import get_logger
from cloud_agent_shared.shared_protocol import CLAIM_REQUEST_TIMEOUT_S

logger = get_logger(__name__)

_WORK_WAIT_GRACE_S = 10.0


#: A refusal that persists is one an operator has to fix; once a minute still
#: notices the fix soon.
CLAIM_REFUSAL_BACKOFF_CAP_S = 60.0


class ClaimRefusals:
    """How long to wait after each refused claim, and what to report about it.

    The control plane's reason is reported once each time it changes, and the
    wait doubles from one tick up to the cap, or follows ``Retry-After`` within
    it. Any answer that is not a refusal resets it.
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
    """The status and the control plane's own reason for a refused claim."""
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
    """A wait's answer: the token for the next wait, and the newest untaken environment run's."""

    token: str
    environment: str | None = None


def claim_payload(
    *,
    base_url: str,
    host_credential: str,
    worker_id: str,
    lease_ttl: float,
    attestation: dict[str, Any] | None = None,
    client: httpx.Client,
) -> dict[str, Any] | None:
    """Claim the next queued job and return the control plane's raw answer.

    The child that runs the turn parses it, in the process that uses the
    credentials it carries.
    """
    payload: dict[str, Any] = {"worker_id": worker_id, "lease_ttl_seconds": lease_ttl}
    if attestation:
        payload["attestation"] = attestation
    try:
        response = client.post(
            f"{base_url.rstrip('/')}/v1/agent/worker/claim",
            json=payload,
            headers={"Authorization": f"Bearer {host_credential}"},
            timeout=CLAIM_REQUEST_TIMEOUT_S,
        )
    except httpx.TransportError as exc:
        # Tagged here, where it means that this host has no turn to run. A job may have
        # been claimed all the same: the control plane returns one it could not hand over
        # in time, and one whose answer was lost waits out its lease.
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
    client: httpx.Client,
) -> WorkWait:
    """Wait until the control plane says there may be work, and return its answer.

    Answers at once when ``since`` is stale and at the latest after ``timeout_s``.
    """
    try:
        response = client.post(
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
    client: httpx.Client,
) -> bool:
    """Hand a claimed turn back to the queue; whether it went back.

    Called only where this host can show the turn never began, which the control
    plane checks from its own side. A turn not released is left to its lease.
    """
    try:
        response = client.post(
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

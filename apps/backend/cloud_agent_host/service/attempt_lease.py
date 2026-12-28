"""An attempt's lease while its turn runs: renewal, and the receipts retried while it holds.

Losing the lease (409) is fatal by design: a superseded attempt must stop
rather than race its replacement.
"""

from __future__ import annotations

import threading
import time
from typing import TYPE_CHECKING, Any

import httpx

from cloud_agent_host.claimed_job import LeaseLost
from cloud_agent_host.control_plane_client import (
    _HEARTBEAT_TIMEOUT_S,
    ControlPlane,
    _log_control_failure,
    retry_with_backoff,
)
from cloud_agent_host.logging_utils import get_logger
from cloud_agent_host.sandbox_manager_client import SandboxManagerError

if TYPE_CHECKING:
    from collections.abc import Callable

logger = get_logger("cloud_agent_host.runner")

HEARTBEAT_INTERVAL_S = 30.0

# Shorter than the renewal interval, so a slow control request cannot consume
# the remaining lease.
_CONTROL_RETRY_INTERVAL_S = 5.0

#: How often a pause between two tries looks for a Stop or a lost lease.
_PAUSE_POLL_S = 0.1

#: Answers a repeated receipt can change; anything else is the receipt refused.
_RECEIPT_RETRY_STATUSES = frozenset({408, 502, 503, 504})

#: Heartbeat answers no retry can change: the worker token and its job are fixed.
_HEARTBEAT_REFUSALS = frozenset({401, 403, 404})

#: The longest lease that still cannot be renewed: a renewal is sent one interval
#: after the last and may take a whole request timeout to land.
_UNRENEWABLE_LEASE_S = HEARTBEAT_INTERVAL_S + _HEARTBEAT_TIMEOUT_S


def pause_unless(seconds: float, stopped: Callable[[], bool]) -> bool:
    """Sleep ``seconds``, or less if ``stopped`` turns true; whether it stayed false."""
    deadline = time.monotonic() + seconds
    while not stopped():
        remaining = deadline - time.monotonic()
        if remaining <= 0:
            return True
        time.sleep(min(remaining, _PAUSE_POLL_S))
    return False


def _retry_lifecycle_receipt(operation: str, job_id: str, call: Callable[[], Any]) -> Any:
    """Retry only idempotent lifecycle receipts, never prompt delivery."""
    for attempt in range(3):
        try:
            return call()
        except (httpx.TransportError, httpx.HTTPStatusError, SandboxManagerError) as exc:
            status = (
                exc.response.status_code
                if isinstance(exc, httpx.HTTPStatusError)
                else exc.status_code
                if isinstance(exc, SandboxManagerError)
                else None
            )
            if attempt == 2 or (status is not None and status not in _RECEIPT_RETRY_STATUSES):
                raise
            _log_control_failure(operation, job_id, exc)
            time.sleep(_CONTROL_RETRY_INTERVAL_S)
    raise AssertionError("lifecycle retry exhausted without a result")


def _retry_control_receipt[Answer](
    operation: str,
    job_id: str,
    call: Callable[[], Answer],
    *,
    heart: Heartbeater,
    ends_on_stop: bool = False,
) -> Answer:
    """Retry a control-plane request that is safe to repeat, while the lease holds.

    A deploy that recreates the control plane outlasts three quick tries, and an
    admitted turn whose settlement it never saw is marked lost. A control plane
    that renews the lease but fails the receipt for a whole lease is given up on,
    and so, with ``ends_on_stop``, is a request whose turn the owner stops
    meanwhile. Giving up raises the last failure.
    """

    def lease_lost(exc: Exception) -> bool:
        if heart.lease_lost:
            raise LeaseLost(f"lease lost while retrying {operation}") from exc
        return False

    def pause(delay: float, exc: Exception) -> bool:
        if not ends_on_stop:
            time.sleep(delay)
            return True
        if pause_unless(delay, lambda: heart.lease_lost or heart.cancel_requested):
            return True
        lease_lost(exc)
        return False

    return retry_with_backoff(
        operation,
        job_id,
        call,
        statuses=_RECEIPT_RETRY_STATUSES,
        give_up_at=lambda: time.monotonic() + heart.ttl,
        give_up=lease_lost,
        pause=pause,
    )


def send_finish(job_id: str, finish: Callable[[], None], *, heart: Heartbeater) -> None:
    """Send the end of a turn until it is stored, while the lease holds.

    The control plane may be restarting, or refuse while the sandbox manager is unavailable: one
    that restarted is ready only after the host's next heartbeat. A finish that is given up on is
    left to the lease reaper, which ends the job from what is already settled or abandoned and
    never replays an admitted prompt. The fence refuses a repeated finish whose earlier try
    landed, so a turn ends once.

    Raises:
        LeaseLost: The lease is gone, or an earlier try had landed.
    """
    try:
        _retry_control_receipt("finish_retry", job_id, finish, heart=heart)
    except Exception as exc:
        _log_control_failure("finish", job_id, exc)
        if isinstance(exc, LeaseLost):
            raise


class Heartbeater:
    """Renews the lease in the background and surfaces cancellation."""

    def __init__(self, control: ControlPlane, *, ttl: float, interval: float) -> None:
        self._control = control
        self._ttl = ttl
        self._interval = interval
        self._stop = threading.Event()
        self._thread: threading.Thread | None = None
        self._cancel_requested = False
        self.lease_lost = False

    @property
    def cancel_requested(self) -> bool:
        """Whether the owner asked this turn to stop.

        An event upload's answer says so far sooner than a renewal's while the
        turn's output flows.
        """
        return self._cancel_requested or self._control.cancel_requested

    @cancel_requested.setter
    def cancel_requested(self, requested: bool) -> None:
        self._cancel_requested = requested

    @property
    def ttl(self) -> float:
        """How long each renewal extends the lease."""
        return self._ttl

    def start(self) -> None:
        """Begin heartbeating on a daemon thread."""
        self._thread = threading.Thread(target=self._run, daemon=True, name="agent-heartbeat")
        self._thread.start()

    def stop(self) -> None:
        """Stop heartbeating and join."""
        self._stop.set()
        if self._thread is not None:
            self._thread.join(timeout=5)

    def _run(self) -> None:
        # The first renewal goes out at once: the handover and preflight have
        # already spent part of the lease, which runs from the claim.
        delay = 0.0
        last_success = time.monotonic()
        failures = 0
        while not self._stop.wait(delay):
            try:
                reply = self._control.heartbeat(self._ttl)
            except LeaseLost as exc:
                _log_control_failure("heartbeat_fenced", self._control.job_id, exc)
                self.lease_lost = True
                return
            except Exception as exc:
                refused = (
                    isinstance(exc, httpx.HTTPStatusError)
                    and exc.response.status_code in _HEARTBEAT_REFUSALS
                )
                if refused or time.monotonic() - last_success >= self._ttl:
                    # No retry can renew it, so stop as for a 409 rather than
                    # write to a workspace the reaper has taken back.
                    _log_control_failure(
                        "heartbeat_refused" if refused else "heartbeat_expired",
                        self._control.job_id,
                        exc,
                    )
                    self.lease_lost = True
                    return
                failures += 1
                delay = min(self._interval, _CONTROL_RETRY_INTERVAL_S)
                # Once per outage; the retry line below carries the count.
                if failures == 1:
                    _log_control_failure("heartbeat", self._control.job_id, exc)
                logger.warning(
                    "agent_heartbeat_retry job_id=%s consecutive_failures=%s "
                    "seconds_since_ack=%.3f retry_in_seconds=%.3f",
                    self._control.job_id,
                    failures,
                    time.monotonic() - last_success,
                    delay,
                )
                continue
            if failures:
                logger.info(
                    "agent_heartbeat_recovered job_id=%s failed_requests=%s seconds_since_ack=%.3f",
                    self._control.job_id,
                    failures,
                    time.monotonic() - last_success,
                )
            failures = 0
            last_success = time.monotonic()
            delay = self._interval
            if reply.get("cancel_requested"):
                # Renewal goes on: releasing the activation, or draining the
                # interrupted turn, still happens under this lease, and one left
                # to expire makes the reaper mark the chat's context lost.
                self.cancel_requested = True

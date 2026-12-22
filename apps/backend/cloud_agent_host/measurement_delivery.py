"""Delivery of finished measurements: what to retry, what to drop, and how much may wait.

A measurement is diagnostic: nothing about it may slow down, fail or block the request it
describes, so every bound here favours dropping over waiting. Drops are reported by count.
"""

from __future__ import annotations

import logging
from dataclasses import dataclass
from typing import TYPE_CHECKING, Any, Final

import httpx

if TYPE_CHECKING:
    from collections.abc import Mapping

logger = logging.getLogger(__name__)

#: How many finished measurements may wait for delivery in one producer.
DELIVERY_QUEUE_MAX: Final = 256

#: Total payload that may wait, in bytes: a count alone does not bound memory.
DELIVERY_BYTES_MAX: Final = 4 * 1024 * 1024

#: Attempts one record gets, including the first.
DELIVERY_ATTEMPTS_MAX: Final = 3

#: Connect and read budget for one attempt.
DELIVERY_TIMEOUT_S: Final = 10.0

#: How long stopping may spend flushing.
DELIVERY_DRAIN_S: Final = 2.0

#: A prompt handoff never waits: that would be hidden user latency before model output.
DELIVERY_HANDOFF_DRAIN_S: Final = 0.0

#: The destination, or a proxy in front of it, asked for time.
RETRYABLE_STATUS: Final = frozenset({408, 425, 429, 500, 502, 503, 504, 507})


@dataclass
class DeliveryOutcome:
    """What happened to one record, and what should happen next."""

    #: ``"delivered"``, ``"duplicate"``, ``"retry"`` or ``"dropped"``.
    result: str
    reason: str = ""
    #: Populated when the attempt raised rather than returning a status.
    error: BaseException | None = None

    @property
    def delivered(self) -> bool:
        """Return whether the destination has this record and is done with it."""
        return self.result in {"delivered", "duplicate"}

    @property
    def retryable(self) -> bool:
        """Return whether another attempt could plausibly succeed."""
        return self.result == "retry"


def classify_response(status_code: int, body: Mapping[str, Any] | None = None) -> DeliveryOutcome:
    """Return what one HTTP response means for delivery.

    A 2xx only says the request was understood: ``conflict``, ``run_conflict`` and ``rejected``
    in its body are refusals that a second identical request cannot change.
    """
    if status_code in {200, 201, 202, 204}:
        stored = str((body or {}).get("result") or "stored")
        if stored in {"conflict", "run_conflict", "rejected"}:
            return DeliveryOutcome("dropped", stored)
        if stored == "duplicate":
            return DeliveryOutcome("duplicate")
        if stored != "stored":
            return DeliveryOutcome("dropped", f"unknown result {stored!r}")
        return DeliveryOutcome("delivered")
    if status_code == 409:
        return DeliveryOutcome("dropped", "conflict")
    if status_code in RETRYABLE_STATUS:
        return DeliveryOutcome("retry", f"status {status_code}")
    return DeliveryOutcome("dropped", f"status {status_code}")


def classify_exception(exc: BaseException) -> DeliveryOutcome:
    """Return what a raised attempt means: only transport failures are retried."""
    if isinstance(exc, (httpx.TransportError, httpx.TimeoutException)):
        return DeliveryOutcome("retry", "transport", error=exc)
    return DeliveryOutcome("dropped", "unexpected", error=exc)


def attempts_exhausted(attempts: int) -> bool:
    """Return whether a record has used its attempts and must be given up on."""
    return attempts >= DELIVERY_ATTEMPTS_MAX

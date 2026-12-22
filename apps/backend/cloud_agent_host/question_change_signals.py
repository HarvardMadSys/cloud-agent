"""Question-change hints posted beside a turn's frame loop."""

from __future__ import annotations

import logging
import threading
from typing import Any

from cloud_agent_host.claimed_job import LeaseLost

logger = logging.getLogger(__name__)


class QuestionHintRelay:
    """Post question hints off the frame loop, coalescing changes in flight.

    Best-effort: the owner's question poll recovers a dropped hint. Changes arriving
    while a POST is in flight collapse into one follow-up, and a lost lease is handed
    back to the loop.
    """

    def __init__(self, control: Any) -> None:
        self._control = control
        self._lock = threading.Lock()
        self._in_flight = False
        self._pending = False
        self._lease_lost = False
        self._closed = False

    def report_question_change(self) -> None:
        """Accept one hint and return without waiting for its POST."""
        # Logged outside the lock, which the turn loop takes to read ``lease_lost``.
        failed: RuntimeError | None = None
        with self._lock:
            if self._closed:
                return
            self._pending = True
            if self._in_flight:
                return
            try:
                # The worker waits for this lock before it takes the pending hint.
                threading.Thread(
                    target=self._post_pending, name="question-hint", daemon=True
                ).start()
                self._in_flight = True
            except RuntimeError as exc:
                # The turn goes on, and the next change tries again.
                self._pending = False
                failed = exc
        if failed is not None:
            logger.warning(
                "question hint worker could not start",
                extra={
                    "event": "question_hint_worker_start_failed",
                    "error_type": type(failed).__name__,
                },
            )

    def _post_pending(self) -> None:
        # The hint that started this worker is posted even when the turn has ended by now.
        while True:
            with self._lock:
                self._pending = False
            try:
                self._control.report_question_change()
            except LeaseLost:
                with self._lock:
                    self._lease_lost = True
            except Exception:
                logger.debug("question hint failed", exc_info=True)
            with self._lock:
                if self._closed or not self._pending:
                    self._in_flight = False
                    return

    @property
    def lease_lost(self) -> bool:
        """Whether a hint POST was fenced out by a newer attempt."""
        with self._lock:
            return self._lease_lost

    def close(self) -> None:
        """Stop accepting hints; an active POST finishes on its daemon thread."""
        with self._lock:
            self._closed = True

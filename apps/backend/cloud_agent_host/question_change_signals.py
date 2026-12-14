"""Coalesced question-state hints shared by resident-turn frame handling."""

from __future__ import annotations

import contextlib
import json
import logging
import threading
from typing import TYPE_CHECKING, Any, TypeVar, overload

from cloud_agent_host.claimed_job import LeaseLost

if TYPE_CHECKING:
    from collections.abc import Iterator

_Key = TypeVar("_Key")
_Value = TypeVar("_Value")
_Default = TypeVar("_Default")
_MISSING = object()
logger = logging.getLogger(__name__)


class ChangeTrackedDict(dict[_Key, _Value]):
    """A dict whose meaningful mutations mark one coalesced change signal."""

    def __init__(self, *args: Any, **kwargs: Any) -> None:
        super().__init__(*args, **kwargs)
        self._changed = False

    def _mark(self) -> None:
        self._changed = True

    def __setitem__(self, key: _Key, value: _Value) -> None:
        super().__setitem__(key, value)
        self._mark()

    @overload
    def pop(self, key: _Key) -> _Value: ...

    @overload
    def pop(self, key: _Key, default: _Default) -> _Value | _Default: ...

    def pop(self, key: _Key, default: Any = _MISSING) -> Any:
        """Remove a key and signal only when it was present."""
        present = key in self
        value = super().pop(key) if default is _MISSING else super().pop(key, default)
        if present:
            self._mark()
        return value

    def clear(self) -> None:
        """Remove all entries and signal when the mapping was nonempty."""
        if self:
            self._mark()
        super().clear()

    def take_change(self) -> bool:
        """Return and clear the coalesced mutation signal."""
        changed = self._changed
        self._changed = False
        return changed


class QuestionChangeTrackable:
    """Expose the tracked question map's coalesced signal under its owner lock."""

    _questions_lock: Any
    _questions: Any

    def take_question_change(self) -> bool:
        """Consume the pending question-change signal under its owner lock."""
        with self._questions_lock:
            return self._questions.take_change()


class QuestionHintRelay:
    """Post question hints off the frame loop, coalescing changes in flight.

    A hint is best-effort: the owner's question poll recovers a dropped one.
    While the owner's change stream is live, that poll is slow: every 15 s
    for the conversation on screen and every 60 s elsewhere
    (``apps/frontend/src/lib/api/questionReadScope.ts``), so a dropped hint
    delays a question by up to that long.
    It must never hold the loop for the POST deadline, so one daemon thread owns
    the call. Changes arriving while a POST is in flight collapse into one
    follow-up, and a lost lease is handed back to the loop instead of being
    raised on a thread nobody joins.
    """

    def __init__(self, control: Any, job_id: str | None) -> None:
        self._control = control
        self._job_id = job_id
        self._lock = threading.Lock()
        self._in_flight = False
        self._pending = False
        self._lease_lost = False
        self._closed = False

    def report_question_change(self, job_id: str) -> None:
        """Accept one hint and return without waiting for its POST."""
        if not isinstance(self._job_id, str) or not self._job_id:
            raise ValueError("question-change frame has no job identity")
        if job_id != self._job_id:
            raise ValueError("question hint is for another job")
        start_error: Exception | None = None
        with self._lock:
            if self._closed:
                return
            self._pending = True
            if self._in_flight:
                return
            self._in_flight = True
            try:
                # Keep startup serialized with reports and close. The new
                # worker waits for this lock before consuming pending state.
                threading.Thread(
                    target=self._post_pending, name="question-hint", daemon=True
                ).start()
            except Exception as exc:
                # A best-effort wake-up must not fail the authoritative turn
                # stream. No worker was started, so discard the coalesced
                # signal and allow the next mutation to try again.
                self._pending = False
                self._in_flight = False
                start_error = exc
        if start_error is not None:
            # Never log while holding the relay lock, and never let a broken
            # diagnostic handler fail the authoritative turn either.
            with contextlib.suppress(Exception):
                logger.warning(
                    "question hint worker could not start",
                    extra={
                        "event": "question_hint_worker_start_failed",
                        "error_type": type(start_error).__name__,
                    },
                )

    def _post_pending(self) -> None:
        while True:
            with self._lock:
                self._pending = False
            try:
                self._control.report_question_change(self._job_id)
            except LeaseLost:
                with self._lock:
                    self._lease_lost = True
            except Exception:
                # A hint is best-effort, including against an unexpected client
                # failure; never strand the relay with its in-flight flag set.
                pass
            with self._lock:
                again = not self._closed and self._pending
                if not again:
                    self._in_flight = False
            if not again:
                break

    @property
    def lease_lost(self) -> bool:
        """Whether a hint POST was fenced out by a newer attempt."""
        with self._lock:
            return self._lease_lost

    def close(self) -> None:
        """Stop accepting hints; an active POST finishes on its daemon thread."""
        with self._lock:
            self._closed = True


def question_change_frames(turn: Any) -> Iterator[str]:
    """Yield one lightweight wire frame when a turn's question set changed."""
    take = getattr(turn, "take_question_change", None)
    if callable(take) and take():
        yield json.dumps({"kind": "question_changed"}, separators=(",", ":")) + "\n"


def question_change_frame_kind(frame: dict[str, Any], control: Any, job: Any) -> str | None:
    """Report a question wake-up and return ordinary frame kinds unchanged."""
    kind = frame.get("kind")
    if kind == "question_changed":
        job_id = getattr(job, "job_id", None)
        if not isinstance(job_id, str) or not job_id:
            raise ValueError("question-change frame has no job identity")
        control.report_question_change(job_id)
        return None
    # Keep malformed frames on the runner's unknown-frame failure path. Only
    # a handled question notification is consumed from the shared stream.
    return kind if isinstance(kind, str) else ""

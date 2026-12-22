"""Observers that collect local sub-stages and report their attribution."""

from __future__ import annotations

from contextlib import AbstractContextManager, contextmanager
from dataclasses import dataclass, field
from typing import TYPE_CHECKING, Any, Protocol

from .clock import clock
from .measurement import _clamp_to_deadline, _recording
from .models import _NULL_SPAN, Measurement
from .schema import DEFAULT_PRODUCER

if TYPE_CHECKING:
    from collections.abc import Iterator


class StageObserver(Protocol):
    """Times named sub-stages for a caller that cannot report its own timings."""

    def stage(self, name: str) -> AbstractContextManager[None]:
        """Time one sub-stage."""
        ...


@dataclass
class StageRecorder:
    """Collects sub-stage durations to report across a process boundary; no offsets cross it."""

    deadline_mono: float = float("inf")
    #: The operation this call belongs to; see :meth:`set_operation`.
    operation: str = ""
    #: Operations this call may be filed under.
    allowed: frozenset[str] = frozenset()
    stages: list[dict[str, Any]] = field(default_factory=list)
    #: Sub-stages clamped at the deadline.
    truncated: int = 0
    #: Sub-stages that never started because the deadline had passed.
    skipped: int = 0

    def expired(self) -> bool:
        """Return whether the inherited experiment has lapsed."""
        return clock().monotonic() > self.deadline_mono

    def stopped_early(self) -> bool:
        """Return whether the deadline cut this collection short."""
        return self.skipped > 0 or self.truncated > 0

    def stage(self, name: str) -> AbstractContextManager[None]:
        """Time one sub-stage onto this recorder."""
        if self.expired():
            self.skipped += 1
            return _NULL_SPAN
        return _recorded_stage(self, name)

    def set_operation(self, operation: str) -> bool:
        """File this call and the stages already timed for it under ``operation``.

        A file path is timed before its kind is known. Returns False, changing
        nothing, for an operation the run does not select.
        """
        named = str(operation)
        if self.allowed and named not in self.allowed:
            return False
        self.operation = named
        for item in self.stages:
            item["operation"] = self.operation
        return True


@contextmanager
def _recorded_stage(recorder: StageRecorder, name: str) -> Iterator[None]:
    """Record one sub-stage duration, closing it on success and failure alike."""
    started = clock().monotonic_ns()
    outcome = "ok"
    truncate = False
    try:
        yield
    except BaseException:
        outcome = "error"
        raise
    finally:
        end = clock().monotonic_ns()
        if recorder.expired():
            end = min(end, int(recorder.deadline_mono * 1_000_000_000))
            truncate = True
            recorder.truncated += 1
        entry: dict[str, Any] = {
            "name": name,
            "duration_us": max(0, (end - started) // 1000),
            "outcome": outcome,
        }
        if truncate:
            entry["truncated"] = True
        recorder.stages.append(entry)


@dataclass
class _MeasurementObserver:
    """Records sub-stages as children of the measurement's current stage."""

    measurement: Measurement

    def stage(self, name: str) -> AbstractContextManager[None]:
        """Time one sub-stage under the last mark, or the whole operation without one."""
        marks = self.measurement.marks
        parent = marks[-1][0] if marks else self.measurement.operation
        return attributed_stage(self.measurement, parent, name)


def stage_observer(measurement: Measurement | None) -> StageObserver | None:
    """Return an observer that records sub-stages onto a live measurement."""
    if measurement is None or measurement.finished:
        return None
    return _MeasurementObserver(measurement)


def substage(observer: StageObserver | None, name: str) -> AbstractContextManager[None]:
    """Return an observer's sub-stage context, or a shared no-op."""
    if observer is None:
        return _NULL_SPAN
    return observer.stage(name)


@contextmanager
def attributed_stage(
    measurement: Measurement | None,
    parent: str,
    name: str,
    *,
    producer: str | None = None,
) -> Iterator[None]:
    """Time one in-process sub-stage under a named parent, before any mark if need be."""
    if measurement is None or not _recording(measurement):
        yield
        return
    started = measurement.offset_us()
    outcome = "ok"
    try:
        yield
    except BaseException:
        outcome = "error"
        raise
    finally:
        end = measurement.offset_us()
        end, truncate = _clamp_to_deadline(measurement, end)
        entry: dict[str, Any] = {
            "stage": name,
            "duration_us": max(0, end - started),
            "outcome": outcome,
            "source": producer or measurement.producer or DEFAULT_PRODUCER,
        }
        if truncate:
            entry["truncated"] = True
        measurement.contributors.add(str(entry["source"]))
        measurement.remote_stages.setdefault(parent, []).append(entry)

"""Observers that collect local sub-stages and report their attribution."""

from __future__ import annotations

from contextlib import AbstractContextManager, contextmanager
from dataclasses import dataclass, field
from typing import TYPE_CHECKING, Any, Protocol

from cloud_agent_shared.trajectory.stages import StageLog

from .clock import clock
from .measurement import _clamp_to_deadline, _recording
from .models import _NULL_SPAN, Measurement
from .schema import DEFAULT_PRODUCER

if TYPE_CHECKING:
    from collections.abc import Iterator

    from cloud_agent_shared.trajectory.stages import TimedStage


class StageObserver(Protocol):
    """Times named sub-stages for a caller that cannot report its own timings."""

    def stage(self, name: str) -> AbstractContextManager[Any]:
        """Time one sub-stage."""
        ...


@dataclass
class StageRecorder:
    """Reports the sub-stage durations that a :class:`StageLog` times across a process boundary.

    No offsets cross it. It adds the experiment to the log: a deadline, and an operation.
    """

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
    #: What times them, and goes on past the deadline: see :func:`timed_by`.
    log: StageLog = field(default_factory=lambda: StageLog(clock()))

    def expired(self) -> bool:
        """Return whether the inherited experiment has lapsed."""
        return clock().monotonic() > self.deadline_mono

    def stopped_early(self) -> bool:
        """Return whether the deadline cut this collection short."""
        return self.skipped > 0 or self.truncated > 0

    @contextmanager
    def stage(self, name: str) -> Iterator[None]:
        """Time one sub-stage onto this recorder, on success and failure alike."""
        skipped = self.expired()
        self.skipped += skipped
        timed: TimedStage | None = None
        try:
            with self.log.stage(name) as timed:
                yield
        finally:
            if timed is not None and not skipped:
                self._report(timed)

    def _report(self, timed: TimedStage) -> None:
        end = timed.ended_ns if timed.ended_ns is not None else timed.began_ns
        truncate = self.expired()
        if truncate:
            end = min(end, int(self.deadline_mono * 1_000_000_000))
            self.truncated += 1
        self.stages.append(
            {
                "name": timed.name,
                "duration_us": max(0, (end - timed.began_ns) // 1000),
                "outcome": "error" if timed.failed else "ok",
                **({"truncated": True} if truncate else {}),
            }
        )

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


def timed_by(log: StageLog, recorder: StageRecorder | None) -> StageObserver:
    """What times the sub-stages of one call on ``log``, and reports them to ``recorder`` if any."""
    if recorder is None:
        return log
    recorder.log = log
    return recorder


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

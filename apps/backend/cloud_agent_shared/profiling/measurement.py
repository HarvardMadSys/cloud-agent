"""Select, collect, freeze, and serialize one local operation measurement."""

from __future__ import annotations

import uuid
from collections.abc import Iterable, Iterator, Mapping
from contextlib import AbstractContextManager, contextmanager
from datetime import UTC, datetime
from typing import Any

from .clock import clock
from .models import _NULL_SPAN, Measurement, _SpanRecord
from .policy import _claim_budget, _load, _release_budget
from .schema import (
    BOUNDARIES_BY_OPERATION,
    BOUNDARY_VERSION,
    COVERAGE_BY_OPERATION,
    DEFAULT_PRODUCER,
    MAX_ATTRIBUTE_CHARS,
    MAX_REMOTE_STAGES,
    MAX_SPANS,
    SCHEMA_VERSION,
    STOP_REASON_EXPIRED,
    V3_OUTCOMES,
)


def _recording(measurement: Measurement) -> bool:
    """Whether a measurement may still collect; expiry is enforced mid-attempt too."""
    if measurement.finished or measurement.frozen:
        return False
    if measurement.past_deadline():
        measurement.expired = True
        return False
    return True


def start_operation(
    *,
    operation: str,
    host: str | None = None,
    worker_id: str | None = None,
    producer: str = DEFAULT_PRODUCER,
    coverage_scope: str = "",
) -> Measurement | None:
    """Begin timing a root operation, or return ``None`` when not selected.

    The reserved budget slot is returned by :func:`discard`, so a claim that
    yielded nothing does not consume the run.
    """
    control = _load()
    run = control.run
    if run is None or operation not in run.operations:
        return None
    if clock().monotonic() > run.deadline_mono:
        return None
    target_host = run.manifest.target.get("host")
    if target_host is not None and target_host != host:
        return None
    if not _claim_budget(run):
        return None

    measurement = Measurement(
        operation=operation,
        run_manifest=run.manifest,
        measurement_id=f"msm_{uuid.uuid4().hex[:16]}",
        started_mono_ns=clock().monotonic_ns(),
        deadline_mono=run.deadline_mono,
        control_revision=control.config_version,
        producer=producer,
        coverage_scope=coverage_scope or COVERAGE_BY_OPERATION.get(operation, ""),
        facts={"operation": operation, "request_kind": operation},
    )
    if host:
        measurement.facts["host"] = host
    if worker_id:
        measurement.facts["worker_id"] = worker_id
    return measurement


def bind(measurement: Measurement | None, **facts: Any) -> bool:
    """Record post-claim facts and report whether the measurement is in the run's target.

    A target field the measurement does not know is a mismatch, not a pass. A
    claim that crossed the deadline is still bound, and later emitted as partial.
    """
    if measurement is None or measurement.finished or measurement.frozen:
        return False
    if measurement.past_deadline():
        measurement.expired = True
    for key, value in facts.items():
        measurement.facts[key] = _bounded(value)
    measurement.bound = True
    for key, wanted in measurement.run_manifest.target.items():
        observed = measurement.facts.get(key)
        if observed is None or str(observed) != wanted:
            measurement.selected = False
            return False
    return measurement.selected


def record_fragment(
    measurement: Measurement | None,
    *,
    producer: str,
    call_id: str | None,
    stage: str,
    response: Any,
) -> bool:
    """Record one call's answer and return whether that fragment was answered.

    An answer with no stages is complete: a legitimate reuse does no timed work.
    """
    if measurement is None or not _recording(measurement) or not call_id:
        return False
    if not isinstance(response, Mapping):
        return False
    if str(response.get("profiling_call_id") or "") != call_id:
        return False
    if not response.get("profiling_recorded"):
        return False
    measurement.answered_fragments.add((producer, call_id))
    measurement.answered_by.add(producer)
    resolved = str(response.get("profiling_operation") or "").strip()
    if resolved:
        run = _load().run
        if run is not None and resolved in run.operations:
            measurement.operation = resolved
    if response.get("profiling_truncated"):
        # The fragment is present, but its duration is a floor.
        measurement.truncated = True
        measurement.truncated_fragments.add((producer, call_id))
    attach_remote_stages(
        measurement,
        stage,
        response.get("stages"),
        source=producer,
        call_id=call_id,
    )
    return True


def _bounded(value: Any) -> Any:
    """Return an attribute value the record may store."""
    if value is None or isinstance(value, (bool, int, float)):
        return value
    return str(value)[:MAX_ATTRIBUTE_CHARS]


def _clamp_to_deadline(measurement: Measurement, end_us: int) -> tuple[int, bool]:
    """Return an interval end that never runs past the run's deadline."""
    if not measurement.past_deadline():
        return end_us, False
    measurement.expired = True
    measurement.truncated = True
    return min(end_us, max(0, measurement.deadline_offset_us())), True


def _bounded_remote_stages(
    stages: Any, source: str, call_id: str | None = None
) -> list[dict[str, Any]]:
    """The reportable sub-stages of an untrusted list, bounded in work and in size."""
    if not isinstance(stages, list):
        return []
    entries: list[dict[str, Any]] = []
    for item in stages[:MAX_REMOTE_STAGES]:
        if not isinstance(item, dict):
            continue
        name = str(item.get("name") or item.get("stage") or "").strip()
        if not name:
            continue
        try:
            duration = int(str(item.get("duration_us")))
        except (TypeError, ValueError):
            continue
        entry: dict[str, Any] = {
            "stage": name[:MAX_ATTRIBUTE_CHARS],
            "duration_us": max(0, duration),
            "outcome": str(item.get("outcome") or "ok")[:MAX_ATTRIBUTE_CHARS],
            "source": source,
        }
        if call_id:
            entry["call_id"] = call_id
        if item.get("truncated"):
            entry["truncated"] = True
        entries.append(entry)
    return entries[:MAX_REMOTE_STAGES]


def attach_remote_stages(
    measurement: Measurement | None,
    stage_name: str,
    stages: Any,
    *,
    source: str,
    call_id: str | None = None,
) -> bool:
    """Attach durations another producer measured to one local stage; False when none was."""
    if measurement is None or not _recording(measurement):
        return False
    entries = _bounded_remote_stages(stages, source, call_id)
    if not entries:
        return False
    measurement.remote_stages.setdefault(stage_name, []).extend(entries)
    measurement.contributors.add(source)
    measurement.answered_by.add(source)
    if any(entry.get("truncated") for entry in entries):
        measurement.truncated = True
    return True


def set_attributes(measurement: Measurement | None, **values: Any) -> None:
    """Attach bounded attributes to a measurement."""
    if measurement is None or not _recording(measurement):
        return
    for key, value in values.items():
        measurement.facts[key] = _bounded(value)


def mark(measurement: Measurement | None, name: str) -> None:
    """Record a milestone; consecutive marks become the derived ``stages`` list."""
    if measurement is None or not _recording(measurement):
        return
    measurement.marks.append((name, measurement.offset_us()))


def span(measurement: Measurement | None, name: str) -> AbstractContextManager[None]:
    """Time one interval. Returns a shared no-op when nothing is selected."""
    if measurement is None or not _recording(measurement):
        return _NULL_SPAN
    if len(measurement.spans) >= MAX_SPANS:
        measurement.dropped_spans += 1
        return _NULL_SPAN
    return _timed_span(measurement, name)


@contextmanager
def _timed_span(measurement: Measurement, name: str) -> Iterator[None]:
    """Record one span, closing it on success and on failure alike."""
    ordinal = measurement.ordinals.get(name, 0) + 1
    measurement.ordinals[name] = ordinal
    measurement.span_counter += 1
    record = _SpanRecord(
        span_id=f"s{measurement.span_counter}",
        name=name,
        ordinal=ordinal,
        start_offset_us=measurement.offset_us(),
        parent_span_id=measurement.stack[-1] if measurement.stack else None,
    )
    measurement.stack.append(record.span_id)
    try:
        yield
    except BaseException:
        record.outcome = "error"
        raise
    finally:
        measurement.stack.pop()
        end, truncate = _clamp_to_deadline(measurement, measurement.offset_us())
        record.duration_us = max(0, end - record.start_offset_us)
        record.truncated = truncate
        if len(measurement.spans) < MAX_SPANS:
            measurement.spans.append(record)
        else:  # pragma: no cover - guarded by the ceiling in span()
            measurement.dropped_spans += 1


def _stages(measurement: Measurement) -> list[dict[str, Any]]:
    """Per-stage durations; with no mark, one stage covers the whole operation."""
    marks = measurement.marks
    if not marks:
        marks = [(measurement.operation, 0)]
    ended = measurement.ended_offset_us
    if ended is None:
        ended = measurement.offset_us()
    following = [offset for _, offset in marks[1:]] + [ended]
    stages: list[dict[str, Any]] = []
    for (name, start), stop in zip(marks, following, strict=False):
        entry: dict[str, Any] = {
            "stage": name,
            "start_offset_us": start,
            "duration_us": max(0, stop - start),
        }
        children = measurement.remote_stages.get(name)
        if children:
            entry["children"] = children
        stages.append(entry)
    return stages


def frozen_record(
    measurement: Measurement | None, outcome: str, failure_stage: str | None = None
) -> dict[str, Any] | None:
    """The one record every report of this measurement reuses, or None when nothing is emitted."""
    if measurement is None or not measurement.selected:
        return None
    finalize(measurement, outcome)
    frozen_outcome = measurement.frozen_outcome
    if frozen_outcome not in V3_OUTCOMES:  # pragma: no cover - guarded by callers
        frozen_outcome = "incomplete"
    if measurement.run_manifest.target and not measurement.bound:
        return None
    if measurement.frozen_payload is None:
        measurement.frozen_failure_stage = failure_stage
        measurement.facts["outcome"] = frozen_outcome
        if failure_stage:
            measurement.facts["failure_stage"] = failure_stage
        if measurement.expired:
            measurement.facts["profiling_stopped"] = STOP_REASON_EXPIRED
        measurement.frozen_payload = to_record(
            measurement,
            outcome=frozen_outcome,
            failure_stage=failure_stage,
        )
    return measurement.frozen_payload


def finalize(measurement: Measurement | None, outcome: str) -> None:
    """Freeze this measurement's end boundary and completeness, once.

    Called when the measured work ends and before a response is built, so the
    response, the log and the stored row cannot disagree about it.
    """
    if measurement is None or measurement.frozen:
        return
    measurement.frozen_outcome = outcome
    measurement.expired = measurement.expired or measurement.past_deadline()
    ended = measurement.offset_us()
    if measurement.expired:
        ended = min(ended, max(0, measurement.deadline_offset_us()))
    measurement.ended_offset_us = ended
    # Computed before the flag is set: ``collection_complete`` returns the frozen answer once there
    # is one.
    complete = collection_complete(measurement, outcome)
    measurement.frozen = True
    measurement.frozen_complete = complete


def collection_complete(measurement: Measurement | None, outcome: str) -> bool:
    """Whether this record collected everything it set out to, a failed operation included."""
    if measurement is None:
        return False
    if measurement.frozen:
        return measurement.frozen_complete
    missing = any(
        (producer, call_id) not in measurement.answered_fragments
        for producer, call_id, _stage in measurement.expected_fragments
    )
    return not (
        outcome == "incomplete"
        or measurement.dropped_spans
        or measurement.expired
        or measurement.truncated
        or missing
    )


def fragment_truncated(measurement: Measurement | None, calls: Iterable[Any]) -> bool:
    """Return whether any of these calls answered but was cut short."""
    if measurement is None:
        return False
    wanted = {str(call) for call in calls}
    return any(call_id in wanted for _producer, call_id in measurement.truncated_fragments)


def to_record(
    measurement: Measurement,
    *,
    outcome: str,
    failure_stage: str | None = None,
) -> dict[str, Any]:
    """Build the emitted record for a finished measurement."""
    ended = measurement.ended_offset_us
    if ended is None:
        ended = measurement.offset_us()
    missing_fragments = sorted(
        f"{producer}:{call_id}:{stage}"
        for producer, call_id, stage in measurement.expected_fragments
        if (producer, call_id) not in measurement.answered_fragments
    )
    missing_producers = sorted({item.split(":", 1)[0] for item in missing_fragments})
    root = measurement.producer or DEFAULT_PRODUCER
    # The root producer leads, then who answered a call, then whose timings reached the timeline.
    contributors = list(
        dict.fromkeys([root, *sorted(measurement.answered_by | measurement.contributors | {root})])
    )
    sources = list(dict.fromkeys([root, *sorted(measurement.contributors | {root})]))
    record: dict[str, Any] = {
        "schema_version": SCHEMA_VERSION,
        "measurement_id": measurement.measurement_id,
        "profiling_run_id": measurement.run_id,
        "operation": measurement.operation,
        "boundary_version": BOUNDARY_VERSION,
        "coverage_scope": measurement.coverage_scope,
        "start_boundary": BOUNDARIES_BY_OPERATION.get(
            measurement.operation, ("unknown", "unknown")
        )[0],
        "end_boundary": BOUNDARIES_BY_OPERATION.get(measurement.operation, ("unknown", "unknown"))[
            1
        ],
        # A server-side record never covers the user's own wait.
        "end_to_end_complete": False,
        "producer": root,
        "producer_instance_id": measurement.producer_instance_id,
        "clock_domain_id": measurement.clock_domain_id,
        "producers": contributors,
        "timing_sources": sources,
        "outcome": outcome,
        "duration_us": ended,
        "collection_complete": collection_complete(measurement, outcome),
        "boundary_frozen": measurement.frozen,
        "dropped_spans": measurement.dropped_spans,
        "spans": [
            item.to_payload()
            for item in sorted(measurement.spans, key=lambda span: span.start_offset_us)
        ],
        "milestones": [
            {"name": name, "offset_us": offset, "source": root}
            for name, offset in measurement.marks
        ],
        "stages": _stages(measurement),
        "observed_at": datetime.now(UTC).isoformat(),
        "facts": measurement.facts,
    }
    # An operation outside any interaction is its own.
    record["interaction_id"] = str(
        measurement.facts.get("interaction_id") or measurement.measurement_id
    )
    if measurement.run_manifest.expires_at is not None:
        record["run_expires_at"] = measurement.run_manifest.expires_at.isoformat()
    elif measurement.run_manifest.continuous:
        record["run_expires_at"] = None
    record["run_source"] = measurement.run_manifest.source
    record["control_revision"] = measurement.control_revision
    if measurement.truncated:
        record["truncated"] = True
    if measurement.truncated_fragments:
        record["truncated_fragments"] = sorted(
            f"{producer}:{call_id}" for producer, call_id in measurement.truncated_fragments
        )
    if missing_fragments:
        record["missing_fragments"] = missing_fragments
        record["missing_producers"] = missing_producers
    if failure_stage is not None:
        record["failure_stage"] = failure_stage
    return record


def discard(measurement: Measurement | None) -> None:
    """Stop timing without emitting, returning the reserved budget slot."""
    if measurement is None or measurement.finished:
        return
    measurement.finished = True
    measurement.selected = False
    if measurement.reserved:
        measurement.reserved = False
        _release_budget(measurement.run_id)

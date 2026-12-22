"""Run descriptors and mutable timing state, without policy or export side effects."""

from __future__ import annotations

from collections.abc import Mapping  # noqa: TC003 -- public dataclass type introspection
from contextlib import AbstractContextManager, nullcontext
from dataclasses import dataclass, field
from datetime import datetime  # noqa: TC003 -- public dataclass type introspection
from types import MappingProxyType
from typing import Any

from .clock import clock
from .schema import (
    CLOCK_DOMAIN_ID,
    DEFAULT_PRODUCER,
    MODE_DISABLED,
    PRODUCER_INSTANCE_ID,
    SOURCE_ENVIRONMENT,
)


@dataclass(frozen=True)
class AdmissionInstance:
    """One producer instance's immutable contribution to a run budget."""

    instance: str
    max_operations: int

    def to_payload(self) -> dict[str, Any]:
        """Return the catalogue and handoff representation."""
        return {"instance": self.instance, "max_operations": self.max_operations}


@dataclass(frozen=True)
class RunManifest:
    """The immutable identity of one profiling experiment, its nested values included."""

    run_id: str
    operations: frozenset[str]
    expires_at: datetime | None
    max_operations: int
    continuous: bool = False
    target: Mapping[str, str] = field(default_factory=dict)
    config_version: int = 1
    admission_instances: tuple[AdmissionInstance, ...] = ()
    #: Who rooted this run: a static deployment descriptor or an administrator.
    source: str = SOURCE_ENVIRONMENT

    def __post_init__(self) -> None:
        """Freeze caller-owned collections at the normalization boundary."""
        object.__setattr__(self, "operations", frozenset(self.operations))
        object.__setattr__(
            self,
            "target",
            MappingProxyType(
                dict(sorted((str(key), str(value)) for key, value in self.target.items()))
            ),
        )
        admissions = tuple(self.admission_instances)
        if not all(isinstance(item, AdmissionInstance) for item in admissions):
            raise TypeError("admission_instances entries must be AdmissionInstance")
        object.__setattr__(self, "admission_instances", admissions)

    def _wire_identity(self) -> dict[str, Any]:
        """Return the fields shared by the catalogue and handoff projections."""
        payload: dict[str, Any] = {
            "run_id": self.run_id,
            "operations": sorted(self.operations),
            "target": dict(self.target),
            "config_version": self.config_version,
            "max_operations": self.max_operations,
        }
        if self.expires_at is not None:
            payload["expires_at"] = self.expires_at.isoformat()
        elif self.continuous:
            payload.update(expires_at=None, continuous=True)
        return payload

    def to_handoff_payload(self, *, control_revision: int) -> dict[str, Any]:
        """Project this identity into the nested process-handoff format."""
        payload = self._wire_identity()
        payload.update(control_revision=control_revision, source=self.source)
        return payload

    def to_catalogue_payload(self) -> dict[str, Any] | None:
        """Project this identity into the trusted storage catalogue format."""
        if self.expires_at is None and not self.continuous:
            return None
        payload = self._wire_identity()
        payload["admission_instances"] = [item.to_payload() for item in self.admission_instances]
        return payload


@dataclass(frozen=True)
class ProfilingRun:
    """A manifest plus the monotonic deadline that enforces its expiry in this process.

    Derived once, so a wall-clock jump cannot extend a run.
    """

    manifest: RunManifest
    deadline_mono: float

    @property
    def run_id(self) -> str:
        """Return the manifest's run id."""
        return self.manifest.run_id

    @property
    def operations(self) -> frozenset[str]:
        """Return the operations selected by the manifest."""
        return self.manifest.operations

    @property
    def max_operations(self) -> int:
        """Return the local admission budget."""
        return self.manifest.max_operations

    @property
    def continuous(self) -> bool:
        """Return whether the run has no time or sample limit."""
        return self.manifest.continuous


@dataclass(frozen=True)
class ControlState:
    """The collection configuration a control source is currently stating.

    ``config_version`` orders configurations (each Start and Stop advances it),
    unlike the run's own ``config_version``, which names its manifest.
    """

    mode: str = MODE_DISABLED
    config_version: int = 0
    run: ProfilingRun | None = None
    #: Why there is no run; shown on the Admin page, never branched on.
    stop_reason: str = ""


@dataclass
class _SpanRecord:
    """One timed interval inside a measurement."""

    span_id: str
    name: str
    ordinal: int
    start_offset_us: int
    parent_span_id: str | None = None
    duration_us: int | None = None
    outcome: str = "ok"
    #: The run's deadline landed inside this interval, so its duration is a floor.
    truncated: bool = False
    attributes: dict[str, Any] = field(default_factory=dict)

    def to_payload(self) -> dict[str, Any]:
        """Return the wire form of this span."""
        payload: dict[str, Any] = {
            "span_id": self.span_id,
            "name": self.name,
            "ordinal": self.ordinal,
            "start_offset_us": self.start_offset_us,
            "outcome": self.outcome,
        }
        if self.parent_span_id is not None:
            payload["parent_span_id"] = self.parent_span_id
        if self.duration_us is not None:
            payload["duration_us"] = self.duration_us
        if self.truncated:
            payload["truncated"] = True
        if self.attributes:
            payload["attributes"] = self.attributes
        return payload


@dataclass
class Measurement:
    """Mutable timing state for one selected root operation."""

    operation: str
    run_manifest: RunManifest
    measurement_id: str
    started_mono_ns: int
    deadline_mono: float
    control_revision: int = 0
    #: Producer that rooted this operation and owns its record.
    producer: str = DEFAULT_PRODUCER
    producer_instance_id: str = PRODUCER_INSTANCE_ID
    clock_domain_id: str = CLOCK_DOMAIN_ID
    #: How far these boundaries reach; empty claims no coverage.
    coverage_scope: str = ""
    facts: dict[str, Any] = field(default_factory=dict)
    spans: list[_SpanRecord] = field(default_factory=list)
    marks: list[tuple[str, int]] = field(default_factory=list)
    ordinals: dict[str, int] = field(default_factory=dict)
    stack: list[str] = field(default_factory=list)
    #: Span ids come from a counter: a nested span closes first, so counting closed spans repeats
    #: ids.
    span_counter: int = 0
    dropped_spans: int = 0
    #: Offset of the closing boundary, which gives the last stage its duration.
    ended_offset_us: int | None = None
    #: Whether the authoritative target check ran.
    bound: bool = False
    #: Sub-stage durations another producer reported, by local stage; no offsets cross clock
    #: domains.
    remote_stages: dict[str, list[dict[str, Any]]] = field(default_factory=dict)
    #: Producers whose durations reached the timeline.
    contributors: set[str] = field(default_factory=set)
    #: Producers that answered a call on this record, timings or not.
    answered_by: set[str] = field(default_factory=set)
    #: (producer, call id, local stage) fragments this path asked for; a retry is a second one.
    expected_fragments: set[tuple[str, str, str]] = field(default_factory=set)
    #: (producer, call id) answers received, one with no stages included.
    answered_fragments: set[tuple[str, str]] = field(default_factory=set)
    call_counter: int = 0
    #: An interval in this record ended at a deadline, here or in another process.
    truncated: bool = False
    #: (producer, call id) fragments that answered but were cut short.
    truncated_fragments: set[tuple[str, str]] = field(default_factory=set)
    #: The run's deadline passed with collecting still open.
    expired: bool = False
    #: Set by :func:`finalize`; no later report re-reads the clock.
    frozen: bool = False
    frozen_outcome: str = ""
    frozen_complete: bool = False
    frozen_payload: dict[str, Any] | None = None
    frozen_failure_stage: str | None = None
    #: The budget slot is held from selection and returned by `discard`.
    reserved: bool = True
    selected: bool = True
    finished: bool = False

    @property
    def run_id(self) -> str:
        """Return the retained manifest's run id."""
        return self.run_manifest.run_id

    def offset_us(self) -> int:
        """Return microseconds since this measurement started."""
        return (clock().monotonic_ns() - self.started_mono_ns) // 1000

    def past_deadline(self) -> bool:
        """Return whether the experiment has ended while this measurement is open."""
        if clock().monotonic() > self.deadline_mono:
            self.expired = True
            return True
        return False

    def deadline_offset_us(self) -> int:
        """Return the offset at which this measurement's run expires."""
        return int(self.deadline_mono * 1_000_000) - self.started_mono_ns // 1000


#: Shared, so the off path allocates nothing.
_NULL_SPAN: AbstractContextManager[None] = nullcontext()

"""What the Admin measurement and profiling-control routes answer, as the OpenAPI document says.

The routes still send the dictionaries their stores and services build: these models describe
them, field for field, without re-serializing them. One typed ``X | Omitted`` is left out rather
than sent as null.

A stored measurement's ``record`` stays a free-form object: it is the producer's frozen record,
whose fields its producer chose and whose older rows may be shaped differently.
"""

from __future__ import annotations

from datetime import datetime  # noqa: TC003 — Pydantic resolves annotations at runtime.
from typing import Any, Literal

from pydantic import BaseModel
from pydantic.json_schema import SkipJsonSchema

#: Left out of a response, never sent as null.
Omitted = SkipJsonSchema[None]

#: ``unavailable``: no control row; ``unmanaged``: the deployment's configuration decides.
ProfilingControlStatus = Literal["off", "on", "unavailable", "unmanaged"]
ProfilingMode = Literal["disabled", "environment", "admin"]
ProfilingLifecycle = Literal["pending", "active", "stopped", "expired", "failed"]


def published(model: type[BaseModel], status: int = 200) -> dict[str, Any]:
    """Route arguments that publish ``model`` as what a route sends, without applying it.

    The answer keeps the bytes its store builds: a response model would re-serialize its times
    and drop or reorder its keys.
    """
    return {
        "status_code": status,
        "response_model": None,
        "responses": {status: {"model": model, "description": "Successful Response"}},
    }


class AdmissionInstance(BaseModel):
    """One producer process's budget of root operations in a run."""

    instance: str
    max_operations: int


class ProfilingRun(BaseModel):
    """One experiment in the catalogue, as its manifest was stored."""

    run_id: str
    operations: list[str]
    target: dict[str, str]
    expires_at: datetime | None
    config_version: int
    admission_instances: list[AdmissionInstance]
    created_at: datetime
    received_at: datetime


class ProfilingRunCatalogue(BaseModel):
    """The experiments that stored samples, most recent first."""

    runs: list[ProfilingRun]
    count: int
    limit: int


class MeasurementSummaryGroup(BaseModel):
    """Counts and percentiles over one group of a run's samples.

    The grouping columns are sent both at the top level and under ``group``. Percentiles and
    bounds are null when no sample was eligible.
    """

    operation: str
    request_kind: str
    boundary_version: int
    coverage_scope: str
    runtime_id: str | None
    runtime_version: str | None
    execution_profile: str | None
    startup_path: str | None
    sample_count: int
    interaction_count: int
    eligible_count: int
    incomplete_count: int
    failed_count: int
    p50_us: float | None
    p95_us: float | None
    min_us: int | None
    max_us: int | None
    group: dict[str, str | int | None]


class MeasurementRunSummary(BaseModel):
    """One experiment's samples, grouped."""

    run_id: str
    groups: list[MeasurementSummaryGroup]


class MeasurementSummary(BaseModel):
    """One stored measurement, without the record it was frozen from."""

    measurement_id: str
    interaction_id: str
    profiling_run_id: str
    schema_version: int
    owner_id: str | None
    job_id: str | None
    thread_id: str | None
    sandbox_id: str | None
    host_id: str | None
    attempt_id: int | None
    lease_generation: int | None
    operation: str
    request_kind: str
    boundary_version: int
    coverage_scope: str
    producer: str
    producer_instance_id: str
    duration_us: int
    outcome: str
    collection_complete: bool
    end_to_end_complete: bool
    startup_path: str | None
    runtime_id: str | None
    runtime_version: str | None
    execution_profile: str | None
    observed_at: datetime
    received_at: datetime


class MeasurementDetail(MeasurementSummary):
    """One stored measurement with the producer's frozen record."""

    record: dict[str, Any]
    payload_hash: str


class MeasurementPage(BaseModel):
    """One page of measurement summaries, newest first; ``count`` counts this page's rows."""

    measurements: list[MeasurementSummary]
    count: int
    limit: int
    next_cursor: str | None
    empty_reason: str | Omitted = None


class MeasurementWriteCounts(BaseModel):
    """What this process's writer did with the records it was handed."""

    stored: int
    duplicate: int
    rejected: int
    conflict: int
    dropped_full: int
    dropped_timeout: int
    dropped_shutdown: int
    failed: int
    reasons: dict[str, int]


class MeasurementWriterStatus(BaseModel):
    """This control-plane process's measurement writer, and nothing about other replicas."""

    scope: Literal["this_control_plane_process"]
    running: bool
    pending: int
    in_flight: int
    queued_bytes: int
    counts: MeasurementWriteCounts


class ProfilingControlRun(BaseModel):
    """An experiment as the control card reads it."""

    run_id: str
    operations: list[str]
    target: dict[str, str]
    expires_at: datetime | None
    continuous: bool
    started_at: datetime
    stopped_at: datetime | None
    stop_reason: str | None
    lifecycle: ProfilingLifecycle | None
    source: str | None
    created_by: str | None
    control_revision: int | None
    seconds_remaining: int


class SelectableOperations(BaseModel):
    """The operations each checkbox selects; none is sent when the Admin API does not control."""

    sandbox_startup: list[str] | Omitted = None
    terminal_open: list[str] | Omitted = None
    file_access: list[str] | Omitted = None


class ProfilingOperations(BaseModel):
    """What an experiment can select."""

    selectable: SelectableOperations
    all: list[str]


class ProfilingBounds(BaseModel):
    """A timed run's allowed length; empty when the Admin API does not control."""

    min_duration_seconds: int | Omitted = None
    max_duration_seconds: int | Omitted = None


class ProfilingControlSnapshot(BaseModel):
    """Everything the Admin control card needs in one answer."""

    deployment: str
    mode: ProfilingMode
    revision: int
    configured: bool
    server_time: datetime
    status: ProfilingControlStatus
    run: ProfilingControlRun | None
    run_active: bool
    last_stopped_run: ProfilingControlRun | None
    stored_samples: int
    budget_scope: Literal["unlimited", "producer_instance"]
    budget_note: str
    sync_note: str
    operations: ProfilingOperations
    bounds: ProfilingBounds


class ProfilingCommandResponse(BaseModel):
    """An accepted Start or Stop, with the control state it left."""

    control: ProfilingControlSnapshot
    run_id: str | None
    revision: int

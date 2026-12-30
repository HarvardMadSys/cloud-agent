"""The host-capacity block: its wire shape, and what the admin page may trust.

Nothing here can refuse a heartbeat: a block that is oversized, of an unknown
version or wrong is dropped and logged, because a missing graph is not worth a
missing host. ``freshness`` and sample ages are computed here, so every view agrees.
"""

from __future__ import annotations

import json
import logging
import uuid
from dataclasses import dataclass
from datetime import UTC, datetime, timedelta
from typing import TYPE_CHECKING, Annotated, Any, Final, Literal, get_args

from pydantic import BaseModel, Field, StrictInt, ValidationError, field_validator, model_validator

from cloud_agent_shared.host_capacity import (
    OTHER_STATES,
    SCHEMA_VERSION,
    SOURCE,
    memory_usage,
    storage_bytes_in_range,
    storage_usage,
)

if TYPE_CHECKING:
    from collections.abc import Mapping, Sequence

logger = logging.getLogger(__name__)

#: The largest capacity block this service looks at, as UTF-8 bytes of its JSON: it
#: rides a liveness message, which must stay cheap.
MAX_CAPACITY_BYTES = 8 * 1024

#: Older than this, an observation is shown as stale: three heartbeat intervals.
FRESH_AFTER_SECONDS = 90.0

#: A report older than this is still the current reading, shown with its age, but is
#: left out of history: a curve cannot say how late a point was.
CAPACITY_HISTORY_MAX_AGE_S = 90.0

#: One historical point per observation minute, and the windows the API serves.
HISTORY_RESOLUTION_SECONDS = 60
HISTORY_RANGES: dict[str, int] = {"1h": 3600, "6h": 21600, "24h": 86400}
DEFAULT_HISTORY_RANGE = "1h"

#: A 24-hour window needs 1441 buckets.
MAX_HISTORY_POINTS = 1500

#: The largest integer a JavaScript client reads unchanged.
_MAX_JSON_INT = 2**53 - 1

#: PostgreSQL cannot store U+0000 in JSONB, which would fail the heartbeat's own write.
_NO_CONTROL_CHARACTERS = r"^[^\x00-\x1f\x7f]*$"

CpuMissingReason = Literal["warming_up", "counter_reset", "source_unavailable", "invalid_sample"]
MemoryMissingReason = Literal["source_unavailable", "invalid_sample"]
StorageMissingReason = Literal[
    "disabled", "unsupported", "unverified", "source_unavailable", "invalid_sample"
]

#: The two reasons the control plane produces: a storage sub-block that did not
#: validate, and a report with neither a reading nor a reason.
STORAGE_MISSING_INVALID_SAMPLE: Final = "invalid_sample"
STORAGE_MISSING_NOT_REPORTED: Final = "not_reported"
StorageAdminMissingReason = Literal[
    "disabled", "unsupported", "unverified", "source_unavailable", "invalid_sample", "not_reported"
]

#: Checked by the validator below, not by the field's ``Literal``: an unknown storage
#: reason must not cost the report its CPU, memory and inventory.
STORAGE_MISSING_REASONS = frozenset(get_args(StorageMissingReason))
InventoryStatus = Literal["available", "partial", "unavailable"]
Freshness = Literal["fresh", "stale"]


class HostCapacityInventory(BaseModel):
    """Container entities one runner counted on its own Docker host, not chat memberships."""

    namespace: str | None = Field(None, max_length=255, pattern=_NO_CONTROL_CHARACTERS)
    status: InventoryStatus = Field(
        ..., description="available: every in-scope container was counted."
    )
    running: int | None = Field(None, ge=0, le=1_000_000)
    stopped: int | None = Field(None, ge=0, le=1_000_000)
    other_states: dict[str, Annotated[int, Field(ge=0, le=1_000_000)] | None] | None = Field(
        None, description="Fixed-key breakdown of every Docker state outside running and exited."
    )
    reason: str | None = Field(
        None,
        max_length=64,
        pattern=r"^[a-z][a-z0-9_]*$",
        description="Bounded identifier explaining a partial or unavailable status.",
    )
    duplicate_sandbox_id: bool = Field(
        False, description="One sandbox id was seen on more than one container."
    )

    @field_validator("other_states")
    @classmethod
    def _normalize_states(cls, value: dict[str, int | None] | None) -> dict[str, int | None] | None:
        if value is None:
            return None
        unknown = sorted(set(value) - set(OTHER_STATES))
        if unknown:
            raise ValueError(f"unknown container states: {unknown}")
        return {name: value.get(name) for name in OTHER_STATES}

    @model_validator(mode="after")
    def _counts_match_status(self) -> HostCapacityInventory:
        if self.status == "unavailable":
            if self.running is not None or self.stopped is not None:
                raise ValueError("an unavailable inventory reports no counts")
        elif self.status == "available":
            if self.running is None or self.stopped is None:
                raise ValueError("an available inventory reports running and stopped")
            if self.other_states is None or any(
                count is None for count in self.other_states.values()
            ):
                raise ValueError("an available inventory reports every state")
        elif not self.reason:
            raise ValueError("a partial inventory says why it is partial")
        return self


class HostCapacityMissing(BaseModel):
    """Why each measurement is absent; a null ``storage`` reports no gap."""

    cpu: CpuMissingReason | None = None
    memory: MemoryMissingReason | None = None
    storage: StorageMissingReason | None = None


class HostCapacityStorage(BaseModel):
    """The filesystem that holds sandbox writable layers, in the ``df`` sense.

    ``free`` includes the blocks reserved for root and ``available`` excludes them.
    Strict integers: a coerced ``true`` or ``"1024"`` would show a figure nobody measured.
    """

    source: str = Field(
        ...,
        min_length=1,
        max_length=64,
        pattern=r"^[a-z0-9_]{1,64}$",
        description="How the reading was produced. Not an enum, so a new probe needs no release here.",
    )
    target: str | None = Field(
        None,
        max_length=256,
        pattern=_NO_CONTROL_CHARACTERS,
        description="Label of the filesystem measured, for a tooltip only.",
    )
    total_bytes: StrictInt = Field(..., ge=0, le=_MAX_JSON_INT)
    free_bytes: StrictInt = Field(..., ge=0, le=_MAX_JSON_INT)
    available_bytes: StrictInt = Field(..., ge=0, le=_MAX_JSON_INT)

    @model_validator(mode="after")
    def _bytes_are_ordered(self) -> HostCapacityStorage:
        if not storage_bytes_in_range(
            total_bytes=self.total_bytes,
            free_bytes=self.free_bytes,
            available_bytes=self.available_bytes,
        ):
            raise ValueError("storage bytes are outside available <= free <= total")
        return self


class HostCapacityReport(BaseModel):
    """One host-capacity observation, exactly as a runner reports it."""

    schema_version: Literal[1] = SCHEMA_VERSION
    sample_id: str = Field(
        ...,
        min_length=36,
        max_length=36,
        description="Identity of this observation. A replay of the same sample never refreshes.",
    )
    sample_age_ms: int = Field(
        ...,
        ge=0,
        le=300_000,
        description="Age when sent, by the runner's monotonic clock; its wall clock is never trusted.",
    )
    linux_boot_id: str | None = Field(
        None,
        min_length=36,
        max_length=36,
        description="Boot id of the Docker host, or null when it could not be read.",
    )
    source: Literal["linux_host_proc_and_docker_list"] = Field(
        SOURCE,
        description="How the observation was taken. A different method is a different source.",
    )
    cpu_percent: float | None = Field(
        None,
        ge=0.0,
        le=100.0,
        allow_inf_nan=False,
        description="Non-idle share of the interval across every CPU, including steal and excluding iowait.",
    )
    cpu_logical_count: int | None = Field(None, ge=1, le=65_536)
    cpu_window_seconds: float | None = Field(
        None, gt=0.0, le=90.0, description="Length of the interval the CPU percentage averages."
    )
    memory_total_bytes: int | None = Field(None, gt=0, le=_MAX_JSON_INT)
    memory_available_bytes: int | None = Field(None, ge=0, le=_MAX_JSON_INT)
    storage: HostCapacityStorage | None = Field(None)
    inventory: HostCapacityInventory
    missing: HostCapacityMissing

    @field_validator("sample_id", "linux_boot_id")
    @classmethod
    def _canonical_uuid(cls, value: str | None) -> str | None:
        if value is None:
            return None
        try:
            return str(uuid.UUID(str(value)))
        except (ValueError, AttributeError, TypeError) as exc:
            raise ValueError("not a UUID") from exc

    @model_validator(mode="before")
    @classmethod
    def _degrade_unusable_storage(cls, data: Any) -> Any:
        """Turn any storage fault into ``missing.storage = "invalid_sample"``.

        Left to the model's own validation, one bad sub-block would cost the host its
        CPU, memory and inventory too. A block without a ``missing`` map is dropped by
        field validation as usual.
        """
        if not isinstance(data, dict) or not isinstance(data.get("missing"), dict):
            return data
        storage = data.get("storage")
        reason = data["missing"].get("storage")
        if storage is None:
            usable = reason is None or (
                isinstance(reason, str) and reason in STORAGE_MISSING_REASONS
            )
        else:
            try:
                HostCapacityStorage.model_validate(storage)
                usable = reason is None
            except ValidationError:
                usable = False
        if usable:
            return data
        return {
            **data,
            "storage": None,
            "missing": {**data["missing"], "storage": STORAGE_MISSING_INVALID_SAMPLE},
        }

    @model_validator(mode="after")
    def _measurements_agree_with_their_reasons(self) -> HostCapacityReport:
        if (self.cpu_percent is None) != (self.missing.cpu is not None):
            raise ValueError("cpu_percent and missing.cpu disagree")
        if (self.memory_total_bytes is None) != (self.missing.memory is not None):
            raise ValueError("memory_total_bytes and missing.memory disagree")
        if self.storage is not None and self.missing.storage is not None:
            raise ValueError("a storage sample and missing.storage disagree")
        if self.memory_total_bytes is None and self.memory_available_bytes is not None:
            raise ValueError("memory_available_bytes without memory_total_bytes")
        if (
            self.memory_total_bytes is not None
            and self.memory_available_bytes is not None
            and self.memory_available_bytes > self.memory_total_bytes
        ):
            raise ValueError("memory_available_bytes exceeds memory_total_bytes")
        if self.cpu_percent is not None and self.cpu_window_seconds is None:
            raise ValueError("cpu_percent without its sampling window")
        if self.linux_boot_id is None and (
            self.cpu_percent is not None
            or self.cpu_logical_count is not None
            or self.memory_total_bytes is not None
        ):
            raise ValueError("host measurements without a boot id")
        return self


def parse_capacity_block(raw: object) -> HostCapacityReport | None:
    """Validate an optional capacity block; ``None`` when it is absent or must be dropped."""
    if raw is None:
        return None
    if not isinstance(raw, dict):
        _log_dropped("not_an_object", detail=type(raw).__name__)
        return None
    try:
        encoded = json.dumps(raw, ensure_ascii=False, default=str).encode("utf-8")
    except (TypeError, ValueError):
        _log_dropped("not_serializable")
        return None
    if len(encoded) > MAX_CAPACITY_BYTES:
        _log_dropped("too_large", detail=str(len(encoded)))
        return None
    try:
        return HostCapacityReport.model_validate(raw)
    except ValidationError as exc:
        first: Mapping[str, Any] = exc.errors()[0] if exc.errors() else {}
        _log_dropped(
            "invalid",
            detail=f"{'.'.join(str(part) for part in first.get('loc', ()))}:{first.get('type')}",
        )
        return None


def _log_dropped(reason: str, *, detail: str | None = None) -> None:
    logger.warning(
        "agent_host_capacity_block_dropped",
        extra={
            "event": "agent_host_capacity_block_dropped",
            "capacity_drop_reason": reason,
            "capacity_drop_detail": detail,
        },
    )


class AgentHostCapacity(BaseModel):
    """A stored observation as the admin page reads it, with the server's own accounting."""

    schema_version: int
    source: str
    sample_id: str
    linux_boot_id: str | None = None
    cpu_percent: float | None = None
    cpu_logical_count: int | None = None
    cpu_window_seconds: float | None = None
    cpu_missing_reason: str | None = None
    memory_total_bytes: int | None = None
    memory_available_bytes: int | None = None
    memory_used_bytes: int | None = None
    memory_used_percent: float | None = None
    memory_missing_reason: str | None = None
    storage_total_bytes: int | None = None
    storage_free_bytes: int | None = None
    storage_available_bytes: int | None = None
    storage_used_bytes: int | None = None
    storage_used_percent: float | None = None
    storage_source: str | None = None
    storage_target: str | None = None
    storage_missing_reason: StorageAdminMissingReason | None = None
    inventory: HostCapacityInventory
    received_at: datetime
    sampled_at: datetime
    sample_age_seconds: float
    freshness: Freshness


def admin_capacity_view(
    *, snapshot: object, received_at: datetime | None, sampled_at: datetime | None, now: datetime
) -> AgentHostCapacity | None:
    """Turn a stored snapshot into the admin view, or ``None`` without a usable one.

    Re-validated, so one corrupt row costs that host its numbers, not the whole page.
    """
    if snapshot is None or received_at is None or sampled_at is None:
        return None
    try:
        report = HostCapacityReport.model_validate(snapshot)
    except ValidationError:
        logger.warning(
            "agent_host_capacity_snapshot_unusable",
            extra={"event": "agent_host_capacity_snapshot_unusable"},
        )
        return None
    usage = memory_usage(
        total_bytes=report.memory_total_bytes, available_bytes=report.memory_available_bytes
    )
    storage = report.storage
    storage_figures = (
        None
        if storage is None
        else storage_usage(
            total_bytes=storage.total_bytes,
            free_bytes=storage.free_bytes,
            available_bytes=storage.available_bytes,
        )
    )
    if storage is not None and storage_figures is None:
        # Well formed, but with no denominator to take a percentage of.
        storage = None
        storage_missing_reason: StorageAdminMissingReason | None = STORAGE_MISSING_INVALID_SAMPLE
    elif storage is None:
        storage_missing_reason = report.missing.storage or STORAGE_MISSING_NOT_REPORTED
    else:
        storage_missing_reason = None
    age = max(0.0, (_as_utc(now) - _as_utc(sampled_at)).total_seconds())
    return AgentHostCapacity(
        schema_version=report.schema_version,
        source=report.source,
        sample_id=report.sample_id,
        linux_boot_id=report.linux_boot_id,
        cpu_percent=report.cpu_percent,
        cpu_logical_count=report.cpu_logical_count,
        cpu_window_seconds=report.cpu_window_seconds,
        cpu_missing_reason=report.missing.cpu,
        memory_total_bytes=report.memory_total_bytes,
        memory_available_bytes=report.memory_available_bytes,
        memory_used_bytes=None if usage is None else usage.used_bytes,
        memory_used_percent=None if usage is None else usage.used_percent,
        memory_missing_reason=report.missing.memory,
        storage_total_bytes=None if storage is None else storage.total_bytes,
        storage_free_bytes=None if storage is None else storage.free_bytes,
        storage_available_bytes=None if storage is None else storage.available_bytes,
        storage_used_bytes=None if storage_figures is None else storage_figures.used_bytes,
        storage_used_percent=None if storage_figures is None else storage_figures.used_percent,
        storage_source=None if storage is None else storage.source,
        storage_target=None if storage is None else storage.target,
        storage_missing_reason=storage_missing_reason,
        inventory=report.inventory,
        received_at=received_at,
        sampled_at=sampled_at,
        sample_age_seconds=age,
        freshness="fresh" if age <= FRESH_AFTER_SECONDS else "stale",
    )


def _as_utc(moment: datetime) -> datetime:
    return moment.replace(tzinfo=UTC) if moment.tzinfo is None else moment.astimezone(UTC)


class AgentHostCapacityPoint(BaseModel):
    """One minute of the history: an observation, or nulls for a minute nobody measured."""

    bucket_at: datetime
    sampled_at: datetime | None = None
    linux_boot_id: str | None = None
    cpu_percent: float | None = None
    cpu_logical_count: int | None = None
    cpu_window_seconds: float | None = None
    cpu_missing_reason: str | None = None
    memory_total_bytes: int | None = None
    memory_available_bytes: int | None = None
    memory_used_bytes: int | None = None
    memory_used_percent: float | None = None
    memory_missing_reason: str | None = None


class AgentHostCapacityHistoryResponse(BaseModel):
    """The stored history of one enrollment's current capacity epoch."""

    host: str
    capacity_epoch: str | None = Field(
        None,
        description="The enrollment these points belong to; a client drops a curve of another one.",
    )
    since: datetime
    until: datetime
    observed_at: datetime = Field(
        ..., description="When the control plane read this window, by its own clock."
    )
    resolution_seconds: int = HISTORY_RESOLUTION_SECONDS
    semantics: Literal["sampled_observation"] = Field(
        default="sampled_observation",
        description="Each point is one observation per minute, not a continuous average and not a peak.",
    )
    points: list[AgentHostCapacityPoint] = Field(
        default_factory=list,
        description=(
            "One point per minute of the window; from `points_since` on, where it was asked for."
        ),
    )


def history_point_grid(
    *, rows: Sequence[Mapping[str, Any]], since: datetime, until: datetime
) -> list[AgentHostCapacityPoint]:
    """Expand stored rows into one point per minute from ``since`` to ``until``, gaps included.

    At most :data:`MAX_HISTORY_POINTS`; rows outside the window are ignored.
    """
    by_bucket = {_as_utc(row["bucket_at"]): row for row in rows}
    step = timedelta(seconds=HISTORY_RESOLUTION_SECONDS)
    points: list[AgentHostCapacityPoint] = []
    cursor = _as_utc(since)
    last = _as_utc(until)
    while cursor <= last and len(points) < MAX_HISTORY_POINTS:
        row = by_bucket.get(cursor)
        points.append(_point_from_row(cursor, row))
        cursor += step
    return points


def _point_from_row(bucket_at: datetime, row: Mapping[str, Any] | None) -> AgentHostCapacityPoint:
    if row is None:
        return AgentHostCapacityPoint(bucket_at=bucket_at)
    usage = memory_usage(
        total_bytes=row.get("memory_total_bytes"), available_bytes=row.get("memory_available_bytes")
    )
    return AgentHostCapacityPoint(
        bucket_at=bucket_at,
        sampled_at=row.get("sampled_at"),
        linux_boot_id=_uuid_text(row.get("linux_boot_id")),
        cpu_percent=row.get("cpu_percent"),
        cpu_logical_count=row.get("cpu_logical_count"),
        cpu_window_seconds=row.get("cpu_window_seconds"),
        cpu_missing_reason=row.get("cpu_missing_reason"),
        memory_total_bytes=row.get("memory_total_bytes"),
        memory_available_bytes=row.get("memory_available_bytes"),
        memory_used_bytes=None if usage is None else usage.used_bytes,
        memory_used_percent=None if usage is None else usage.used_percent,
        memory_missing_reason=row.get("memory_missing_reason"),
    )


@dataclass(frozen=True)
class CapacityHistoryPointWrite:
    """One observation's scalars, destined for the bounded history table."""

    bucket_at: datetime
    sampled_at: datetime
    sample_id: str
    linux_boot_id: str | None
    cpu_percent: float | None
    cpu_logical_count: int | None
    cpu_window_seconds: float | None
    cpu_missing_reason: str | None
    memory_total_bytes: int | None
    memory_available_bytes: int | None
    memory_missing_reason: str | None


def bucket_for(sampled_at: datetime) -> datetime:
    """The UTC minute an observation was taken in, not the one it arrived in."""
    return _as_utc(sampled_at).replace(second=0, microsecond=0)


def history_point_write_from_block(
    block: Mapping[str, Any], *, sampled_at: datetime, sample_id: str
) -> CapacityHistoryPointWrite:
    """Convert one validated capacity block into a history point.

    ``sampled_at`` and ``sample_id`` are what the accepting write stored. The table
    keeps both memory figures or neither.
    """
    missing = block["missing"]
    total_bytes, available_bytes = block["memory_total_bytes"], block["memory_available_bytes"]
    if available_bytes is None:
        total_bytes = None
    return CapacityHistoryPointWrite(
        bucket_at=bucket_for(sampled_at),
        sampled_at=sampled_at,
        sample_id=sample_id,
        linux_boot_id=block["linux_boot_id"],
        cpu_percent=block["cpu_percent"],
        cpu_logical_count=block["cpu_logical_count"],
        cpu_window_seconds=block["cpu_window_seconds"],
        cpu_missing_reason=missing["cpu"],
        memory_total_bytes=total_bytes,
        memory_available_bytes=available_bytes,
        memory_missing_reason=missing["memory"],
    )


def _uuid_text(value: object) -> str | None:
    """A canonical UUID string from what asyncpg returns, or ``None``."""
    if value is None:
        return None
    try:
        return str(uuid.UUID(str(value)))
    except ValueError:
        return None


def history_window(*, now: datetime, seconds: int) -> tuple[datetime, datetime]:
    """``(since, until)`` on whole minutes, ``until`` being the last complete one."""
    current = bucket_for(now)
    until = current - timedelta(seconds=HISTORY_RESOLUTION_SECONDS)
    return until - timedelta(seconds=seconds), until


def first_history_point(
    *, points_since: datetime | None, since: datetime, until: datetime
) -> datetime:
    """The minute the answered points begin at, always one of the window."""
    if points_since is None:
        return since
    return bucket_for(min(max(points_since, since), until))

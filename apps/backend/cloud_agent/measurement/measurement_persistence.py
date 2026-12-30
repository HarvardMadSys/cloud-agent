"""Persisting a measurement, for the delivery endpoint and this process's own producers."""

from __future__ import annotations

from dataclasses import dataclass
from typing import TYPE_CHECKING, Any, Literal, Protocol

from cloud_agent.logging_utils import get_logger
from cloud_agent.measurement.measurement_ingest import (
    MeasurementRejected,
    require_record_matches_its_experiment,
    validate_measurement,
    validate_run,
)

if TYPE_CHECKING:
    from collections.abc import Mapping

    from cloud_agent.domain.operation_measurements import MeasurementWriteResult
    from cloud_agent.measurement.measurement_ingest import Owner

logger = get_logger(__name__)

#: The repository's outcomes, plus a record this service will not store. A store that failed is not
#: here: it raises, so a producer can be told to try again.
PersistenceResult = Literal["stored", "duplicate", "conflict", "run_conflict", "rejected"]


@dataclass(frozen=True)
class PreparedMeasurement:
    """A validated record: ``payload`` for the queue's byte bound, ``row`` to store."""

    row: dict[str, Any]
    run: dict[str, Any] | None
    payload: dict[str, Any]


def prepare_measurement(
    *,
    record: Mapping[str, Any],
    owner: Owner,
    run: Mapping[str, Any] | None,
    now: Any,
) -> tuple[PreparedMeasurement | None, str]:
    """Validate one record without touching the database: what to store, or why it is refused."""
    try:
        measured = validate_measurement(record, owner=owner)
        validated = validate_run(run) if run is not None else None
        require_record_matches_its_experiment(record=record, run=validated, now=now)
    except MeasurementRejected as exc:
        reason = str(exc)
        logger.warning(
            "operation_measurement_rejected",
            extra={"event": "operation_measurement_rejected", "reason": reason},
        )
        return None, reason
    return PreparedMeasurement(row=measured.as_row(), run=validated, payload=dict(record)), ""


class _MeasurementStore(Protocol):
    """What a writer asks of ``Storage.operation_measurements``."""

    async def record_operation_measurement(
        self, *, measurement: Mapping[str, Any], run: Mapping[str, Any] | None = None
    ) -> MeasurementWriteResult: ...


async def store_prepared(
    capability: _MeasurementStore, prepared: PreparedMeasurement
) -> MeasurementWriteResult:
    """Write one prepared record, returning the store's outcome."""
    return await capability.record_operation_measurement(measurement=prepared.row, run=prepared.run)


async def persist_measurement(
    *,
    capability: _MeasurementStore,
    record: Mapping[str, Any],
    owner: Owner,
    run: Mapping[str, Any] | None,
    now: Any,
) -> tuple[PersistenceResult, str]:
    """Validate and store one record, for a caller that must answer its producer."""
    prepared, reason = prepare_measurement(record=record, owner=owner, run=run, now=now)
    if prepared is None:
        return "rejected", reason
    return await store_prepared(capability, prepared), ""

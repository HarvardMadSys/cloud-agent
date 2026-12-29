"""Bounded worker event ingestion."""

from __future__ import annotations

from itertools import pairwise
from typing import Any

from pydantic import BaseModel, Field, field_validator, model_validator

from cloud_agent.schemas._host_reports import (
    ReportedTime,  # noqa: TC001 — Pydantic resolves annotations at runtime.
)
from cloud_agent_shared.event_payloads import MAX_EVENT_BATCH_EVENTS, encode_event_payload
from cloud_agent_shared.storable_fields import DbBigint

EVENT_TYPE_PATTERN = r"^[a-z][a-z0-9_]{0,63}$"


class WorkerEventRequest(BaseModel):
    """One normalized event reported by a worker: its type and bounded payload."""

    event_type: str = Field(
        ..., pattern=EVENT_TYPE_PATTERN, description="thinking|message|tool_use|...|lifecycle"
    )
    payload: dict[str, Any] | None = None

    @field_validator("payload")
    @classmethod
    def bound_payload(cls, value: dict[str, Any] | None) -> dict[str, Any] | None:
        """Bound the payload; it keeps the JSON its bound measured, which the store writes."""
        return encode_event_payload(value) if value is not None else None


class WorkerBatchEvent(WorkerEventRequest):
    """One event of a batch, which always carries the worker's number for it."""

    event_seq: DbBigint = Field(
        ...,
        ge=1,
        description="The worker's own number for this event; a replayed one is stored once.",
    )
    occurred_at: ReportedTime | None = Field(
        None, description="When it happened, by the worker's clock."
    )


class WorkerEventBatchRequest(BaseModel):
    """Normalized events a worker reports together, oldest first."""

    events: list[WorkerBatchEvent] = Field(
        ...,
        min_length=1,
        max_length=MAX_EVENT_BATCH_EVENTS,
        description="Stored in this order, so their numbers must increase.",
    )

    @model_validator(mode="after")
    def _numbered_in_order(self) -> WorkerEventBatchRequest:
        """Refuse a batch whose order and numbering disagree."""
        if any(later.event_seq <= earlier.event_seq for earlier, later in pairwise(self.events)):
            raise ValueError("event_seq must increase within a batch")
        return self


class WorkerEventBatchResponse(BaseModel):
    """The id of each event in the batch, in the order it was sent, and whether to stop."""

    cancel_requested: bool = Field(
        description="Whether the job's owner has asked it to stop, so the runner learns before its heartbeat."
    )

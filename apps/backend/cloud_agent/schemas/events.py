"""Owner-visible event streams and bounded worker event ingestion."""

from __future__ import annotations

from itertools import pairwise
from typing import Annotated, Any

from pydantic import BaseModel, Field, field_validator, model_validator

from cloud_agent.schemas._host_reports import (
    ReportedTime,  # noqa: TC001 — Pydantic resolves annotations at runtime.
)
from cloud_agent_shared.event_payloads import MAX_EVENT_BATCH_EVENTS, encode_event_payload
from cloud_agent_shared.storable_fields import DbBigint

# An event type is interpolated into the SSE ``event:`` field, where a newline would let a
# worker inject arbitrary frames into the owner's stream.
EVENT_TYPE_PATTERN = r"^[a-z][a-z0-9_]{0,63}$"


class AgentJobEvent(BaseModel):
    """One normalized event from an agent job's append-only stream."""

    id: int
    attempt_id: int
    seq: int
    event_type: str
    payload: dict[str, Any] | None = None
    created_at: str | None = None


class AgentThreadEvent(AgentJobEvent):
    """One event, with the turn it belongs to."""

    job_id: str
    turn_no: int = 1


_HasMore = Annotated[
    bool,
    Field(
        description="Whether more events may follow. Large events make a page shorter than its limit."
    ),
]


class AgentThreadEventsResponse(BaseModel):
    """A page of a whole thread's events, plus the cursor to resume from."""

    events: list[AgentThreadEvent]
    next_cursor: int
    has_more: _HasMore


class AgentJobEventsResponse(BaseModel):
    """A page of events plus the cursor to resume from."""

    events: list[AgentJobEvent]
    next_cursor: int
    has_more: _HasMore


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

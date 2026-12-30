"""What a host uploads of the turn it runs."""

from __future__ import annotations

from typing import Any

from pydantic import BaseModel, Field

from cloud_agent.schemas._host_reports import (
    ReportedText,  # noqa: TC001 — Pydantic resolves annotations at runtime.
)
from cloud_agent_shared.storable_fields import INTEGER_MAX
from cloud_agent_shared.trajectory.uploads import MAX_UPLOAD_RECORDS


class WorkerListedModels(BaseModel):
    """The models a subscription offers, as its agent listed them."""

    runtime: ReportedText = Field(max_length=64)
    models: list[Any]


class WorkerTurnNews(BaseModel):
    """What the host knows of its turn and the control plane acts on.

    No record says it: records tell what an agent did, which it can make up.
    """

    prompt_delivered: bool = Field(default=False, description="The prompt was handed to the agent.")
    waiting_for_sign_in: bool | None = Field(
        default=None,
        description="Whether the turn waits for its owner to sign in. Null: as before.",
    )
    session_title: ReportedText | None = Field(
        default=None, description="The name the agent gave its session."
    )
    listed_models: WorkerListedModels | None = None
    environment: dict[str, Any] | None = Field(
        default=None, description="The receipt of the environment's preparation."
    )


class WorkerRecordsRequest(BaseModel):
    """The next records of a turn's log, in the order they were made."""

    number: int = Field(
        ge=1,
        le=INTEGER_MAX,
        description="Counts the uploads of an attempt. One sent again is stored once.",
    )
    records: list[Any] = Field(
        default_factory=list,
        max_length=MAX_UPLOAD_RECORDS,
        description="One that cannot be read is noted in the log, and the others are stored.",
    )
    turn: WorkerTurnNews = WorkerTurnNews()


class WorkerRecordsResponse(BaseModel):
    """The upload is stored."""

    cancel_requested: bool = Field(
        description="Whether the turn's owner asked it to stop, so the host learns before its heartbeat."
    )

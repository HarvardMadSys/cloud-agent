"""One model of a connection, as whoever saved it sees it."""

from __future__ import annotations

from typing import Literal

from pydantic import BaseModel, Field

from cloud_agent.schemas.config import (
    ModelEffortOffer,  # noqa: TC001 — Pydantic resolves annotations at runtime.
)


class ProtocolResultView(BaseModel):
    """What one native API's check found for a model: a diagnostic."""

    status: str
    category: str
    message: str
    http_status: int | None = None


class EffortFactView(BaseModel):
    """What the provider's listings declared about one API's reasoning levels for a model.

    ``reason`` says why it is ``unknown``: ``not_read``, ``listing_unavailable``, ``not_listed``
    or ``not_declared``.
    """

    status: Literal["supported", "unsupported", "unknown"]
    levels: list[str] = Field(default_factory=list)
    source: str = ""
    reason: str = ""


class AgentPathView(BaseModel):
    """How one agent reaches a model: directly, or through the member's helper."""

    runtime: str
    mode: Literal["direct", "translated"]
    client_protocol: str
    upstream_protocol: str


class ModelStatusView(BaseModel):
    """One listed model as its owner sees it.

    ``runtimes`` are the agents a task may run it with now, exactly what the execution gates
    accept.
    """

    model: str
    status: Literal["ready", "unverified", "failed", "unsupported"]
    category: str | None = None
    message: str = ""
    runtimes: list[str]
    paths: list[AgentPathView] = Field(default_factory=list)
    protocols: dict[str, ProtocolResultView] = Field(default_factory=dict)
    #: Each agent a verified model has no path for, with the APIs whose checks it needed.
    unavailable: dict[str, list[str]] = Field(default_factory=dict)
    checked_at: str | None = None
    efforts: dict[str, EffortFactView] = Field(default_factory=dict)
    #: When the listings were last asked; a fact a refresh kept is older.
    efforts_checked_at: str | None = None
    #: Per agent in ``runtimes``, the levels a turn may run at besides Auto.
    agent_efforts: dict[str, ModelEffortOffer] = Field(default_factory=dict)

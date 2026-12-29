"""Models the deployment provides, as an administrator sets them up.

A connection's key never leaves the control plane. Money is in whole millionths of
a US dollar (``…_microusd``), and a price in those per million tokens.
"""

from __future__ import annotations

from datetime import (
    date,  # noqa: TC003 — Pydantic resolves annotations at runtime.
    datetime,  # noqa: TC003 — Pydantic resolves annotations at runtime.
)
from typing import Any

from pydantic import BaseModel, ConfigDict, Field, field_validator

from cloud_agent.domain.operator_models import (
    MAX_MODEL_DESCRIPTION_CHARS,
    ModelNoteInvalid,
    clean_model_description,
)
from cloud_agent.schemas.config import (
    ProvidedModelNote,  # noqa: TC001 — Pydantic resolves annotations at runtime.
)
from cloud_agent_shared.model_connections import MAX_MODELS

_PRICE_UNIT = "In millionths of a US dollar per million tokens: 2800000 is $2.80."


class OperatorModelPrices(BaseModel):
    """What one model costs, as the provider's listing gives it."""

    input_price: int = Field(..., description=f"The price of input tokens. {_PRICE_UNIT}")
    output_price: int = Field(
        ..., description=f"The price of output tokens, reasoning included. {_PRICE_UNIT}"
    )
    cache_read_price: int | None = Field(
        None,
        description=f"Without one, cached reads are recorded at the input price. {_PRICE_UNIT}",
    )
    cache_write_price: int | None = Field(
        None,
        description=f"Without one, cache writes are recorded at the input price. {_PRICE_UNIT}",
    )


class OperatorModelConnectionView(BaseModel):
    """One provided connection, as an administrator reads it. Never its key."""

    id: str
    name: str
    base_url: str
    models: list[str]
    enabled: bool = False
    #: A model absent here was listed without prices, and is recorded by tokens alone.
    prices: dict[str, OperatorModelPrices] = Field(default_factory=dict)
    #: Each model's verification, as ``schemas.model_connections.ModelStatusView``.
    model_status: list[dict[str, Any]] = Field(default_factory=list)
    model_notes: dict[str, ProvidedModelNote] = Field(default_factory=dict)
    #: Since when the provider has refused the stored key; ``None`` is healthy.
    key_refused_at: datetime | None = None
    created_at: datetime
    updated_at: datetime


class OperatorModelNoteInput(BaseModel):
    """What an administrator says about one model: a few words, and whether they recommend it."""

    model_config = ConfigDict(extra="forbid")

    description: str = Field(
        "",
        max_length=MAX_MODEL_DESCRIPTION_CHARS * 4,
        description=(
            f"Shown in the Model menu; at most {MAX_MODEL_DESCRIPTION_CHARS} characters after "
            "whitespace is collapsed. Empty gives it none."
        ),
    )
    recommended: bool = Field(
        False, description="Whether the composer's Model menu marks the model Recommended."
    )

    @field_validator("description")
    @classmethod
    def _description(cls, value: str) -> str:
        try:
            return clean_model_description(value)
        except ModelNoteInvalid as exc:
            raise ValueError(str(exc)) from None


class OperatorModelNotesUpdate(BaseModel):
    """Every model's note at once: a model left out has none afterwards."""

    model_config = ConfigDict(extra="forbid")

    notes: dict[str, OperatorModelNoteInput] = Field(
        default_factory=dict,
        max_length=MAX_MODELS,
        description="By model id; each must be a model the connection lists.",
    )


class OperatorModelConnectionList(BaseModel):
    """Every provided connection, and whether any host can run a turn on one."""

    connections: list[OperatorModelConnectionView] = Field(default_factory=list)
    #: Enrolled hosts that reach the model relay; at zero, turns on these models wait.
    relay_hosts: int = 0
    #: Whether owner and provided connections are switched on at all.
    feature_enabled: bool = True


class OperatorModelUsageRow(BaseModel):
    """What one account used of one model on one UTC day, and what it cost."""

    day: date
    account_id: str
    email: str = ""
    model: str
    requests: int
    cost_microusd: int = 0
    #: The cached ones included.
    input_tokens: int = 0
    cache_read_tokens: int = 0
    cache_write_tokens: int = 0
    output_tokens: int = 0
    #: Recorded by estimate, because the answer named no usage or was cut short.
    estimated_requests: int = 0


class OperatorModelUsageResponse(BaseModel):
    """Use per day, account and model, newest day first and the dearest first within a day."""

    rows: list[OperatorModelUsageRow] = Field(default_factory=list)
    truncated: bool = False

"""What one request on a provided model used, added to its owner's use.

The model relay records its requests this way, and so does a prompt rewrite, which the API sends to
a provided model itself.
"""

from __future__ import annotations

from dataclasses import dataclass
from typing import TYPE_CHECKING, Any

from cloud_agent.logging_utils import get_logger

if TYPE_CHECKING:
    from datetime import date

    from cloud_agent.domain.model_usage import TokenUsage
    from cloud_agent.storage.assembly import Storage

# The model relay's logger, so that every line about a charge has one name.
logger = get_logger("cloud_agent.model_relay")


@dataclass(frozen=True)
class Charge:
    """One served request's tokens and cost, as they are added to its owner's use."""

    connection_id: str
    user_id: str
    model: str
    #: The UTC day its answer ended on, whenever it is written.
    day: date
    cost_microusd: int
    used: TokenUsage
    estimated: bool
    job_id: str | None = None

    def facts(self) -> dict[str, Any]:
        """What a log line says of it: who, which model, what it cost. Never content."""
        return {
            "job_id": self.job_id,
            "connection_id": self.connection_id,
            "user_id": self.user_id,
            "model": self.model,
            "day": self.day.isoformat(),
            "cost_microusd": self.cost_microusd,
            "input_tokens": self.used.prompt,
            "cache_read_tokens": self.used.cache_read,
            "cache_write_tokens": self.used.cache_write,
            "output_tokens": self.used.output,
            "estimated": self.estimated,
        }


async def write_charge(store: Storage, charge: Charge) -> None:
    """Add ``charge`` to its owner's use on its day; raises when the write failed."""
    await store.operator_models.record_operator_request(
        connection_id=charge.connection_id,
        user_id=charge.user_id,
        model=charge.model,
        cost_microusd=charge.cost_microusd,
        input_tokens=charge.used.prompt,
        cache_read_tokens=charge.used.cache_read,
        cache_write_tokens=charge.used.cache_write,
        output_tokens=charge.used.output,
        estimated=charge.estimated,
        day=charge.day,
    )


def report(event: str, charge: Charge, *, error: bool = False) -> None:
    """One structured line about a charge."""
    log = logger.error if error else logger.info
    log(event, extra={"event": event, **charge.facts()})

"""One request the model relay lets on, and the record of what it used."""

from __future__ import annotations

import asyncio
from dataclasses import dataclass
from datetime import UTC, datetime
from typing import TYPE_CHECKING, Any

from cloud_agent.application.models.operator_model_charges import Charge, report, write_charge
from cloud_agent.domain.model_usage import TokenUsage
from cloud_agent.domain.operator_models import ChargeOutcomeUnknown, request_cost
from cloud_agent.logging_utils import get_logger

if TYPE_CHECKING:
    from cloud_agent.domain.operator_models import ModelPrices, RelayRoute
    from cloud_agent.relays.limits import RelaySlot
    from cloud_agent.relays.model.charges import PendingCharges
    from cloud_agent.relays.placeholder import Residency
    from cloud_agent.storage.assembly import Storage

logger = get_logger("cloud_agent.model_relay")

#: Charge writes still running after their request was cancelled, held so the loop does not drop
#: them, each with what it writes.
settling: dict[asyncio.Task[None], Charge] = {}


@dataclass
class Admitted:
    """One request this relay will forward, and whose use it is recorded as."""

    store: Storage
    pending: PendingCharges
    caller: dict[str, Any]
    #: The residency its placeholder names, and when ``caller`` was asked for it.
    residency: Residency | None = None
    resolved_at: float = 0.0
    #: ``None`` until the caller's connection is known.
    route: RelayRoute | None = None
    #: The query forwarded with the path, as the relay wrote it.
    query: str = ""
    model: str | None = None
    prices: ModelPrices | None = None
    #: The request's text as input tokens: recorded when the answer names none.
    estimated_tokens: int = 0
    charged: bool = False
    #: Whether the provider was handed the request, and so may have served it.
    sent: bool = False
    slot: RelaySlot | None = None

    def release(self) -> None:
        """Give back the request's place in the relay's limits. Idempotent."""
        if self.slot is not None:
            self.slot.release()

    @property
    def connection(self) -> dict[str, Any]:
        """The connection the turn runs on."""
        connection: dict[str, Any] = self.caller["connection"]
        return connection

    @property
    def owned(self) -> bool:
        """Whether that connection is the turn owner's own, not one the deployment provides."""
        return bool(self.caller.get("owned"))

    @property
    def recorded(self) -> bool:
        """Whether what the request uses is recorded: an inference call on a provided connection."""
        return (
            self.model is not None
            and not self.owned
            and self.route is not None
            and self.route.inference
        )

    async def charge(self, used: TokenUsage, *, estimated: bool) -> None:
        """Add what the request used, and what that cost, to its owner's use today, once.

        Never for a request that is not inference, or on the owner's own connection. A write
        that failed is kept and written later; one whose outcome is unknown is reported, not
        written twice.
        """
        if self.charged or not self.recorded:
            return
        assert self.model is not None
        self.charged = True
        charge = Charge(
            connection_id=str(self.connection["id"]),
            user_id=str(self.caller["user_id"]),
            model=self.model,
            day=datetime.now(UTC).date(),
            cost_microusd=0 if self.prices is None else request_cost(self.prices, used),
            used=used,
            estimated=estimated,
            job_id=self.caller.get("job_id"),
        )
        write = asyncio.get_running_loop().create_task(write_charge(self.store, charge))
        try:
            # Shielded: a request cancelled while its charge is written leaves the write to
            # finish.
            await asyncio.shield(write)
        except ChargeOutcomeUnknown:
            report("agent_model_relay_charge_unknown", charge, error=True)
            return
        except asyncio.CancelledError:
            settling[write] = charge
            write.add_done_callback(lambda done: self._settle(charge, done))
            raise
        except Exception:
            # The answer was relayed, so its record is written later rather than failing the
            # turn.
            logger.warning(
                "agent_model_relay_charge_retry",
                extra={"event": "agent_model_relay_charge_retry", **charge.facts()},
                exc_info=True,
            )
            self.pending.keep(self.store, charge)
            return
        report("agent_model_relay_charged", charge)

    def _settle(self, charge: Charge, write: asyncio.Task[None]) -> None:
        """Say how a charge ended whose request was cancelled while it was written."""
        if settling.pop(write, None) is None:
            return
        failure = None if write.cancelled() else write.exception()
        if write.cancelled() or isinstance(failure, ChargeOutcomeUnknown):
            report("agent_model_relay_charge_unknown", charge, error=True)
        elif failure is not None:
            logger.warning(
                "agent_model_relay_charge_retry",
                extra={"event": "agent_model_relay_charge_retry", **charge.facts()},
            )
            self.pending.keep(self.store, charge)
        else:
            report("agent_model_relay_charged", charge)

    async def charge_estimate(self) -> None:
        """Record a request whose answer was never read: its input, by estimate."""
        await self.charge(TokenUsage(prompt=self.estimated_tokens), estimated=True)

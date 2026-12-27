"""Models the deployment provides: what an owner is offered, and closing what a change left behind.

See "Provided models" in ``docs/developer/operations.md``.
"""

from __future__ import annotations

import asyncio
import secrets
from typing import TYPE_CHECKING, Any, Protocol

from cloud_agent.application.model_connection_status import model_efforts, usable_runtimes
from cloud_agent.application.residency import end_stale_residencies
from cloud_agent.domain.operator_models import first_usable_model, model_notes, shown_prices
from cloud_agent.logging_utils import get_logger

if TYPE_CHECKING:
    from cloud_agent.ports import HostPoolRepository, OperatorModelRepository, ResidencyRepository

logger = get_logger(__name__)


class OperatorModelStorage(Protocol):
    """What reading and invalidating a provided connection reaches for."""

    operator_models: OperatorModelRepository
    residency: ResidencyRepository
    host_pool: HostPoolRepository


def new_operator_connection_id() -> str:
    """A fresh id for a provided connection."""
    return f"oconn_{secrets.token_hex(16)}"


def _of(models: list[str], facts: dict[str, Any]) -> dict[str, Any]:
    """``facts``' entries for ``models`` alone, in their order."""
    return {model: facts[model] for model in models if model in facts}


async def provided_sources(operator_models: OperatorModelRepository) -> list[dict[str, Any]]:
    """Every provided connection as an owner's composer offers it, oldest first.

    One with no model an agent can use is left out.
    """
    sources: list[dict[str, Any]] = []
    rows = await operator_models.enabled_operator_connections()
    if not rows:
        return sources
    ids = [row["id"] for row in rows]
    prices, context_lengths = await asyncio.gather(
        operator_models.operator_prices(connection_ids=ids),
        operator_models.operator_context_lengths(connection_ids=ids),
    )
    for row in rows:
        runtimes = usable_runtimes(row)
        models = [model for model in row["models"] if runtimes.get(model)]
        if not models:
            continue
        listed_prices = prices.get(row["id"], {})
        sources.append(
            {
                "id": row["id"],
                "name": row["name"],
                "models": models,
                "enabled": True,
                "model_runtimes": {model: runtimes[model] for model in models},
                "model_efforts": model_efforts({**row, "models": models}),
                "model_prices": {
                    model: shown
                    for model in models
                    if (shown := shown_prices(listed_prices.get(model))) is not None
                },
                "model_context_lengths": _of(models, context_lengths.get(row["id"], {})),
                "model_notes": model_notes(row.get("model_notes"), models),
            }
        )
    return sources


def without_own_models(
    sources: list[dict[str, Any]], own: list[dict[str, Any]]
) -> list[dict[str, Any]]:
    """``sources`` less every model one of the owner's enabled connections offers.

    A model id is listed once in a composer, and the owner chose their own key for it.
    """
    mine = {
        model
        for row in own
        if row.get("enabled")
        for model, runtimes in usable_runtimes(row).items()
        if runtimes
    }
    kept: list[dict[str, Any]] = []
    for source in sources:
        models = [model for model in source["models"] if model not in mine]
        if not models:
            continue
        if len(models) == len(source["models"]):
            kept.append(source)
            continue
        kept.append(
            {
                **source,
                "models": models,
                "model_runtimes": {model: source["model_runtimes"][model] for model in models},
                "model_efforts": _of(models, source["model_efforts"]),
                "model_prices": _of(models, source["model_prices"]),
                "model_context_lengths": _of(models, source["model_context_lengths"]),
                "model_notes": model_notes(source.get("model_notes"), models),
            }
        )
    return kept


def provided_default(sources: list[dict[str, Any]]) -> tuple[str, str] | None:
    """``(model, connection_id)`` an owner with no history starts on, when there is one."""
    for source in sources:
        model = first_usable_model(source["models"], source["model_runtimes"])
        if model is not None:
            return model, str(source["id"])
    return None


async def invalidate_operator_connection(store: OperatorModelStorage, *, connection_id: str) -> int:
    """End every member process still running on an older state of a provided connection.

    A turn running on it is stopped first; returns how many processes that is in all.

    Called after the change committed: a residency bound since was bound at the new
    revision or refused. A rotated key closes nothing, since no process holds it.
    """
    ended = await end_stale_residencies(store, connection_id=connection_id)
    if ended.released or ended.stopping:
        logger.info(
            "agent_operator_model_connection_residencies_released",
            extra={
                "event": "agent_operator_model_connection_residencies_released",
                "connection_id": connection_id,
                "count": len(ended.released),
                "stopping": len(ended.stopping),
            },
        )
    return len(ended.released) + len(ended.stopping)

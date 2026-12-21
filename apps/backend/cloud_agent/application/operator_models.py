"""Models the deployment provides: what an owner is offered, and closing what a change left behind.

An administrator configures a *provided* connection: a provider's Base URL and
the deployment's own key, and it lists what the provider lists for that key.
Every admitted owner may run turns on it with no setup; the provider's own
budget on the key is what limits them. Turns
resolve it through :mod:`cloud_agent.application.model_connections`, like an
owner's own connection; the model relay (:mod:`cloud_agent.api.model_relay`)
is what holds the key. This module is the rest: what the composer is told, and
what happens to running processes when the connection changes.

See "Provided models" in ``docs/developer/operations.md``.
"""

from __future__ import annotations

import asyncio
import secrets
from typing import TYPE_CHECKING, Any, Protocol

from cloud_agent.application.model_connection_status import model_efforts, usable_runtimes
from cloud_agent.application.residency import close_released_residencies
from cloud_agent.domain.operator_models import first_usable_model, model_notes
from cloud_agent.logging_utils import get_logger

if TYPE_CHECKING:
    from cloud_agent.ports import HostPoolRepository, OperatorModelRepository

logger = get_logger(__name__)


class OperatorModelStorage(Protocol):
    """What reading and invalidating a provided connection reaches for."""

    operator_models: OperatorModelRepository
    host_pool: HostPoolRepository


def new_operator_connection_id() -> str:
    """A fresh id for a provided connection."""
    return f"oconn_{secrets.token_hex(16)}"


def _of(models: list[str], facts: dict[str, Any]) -> dict[str, Any]:
    """``facts``' entries for ``models`` alone, in their order."""
    return {model: facts[model] for model in models if model in facts}


async def provided_sources(operator_models: OperatorModelRepository) -> list[dict[str, Any]]:
    """Every provided connection as an owner's composer offers it, oldest first.

    Each enabled connection with the models an agent can use, in the order
    its provider lists them, the input and output prices and the context size
    that listing gives each, and the administrator's note on each that has
    one; a connection with no such model is not listed. Every admitted owner
    is offered the same.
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
                    model: {
                        "input_price": listed_prices[model].input,
                        "output_price": listed_prices[model].output,
                    }
                    for model in models
                    if model in listed_prices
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

    A model id is listed once in an owner's composer. Where the owner's own
    connection and a provided one both offer it, the owner chose their own key
    for it, so theirs is the one listed; the provided copy is not offered to
    them, and a source left with no model is not listed. Other owners still
    see it.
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
    """``(model, connection_id)`` an owner with no history starts on, when there is one.

    The oldest provided connection's first model an agent can use.
    """
    for source in sources:
        model = first_usable_model(source["models"], source["model_runtimes"])
        if model is not None:
            return model, str(source["id"])
    return None


async def invalidate_operator_connection(store: OperatorModelStorage, *, connection_id: str) -> int:
    """Close every member process still running on an older state of a provided connection.

    Called after the change committed, as for an owner's connection: a
    residency bound before it is found here, and one bound after was bound at
    the new revision or refused. Only a new Base URL, disabling and deleting
    leave anything to close; a rotated key does not, since no process holds
    the key.
    """
    released = await store.operator_models.release_stale_operator_residencies(
        connection_id=connection_id
    )
    if released:
        logger.info(
            "agent_operator_model_connection_residencies_released",
            extra={
                "event": "agent_operator_model_connection_residencies_released",
                "connection_id": connection_id,
                "count": len(released),
            },
        )
        await close_released_residencies(store.host_pool, released)
    return len(released)


__all__ = [
    "OperatorModelStorage",
    "invalidate_operator_connection",
    "new_operator_connection_id",
    "provided_default",
    "provided_sources",
    "without_own_models",
]

"""Turns on an owner's own vendor subscription: what is offered, and the one predicate.

A subscription is a source a turn names in ``model_connection_id``
(``sub_<runtime>``) and is no connection: no row, no key, nothing verified.
Whether it may run is the administrator's switch for its agent
(``domain.subscriptions``), asked by the same paths that ask of a connection
-- admission, follow-ups, waiting messages, goal rounds, claims, residencies
and Fork -- through :func:`require_subscription`. Whether the owner is signed
in, and which models their plan offers, is known only to their member's CLI:
the host asks the first before the CLI starts, and reports the second once it
has (``cloud_agent_shared.subscription_models``).
"""

from __future__ import annotations

from typing import TYPE_CHECKING

from cloud_agent.domain.model_connections import ModelConnectionUnusable
from cloud_agent.domain.model_efforts import EFFORT_SUPPORTED, SOURCE_SUBSCRIPTION_VENDOR
from cloud_agent.domain.subscriptions import (
    SUBSCRIPTION_SETTINGS,
    SubscriptionOffer,
    configured_subscription,
    subscription_efforts,
)
from cloud_agent.settings import get_setting
from cloud_agent_shared.model_connections import MODEL_ID, ModelConnectionAccess, ProtocolPlan
from cloud_agent_shared.subscriptions import (
    SUBSCRIPTION_REVISION,
    SUBSCRIPTION_VENDORS,
    subscription_runtime,
)

if TYPE_CHECKING:
    from collections.abc import Mapping


def _values() -> dict[str, object]:
    return {setting.key: get_setting(setting.key) for setting in SUBSCRIPTION_SETTINGS}


def subscription_offers() -> list[SubscriptionOffer]:
    """Every agent this deployment offers on owners' own subscriptions, in runtime order."""
    values = _values()
    offers = (configured_subscription(values, runtime) for runtime in sorted(SUBSCRIPTION_VENDORS))
    return [offer for offer in offers if offer is not None]


def subscription_offer(runtime: str) -> SubscriptionOffer | None:
    """``runtime``'s offer, or ``None`` while the deployment does not make one."""
    return configured_subscription(_values(), runtime)


def require_subscription(
    source_id: str, *, runtime: str, model: str, reasoning_effort: str | None = None
) -> ProtocolPlan:
    """The plan a turn on a subscription runs with, or the owner-facing refusal.

    A subscription runs only its own agent, only while the deployment offers
    it, and any model id: which models the owner's plan offers is the
    vendor's answer, in the turn, as the CLI that listed them for the
    composer would give it. It runs at Auto, where the CLI on its
    vendor's sign-in chooses its own level, unless the vendor documents levels
    for the model that the agent sets apart from it (``subscription_efforts``):
    then also at one of those. Nothing here knows any other level the owner's
    plan allows. The plan is always direct, in the agent's own protocol.
    """
    subscribed = subscription_runtime(source_id)
    if subscribed is None:
        raise ModelConnectionUnusable("not_found")
    if subscribed != runtime:
        raise ModelConnectionUnusable("subscription_agent_mismatch")
    offer = subscription_offer(runtime)
    if offer is None:
        raise ModelConnectionUnusable("subscription_unavailable")
    if not MODEL_ID.fullmatch(model):
        raise ModelConnectionUnusable("subscription_model_unavailable")
    if reasoning_effort is not None:
        levels = subscription_efforts(runtime, model)
        if not levels:
            raise ModelConnectionUnusable("subscription_effort_auto")
        if reasoning_effort not in levels:
            raise ModelConnectionUnusable("effort_level_unsupported", offered=list(levels))
    # The vendor's own API, which the CLI calls with its own sign-in. An agent
    # on a subscription may have no model connection protocol at all (Grok
    # Build runs on nothing else), so the plan never asks for one.
    protocol = SUBSCRIPTION_VENDORS[runtime].protocol
    return ProtocolPlan(protocol, protocol)


def subscription_access(source_id: str, plan: ProtocolPlan) -> ModelConnectionAccess:
    """What a claim and a residency hand a host for a turn on a subscription: no secret."""
    runtime = subscription_runtime(source_id)
    assert runtime is not None
    return ModelConnectionAccess(
        connection_id=source_id,
        revision=SUBSCRIPTION_REVISION,
        base_url=SUBSCRIPTION_VENDORS[runtime].origin,
        protocol=plan.upstream_protocol,
        client_protocol="",
        api_key="",
        local_token="",
        relayed=False,
        subscription=True,
    )


def subscription_sources(listed: Mapping[str, tuple[str, ...]]) -> list[dict[str, object]]:
    """The offers as the composer and the default-model rule read sources, for one owner.

    The shape of a provided source: ``id``, ``name``, ``models`` and, for each
    model, the one agent that runs it. The models are those the owner's CLI
    ``listed`` for each agent, by runtime, else its vendor's defaults.
    Reasoning levels only for a model whose vendor documents them
    (``subscription_efforts``); any other runs at Auto only, and is left out
    of ``model_efforts``.
    """
    sources: list[dict[str, object]] = []
    for offer in subscription_offers():
        models = offer.models(listed)
        sources.append(
            {
                "id": offer.source_id,
                "name": offer.account,
                "agent": offer.agent,
                "enabled": True,
                "models": list(models),
                "model_runtimes": {model: [offer.runtime] for model in models},
                "model_efforts": _model_efforts(offer, models),
            }
        )
    return sources


def _model_efforts(
    offer: SubscriptionOffer, models: tuple[str, ...]
) -> dict[str, dict[str, dict[str, object]]]:
    """Per model, the levels its agent may run it at on the owner's sign-in."""
    efforts: dict[str, dict[str, dict[str, object]]] = {}
    for model in models:
        levels = subscription_efforts(offer.runtime, model)
        if levels:
            efforts[model] = {
                offer.runtime: {
                    "status": EFFORT_SUPPORTED,
                    "levels": list(levels),
                    "source": SOURCE_SUBSCRIPTION_VENDOR,
                }
            }
    return efforts


__all__ = [
    "require_subscription",
    "subscription_access",
    "subscription_offer",
    "subscription_offers",
    "subscription_sources",
]

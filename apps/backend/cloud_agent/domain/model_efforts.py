"""Which reasoning levels a model on an owner's connection takes, from its provider's word.

Only a provider's own declaration counts, in a format documented for the API it describes: the
Anthropic Models API's ``capabilities.effort`` (Messages), OpenRouter's
``reasoning.supported_efforts`` (both OpenAI APIs) and DeepSeek's ``effort.supported_levels`` (Chat
Completions only). Anything else is ``unknown``, which offers only Auto: a level is never inferred
from a model's name or from an accepted request, since a provider may accept a parameter and ignore
it.

A runtime is offered the declared levels its pinned CLI can send
(``cloud_agent_shared.runtime_catalog``) on its plan's upstream API. Nothing is renamed or rounded.
"""

from __future__ import annotations

from dataclasses import asdict, dataclass, field
from typing import TYPE_CHECKING, Any

from cloud_agent.domain.operator_models import entry_context_length
from cloud_agent_shared.model_connections import (
    ANTHROPIC_MESSAGES,
    CHAT_COMPLETIONS,
    PROTOCOLS,
    RESPONSES,
)
from cloud_agent_shared.runtime_catalog import runtime_reasoning_efforts

if TYPE_CHECKING:
    from collections.abc import Callable

    from cloud_agent_shared.model_connections import ProtocolPlan

#: The provider declared these levels; that the model takes none; or nothing that settles it.
EFFORT_SUPPORTED = "supported"
EFFORT_UNSUPPORTED = "unsupported"
EFFORT_UNKNOWN = "unknown"

#: Why a fact is ``unknown`` (or why a declared model offers an agent nothing).
REASON_NOT_READ = "not_read"
REASON_LISTING_UNAVAILABLE = "listing_unavailable"
REASON_NOT_LISTED = "not_listed"
REASON_NOT_DECLARED = "not_declared"
REASON_AGENT_CANNOT_EXPRESS = "agent_cannot_express"
REASON_CONFLICTING = "conflicting_declarations"


_ANTHROPIC_LEVELS = ("low", "medium", "high", "xhigh", "max")
#: What OpenRouter's ``supported_efforts: null`` stands for.
_ALL_LISTING_LEVELS = ("none", "minimal", "low", "medium", "high", "xhigh", "max")
#: Which listing describes which API.
ANTHROPIC_LISTING_PROTOCOLS = (ANTHROPIC_MESSAGES,)
OPENAI_LISTING_PROTOCOLS = (CHAT_COMPLETIONS, RESPONSES)
#: A level is a short lower-case word; anything else in a listing is ignored.
_MAX_LEVEL_CHARS = 16


def _level(value: object) -> str | None:
    if isinstance(value, str) and 0 < len(value) <= _MAX_LEVEL_CHARS and value.isascii():
        word = value.strip().lower()
        if word.isalpha():
            return word
    return None


def _levels(declared: list[Any]) -> list[str]:
    """The readable levels of a declared list, each once, in its order."""
    return list(dict.fromkeys(level for value in declared if (level := _level(value)) is not None))


def fact(status: str, *, levels: list[str] | None = None, reason: str = "") -> dict[str, Any]:
    """One stored fact: ``{status, levels, reason}``."""
    return {"status": status, "levels": levels or [], "reason": reason}


def unknown(reason: str) -> dict[str, Any]:
    """A fact that settles nothing, with why."""
    return fact(EFFORT_UNKNOWN, reason=reason)


def _entries(listing: object) -> dict[str, dict[str, Any]]:
    """A listing's ``data`` entries by model id; empty when it has none."""
    data = listing.get("data") if isinstance(listing, dict) else None
    if not isinstance(data, list):
        return {}
    entries: dict[str, dict[str, Any]] = {}
    for entry in data:
        model = entry.get("id") if isinstance(entry, dict) else None
        if isinstance(model, str) and model not in entries:
            entries[model] = entry
    return entries


def anthropic_effort(entry: dict[str, Any]) -> dict[str, Any]:
    """What one Anthropic Models API entry declares about ``output_config.effort``."""
    capabilities = entry.get("capabilities")
    effort = capabilities.get("effort") if isinstance(capabilities, dict) else None
    if not isinstance(effort, dict) or not isinstance(effort.get("supported"), bool):
        return unknown(REASON_NOT_DECLARED)
    if not effort["supported"]:
        return fact(EFFORT_UNSUPPORTED)
    levels = [
        level
        for level in _ANTHROPIC_LEVELS
        if isinstance(effort.get(level), dict) and effort[level].get("supported") is True
    ]
    return fact(EFFORT_SUPPORTED, levels=levels) if levels else unknown(REASON_NOT_DECLARED)


def listing_effort(entry: dict[str, Any]) -> dict[str, Any]:
    """What one OpenAI-style ``/models`` entry's ``reasoning`` object declares.

    An object without ``supported_efforts`` exposes no effort selection; ``mandatory``
    means ``none`` must not be sent.
    """
    reasoning = entry.get("reasoning")
    if not isinstance(reasoning, dict):
        return unknown(REASON_NOT_DECLARED)
    declared = reasoning.get("supported_efforts", [])
    if declared is None:
        declared = list(_ALL_LISTING_LEVELS)
    if not isinstance(declared, list):
        return unknown(REASON_NOT_DECLARED)
    levels = _levels(declared)
    if reasoning.get("mandatory") is True and "none" in levels:
        levels.remove("none")
    return fact(EFFORT_SUPPORTED, levels=levels) if levels else fact(EFFORT_UNSUPPORTED)


def effort_levels(entry: dict[str, Any]) -> dict[str, Any]:
    """What one OpenAI-style ``/models`` entry's ``effort`` object declares.

    The shape leaves ``none`` out by definition, so its absence says nothing.
    """
    effort = entry.get("effort")
    declared = effort.get("supported_levels") if isinstance(effort, dict) else None
    if not isinstance(declared, list):
        return unknown(REASON_NOT_DECLARED)
    if not declared:
        return fact(EFFORT_UNSUPPORTED)
    levels = _levels(declared)
    return fact(EFFORT_SUPPORTED, levels=levels) if levels else unknown(REASON_NOT_DECLARED)


def _chat_effort(entry: dict[str, Any]) -> dict[str, Any]:
    """Chat Completions' fact from both OpenAI-style shapes one entry may carry."""
    reasoning = listing_effort(entry)
    levels = effort_levels(entry)
    if levels["status"] == EFFORT_UNKNOWN:
        return reasoning
    if reasoning["status"] == EFFORT_UNKNOWN:
        return levels
    if reasoning["status"] == levels["status"] and set(reasoning["levels"]) == set(
        levels["levels"]
    ):
        return reasoning
    return unknown(REASON_CONFLICTING)


@dataclass(frozen=True)
class ListingRead:
    """One listing's outcome: its parsed body, or the category it failed with."""

    body: object = None
    failure: str = ""
    #: The HTTP status it failed on, 200 for an answer it could not use; ``None`` when read or
    #: unanswered.
    status: int | None = None


def _from_listing(
    read: ListingRead, model: str, declared: Callable[[dict[str, Any]], dict[str, Any]]
) -> dict[str, Any]:
    if read.failure or read.body is None:
        return unknown(REASON_LISTING_UNAVAILABLE)
    entry = _entries(read.body).get(model)
    return unknown(REASON_NOT_LISTED) if entry is None else declared(entry)


def effort_facts(
    models: list[str], *, anthropic: ListingRead, openai: ListingRead
) -> dict[str, dict[str, dict[str, Any]]]:
    """Every model's facts, per API, from the two listings' outcomes."""
    return {
        model: {
            ANTHROPIC_MESSAGES: _from_listing(anthropic, model, anthropic_effort),
            CHAT_COMPLETIONS: _from_listing(openai, model, _chat_effort),
            RESPONSES: _from_listing(openai, model, listing_effort),
        }
        for model in models
    }


def context_lengths(models: list[str], openai: ListingRead) -> dict[str, int | None]:
    """The context size the OpenAI-style listing gives each model; empty when it was not read."""
    if openai.failure or openai.body is None:
        return {}
    entries = _entries(openai.body)
    return {model: entry_context_length(entries.get(model, {})) for model in models}


def stored_fact(entry: dict[str, Any] | None, protocol: str) -> dict[str, Any]:
    """The stored fact for ``protocol`` in one model's check entry; malformed is ``unknown``."""
    stored = ((entry or {}).get("efforts") or {}).get(protocol)
    if not isinstance(stored, dict) or stored.get("status") not in (
        EFFORT_SUPPORTED,
        EFFORT_UNSUPPORTED,
        EFFORT_UNKNOWN,
    ):
        return unknown(REASON_NOT_READ)
    if stored["status"] != EFFORT_SUPPORTED:
        return fact(stored["status"], reason=str(stored.get("reason") or ""))
    declared = stored.get("levels")
    levels = _levels(declared) if isinstance(declared, list) else []
    return fact(EFFORT_SUPPORTED, levels=levels) if levels else unknown(REASON_NOT_DECLARED)


@dataclass(frozen=True)
class EffortOffer:
    """What a composer offers for one (connection, model, runtime), and why."""

    status: str
    #: Selectable levels besides Auto, weakest first; empty unless ``status`` is ``supported``.
    levels: list[str] = field(default_factory=list)
    reason: str = ""

    def as_dict(self) -> dict[str, Any]:
        """The ``/config`` form."""
        return asdict(self)


def effort_offer(entry: dict[str, Any] | None, *, runtime: str, plan: ProtocolPlan) -> EffortOffer:
    """The levels ``runtime`` may run a model at on ``plan``, from that model's check entry."""
    declared = stored_fact(entry, plan.upstream_protocol)
    if declared["status"] != EFFORT_SUPPORTED:
        return EffortOffer(declared["status"], reason=declared["reason"])
    vocabulary = runtime_reasoning_efforts().get(runtime, [])
    levels = [level for level in vocabulary if level in declared["levels"]]
    if not levels:
        return EffortOffer(EFFORT_UNSUPPORTED, reason=REASON_AGENT_CANNOT_EXPRESS)
    return EffortOffer(EFFORT_SUPPORTED, levels=levels)


def facts_view(entry: dict[str, Any] | None) -> dict[str, dict[str, Any]]:
    """Every API's stored fact for one model, for its owner's settings page."""
    return {protocol: stored_fact(entry, protocol) for protocol in PROTOCOLS}

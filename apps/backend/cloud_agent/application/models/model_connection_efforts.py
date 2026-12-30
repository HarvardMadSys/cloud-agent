"""Reading which reasoning levels and context size an owner's provider lists for their models.

Two model listings at the connection's endpoint, under the rules of every other call to
it (``model_connection_check``): the OpenAI-style ``/models`` and the Anthropic Models
API. A listing that fails reads as ``unknown``, never "unsupported", and never fails a
save. How the answers are read is ``domain.model_efforts``.
"""

from __future__ import annotations

import asyncio
import json
from dataclasses import dataclass
from datetime import UTC, datetime
from typing import TYPE_CHECKING, Any

from cloud_agent.application.models.model_connection_anthropic import anthropic_headers, models_url
from cloud_agent.application.models.model_connection_check import (
    CheckStop,
    guard_base_url,
    patient_get,
)
from cloud_agent.domain.model_connections import CONTEXT_LENGTH
from cloud_agent.domain.model_efforts import (
    ANTHROPIC_LISTING_PROTOCOLS,
    EFFORT_UNKNOWN,
    OPENAI_LISTING_PROTOCOLS,
    REASON_LISTING_UNAVAILABLE,
    ListingRead,
    context_lengths,
    effort_facts,
)

if TYPE_CHECKING:
    from collections.abc import Awaitable, Callable, Iterable

    import httpx

#: The Anthropic Models API pages at 20 by default and allows up to 1000.
ANTHROPIC_LISTING_QUERY = "?limit=1000"
#: The longest one read waits for both listings together.
READ_TIMEOUT_S = 70.0
#: The failures reading a listing again would meet again. Not ``invalid_response``: some
#: gateways answer a passing error of their own with a 200.
_LASTING_FAILURES = frozenset(
    {
        "blocked_address",
        "redirected",
        "auth",
        "endpoint_missing",
        "request_rejected",
        "too_large",
    }
)


@dataclass(frozen=True)
class EffortRead:
    """One read of both listings: each model's facts, and how each listing failed.

    ``facts`` is what each model's check entry stores. It names a context size, ``None`` for one
    not given, only when the listing that gives it was read. A ``*_failure`` is the category its
    listing failed with, empty when it was read.
    """

    facts: dict[str, dict[str, Any]]
    openai_failure: str = ""
    anthropic_failure: str = ""
    openai_status: int | None = None
    anthropic_status: int | None = None

    def key_refused(self, stored: dict[str, dict[str, Any]]) -> bool:
        """Whether the provider refused the key, so a retry with it cannot help.

        Both listings refusing it says so, and so does a 401 from one that answered it here
        before: an endpoint refuses the other API's authentication whatever the key, and a
        lone 403 may come from a firewall or a region block.
        """
        if "" in (self.openai_failure, self.anthropic_failure):
            return False
        if self.openai_failure == self.anthropic_failure == "auth":
            return True
        return (self.openai_status == 401 and _answered(stored, OPENAI_LISTING_PROTOCOLS)) or (
            self.anthropic_status == 401 and _answered(stored, ANTHROPIC_LISTING_PROTOCOLS)
        )

    def rate_limited(self) -> bool:
        """Whether a listing was still refused for its rate limit when the read gave up."""
        return "rate_limited" in (self.openai_failure, self.anthropic_failure)

    def lasting(self) -> bool:
        """Whether reading again with this key at this Base URL fails the same way."""
        return {self.openai_failure, self.anthropic_failure} <= _LASTING_FAILURES


async def _listing(
    url: str, headers: dict[str, str], transport: httpx.AsyncBaseTransport | None, deadline: float
) -> ListingRead:
    """One listing's outcome, read by ``deadline`` (the event loop's clock) at the latest."""
    try:
        async with asyncio.timeout_at(deadline):
            body = await patient_get(client_transport=transport, url=url, headers=headers)
    except CheckStop as stop:
        return ListingRead(failure=stop.category, status=stop.http_status)
    except TimeoutError:
        return ListingRead(failure="unreachable")
    try:
        listing = json.loads(body)
    except (ValueError, UnicodeDecodeError, RecursionError):
        listing = None
    if not isinstance(listing, dict) or not isinstance(listing.get("data"), list):
        # Says nothing about any model: unread, not "not listed".
        return ListingRead(failure="invalid_response", status=200)
    return ListingRead(body=listing)


async def read_effort_facts(
    *,
    base_url: str,
    api_key: str,
    models: list[str],
    resolve: Callable[[str, int], Awaitable[Iterable[str]]] | None = None,
    transport: httpx.AsyncBaseTransport | None = None,
) -> EffortRead:
    """Each of ``models``' effort facts at this endpoint, and how each listing failed.

    Never raises for the provider's behaviour.
    """
    # Each listing meets the one deadline on its own, so a slow one does not void the other.
    deadline = asyncio.get_running_loop().time() + READ_TIMEOUT_S
    try:
        async with asyncio.timeout_at(deadline):
            await guard_base_url(base_url, resolve=resolve)
    except CheckStop as stop:
        openai = anthropic = ListingRead(failure=stop.category)
    except TimeoutError:
        openai = anthropic = ListingRead(failure="unreachable")
    else:
        openai, anthropic = await asyncio.gather(
            _listing(
                base_url + "/models", {"authorization": f"Bearer {api_key}"}, transport, deadline
            ),
            _listing(
                models_url(base_url) + ANTHROPIC_LISTING_QUERY,
                anthropic_headers(api_key),
                transport,
                deadline,
            ),
        )
    checked_at = datetime.now(UTC).isoformat()
    facts = effort_facts(models, anthropic=anthropic, openai=openai)
    sizes = context_lengths(models, openai)
    return EffortRead(
        facts={
            model: {
                "efforts": facts[model],
                "efforts_checked_at": checked_at,
                **({CONTEXT_LENGTH: sizes[model]} if model in sizes else {}),
            }
            for model in models
        },
        openai_failure=openai.failure,
        anthropic_failure=anthropic.failure,
        openai_status=openai.status,
        anthropic_status=anthropic.status,
    )


def with_efforts(
    checks: dict[str, dict[str, Any]], efforts: dict[str, dict[str, Any]]
) -> dict[str, dict[str, Any]]:
    """``checks`` with each model's effort facts and context size replaced by ``efforts``'."""
    return {model: {**entry, **efforts.get(model, {})} for model, entry in checks.items()}


def with_kept_efforts(
    checks: dict[str, dict[str, Any]], stored: dict[str, dict[str, Any]]
) -> dict[str, dict[str, Any]]:
    """``checks``, with the ``stored`` fact and size from each listing that failed this time.

    Also for facts read with another key, as long as the Base URL is the same: the provider
    lists a model's levels and size there, not for the key.
    """
    result: dict[str, dict[str, Any]] = {}
    for model, entry in checks.items():
        previous = stored.get(model, {})
        before = previous.get("efforts")
        kept: dict[str, Any] = before if isinstance(before, dict) else {}
        efforts = {
            protocol: kept[protocol]
            if _unread(fact) and isinstance(kept.get(protocol), dict)
            else fact
            for protocol, fact in entry.get("efforts", {}).items()
        }
        size = {CONTEXT_LENGTH: previous[CONTEXT_LENGTH]} if CONTEXT_LENGTH in previous else {}
        result[model] = {**size, **entry, "efforts": efforts}
    return result


def _unread(fact: dict[str, Any]) -> bool:
    """Whether ``fact`` says only that its listing could not be read."""
    return fact.get("status") == EFFORT_UNKNOWN and fact.get("reason") == REASON_LISTING_UNAVAILABLE


def _answered(stored: dict[str, dict[str, Any]], protocols: Iterable[str]) -> bool:
    """Whether the listing describing ``protocols`` gave one of ``stored``'s facts."""
    for entry in stored.values():
        efforts = entry.get("efforts")
        if not isinstance(efforts, dict):
            continue
        for protocol in protocols:
            fact = efforts.get(protocol)
            if isinstance(fact, dict) and not _unread(fact):
                return True
    return False


@dataclass(frozen=True)
class RefreshedEfforts:
    """What a refresh writes, and whether it kept what a listing said at an earlier read."""

    #: Every model's check entry, with what the refresh read.
    checks: dict[str, dict[str, Any]]
    #: A listing that answered this key before could not be read now, so its facts were kept.
    kept_previous: bool = False


def refreshed_efforts(
    checks: dict[str, dict[str, Any]], efforts: dict[str, dict[str, Any]]
) -> RefreshedEfforts | None:
    """``checks`` with what a refresh read, or ``None`` when it could read no listing.

    Each API of a listing the refresh cannot read keeps its stored fact, and the model its
    context size: erasing a declared level would make every turn at it fail its level check until
    a later read.
    """
    merged: dict[str, dict[str, Any]] = {}
    read = kept_previous = False
    for model, entry in checks.items():
        fresh = efforts.get(model)
        if fresh is None:
            merged[model] = entry
            continue
        stored = entry.get("efforts")
        kept: dict[str, Any] = stored if isinstance(stored, dict) else {}
        facts: dict[str, Any] = {}
        for protocol, fact in fresh["efforts"].items():
            previous = kept.get(protocol)
            if _unread(fact) and isinstance(previous, dict):
                facts[protocol] = previous
                kept_previous = kept_previous or not _unread(previous)
            else:
                facts[protocol] = fact
                read = read or not _unread(fact)
        merged[model] = {**entry, **fresh, "efforts": facts}
    return RefreshedEfforts(merged, kept_previous=kept_previous) if read else None

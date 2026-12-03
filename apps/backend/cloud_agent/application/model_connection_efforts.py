"""Reading which reasoning levels an owner's provider declares for their models.

Two model listings at the connection's endpoint, with the owner's key, under
the same rules as every other call the control plane makes to it
(``model_connection_check``): public IPv4 HTTPS only, pinned, no redirect, no
proxy, a bounded read, and nothing the provider sent echoed back:

- ``GET <Base URL>/models`` with the bearer key, the OpenAI-style listing, read
  for each entry's ``reasoning`` object;
- ``GET <Anthropic base>/v1/models?limit=1000`` with ``x-api-key`` and
  ``anthropic-version``, the Anthropic Models API, read for each entry's
  ``capabilities.effort``. A HybridInference gateway answers this request
  with its Anthropic-shaped listing.

At most those two requests per read, whatever the number of models, and no
inference: a listing costs the provider nothing to answer. A save reads them
beside its verification, within its own reservation and deadline; the
owner's "refresh" reads them for a saved connection for one hourly check. A
listing that fails reads as ``unknown``, never "unsupported", and never fails
a save. A refresh reads the endpoint and key its facts came from, so a listing
it cannot read keeps the facts last read from it (``refreshed_efforts``), and
one that can read neither tells a refused key (``EffortRead.key_refused``) and
failures a retry repeats (``EffortRead.lasting``) from one a retry may cure.
How the answers are read is ``domain.model_efforts``.
"""

from __future__ import annotations

import asyncio
import json
from dataclasses import dataclass
from datetime import UTC, datetime
from typing import TYPE_CHECKING, Any

from cloud_agent.application.model_connection_anthropic import anthropic_headers, models_url
from cloud_agent.application.model_connection_check import (
    CheckStop,
    bounded_get,
    guard_base_url,
)
from cloud_agent.domain.model_efforts import (
    ANTHROPIC_LISTING_PROTOCOLS,
    EFFORT_UNKNOWN,
    OPENAI_LISTING_PROTOCOLS,
    REASON_LISTING_UNAVAILABLE,
    ListingRead,
    effort_facts,
)

if TYPE_CHECKING:
    from collections.abc import Awaitable, Callable, Iterable

    import httpx

#: The Anthropic Models API pages at 20 by default and allows up to 1000.
ANTHROPIC_LISTING_QUERY = "?limit=1000"
#: The longest one read waits for both listings together. A listing still
#: answering then is unread; the other one's read stands.
READ_TIMEOUT_S = 70.0
#: The failures that reading a listing again, with the same key at the same
#: Base URL, meets again: an address a read may not use, a redirect, a
#: refusal, no listing there (404), a rejected request, or an answer too
#: large. Not a timeout, a 5xx or a rate limit, which pass, nor a status no
#: category covers (``unexpected_status``) or an answer that is not a model
#: list (``invalid_response``), which may: some gateways answer an error of
#: their own with a 200, a passing one such as "busy" too.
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

    ``facts`` is what each model's check entry stores,
    ``{model: {"efforts": {<protocol>: fact}, "efforts_checked_at": iso}}``.
    A ``*_failure`` is the category its listing failed with (``CheckStop``'s,
    such as ``auth`` or ``upstream_error``), empty when it was read, and a
    ``*_status`` the HTTP status it failed with, if it got one.
    """

    facts: dict[str, dict[str, Any]]
    openai_failure: str = ""
    anthropic_failure: str = ""
    openai_status: int | None = None
    anthropic_status: int | None = None

    def key_refused(self, stored: dict[str, dict[str, Any]]) -> bool:
        """Whether the provider refused the key, so a retry with it cannot help.

        ``stored`` is each model's check entry, read from this endpoint with
        this key. Never when a listing answered the key now. Both listings
        refusing it (401 or 403) says so, and so does a 401 from one that
        answered it here before (``_answered``): a revoked key's listing
        refuses it beside one this endpoint does not serve (404), or beside
        one failing for a while (503). A refusal from a listing that never
        answered says nothing about the key beside another failure: an
        endpoint refuses the other API's authentication whatever the key
        (OpenAI's own Base URL answers the Anthropic-style request, which
        carries no bearer token, with 401). Nor does a 403 from one listing
        alone, which a firewall or a region block answers too.
        """
        if "" in (self.openai_failure, self.anthropic_failure):
            return False
        if self.openai_failure == self.anthropic_failure == "auth":
            return True
        return (self.openai_status == 401 and _answered(stored, OPENAI_LISTING_PROTOCOLS)) or (
            self.anthropic_status == 401 and _answered(stored, ANTHROPIC_LISTING_PROTOCOLS)
        )

    def lasting(self) -> bool:
        """Whether reading again with this key at this Base URL fails the same way.

        Both listings failed, each in a way that does not pass by itself
        (``_LASTING_FAILURES``). One that failed for a while, a timeout, a 5xx
        or a rate limit, may answer the next read whatever the other did.
        """
        return {self.openai_failure, self.anthropic_failure} <= _LASTING_FAILURES


async def _listing(
    url: str, headers: dict[str, str], transport: httpx.AsyncBaseTransport | None, deadline: float
) -> ListingRead:
    """One listing's outcome, read by ``deadline`` (the event loop's clock) at the latest."""
    try:
        async with asyncio.timeout_at(deadline):
            body = await bounded_get(client_transport=transport, url=url, headers=headers)
    except CheckStop as stop:
        return ListingRead(failure=stop.category, status=stop.http_status)
    except TimeoutError:
        return ListingRead(failure="unreachable")
    try:
        listing = json.loads(body)
    except (ValueError, UnicodeDecodeError, RecursionError):
        # Not JSON, or nested deeper than the parser recurses: no model list.
        listing = None
    if not isinstance(listing, dict) or not isinstance(listing.get("data"), list):
        # An error object in a 200, or anything else that is not a model list,
        # says nothing about any model (``discover_listing`` reads it the same
        # way): the APIs it describes are unread, not "not listed".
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

    Never raises for the provider's behaviour: a blocked address, a timeout or
    a refused listing is an ``unknown`` fact with its reason, and its
    listing's failure category.
    """
    # One deadline for the whole read, which each listing meets on its own, so
    # one still answering when it passes does not take the other's read along.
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
    return EffortRead(
        facts={
            model: {"efforts": facts[model], "efforts_checked_at": checked_at} for model in models
        },
        openai_failure=openai.failure,
        anthropic_failure=anthropic.failure,
        openai_status=openai.status,
        anthropic_status=anthropic.status,
    )


def with_efforts(
    checks: dict[str, dict[str, Any]], efforts: dict[str, dict[str, Any]]
) -> dict[str, dict[str, Any]]:
    """``checks`` with each model's effort facts replaced by ``efforts``'."""
    return {model: {**entry, **efforts.get(model, {})} for model, entry in checks.items()}


def _unread(fact: dict[str, Any]) -> bool:
    """Whether ``fact`` says only that its listing could not be read."""
    return fact.get("status") == EFFORT_UNKNOWN and fact.get("reason") == REASON_LISTING_UNAVAILABLE


def _answered(stored: dict[str, dict[str, Any]], protocols: Iterable[str]) -> bool:
    """Whether the listing describing ``protocols`` gave one of ``stored``'s facts.

    A fact other than "could not be read" for one of its APIs, as
    ``refreshed_efforts`` counts one it keeps: that listing answered when
    the fact was read.
    """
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
    #: A listing read before, at this key and Base URL, could not be read
    #: now, so what it said then was kept for its APIs. Not for a listing
    #: that could not be read then either.
    kept_previous: bool = False


def refreshed_efforts(
    checks: dict[str, dict[str, Any]], efforts: dict[str, dict[str, Any]]
) -> RefreshedEfforts | None:
    """``checks`` with what a refresh read, or ``None`` when it could read no listing.

    The facts in ``checks`` were read from this same endpoint with this same
    key, so a listing the refresh cannot read (a timeout, a 503, a refused
    key) says nothing new about them: each API it describes keeps the fact
    stored for it, and one with none stored takes the new ``unknown``.
    Erasing a declared level would make every turn at it, follow-ups, waiting
    messages, goal rounds and claims included, fail its level check until a
    later read. With neither listing read there is nothing to write.

    A kept fact that its listing gave when it was read (not one saying it
    could not be read) means that listing answered this key at this Base URL
    before and does not now, which the owner is told (``kept_previous``).

    ``efforts_checked_at`` becomes this read's time for every model it read,
    one whose facts for an API were kept from an earlier read included: it
    says when the listings were last asked, not how old each fact is.
    Nothing reads it for staleness (the settings page shows no time and
    nothing refreshes by age); anything that did would need a time per API.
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


__all__ = [
    "ANTHROPIC_LISTING_QUERY",
    "READ_TIMEOUT_S",
    "EffortRead",
    "RefreshedEfforts",
    "read_effort_facts",
    "refreshed_efforts",
    "with_efforts",
]

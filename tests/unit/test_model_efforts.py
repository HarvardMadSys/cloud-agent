"""Reasoning levels on an owner's connection come from the provider's own declaration."""

from __future__ import annotations

import asyncio
import json
import time
from pathlib import Path
from typing import Any
from unittest.mock import AsyncMock

import httpx
import pytest

from cloud_agent.application.models import (
    model_connection_check as check,
    model_connection_efforts as efforts_io,
)
from cloud_agent.application.models.model_connection_status import model_efforts, model_status
from cloud_agent.domain.model_connections import (
    ModelConnectionUnusable,
    model_effort_offer,
    require_usable,
)
from cloud_agent.domain.model_efforts import (
    ListingRead,
    anthropic_effort,
    effort_facts,
    effort_levels,
    listing_effort,
    stored_fact,
)
from cloud_agent_shared.model_connections import PROTOCOLS

GATEWAY = Path(__file__).resolve().parents[1] / "fixtures" / "gateway_model_effort_listing"
DEEPSEEK_LIKE = "deepseek-like-reasoner"
#: The gateway's route with a reasoning_effort_map: public low/high/max (it
#: sends other names upstream, which the listing never shows).
MAPPED = "mapped-reasoner"
_GATEWAY_MODELS = [
    DEEPSEEK_LIKE,
    MAPPED,
    "plain-chat",
    "undeclared-reasoner",
    "malformed-domain",
    "native-anthropic",
    "mixed-routes",
    "minimal-only",
]


def _gateway(shape: str) -> dict[str, Any]:
    return json.loads((GATEWAY / f"{shape}.json").read_text())


def _gateway_facts(models: list[str] | None = None) -> dict[str, dict[str, dict[str, Any]]]:
    return effort_facts(
        models or _GATEWAY_MODELS,
        anthropic=ListingRead(body=_gateway("anthropic")),
        openai=ListingRead(body=_gateway("openai")),
    )


def _status(fact: dict[str, Any]) -> tuple[str, list[str], str]:
    return fact["status"], fact["levels"], fact["reason"]


def _statuses(facts: dict[str, dict[str, Any]]) -> list[tuple[str, list[str], str]]:
    """Every API's outcome, de-duplicated."""
    seen: list[tuple[str, list[str], str]] = []
    for fact in facts.values():
        if _status(fact) not in seen:
            seen.append(_status(fact))
    return seen


# -- reading a declaration -----------------------------------------------------


def test_the_gateways_listings_read_as_declared():
    facts = _gateway_facts()
    reasoner = facts[DEEPSEEK_LIKE]
    assert _status(reasoner["anthropic_messages"]) == ("supported", ["high", "max"], "")
    for protocol in ("chat_completions", "responses"):
        assert _status(reasoner[protocol]) == ("supported", ["high", "max"], "")
    # Declared "no level": an empty list in one shape, ``supported: false`` in the other.
    assert {f["status"] for f in facts["plain-chat"].values()} == {"unsupported"}
    # The gateway does not know: unknown, never unsupported.
    for model in ("undeclared-reasoner", "malformed-domain", "native-anthropic"):
        assert _statuses(facts[model]) == [("unknown", [], "not_declared")]
    # A mapped route lists its public levels in both shapes, the same three.
    assert _statuses(facts[MAPPED]) == [("supported", ["low", "high", "max"], "")]
    # Levels the Anthropic shape cannot name stay on the OpenAI APIs only.
    minimal = facts["minimal-only"]
    assert _status(minimal["chat_completions"]) == ("supported", ["none", "minimal"], "")
    assert minimal["anthropic_messages"]["status"] == "unsupported"


@pytest.mark.parametrize(
    ("entry", "expected"),
    [
        ({"id": "m"}, ("unknown", [], "not_declared")),
        (
            {"id": "m", "capabilities": {"effort": {"supported": "yes"}}},
            ("unknown", [], "not_declared"),
        ),
        ({"id": "m", "capabilities": {"effort": {"supported": False}}}, ("unsupported", [], "")),
        (
            # Anthropic's own shape, with ``xhigh: null`` (not declared).
            {
                "id": "m",
                "capabilities": {
                    "effort": {
                        "supported": True,
                        "low": {"supported": True},
                        "medium": {"supported": True},
                        "high": {"supported": True},
                        "xhigh": None,
                        "max": {"supported": True},
                    }
                },
            },
            ("supported", ["low", "medium", "high", "max"], ""),
        ),
        (
            {"id": "m", "capabilities": {"effort": {"supported": True}}},
            ("unknown", [], "not_declared"),
        ),
    ],
)
def test_anthropic_capabilities(entry, expected):
    assert _status(anthropic_effort(entry)) == expected


@pytest.mark.parametrize(
    ("entry", "expected"),
    [
        ({"id": "m"}, ("unknown", [], "not_declared")),
        ({"id": "m", "reasoning": {"supported_efforts": "high"}}, ("unknown", [], "not_declared")),
        # OpenRouter: a reasoning model without effort selection.
        ({"id": "m", "reasoning": {"mandatory": True}}, ("unsupported", [], "")),
        ({"id": "m", "reasoning": {"supported_efforts": []}}, ("unsupported", [], "")),
        (
            {"id": "m", "reasoning": {"supported_efforts": ["high", "medium", "low", "minimal"]}},
            ("supported", ["high", "medium", "low", "minimal"], ""),
        ),
        # ``null``: every value the parameter takes; ``mandatory`` refuses ``none``.
        (
            {"id": "m", "reasoning": {"supported_efforts": None, "mandatory": True}},
            ("supported", ["minimal", "low", "medium", "high", "xhigh", "max"], ""),
        ),
        (
            {"id": "m", "reasoning": {"supported_efforts": ["high", 7, "", "high", "x y"]}},
            ("supported", ["high"], ""),
        ),
    ],
)
def test_listing_reasoning(entry, expected):
    assert _status(listing_effort(entry)) == expected


#: DeepSeek's List Models entry, as its API reference documents the shape.
_EFFORT_ENTRY = {
    "id": "m",
    "object": "model",
    "effort": {"supported_levels": ["low", "high", "max"], "default_level": "high"},
}


@pytest.mark.parametrize(
    ("entry", "expected"),
    [
        (_EFFORT_ENTRY, ("supported", ["low", "high", "max"], "")),
        ({"id": "m", "effort": {"supported_levels": []}}, ("unsupported", [], "")),
        ({"id": "m"}, ("unknown", [], "not_declared")),
        # Without the required list nothing is declared -- not "every level".
        ({"id": "m", "effort": {"default_level": "high"}}, ("unknown", [], "not_declared")),
        ({"id": "m", "effort": {"supported_levels": "high"}}, ("unknown", [], "not_declared")),
        (
            {"id": "m", "effort": {"supported_levels": [7, "", "x y"]}},
            ("unknown", [], "not_declared"),
        ),
        (
            {"id": "m", "effort": {"supported_levels": ["max", 7, "max", "low"]}},
            ("supported", ["max", "low"], ""),
        ),
    ],
)
def test_listing_effort_levels(entry, expected):
    assert _status(effort_levels(entry)) == expected


def _listed(entry: dict[str, Any]) -> dict[str, dict[str, Any]]:
    return effort_facts(
        [entry["id"]],
        anthropic=ListingRead(failure="not_found"),
        openai=ListingRead(body={"object": "list", "data": [entry]}),
    )[entry["id"]]


def test_both_shapes_in_one_entry_must_agree():
    agreeing = {**_EFFORT_ENTRY, "reasoning": {"supported_efforts": ["max", "high", "low"]}}
    facts = _listed(agreeing)
    assert _status(facts["chat_completions"]) == ("supported", ["max", "high", "low"], "")
    assert _status(facts["responses"]) == ("supported", ["max", "high", "low"], "")
    conflicting = {**_EFFORT_ENTRY, "reasoning": {"supported_efforts": ["high", "xhigh"]}}
    facts = _listed(conflicting)
    assert _status(facts["chat_completions"]) == ("unknown", [], "conflicting_declarations")
    # Responses reads only the reasoning object, which is not in conflict with itself.
    assert _status(facts["responses"]) == ("supported", ["high", "xhigh"], "")


def test_a_failed_or_silent_listing_is_unknown_with_its_reason():
    facts = effort_facts(
        ["listed", "absent"],
        anthropic=ListingRead(failure="auth"),
        openai=ListingRead(body={"data": [{"id": "listed"}]}),
    )
    assert _status(facts["listed"]["anthropic_messages"]) == ("unknown", [], "listing_unavailable")
    assert _status(facts["listed"]["chat_completions"]) == ("unknown", [], "not_declared")
    assert _status(facts["absent"]["responses"]) == ("unknown", [], "not_listed")


def test_a_model_verified_before_levels_were_read_is_unknown_not_read():
    assert _status(stored_fact({"protocols": {}}, "chat_completions")) == (
        "unknown",
        [],
        "not_read",
    )
    garbage = {"efforts": {"chat_completions": {"status": "supported", "levels": "high"}}}
    assert stored_fact(garbage, "chat_completions")["status"] == "unknown"


# -- what each runtime is offered ---------------------------------------------


def _verified(protocols: list[str], efforts: dict[str, dict[str, Any]]) -> dict[str, Any]:
    return {
        "revision": 1,
        "protocols": {
            protocol: {
                "status": "supported" if protocol in protocols else "unsupported",
                "category": "supported" if protocol in protocols else "request_rejected",
            }
            for protocol in PROTOCOLS
        },
        "efforts": efforts,
    }


def _row(protocols: list[str], efforts: dict[str, dict[str, Any]], model: str = DEEPSEEK_LIKE):
    return {
        "enabled": True,
        "deleted_at": None,
        "models": [model],
        "config_revision": 1,
        "model_checks": {model: _verified(protocols, efforts)},
    }


def _all(levels: list[str]) -> dict[str, Any]:
    fact = {"status": "supported", "levels": levels, "reason": ""}
    return dict.fromkeys(PROTOCOLS, fact)


def _offer(row: dict[str, Any], runtime: str, model: str = DEEPSEEK_LIKE):
    offer = model_effort_offer(row, model, runtime)
    assert offer is not None
    return offer.status, offer.levels, offer.reason


def test_each_runtime_is_offered_only_the_declared_levels_its_cli_can_send():
    row = _row(
        ["chat_completions", "responses", "anthropic_messages"],
        _all(["none", "minimal", "low", "medium", "high", "xhigh", "max"]),
    )
    assert _offer(row, "claude-code")[1] == ["low", "medium", "high", "xhigh", "max"]
    # pi's ``xhigh`` arrives as ``high`` on the wire; it is never offered.
    assert _offer(row, "pi")[1] == ["minimal", "low", "medium", "high"]
    for runtime in ("codex", "opencode", "kilo"):
        assert _offer(row, runtime)[1] == [
            "none",
            "minimal",
            "low",
            "medium",
            "high",
            "xhigh",
            "max",
        ]


def test_a_runtime_whose_cli_can_send_no_declared_level_is_offered_auto_only():
    row = _row(["chat_completions"], _all(["xhigh", "max"]))
    assert _offer(row, "pi") == ("unsupported", [], "agent_cannot_express")
    assert _offer(row, "opencode") == ("supported", ["xhigh", "max"], "")


def test_the_screenshots_pairing_reads_the_gateways_anthropic_declaration_directly():
    """Claude Code on a DeepSeek-like model a gateway serves over Messages."""
    facts = _gateway_facts([DEEPSEEK_LIKE])[DEEPSEEK_LIKE]
    direct = _row(["chat_completions", "anthropic_messages"], facts)
    assert _offer(direct, "claude-code") == ("supported", ["high", "max"], "")
    assert _offer(direct, "opencode") == ("supported", ["high", "max"], "")
    # A declared level runs, and Auto always does.
    for level in (None, "high", "max"):
        require_usable(direct, runtime="claude-code", model=DEEPSEEK_LIKE, reasoning_effort=level)


@pytest.mark.parametrize(
    "protocols",
    [
        pytest.param(["anthropic_messages", "chat_completions"], id="direct-messages"),
        pytest.param(["chat_completions"], id="translated-onto-chat"),
    ],
)
def test_a_configured_gateway_route_offers_its_three_public_levels(protocols):
    """The gateway's mapped route: Auto plus low/high/max on either plan, never xhigh."""
    facts = _gateway_facts([MAPPED])[MAPPED]
    row = _row(protocols, facts, model=MAPPED)
    for runtime in ("claude-code", "codex"):
        assert _offer(row, runtime, model=MAPPED) == ("supported", ["low", "high", "max"], "")
        for level in (None, "low", "high", "max"):
            require_usable(row, runtime=runtime, model=MAPPED, reasoning_effort=level)
        for level in ("xhigh", "medium", "none"):
            with pytest.raises(ModelConnectionUnusable) as refused:
                require_usable(row, runtime=runtime, model=MAPPED, reasoning_effort=level)
            assert refused.value.reason == "effort_level_unsupported"
            assert refused.value.offered == ["low", "high", "max"]


def test_a_deepseek_style_listing_speaks_for_chat_completions_only_and_offers_no_none():
    facts = _listed(_EFFORT_ENTRY)
    assert _status(facts["chat_completions"]) == ("supported", ["low", "high", "max"], "")
    # Nothing in it describes Responses or Messages; neither is assumed.
    assert _status(facts["responses"]) == ("unknown", [], "not_declared")
    assert _status(facts["anthropic_messages"]) == ("unknown", [], "listing_unavailable")
    row = _row(["chat_completions"], facts, model="m")
    # Codex's CLI can send ``none``; the declaration does not list it, so it is not offered.
    assert _offer(row, "codex", model="m") == ("supported", ["low", "high", "max"], "")
    assert _offer(row, "claude-code", model="m") == ("supported", ["low", "high", "max"], "")
    # A Responses plan reads nothing from it.
    responses = _row(["responses"], facts, model="m")
    assert _offer(responses, "codex", model="m")[0] == "unknown"


def test_a_translated_plan_is_offered_what_its_chat_upstream_declares():
    # The Messages declaration would say otherwise; Claude Code is translated
    # onto Chat Completions here, so only Chat's counts.
    efforts = {
        **_all(["low", "high"]),
        "anthropic_messages": {
            "status": "supported",
            "levels": ["max"],
            "reason": "",
        },
    }
    row = _row(["chat_completions"], efforts)
    assert _offer(row, "claude-code") == ("supported", ["low", "high"], "")
    assert _offer(row, "codex") == ("supported", ["low", "high"], "")


def test_an_unknown_declaration_offers_auto_only_and_says_why():
    row = _row(["chat_completions"], {})
    assert _offer(row, "opencode") == ("unknown", [], "not_read")


def test_settings_show_each_agent_the_levels_its_composer_offers():
    """Per agent, as ``/config`` offers them: never the union of every API's levels."""
    efforts = {
        **_all(["none", "low", "high"]),
        "anthropic_messages": {
            "status": "supported",
            "levels": ["high", "max"],
            "reason": "",
        },
    }
    row = _row(["chat_completions", "responses", "anthropic_messages"], efforts)
    status = model_status(row, DEEPSEEK_LIKE)
    assert status["agent_efforts"] == model_efforts(row)[DEEPSEEK_LIKE]
    assert sorted(status["agent_efforts"]) == status["runtimes"]
    offered = {runtime: offer["levels"] for runtime, offer in status["agent_efforts"].items()}
    assert offered["claude-code"] == ["high", "max"]
    assert offered["codex"] == ["none", "low", "high"]
    assert offered["pi"] == ["low", "high"]
    # A model no agent can run is offered nothing.
    unusable = _row([], efforts)
    assert model_status(unusable, DEEPSEEK_LIKE)["agent_efforts"] == {}


# -- what a turn may run at ----------------------------------------------------


@pytest.mark.parametrize(
    ("efforts", "runtime", "level", "reason", "offered"),
    [
        (_all(["high", "max"]), "claude-code", "low", "effort_level_unsupported", ["high", "max"]),
        # A level the provider declares but the CLI cannot send is not offered.
        (_all(["high", "xhigh"]), "pi", "xhigh", "effort_level_unsupported", ["high"]),
        # "Supported" with no level is not a declaration anyone could pick from.
        (_all([]), "opencode", "high", "effort_unknown", []),
        (
            {p: {"status": "unsupported", "levels": [], "reason": ""} for p in PROTOCOLS},
            "opencode",
            "high",
            "effort_unsupported",
            [],
        ),
    ],
)
def test_anything_else_is_refused_with_what_is_offered(efforts, runtime, level, reason, offered):
    row = _row(["chat_completions", "anthropic_messages"], efforts)
    with pytest.raises(ModelConnectionUnusable) as refused:
        require_usable(row, runtime=runtime, model=DEEPSEEK_LIKE, reasoning_effort=level)
    assert refused.value.reason == reason
    assert refused.value.offered == offered
    if offered:
        assert ", ".join(offered) in str(refused.value)


# -- reading the listings -------------------------------------------------------


async def test_one_read_makes_two_listing_requests_with_each_apis_own_authentication():
    seen: list[httpx.Request] = []

    def answer(request: httpx.Request) -> httpx.Response:
        seen.append(request)
        shape = "anthropic" if "anthropic-version" in request.headers else "openai"
        return httpx.Response(200, json=_gateway(shape))

    async def resolve(host: str, port: int) -> list[str]:
        return ["93.184.216.34"]

    read = await efforts_io.read_effort_facts(
        base_url="https://gateway.example/v1",
        api_key="sk-owner-fixture",
        models=[DEEPSEEK_LIKE, "plain-chat"],
        resolve=resolve,
        transport=httpx.MockTransport(answer),
    )
    facts = read.facts

    assert sorted(str(r.url) for r in seen) == [
        "https://gateway.example/v1/models",
        "https://gateway.example/v1/models?limit=1000",
    ]
    for request in seen:
        if "anthropic-version" in request.headers:
            assert request.headers["x-api-key"] == "sk-owner-fixture"
            assert "authorization" not in request.headers
        else:
            assert request.headers["authorization"] == "Bearer sk-owner-fixture"
            assert "x-api-key" not in request.headers
        assert request.method == "GET"
    reasoner = facts[DEEPSEEK_LIKE]["efforts"]
    assert reasoner["anthropic_messages"]["levels"] == ["high", "max"]
    assert reasoner["chat_completions"]["levels"] == ["high", "max"]
    assert facts["plain-chat"]["efforts"]["chat_completions"]["status"] == "unsupported"
    assert facts[DEEPSEEK_LIKE]["efforts_checked_at"]


async def test_a_listing_that_fails_is_unknown_and_never_raises():
    def answer(request: httpx.Request) -> httpx.Response:
        if "anthropic-version" in request.headers:
            return httpx.Response(404)
        return httpx.Response(200, content=b"not json")

    async def resolve(host: str, port: int) -> list[str]:
        return ["93.184.216.34"]

    read = await efforts_io.read_effort_facts(
        base_url="https://provider.example/v1",
        api_key="k",
        models=["m"],
        resolve=resolve,
        transport=httpx.MockTransport(answer),
    )
    assert _statuses(read.facts["m"]["efforts"]) == [("unknown", [], "listing_unavailable")]


async def test_a_listing_nested_deeper_than_the_parser_goes_is_unreadable_and_never_raises():
    def answer(request: httpx.Request) -> httpx.Response:
        if "anthropic-version" in request.headers:
            # Well under the read bound, and deeper than the JSON parser recurses.
            return httpx.Response(200, content=b"[" * 200_000)
        return httpx.Response(200, json=_gateway("openai"))

    async def resolve(host: str, port: int) -> list[str]:
        return ["93.184.216.34"]

    read = await efforts_io.read_effort_facts(
        base_url="https://provider.example/v1",
        api_key="k",
        models=[MAPPED],
        resolve=resolve,
        transport=httpx.MockTransport(answer),
    )

    assert (read.openai_failure, read.anthropic_failure) == ("", "invalid_response")
    efforts = read.facts[MAPPED]["efforts"]
    assert _status(efforts["anthropic_messages"]) == ("unknown", [], "listing_unavailable")
    # The other listing's read stands.
    assert _status(efforts["chat_completions"]) == ("supported", ["low", "high", "max"], "")


@pytest.mark.parametrize(
    "body",
    [
        {"error": {"message": "upstream busy"}},
        [],
    ],
    ids=["error-object", "array"],
)
async def test_a_200_that_is_not_a_model_list_reads_nothing_and_keeps_what_was_declared(body):
    """A 200 whose body is not a model list says nothing about any model."""

    async def resolve(host: str, port: int) -> list[str]:
        return ["93.184.216.34"]

    async def read(*, openai: Any) -> efforts_io.EffortRead:
        def answer(request: httpx.Request) -> httpx.Response:
            listing = body if "anthropic-version" in request.headers else openai
            return httpx.Response(200, content=json.dumps(listing).encode())

        return await efforts_io.read_effort_facts(
            base_url="https://provider.example/v1",
            api_key="k",
            models=[MAPPED],
            resolve=resolve,
            transport=httpx.MockTransport(answer),
        )

    declared = {"status": "supported", "levels": ["high", "max"], "reason": ""}
    checks = {MAPPED: {"protocols": {}, "efforts": dict.fromkeys(PROTOCOLS, declared)}}

    one = await read(openai=_gateway("openai"))
    assert (one.openai_failure, one.anthropic_failure) == ("", "invalid_response")
    assert one.anthropic_status == 200
    assert _status(one.facts[MAPPED]["efforts"]["anthropic_messages"]) == (
        "unknown",
        [],
        "listing_unavailable",
    )
    # Not "not listed": a refresh keeps what that listing declared before.
    refreshed = efforts_io.refreshed_efforts(checks, one.facts)
    assert refreshed is not None
    assert refreshed.checks[MAPPED]["efforts"]["anthropic_messages"] == declared
    assert refreshed.kept_previous

    # Neither answer is a model list: there is nothing to write.
    neither = await read(openai=body)
    assert (neither.openai_failure, neither.anthropic_failure) == (
        "invalid_response",
        "invalid_response",
    )
    assert efforts_io.refreshed_efforts(checks, neither.facts) is None


async def test_a_listing_still_answering_at_the_deadline_leaves_the_others_read(monkeypatch):
    monkeypatch.setattr(efforts_io, "READ_TIMEOUT_S", 0.3)

    async def answer(request: httpx.Request) -> httpx.Response:
        if "anthropic-version" in request.headers:
            # Connected, and still answering when the read's time runs out.
            await asyncio.sleep(30)
            return httpx.Response(200, json=_gateway("anthropic"))
        return httpx.Response(200, json=_gateway("openai"))

    async def resolve(host: str, port: int) -> list[str]:
        return ["93.184.216.34"]

    started = time.monotonic()
    read = await efforts_io.read_effort_facts(
        base_url="https://provider.example/v1",
        api_key="k",
        models=[MAPPED],
        resolve=resolve,
        transport=httpx.MockTransport(answer),
    )

    # The read still ends at its deadline, not when the slow listing does.
    assert time.monotonic() - started < 10
    assert (read.openai_failure, read.anthropic_failure) == ("", "unreachable")
    efforts = read.facts[MAPPED]["efforts"]
    assert _status(efforts["chat_completions"]) == ("supported", ["low", "high", "max"], "")
    assert _status(efforts["anthropic_messages"]) == ("unknown", [], "listing_unavailable")
    # So a refresh writes what the listing that answered declared.
    declared = {"status": "supported", "levels": ["high", "max"], "reason": ""}
    checks = {MAPPED: {"protocols": {}, "efforts": dict.fromkeys(PROTOCOLS, declared)}}
    refreshed = efforts_io.refreshed_efforts(checks, read.facts)
    assert refreshed is not None
    assert refreshed.checks[MAPPED]["efforts"]["chat_completions"]["levels"] == [
        "low",
        "high",
        "max",
    ]
    assert refreshed.checks[MAPPED]["efforts"]["anthropic_messages"] == declared


async def test_a_blocked_address_reads_nothing():
    calls: list[httpx.Request] = []

    async def private(host: str, port: int) -> list[str]:
        return ["10.0.0.5"]

    read = await efforts_io.read_effort_facts(
        base_url="https://internal.example/v1",
        api_key="k",
        models=["m"],
        resolve=private,
        transport=httpx.MockTransport(lambda r: calls.append(r) or httpx.Response(200)),
    )
    assert calls == []
    assert {f["reason"] for f in read.facts["m"]["efforts"].values()} == {"listing_unavailable"}


async def test_a_read_says_the_key_was_refused_only_when_no_retry_with_it_can_help():
    async def resolve(host: str, port: int) -> list[str]:
        return ["93.184.216.34"]

    async def read(openai: int, anthropic: int) -> efforts_io.EffortRead:
        def answer(request: httpx.Request) -> httpx.Response:
            if "anthropic-version" in request.headers:
                return httpx.Response(anthropic, json=_gateway("anthropic"))
            return httpx.Response(openai, json=_gateway("openai"))

        return await efforts_io.read_effort_facts(
            base_url="https://provider.example/v1",
            api_key="k",
            models=[MAPPED],
            resolve=resolve,
            transport=httpx.MockTransport(answer),
        )

    # What an earlier read stored: both listings answered; only the
    # OpenAI-style one, as at OpenAI's own Base URL; or neither.
    both = (await read(200, 200)).facts
    openai_only = (await read(200, 401)).facts
    neither = (await read(503, 503)).facts

    # A revoked key: both listings refuse it, and a retry with it cannot help.
    revoked = await read(401, 403)
    assert (revoked.openai_failure, revoked.anthropic_failure) == ("auth", "auth")
    assert revoked.key_refused(neither)
    # OpenAI's own Base URL refuses the Anthropic-style request, which carries
    # no bearer token, whatever the key: beside a 503 the key is not the cause.
    outage = await read(503, 401)
    assert (outage.openai_failure, outage.anthropic_failure) == ("upstream_error", "auth")
    assert not outage.key_refused(openai_only)
    # Unless that listing answered this key before: then it refuses the key.
    assert outage.key_refused(both)
    # A revoked key at an endpoint with no Anthropic listing (404): the
    # listing that answered it before refuses it now ...
    missing = await read(401, 404)
    assert (missing.openai_failure, missing.anthropic_failure) == ("auth", "endpoint_missing")
    assert missing.key_refused(openai_only)
    # ... which says nothing about the key when it never answered.
    assert not missing.key_refused(neither)
    # A 403 from one listing alone may be a firewall's or a region block's,
    # not the key's, even from a listing that answered before.
    blocked = await read(403, 404)
    assert (blocked.openai_failure, blocked.anthropic_failure) == ("auth", "endpoint_missing")
    assert (blocked.openai_status, blocked.anthropic_status) == (403, 404)
    assert not blocked.key_refused(openai_only)
    assert not (await read(503, 403)).key_refused(both)
    # A listing that was read failed with nothing, and took the key.
    answered = await read(200, 401)
    assert (answered.openai_failure, answered.anthropic_failure) == ("", "auth")
    assert (answered.openai_status, answered.anthropic_status) == (None, 401)
    assert not answered.key_refused(both)


async def test_a_read_says_whether_reading_again_would_fail_the_same_way(monkeypatch):
    # The pauses of a read that is asked to slow down.
    monkeypatch.setattr(check, "_pause", AsyncMock())

    async def public(host: str, port: int) -> list[str]:
        return ["93.184.216.34"]

    async def read(
        openai: int | dict[str, Any], anthropic: int | dict[str, Any], resolve: Any = public
    ) -> efforts_io.EffortRead:
        def answer(request: httpx.Request) -> httpx.Response:
            outcome = anthropic if "anthropic-version" in request.headers else openai
            if isinstance(outcome, dict):
                return httpx.Response(200, json=outcome)
            return httpx.Response(outcome, json=_gateway("openai"))

        return await efforts_io.read_effort_facts(
            base_url="https://provider.example/v1",
            api_key="k",
            models=[MAPPED],
            resolve=resolve,
            transport=httpx.MockTransport(answer),
        )

    async def private(host: str, port: int) -> list[str]:
        return ["10.0.0.5"]

    # No model list, a refusal, a redirect, a rejected request, an address a
    # read may not use: the same key at the same Base URL gets the same again.
    assert (await read(404, 404)).lasting()
    assert (await read(401, 404)).lasting()
    assert (await read(302, 400)).lasting()
    assert (await read(200, 200, resolve=private)).lasting()
    # A list failing for a while may answer the next read, beside anything.
    assert not (await read(503, 404)).lasting()
    assert not (await read(429, 401)).lasting()
    # So may one answering a status no category covers, or an answer that is
    # not a model list: some gateways send their errors with a 200, a passing
    # one like this too.
    assert not (await read(408, 404)).lasting()
    assert not (await read({"error": {"message": "busy"}}, 404)).lasting()
    # A list that was read did not fail.
    assert not (await read(200, 404)).lasting()


def _read_now(
    checks: dict[str, dict[str, Any]], *, anthropic: ListingRead, openai: ListingRead
) -> dict[str, dict[str, Any]]:
    """What a refresh of ``checks``' models reads, from each listing's outcome."""
    facts = effort_facts(list(checks), anthropic=anthropic, openai=openai)
    return {model: {"efforts": facts[model], "efforts_checked_at": "now"} for model in facts}


def test_a_refresh_keeps_what_a_listing_it_cannot_read_said_last():
    high = {"status": "supported", "levels": ["high"], "reason": ""}
    checks = {
        MAPPED: {"protocols": {}, "efforts": dict.fromkeys(PROTOCOLS, high)},
        "never-read": {"protocols": {}},
    }

    # The OpenAI-style listing is read; the Anthropic one cannot be.
    refreshed = efforts_io.refreshed_efforts(
        checks,
        _read_now(
            checks,
            anthropic=ListingRead(failure="unreachable"),
            openai=ListingRead(body=_gateway("openai")),
        ),
    )
    assert refreshed is not None
    mapped = refreshed.checks[MAPPED]["efforts"]
    assert _status(mapped["chat_completions"]) == ("supported", ["low", "high", "max"], "")
    assert mapped["anthropic_messages"] == high
    assert refreshed.checks[MAPPED]["efforts_checked_at"] == "now"
    # It was read before, at this key and Base URL, and is not now.
    assert refreshed.kept_previous
    # Nothing was stored for it, so it takes what this read found.
    never = refreshed.checks["never-read"]["efforts"]["anthropic_messages"]
    assert _status(never) == ("unknown", [], "listing_unavailable")

    # Neither listing read: nothing to write.
    unread = _read_now(
        checks, anthropic=ListingRead(failure="auth"), openai=ListingRead(failure="auth")
    )
    assert efforts_io.refreshed_efforts(checks, unread) is None


@pytest.mark.parametrize(
    ("openai", "size"),
    [
        (ListingRead(body={"data": [{"id": MAPPED, "context_length": 65_536}]}), 65_536),
        # Read, and it gives the model no size, or no longer lists it.
        (ListingRead(body={"data": [{"id": MAPPED}]}), None),
        (ListingRead(body={"data": []}), None),
        # Not read: the size read last stands, as a level does.
        (ListingRead(failure="unreachable"), 200_000),
    ],
)
async def test_a_models_context_size_is_the_last_one_its_listing_gave(monkeypatch, openai, size):
    anthropic = ListingRead(body={"data": []})

    async def listing(url: str, *_: Any) -> ListingRead:
        return anthropic if url.endswith("limit=1000") else openai

    monkeypatch.setattr(efforts_io, "_listing", listing)
    monkeypatch.setattr(efforts_io, "guard_base_url", AsyncMock())
    read = await efforts_io.read_effort_facts(
        base_url="https://gateway.example/v1", api_key="sk-owner-fixture", models=[MAPPED]
    )
    stored = {MAPPED: {"protocols": {}, "efforts": {}, "context_length": 200_000}}

    refreshed = efforts_io.refreshed_efforts(stored, read.facts)
    assert refreshed is not None
    assert refreshed.checks[MAPPED]["context_length"] == size
    # A save with a new key at the same Base URL keeps it by the same rule.
    fresh = efforts_io.with_efforts({MAPPED: {"protocols": {}}}, read.facts)
    assert efforts_io.with_kept_efforts(fresh, stored)[MAPPED]["context_length"] == size


@pytest.mark.parametrize(
    ("before", "kept_previous"),
    [
        # The Anthropic listing's word that it does not list the model: it was
        # read then.
        ({"status": "unknown", "levels": [], "reason": "not_listed"}, True),
        # It could not be read then either, as at OpenAI's own Base URL, which
        # refuses the Anthropic-style request whatever the key.
        (
            {"status": "unknown", "levels": [], "reason": "listing_unavailable"},
            False,
        ),
        # Saved before levels were read: nothing to keep.
        (None, False),
    ],
)
def test_a_refresh_reports_a_kept_fact_only_from_a_listing_read_before(before, kept_previous):
    efforts = {} if before is None else {"anthropic_messages": before}
    checks = {MAPPED: {"protocols": {}, "efforts": efforts}}

    refreshed = efforts_io.refreshed_efforts(
        checks,
        _read_now(
            checks,
            anthropic=ListingRead(failure="upstream_error"),
            openai=ListingRead(body=_gateway("openai")),
        ),
    )

    assert refreshed is not None
    assert refreshed.kept_previous is kept_previous


async def test_a_listing_that_is_rate_limited_is_asked_again(monkeypatch):
    waited: list[float] = []

    async def pause(seconds: float) -> None:
        waited.append(seconds)

    monkeypatch.setattr(check, "_pause", pause)
    monkeypatch.setattr(check, "_RATE_LIMIT_JITTER_S", 0.0)
    refused: set[str] = set()

    def answer(request: httpx.Request) -> httpx.Response:
        shape = "anthropic" if "anthropic-version" in request.headers else "openai"
        if shape not in refused:
            refused.add(shape)
            return httpx.Response(429, headers={"retry-after": "3"})
        return httpx.Response(200, json=_gateway(shape))

    async def resolve(host: str, port: int) -> list[str]:
        return ["93.184.216.34"]

    read = await efforts_io.read_effort_facts(
        base_url="https://provider.example/v1",
        api_key="k",
        models=[MAPPED],
        resolve=resolve,
        transport=httpx.MockTransport(answer),
    )

    assert (read.openai_failure, read.anthropic_failure) == ("", "")
    assert waited == [3.0, 3.0]

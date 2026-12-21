"""Re-checking one saved model of an owner's connection, through the API (#1685).

A provider that rate limits a key minted moments before its first save leaves
a model's APIs ``failed`` with ``rate_limited``, which keeps it from every
agent that needs them. The owner's re-check verifies that one model again
with the saved key at the saved Base URL: bounded and owner-scoped like a
refresh, guarded like an edit, and never taking a check that could not
finish for a verdict on the API. The provider is faked (``provider``, ``listings``).
"""

from __future__ import annotations

import copy
from typing import Any

import pytest
from tests.servers.test_agent_jobs_api import (  # noqa: F401 -- autouse fixtures
    _api_key_secret,
    _build_app,
    _FakeOwners,
)
from tests.servers.test_model_connections_api import (  # noqa: F401 -- autouse fixtures
    _KEY,
    PATH,
    _client,
    _create,
    _encryption,
    _Provider,
    _settings_app,
    _Store,
)

from cloud_agent.application import model_connection_check as check
from cloud_agent.application.model_connection_save import rechecked_entry


@pytest.fixture(autouse=True)
def provider(monkeypatch) -> _Provider:
    """Stands in for ``verify_model``: Chat Completions works unless a test says otherwise."""
    fake = _Provider()
    monkeypatch.setattr(check, "verify_model", fake)
    return fake


_CATEGORY_STATUS = {
    "supported": "supported",
    "endpoint_missing": "unsupported",
    "no_tool_call": "unsupported",
    "rate_limited": "failed",
    "unreachable": "failed",
    "upstream_error": "failed",
    "unexpected_status": "failed",
    "stream_error": "failed",
    "incomplete_stream": "failed",
    "too_large": "failed",
    "auth": "failed",
    "tls": "failed",
    "blocked_address": "failed",
    "redirected": "failed",
}


def _found(
    chat: str, responses: str, anthropic: str, *, at: str = "2026-12-21T04:24:00+00:00"
) -> dict[str, Any]:
    """What ``verify_model`` answers: each API's check category, with its status."""
    return {
        "checked_at": at,
        "protocols": {
            protocol: {
                "status": _CATEGORY_STATUS[category],
                "category": category,
                "http_status": 429 if category == "rate_limited" else None,
            }
            for protocol, category in (
                ("chat_completions", chat),
                ("responses", responses),
                ("anthropic_messages", anthropic),
            )
        },
    }


#: The issue's models: Anthropic Messages passed, both OpenAI APIs were rate limited.
_RATE_LIMITED = _found("rate_limited", "rate_limited", "supported", at="2026-12-21T04:23:56+00:00")
_ALL = _found("supported", "supported", "supported")
_ALL_AGENTS = ["claude-code", "codex", "kilo", "opencode", "pi"]


async def _recheck(store: _Store, connection_id: str, model: str, owner: str = "owner-1"):
    async with await _client(_settings_app(store, owner)) as client:
        return await client.post(f"{PATH}/{connection_id}/recheck", json={"model": model})


async def _saved_rate_limited(provider) -> tuple[_Store, dict[str, Any]]:
    """A connection saved while the provider rate limited ``gpt-4.1``'s OpenAI APIs."""
    provider.answers["gpt-4.1"] = copy.deepcopy(_RATE_LIMITED)
    store = _Store()
    view = await _create(store)
    status = {m["model"]: m for m in view["model_status"]}["gpt-4.1"]
    assert status["runtimes"] == ["claude-code"]
    provider.calls.clear()
    return store, view


def _status(response, model: str = "gpt-4.1") -> dict[str, Any]:
    return {m["model"]: m for m in response.json()["model_status"]}[model]


async def test_a_rate_limited_model_is_verified_again_and_reaches_every_agent(provider):
    store, view = await _saved_rate_limited(provider)
    before = copy.deepcopy(store.model_connections.rows[view["id"]])
    provider.answers["gpt-4.1"] = copy.deepcopy(_ALL)

    response = await _recheck(store, view["id"], "gpt-4.1")

    assert response.status_code == 200, response.text
    assert _status(response)["runtimes"] == _ALL_AGENTS
    # That one model, with the saved key at the saved Base URL, for one check.
    assert provider.calls == [{"base_url": before["base_url"], "api_key": _KEY, "model": "gpt-4.1"}]
    assert store.model_connections.checks.count("owner-1") == len(before["models"]) + 1
    row = store.model_connections.rows[view["id"]]
    assert row["model_checks"]["gpt-4.1"]["protocols"] == _ALL["protocols"]
    # Nothing else is written, no revision moves and no process is closed.
    assert row["model_checks"]["openai/gpt-4.1"] == before["model_checks"]["openai/gpt-4.1"]
    for column in ("credential_revision", "config_revision", "models", "base_url", "enabled"):
        assert row[column] == before[column]
    assert store.model_connections.release_calls == []
    assert _KEY not in response.text


async def test_an_api_still_rate_limited_keeps_what_an_earlier_check_found(provider):
    # Saved: Chat Completions worked, Responses is not offered, Anthropic
    # Messages was rate limited.
    provider.answers["gpt-4.1"] = _found("supported", "endpoint_missing", "rate_limited")
    store = _Store()
    view = await _create(store)
    # Now the provider rate limits both OpenAI APIs and answers Anthropic Messages.
    provider.answers["gpt-4.1"] = _found("rate_limited", "upstream_error", "supported")

    response = await _recheck(store, view["id"], "gpt-4.1")

    assert response.status_code == 200, response.text
    protocols = store.model_connections.rows[view["id"]]["model_checks"]["gpt-4.1"]["protocols"]
    assert {protocol: result["category"] for protocol, result in protocols.items()} == {
        "chat_completions": "supported",
        "responses": "endpoint_missing",
        "anthropic_messages": "supported",
    }
    status = _status(response)
    assert status["runtimes"] == _ALL_AGENTS
    assert status["checked_at"] == "2026-12-21T04:24:00+00:00"


async def test_a_definite_answer_replaces_the_earlier_one(provider):
    provider.answers["gpt-4.1"] = _found("supported", "supported", "supported")
    store = _Store()
    view = await _create(store)
    # The provider has since stopped offering Responses for this model.
    provider.answers["gpt-4.1"] = _found("supported", "endpoint_missing", "supported")

    response = await _recheck(store, view["id"], "gpt-4.1")

    assert response.status_code == 200, response.text
    protocols = store.model_connections.rows[view["id"]]["model_checks"]["gpt-4.1"]["protocols"]
    assert protocols["responses"]["category"] == "endpoint_missing"
    # Codex now reaches it through the helper on Chat Completions.
    assert {p["runtime"]: p["mode"] for p in _status(response)["paths"]}["codex"] == "translated"


async def test_a_stream_cut_short_keeps_an_api_an_earlier_check_found(provider):
    provider.answers["gpt-4.1"] = _found("supported", "supported", "supported")
    store = _Store()
    view = await _create(store)
    # The provider cut Responses' stream short this time, and reported an
    # error inside the Messages stream: neither says the API is gone.
    provider.answers["gpt-4.1"] = _found("supported", "incomplete_stream", "stream_error")

    response = await _recheck(store, view["id"], "gpt-4.1")

    assert response.status_code == 200, response.text
    protocols = store.model_connections.rows[view["id"]]["model_checks"]["gpt-4.1"]["protocols"]
    assert protocols["responses"]["category"] == "supported"
    assert protocols["anthropic_messages"]["category"] == "supported"
    assert {p["runtime"]: p["mode"] for p in _status(response)["paths"]}["codex"] == "direct"


async def test_a_re_check_leaving_the_model_unusable_writes_nothing(provider):
    store, view = await _saved_rate_limited(provider)
    before = copy.deepcopy(store.model_connections.rows[view["id"]])
    # The key was revoked meanwhile: every API refuses it.
    provider.answers["gpt-4.1"] = _found("auth", "auth", "auth")

    response = await _recheck(store, view["id"], "gpt-4.1")

    assert response.status_code == 422, response.text
    error = response.json()["detail"]["error"]
    assert error["type"] == "model_connection_verification_failed"
    assert [(m["model"], m["status"], m["category"]) for m in error["models"]] == [
        ("gpt-4.1", "failed", "auth")
    ]
    assert store.model_connections.rows[view["id"]] == before


async def test_a_re_check_is_owner_scoped_and_needs_a_listed_model(provider):
    store, view = await _saved_rate_limited(provider)

    foreign = await _recheck(store, view["id"], "gpt-4.1", owner="owner-2")
    unlisted = await _recheck(store, view["id"], "gpt-5")
    malformed = await _recheck(store, view["id"], "not a model id")

    assert foreign.status_code == 404
    assert foreign.json()["detail"]["error"]["type"] == "model_connection_not_found"
    assert unlisted.status_code == 404
    assert unlisted.json()["detail"]["error"]["type"] == "model_connection_model_not_listed"
    assert malformed.status_code == 422
    assert malformed.json()["error"]["type"] == "invalid_model_connection"
    assert provider.calls == []


async def test_a_re_check_past_the_hourly_limit_calls_no_provider(provider):
    store, view = await _saved_rate_limited(provider)
    before = copy.deepcopy(store.model_connections.rows[view["id"]])
    store.model_connections.checks = ["owner-1"] * check.CHECKS_PER_HOUR

    response = await _recheck(store, view["id"], "gpt-4.1")

    assert response.status_code == 429, response.text
    assert response.json()["detail"]["error"]["type"] == "model_connection_check_limit"
    assert provider.calls == []
    assert store.model_connections.rows[view["id"]] == before


async def test_with_the_gate_off_nothing_is_re_checked(provider, monkeypatch):
    store, view = await _saved_rate_limited(provider)
    monkeypatch.setenv("AGENT_MODEL_CONNECTIONS_ENABLED", "false")

    response = await _recheck(store, view["id"], "gpt-4.1")

    assert response.status_code == 403
    assert provider.calls == [] and store.model_connections.checks.count("owner-1") == 2


@pytest.mark.parametrize("outcome", ["usable", "unusable"])
async def test_a_re_check_overtaken_by_an_edit_writes_nothing(provider, outcome):
    store, view = await _saved_rate_limited(provider)
    rows = store.model_connections.rows
    provider.answers["gpt-4.1"] = copy.deepcopy(
        _ALL if outcome == "usable" else _found("auth", "auth", "auth")
    )

    async def edited_meanwhile(kwargs):
        row = rows[view["id"]]
        row["models"] = ["gpt-4.1"]
        row["model_checks"] = {"gpt-4.1": row["model_checks"]["gpt-4.1"]}

    provider.during = edited_meanwhile
    response = await _recheck(store, view["id"], "gpt-4.1")
    meanwhile = rows[view["id"]]

    # An answer about the model would speak of a connection that is no longer this one.
    assert response.status_code == 409, response.text
    assert response.json()["detail"]["error"]["type"] == "model_connection_changed"
    assert meanwhile["model_checks"]["gpt-4.1"]["protocols"] == _RATE_LIMITED["protocols"]


#: What a listing declared for a model, and what is stored when it cannot be read.
_DECLARED = {"status": "supported", "levels": ["high"], "source": "x", "reason": ""}
_UNREAD = {"status": "unknown", "levels": [], "source": "", "reason": "listing_unavailable"}


async def test_a_re_check_keeps_the_levels_of_a_listing_it_cannot_read(provider, listings):
    listings.answers["gpt-4.1"] = {
        "chat_completions": _DECLARED,
        "responses": _DECLARED,
        "anthropic_messages": _DECLARED,
    }
    store, view = await _saved_rate_limited(provider)
    listings.answers["gpt-4.1"] = {
        "chat_completions": _UNREAD,
        "responses": _UNREAD,
        "anthropic_messages": {**_DECLARED, "levels": ["low"]},
    }
    provider.answers["gpt-4.1"] = copy.deepcopy(_ALL)

    response = await _recheck(store, view["id"], "gpt-4.1")

    assert response.status_code == 200, response.text
    efforts = store.model_connections.rows[view["id"]]["model_checks"]["gpt-4.1"]["efforts"]
    assert efforts["chat_completions"] == _DECLARED
    assert efforts["anthropic_messages"]["levels"] == ["low"]


def test_only_an_unfinished_check_keeps_the_earlier_outcome():
    previous = _found("supported", "endpoint_missing", "rate_limited", at="before")
    fresh = _found("unreachable", "rate_limited", "upstream_error", at="now")

    merged = rechecked_entry(previous, fresh)

    assert {p: r["category"] for p, r in merged["protocols"].items()} == {
        "chat_completions": "supported",
        "responses": "endpoint_missing",
        # Nothing definite was found before either: the newer failure stands.
        "anthropic_messages": "upstream_error",
    }
    assert merged["checked_at"] == "now"
    # A model with no stored facts takes the new ones as they are.
    assert rechecked_entry({}, fresh)["protocols"] == fresh["protocols"]


@pytest.mark.parametrize(
    "category",
    [
        "rate_limited",
        "unreachable",
        "upstream_error",
        "unexpected_status",
        "stream_error",
        "incomplete_stream",
        "too_large",
    ],
)
def test_a_check_that_could_not_finish_never_undoes_a_supported_api(category):
    previous = _found("supported", "endpoint_missing", "supported", at="before")
    fresh = _found(category, category, category, at="now")

    merged = rechecked_entry(previous, fresh)

    assert merged["protocols"] == previous["protocols"]
    assert check.CheckResult("chat_completions", "m", category).status == "failed"


@pytest.mark.parametrize("category", ["auth", "tls", "blocked_address", "redirected"])
def test_a_failure_of_the_connection_itself_replaces_the_earlier_outcome(category):
    previous = _found("supported", "supported", "supported", at="before")
    fresh = _found(category, category, category, at="now")

    merged = rechecked_entry(previous, fresh)

    assert merged["protocols"] == fresh["protocols"]


def test_every_failed_category_is_either_inconclusive_or_a_verdict():
    failed = {
        category
        for category in check.CHECK_MESSAGES
        if check.CheckResult("chat_completions", "m", category).status == "failed"
    }
    connection = {"auth", "tls", "blocked_address", "redirected"}

    assert check.INCONCLUSIVE_FAILURES <= failed
    assert failed == check.INCONCLUSIVE_FAILURES | connection
    assert not check.INCONCLUSIVE_FAILURES & connection

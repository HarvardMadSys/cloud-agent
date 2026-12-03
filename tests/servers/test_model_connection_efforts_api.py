"""Reasoning levels on owner connections, through the API: read, refreshed, admitted, inherited.

What a save stores from the provider's listings, the owner's refresh of a saved
connection (bounded, owner-scoped, guarded like an edit, closing nothing), and
a level's way through admission, follow-ups, claims and ``/config``. The
listings themselves are faked (``listings``); how they are read is
``tests/unit/test_model_efforts.py``.
"""

from __future__ import annotations

import copy
from typing import Any

import pytest
from httpx import ASGITransport, AsyncClient
from tests.servers.test_agent_jobs_api import (  # noqa: F401 -- autouse fixtures
    _api_key_secret,
    _build_app,
    _FakeOwners,
)
from tests.servers.test_model_connections_api import (  # noqa: F401 -- autouse fixtures
    _KEY,
    PATH,
    FakeModelConnections,
    _claim,
    _client,
    _connection_row,
    _ConnectionClaimStore,
    _create,
    _create_job,
    _encryption,
    _follow_up,
    _parent,
    _settings_app,
    _Store,
    _turn_app,
    _TurnStorage,
    provider,
)
from tests.support.refusals import raises_http

from cloud_agent.api import model_connections as api
from cloud_agent.api.deps import get_owner_directory
from cloud_agent.domain.model_efforts import OPENAI_LISTING_PROTOCOLS
from cloud_agent_shared.model_connections import PROTOCOLS

#: What a provider's listings declared for a model, per API, as stored.
_DECLARED = {
    protocol: {
        "status": "supported",
        "levels": ["high", "max"],
        "source": "models_listing_reasoning",
        "reason": "",
    }
    for protocol in PROTOCOLS
}


def _declared_row(**changes: Any) -> dict[str, Any]:
    row = _connection_row(**changes)
    for entry in row["model_checks"].values():
        entry["efforts"] = copy.deepcopy(_DECLARED)
    return row


async def test_a_verified_save_reads_the_declared_levels_once_beside_the_verification(listings):
    listings.answers["gpt-4.1"] = copy.deepcopy(_DECLARED)
    store = _Store()
    view = await _create(store)

    # One read for the save, whatever the number of models, at the saved endpoint.
    assert listings.calls == [
        {
            "base_url": "https://models.example/v1",
            "api_key": _KEY,
            "models": ["gpt-4.1", "openai/gpt-4.1"],
        }
    ]
    # It spends no check of its own: one per verified model, as before.
    assert store.model_connections.checks == ["owner-1", "owner-1"]
    row = store.model_connections.rows[view["id"]]
    assert row["model_checks"]["gpt-4.1"]["efforts"] == _DECLARED
    shown = {m["model"]: m["efforts"] for m in view["model_status"]}
    assert shown["gpt-4.1"]["chat_completions"]["levels"] == ["high", "max"]
    assert shown["openai/gpt-4.1"]["chat_completions"]["status"] == "unknown"


async def test_refreshing_reads_the_levels_of_a_saved_connection_and_changes_nothing_else(
    listings,
):
    store = _Store()
    view = await _create(store)
    before = copy.deepcopy(store.model_connections.rows[view["id"]])
    listings.calls.clear()
    listings.answers["gpt-4.1"] = copy.deepcopy(_DECLARED)

    async with await _client(_settings_app(store)) as client:
        refreshed = await client.post(f"{PATH}/{view['id']}/refresh-efforts")

    assert refreshed.status_code == 200, refreshed.text
    # Both listings were read: nothing was kept from an earlier read.
    assert refreshed.json()["kept_previous_efforts"] is False
    # The saved key at the saved Base URL, for every verified model; one check.
    assert listings.calls == [
        {"base_url": before["base_url"], "api_key": _KEY, "models": before["models"]}
    ]
    assert store.model_connections.checks.count("owner-1") == 3
    row = store.model_connections.rows[view["id"]]
    assert row["model_checks"]["gpt-4.1"]["efforts"] == _DECLARED
    for column in ("credential_revision", "config_revision", "models", "base_url", "enabled"):
        assert row[column] == before[column]
    assert (
        row["model_checks"]["gpt-4.1"]["protocols"]
        == before["model_checks"]["gpt-4.1"]["protocols"]
    )
    # A level is re-checked when a turn is claimed: no process is closed.
    assert store.model_connections.release_calls == []
    assert _KEY not in refreshed.text


async def test_a_refresh_is_bounded_and_owner_scoped(listings, monkeypatch):
    store = _Store()
    view = await _create(store)
    async with await _client(_settings_app(store, owner="owner-2")) as client:
        foreign = await client.post(f"{PATH}/{view['id']}/refresh-efforts")
    assert foreign.status_code == 404

    monkeypatch.setattr(api, "CHECKS_PER_HOUR", 2)
    async with await _client(_settings_app(store)) as client:
        limited = await client.post(f"{PATH}/{view['id']}/refresh-efforts")
    assert limited.status_code == 429
    assert len(listings.calls) == 1  # the save's own read only


async def test_a_refresh_overtaken_by_an_edit_writes_nothing(listings):
    store = _Store()
    view = await _create(store)
    listings.answers["gpt-4.1"] = copy.deepcopy(_DECLARED)

    async def edited_meanwhile(kwargs):
        row = store.model_connections.rows[view["id"]]
        row["models"] = ["gpt-4.1"]
        row["model_checks"] = {"gpt-4.1": row["model_checks"]["gpt-4.1"]}

    listings.during = edited_meanwhile
    async with await _client(_settings_app(store)) as client:
        late = await client.post(f"{PATH}/{view['id']}/refresh-efforts")

    assert late.status_code == 409, late.text
    kept = store.model_connections.rows[view["id"]]["model_checks"]["gpt-4.1"]
    assert kept["efforts"]["chat_completions"]["status"] == "unknown"


async def _rotate(connections: FakeModelConnections, connection_id: str) -> None:
    row = copy.deepcopy(connections.rows[connection_id])
    await connections.commit_verified_update(
        user_id="owner-1",
        connection_id=connection_id,
        expected=row,
        changes={"api_key_ciphertext": "a-newer-key-ciphertext"},
        model_checks=row["model_checks"],
    )


async def _disable(connections: FakeModelConnections, connection_id: str) -> None:
    await connections.update_model_connection(
        user_id="owner-1", connection_id=connection_id, changes={"enabled": False}
    )


async def _remove_a_model(connections: FakeModelConnections, connection_id: str) -> None:
    await connections.update_model_connection(
        user_id="owner-1", connection_id=connection_id, changes={"models": ["gpt-4.1"]}
    )


async def _delete(connections: FakeModelConnections, connection_id: str) -> None:
    await connections.delete_model_connection(user_id="owner-1", connection_id=connection_id)


@pytest.mark.parametrize(
    ("change", "status", "kind"),
    [
        (_rotate, 409, "model_connection_changed"),
        (_disable, 409, "model_connection_changed"),
        (_remove_a_model, 409, "model_connection_changed"),
        (_delete, 404, "model_connection_not_found"),
    ],
    ids=["key-rotated", "disabled", "model-removed", "deleted"],
)
async def test_a_refresh_that_reads_nothing_answers_for_the_connection_as_it_is_now(
    listings, change, status, kind
):
    listings.answers["gpt-4.1"] = copy.deepcopy(_DECLARED)
    store = _Store()
    view = await _create(store)
    listings.answers.clear()
    # Both listings refuse the key the refresh reads with: on its own, the
    # owner would be told to update that key.
    listings.failures = (401, 401)

    async def changed_meanwhile(kwargs):
        await change(store.model_connections, view["id"])

    listings.during = changed_meanwhile
    async with await _client(_settings_app(store)) as client:
        late = await client.post(f"{PATH}/{view['id']}/refresh-efforts")

    # As a refresh that read something would answer: the 422 would speak of a
    # key, models or a connection that are no longer this connection's.
    assert late.status_code == status, late.text
    assert late.json()["detail"]["error"]["type"] == kind


#: What a read stores for an API whose listing could not be read.
_UNREAD = {"status": "unknown", "levels": [], "source": "", "reason": "listing_unavailable"}


async def test_a_refresh_keeps_the_levels_of_a_listing_it_cannot_read(listings):
    listings.answers["gpt-4.1"] = copy.deepcopy(_DECLARED)
    store = _Store()
    view = await _create(store)
    # The OpenAI-style listing now declares ``high`` only; the Anthropic one
    # cannot be read at all.
    high = {**_DECLARED["chat_completions"], "levels": ["high"]}
    listings.answers["gpt-4.1"] = {
        "chat_completions": high,
        "responses": high,
        "anthropic_messages": _UNREAD,
    }

    async with await _client(_settings_app(store)) as client:
        refreshed = await client.post(f"{PATH}/{view['id']}/refresh-efforts")

    assert refreshed.status_code == 200, refreshed.text
    efforts = store.model_connections.rows[view["id"]]["model_checks"]["gpt-4.1"]["efforts"]
    assert efforts["chat_completions"] == efforts["responses"] == high
    # Not read, so not changed: what the save read stays, and Claude Code's
    # turns at ``max`` still pass their level check.
    assert efforts["anthropic_messages"] == _DECLARED["anthropic_messages"]
    shown = {m["model"]: m["efforts"] for m in refreshed.json()["model_status"]}
    assert shown["gpt-4.1"]["anthropic_messages"]["levels"] == ["high", "max"]
    # The save read that listing and this refresh could not: the owner is told.
    assert refreshed.json()["kept_previous_efforts"] is True


async def test_a_refresh_does_not_report_a_listing_it_could_never_read(listings):
    # OpenAI's own Base URL refuses the Anthropic-style request whatever the
    # key: the save could not read that listing, and no refresh will.
    high = {**_DECLARED["chat_completions"], "levels": ["high"]}
    listings.answers["gpt-4.1"] = {
        "chat_completions": high,
        "responses": high,
        "anthropic_messages": _UNREAD,
    }
    store = _Store()
    view = await _create(store)

    async with await _client(_settings_app(store)) as client:
        refreshed = await client.post(f"{PATH}/{view['id']}/refresh-efforts")

    assert refreshed.status_code == 200, refreshed.text
    assert refreshed.json()["kept_previous_efforts"] is False


async def test_a_refresh_that_reads_no_listing_writes_nothing_and_says_so(listings):
    listings.answers["gpt-4.1"] = copy.deepcopy(_DECLARED)
    store = _Store()
    view = await _create(store)
    before = copy.deepcopy(store.model_connections.rows[view["id"]])
    listings.calls.clear()
    # A 503 or a timeout: neither listing can be read now.
    listings.answers.clear()

    async with await _client(_settings_app(store)) as client:
        refused = await client.post(f"{PATH}/{view['id']}/refresh-efforts")

    assert refused.status_code == 422, refused.text
    error = refused.json()["detail"]["error"]
    assert error["type"] == "model_connection_listing_unavailable"
    assert "Nothing was changed" in error["message"]
    # The declared levels stay, and so does everything else.
    assert store.model_connections.rows[view["id"]] == before
    # The listings were asked, for the check the refresh spends.
    assert len(listings.calls) == 1
    assert store.model_connections.checks.count("owner-1") == 3
    assert _KEY not in refused.text


#: What the save read: both listings; only the OpenAI-style one, as at
#: OpenAI's own Base URL, which refuses the Anthropic-style request whatever
#: the key, or at an endpoint with no Anthropic listing; only the Anthropic
#: one, as at an Anthropic-native endpoint, which refuses the OpenAI-style
#: request whatever the key; or neither.
_BOTH_READ = _DECLARED
_OPENAI_READ = {**_DECLARED, "anthropic_messages": _UNREAD}
_ANTHROPIC_READ = {**_DECLARED, **dict.fromkeys(OPENAI_LISTING_PROTOCOLS, _UNREAD)}
_NONE_READ = dict.fromkeys(PROTOCOLS, _UNREAD)
_KEY_REFUSED = ("model_connection_key_refused", "update the key")
_UNAVAILABLE = ("model_connection_listing_unavailable", "try again later")
_UNUSABLE = ("model_connection_listing_unusable", "trying again will not help")


@pytest.mark.parametrize(
    ("saved", "failures", "answer"),
    [
        # A revoked key: both listings refuse it, and every retry would too,
        (_BOTH_READ, (401, 401), _KEY_REFUSED),
        # whether with 401 or, as some providers answer, 403.
        (_BOTH_READ, (403, 401), _KEY_REFUSED),
        # A listing that answered this key here before refuses it now (401):
        # the key was revoked, whether the other listing is one this endpoint
        # does not serve (404) ...
        (_OPENAI_READ, (401, 404), _KEY_REFUSED),
        # ... or one failing for a while (503).
        (_BOTH_READ, (503, 401), _KEY_REFUSED),
        # A 403 from one listing alone may be a firewall's or a region block's,
        # even from one that answered before; neither goes away by itself.
        (_BOTH_READ, (503, 403), _UNAVAILABLE),
        (_OPENAI_READ, (403, 404), _UNUSABLE),
        # OpenAI's own Base URL refuses the Anthropic-style request whatever
        # the key, so that listing never answered: beside a 503 the key is not
        # the cause ...
        (_OPENAI_READ, (503, 401), _UNAVAILABLE),
        # ... nor at an Anthropic-native endpoint, where the OpenAI-style
        # listing never answered.
        (_ANTHROPIC_READ, (401, 503), _UNAVAILABLE),
        # Nothing answered this key before: one refusal says nothing about it,
        # and the same key at the same Base URL is refused the same way again.
        (_NONE_READ, (401, 404), _UNUSABLE),
        (_BOTH_READ, ("unreachable", "unreachable"), _UNAVAILABLE),
    ],
    ids=[
        "both-refuse",
        "both-refuse-one-with-403",
        "answered-before-beside-404",
        "answered-before-beside-503",
        "403-beside-503",
        "403-beside-404",
        "openai-native-beside-503",
        "anthropic-native-beside-503",
        "nothing-answered-before",
        "unreachable",
    ],
)
async def test_a_refresh_that_reads_no_listing_says_whether_the_key_was_refused(
    listings, saved, failures, answer
):
    kind, advice = answer
    listings.answers["gpt-4.1"] = copy.deepcopy(saved)
    store = _Store()
    view = await _create(store)
    before = copy.deepcopy(store.model_connections.rows[view["id"]])
    listings.answers.clear()
    listings.failures = failures

    async with await _client(_settings_app(store)) as client:
        refused = await client.post(f"{PATH}/{view['id']}/refresh-efforts")

    assert refused.status_code == 422, refused.text
    error = refused.json()["detail"]["error"]
    assert error["type"] == kind
    assert "Nothing was changed" in error["message"]
    assert advice in error["message"]
    assert store.model_connections.rows[view["id"]] == before
    assert _KEY not in refused.text


@pytest.mark.parametrize(
    ("saved", "failures", "answer"),
    [
        # A provider with no model list at all: nothing was read at the save
        # either, and no read ever will be.
        (_NONE_READ, (404, 404), _UNUSABLE),
        # The list read at the save is gone, and the other was never served.
        (_OPENAI_READ, (404, 404), _UNUSABLE),
        # The Base URL now resolves to an address a read may not use, ...
        (_BOTH_READ, ("blocked_address", "blocked_address"), _UNUSABLE),
        # ... or redirects elsewhere.
        (_BOTH_READ, (302, 302), _UNUSABLE),
        # Both lists answer with something a read cannot use: larger than it
        # reads, or a rejected request.
        (_BOTH_READ, ("too_large", "too_large"), _UNUSABLE),
        (_BOTH_READ, (400, 422), _UNUSABLE),
        # One list failing for a while may answer the next read, whatever the
        # other did: a 5xx, a rate limit or no answer in time.
        (_OPENAI_READ, (503, 404), _UNAVAILABLE),
        (_BOTH_READ, ("too_large", 429), _UNAVAILABLE),
        (_BOTH_READ, ("unreachable", "endpoint_missing"), _UNAVAILABLE),
        # So may one answering a status no category covers, such as 408, or
        # with something that is not a model list: some gateways send their
        # errors with a 200, passing ones too.
        (_BOTH_READ, (408, 404), _UNAVAILABLE),
        (_BOTH_READ, ("invalid_response", "invalid_response"), _UNAVAILABLE),
        (_OPENAI_READ, ("invalid_response", "endpoint_missing"), _UNAVAILABLE),
    ],
    ids=[
        "no-listing-at-all",
        "listing-gone",
        "blocked-address",
        "redirected",
        "too-large",
        "request-rejected",
        "503-beside-404",
        "429-beside-too-large",
        "unreachable-beside-404",
        "unexpected-status-beside-404",
        "not-a-model-list",
        "not-a-model-list-beside-404",
    ],
)
async def test_a_refresh_that_reads_no_listing_says_whether_trying_again_can_help(
    listings, saved, failures, answer
):
    kind, advice = answer
    listings.answers["gpt-4.1"] = copy.deepcopy(saved)
    store = _Store()
    view = await _create(store)
    before = copy.deepcopy(store.model_connections.rows[view["id"]])
    listings.answers.clear()
    listings.failures = failures

    async with await _client(_settings_app(store)) as client:
        refused = await client.post(f"{PATH}/{view['id']}/refresh-efforts")

    assert refused.status_code == 422, refused.text
    error = refused.json()["detail"]["error"]
    assert error["type"] == kind
    assert "Nothing was changed" in error["message"]
    assert advice in error["message"]
    assert store.model_connections.rows[view["id"]] == before


async def test_a_task_runs_at_a_declared_level_and_stores_it():
    store = _TurnStorage()
    row = _declared_row()
    store.connections.rows[row["id"]] = row
    async with AsyncClient(transport=ASGITransport(app=_turn_app(store)), base_url="http://t") as c:
        chosen = await _create_job(
            c, model="gpt-4.1", model_connection_id=row["id"], reasoning_effort="max"
        )
        auto = await _create_job(
            c, model="gpt-4.1", model_connection_id=row["id"], reasoning_effort="auto"
        )
        omitted = await _create_job(c, model="gpt-4.1", model_connection_id=row["id"])
        refused = await _create_job(
            c, model="gpt-4.1", model_connection_id=row["id"], reasoning_effort="low"
        )

    assert chosen.status_code == 201, chosen.text
    assert chosen.json()["reasoning_effort"] == "max"
    assert store.jobs[chosen.json()["id"]]["reasoning_effort"] == "max"
    assert auto.status_code == omitted.status_code == 201
    assert store.jobs[auto.json()["id"]]["reasoning_effort"] is None
    assert store.jobs[omitted.json()["id"]]["reasoning_effort"] is None
    assert refused.status_code == 400
    error = refused.json()["detail"]["error"]
    assert (error["reason"], error["offered_efforts"]) == (
        "effort_level_unsupported",
        ["high", "max"],
    )
    assert "high, max" in error["message"]


async def test_a_follow_up_inherits_its_level_and_rechecks_it_against_a_new_model():
    connections = FakeModelConnections()
    row = _declared_row(models=("gpt-4.1", "o4-mini"))
    row["model_checks"]["o4-mini"].pop("efforts")
    connections.rows[row["id"]] = row
    parent = _parent(reasoning_effort="max")

    inherited = await _follow_up(connections, parent)
    assert (inherited.reasoning_effort, inherited.reset_reasoning_effort) == (None, False)
    changed = await _follow_up(connections, parent, reasoning_effort="high")
    assert changed.reasoning_effort == "high"

    # o4-mini declares nothing: the inherited ``max`` is refused, not dropped.
    with raises_http() as refused:
        await _follow_up(connections, parent, model="o4-mini", model_connection_id=row["id"])
    assert refused.value.detail["error"]["reason"] == "effort_unknown"
    switched = await _follow_up(
        connections, parent, model="o4-mini", model_connection_id=row["id"], reasoning_effort="auto"
    )
    assert switched.reset_reasoning_effort is True


async def test_a_claim_rechecks_the_level_against_the_current_declaration():
    row = _declared_row()
    store = _ConnectionClaimStore(row, effort="max")
    granted = await _claim(store)
    assert granted.status_code == 200, granted.text
    assert granted.json()["reasoning_effort"] == "max"

    # A later refresh found the provider no longer declares ``max``.
    for entry in row["model_checks"].values():
        for fact in entry["efforts"].values():
            fact["levels"] = ["high"]
    store = _ConnectionClaimStore(row, effort="max")
    refused = await _claim(store)
    assert refused.status_code == 403
    assert refused.json()["detail"]["error"]["reason"] == "effort_level_unsupported"


async def test_config_offers_each_agent_the_declared_levels_it_can_send():
    store = _TurnStorage()
    row = _declared_row()
    for entry in row["model_checks"].values():
        for fact in entry["efforts"].values():
            fact["levels"] = ["minimal", "high", "xhigh", "max"]
    store.connections.rows[row["id"]] = row
    app = _build_app(store)
    app.dependency_overrides[get_owner_directory] = _FakeOwners
    async with AsyncClient(transport=ASGITransport(app=app), base_url="http://t") as client:
        config = (await client.get("/v1/agent/config")).json()

    offers = config["model_connections"][0]["model_efforts"]["gpt-4.1"]
    levels = {runtime: offer["levels"] for runtime, offer in offers.items()}
    assert levels == {
        "claude-code": ["high", "xhigh", "max"],
        "codex": ["minimal", "high", "xhigh", "max"],
        "kilo": ["minimal", "high", "xhigh", "max"],
        "opencode": ["minimal", "high", "xhigh", "max"],
        "pi": ["minimal", "high"],
    }
    assert {offer["status"] for offer in offers.values()} == {"supported"}


#: As a refresh stores a configured HybridInference gateway route's listing
#: (``tests/fixtures/gateway_model_effort_listing``, model ``mapped-reasoner``):
#: three public levels, the same in both listing shapes.
_GATEWAY_MAPPED = {
    protocol: {
        "status": "supported",
        "levels": ["low", "high", "max"],
        "source": "anthropic_models_api"
        if protocol == "anthropic_messages"
        else "models_listing_reasoning",
        "reason": "",
    }
    for protocol in PROTOCOLS
}


def _gateway_row() -> dict[str, Any]:
    row = _connection_row()
    for entry in row["model_checks"].values():
        entry["efforts"] = copy.deepcopy(_GATEWAY_MAPPED)
    return row


async def test_a_configured_gateway_connection_offers_auto_low_high_max_and_stores_the_choice():
    store = _TurnStorage()
    row = _gateway_row()
    store.connections.rows[row["id"]] = row
    app = _build_app(store)
    app.dependency_overrides[get_owner_directory] = _FakeOwners
    async with AsyncClient(transport=ASGITransport(app=app), base_url="http://t") as client:
        config = (await client.get("/v1/agent/config")).json()
    offers = config["model_connections"][0]["model_efforts"]["gpt-4.1"]
    for runtime in ("claude-code", "codex"):
        assert offers[runtime] == {
            "status": "supported",
            "levels": ["low", "high", "max"],
            "reason": "",
            "source": offers[runtime]["source"],
        }

    async with AsyncClient(transport=ASGITransport(app=_turn_app(store)), base_url="http://t") as c:
        stored = {}
        for level in ("low", "high", "max"):
            created = await _create_job(
                c, model="gpt-4.1", model_connection_id=row["id"], reasoning_effort=level
            )
            assert created.status_code == 201, created.text
            stored[level] = store.jobs[created.json()["id"]]["reasoning_effort"]
        refused = await _create_job(
            c, model="gpt-4.1", model_connection_id=row["id"], reasoning_effort="xhigh"
        )
    # Stored as the public level chosen; the gateway translates it, not the agent.
    assert stored == {"low": "low", "high": "high", "max": "max"}
    assert refused.status_code == 400
    error = refused.json()["detail"]["error"]
    assert (error["reason"], error["offered_efforts"]) == (
        "effort_level_unsupported",
        ["low", "high", "max"],
    )


async def test_a_follow_up_on_a_configured_gateway_keeps_low():
    connections = FakeModelConnections()
    row = _gateway_row()
    connections.rows[row["id"]] = row
    parent = _parent(reasoning_effort="low")
    inherited = await _follow_up(connections, parent)
    assert (inherited.reasoning_effort, inherited.reset_reasoning_effort) == (None, False)
    changed = await _follow_up(connections, parent, reasoning_effort="max")
    assert changed.reasoning_effort == "max"
    with raises_http() as refused:
        await _follow_up(connections, parent, reasoning_effort="medium")
    assert refused.value.detail["error"]["offered_efforts"] == ["low", "high", "max"]

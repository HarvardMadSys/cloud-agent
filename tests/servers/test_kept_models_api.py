"""Offering an owner the models the sign-in provider keeps for this deployment, and adding one.

The routes run through ASGI on the in-memory repository every connection test
uses, with model verification stood in for by the same fake. What the provider
keeps is stood in for at ``kept_by_provider`` (its listings are pinned in
``tests/unit/test_kept_models.py``). What is pinned here: an owner is offered
only what none of their connections lists, and only on their own connections
to the provider; reading the offer writes nothing and spends no hourly check;
and adding one is an ordinary edit that verifies that one model with the
saved key, against the list as it is now, and adds nothing an agent cannot
use.
"""

from __future__ import annotations

from typing import Any

import pytest
from tests.servers.test_model_connections_api import (  # noqa: F401 -- autouse fixtures
    _KEY,
    _UNUSABLE,
    PATH,
    _client,
    _create,
    _encryption,
    _patch,
    _Provider,
    _settings_app,
    _Store,
)

from cloud_agent.application import (
    kept_models,
    model_connection_check as check,
    model_sign_in_secret as secret,
)
from cloud_agent.domain.model_sign_in import KEY_BASE_URL, KEY_SECRET
from cloud_agent_shared.model_connections import MAX_MODELS

KEPT = f"{PATH}/kept-models"
_BASE_URL = "https://models.example/v1"
_SECRET = "s3cret-" + "a" * 32


@pytest.fixture(autouse=True)
def configured(monkeypatch) -> dict[str, str]:
    """The sign-in provider is the connections' provider, and its secret is set."""
    values = {KEY_BASE_URL: _BASE_URL + "/", KEY_SECRET: _SECRET}
    monkeypatch.setattr(secret, "text_setting", lambda key: values.get(key, ""))
    return values


@pytest.fixture(autouse=True)
def verifier(monkeypatch) -> _Provider:
    """Every verification answers Chat Completions working, unless a test says otherwise."""
    fake = _Provider()
    monkeypatch.setattr(check, "verify_model", fake)
    return fake


class _Kept:
    """Stands in for ``kept_by_provider``: what the provider keeps, and each read."""

    def __init__(self) -> None:
        self.models: list[str] = []
        self.reads: list[dict[str, str]] = []

    async def __call__(self, *, base_url: str, api_key: str) -> list[str]:
        self.reads.append({"base_url": base_url, "api_key": api_key})
        return list(self.models)


@pytest.fixture(autouse=True)
def kept(monkeypatch) -> _Kept:
    kept_models.kept_model_cache().clear()
    fake = _Kept()
    monkeypatch.setattr(kept_models, "kept_by_provider", fake)
    yield fake
    kept_models.kept_model_cache().clear()


async def _offers(store: _Store, owner: str = "owner-1") -> list[dict[str, Any]]:
    async with await _client(_settings_app(store, owner)) as client:
        response = await client.get(KEPT)
    assert response.status_code == 200, response.text
    assert response.headers["cache-control"] == "no-store"
    return response.json()["offers"]


async def _add(store: _Store, connection_id: str, model: str, owner: str = "owner-1"):
    async with await _client(_settings_app(store, owner)) as client:
        return await client.post(f"{PATH}/{connection_id}/models", json={"model": model})


def _error(response) -> str:
    body = response.json()
    return (body.get("detail") or body)["error"]["type"]


# -- the offer ------------------------------------------------------------------------


async def test_the_owner_is_offered_what_the_provider_keeps_and_no_connection_lists(kept):
    store = _Store()
    view = await _create(store)
    other = await _create(
        store, name="Elsewhere", base_url="https://other.example/v1", models=["model-x"]
    )
    kept.models = ["kept-b", "gpt-4.1", "model-x", "kept-c"]
    checks = list(store.model_connections.checks)

    offers = await _offers(store)

    assert offers == [
        {
            "connection_id": view["id"],
            "connection_name": "My provider",
            "models": ["kept-b", "kept-c"],
            "room": MAX_MODELS - 2,
        }
    ]
    # Read with the saved key at the saved Base URL; the other provider is not asked.
    assert kept.reads == [{"base_url": _BASE_URL, "api_key": _KEY}]
    assert other["id"] not in {offer["connection_id"] for offer in offers}
    # Reading the offer spends no hourly check and writes nothing.
    assert store.model_connections.checks == checks


async def test_the_provider_is_read_at_most_once_in_a_while(kept):
    store = _Store()
    await _create(store)
    kept.models = ["kept-b"]
    await _offers(store)
    await _offers(store)
    assert len(kept.reads) == 1


async def test_nothing_is_offered_without_the_secret(configured, kept):
    configured[KEY_SECRET] = ""
    store = _Store()
    await _create(store)
    kept.models = ["kept-b"]

    assert await _offers(store) == []
    assert kept.reads == []


async def test_a_disabled_connection_is_offered_nothing(kept):
    store = _Store()
    view = await _create(store)
    await _patch(store, view["id"], {"enabled": False})
    kept.models = ["kept-b"]

    assert await _offers(store) == []
    assert kept.reads == []


async def test_another_owner_is_offered_nothing_of_it(kept):
    store = _Store()
    await _create(store)
    kept.models = ["kept-b"]
    assert await _offers(store, owner="owner-2") == []
    assert kept.reads == []


async def _listed(store: _Store, owner: str = "owner-1") -> dict[str, Any]:
    async with await _client(_settings_app(store, owner)) as client:
        response = await client.get(PATH)
    assert response.status_code == 200, response.text
    return response.json()


async def test_every_answer_says_whether_a_connection_can_be_offered_kept_models(configured, kept):
    """``relayed`` is in each view, so a save that makes a connection eligible says so at once.

    The Models page asks for offers only while an enabled connection is
    relayed; it learns that from the answer to the save itself, not from a
    connection list it read before the save. Saying so reads nothing.
    """
    store = _Store()
    view = await _create(store)
    other = await _create(
        store, name="Elsewhere", base_url="https://other.example/v1", models=["model-x"]
    )
    assert view["relayed"] is True
    assert other["relayed"] is False
    listed = {row["id"]: row["relayed"] for row in (await _listed(store))["connections"]}
    assert listed == {view["id"]: True, other["id"]: False}

    disabled = await _patch(store, view["id"], {"enabled": False})
    assert disabled.status_code == 200, disabled.text
    assert disabled.json()["relayed"] is True
    enabled = await _patch(store, view["id"], {"enabled": True})
    assert enabled.status_code == 200, enabled.text
    assert (enabled.json()["enabled"], enabled.json()["relayed"]) == (True, True)

    # Without the secret nothing is relayed, so nothing is offered either.
    configured[KEY_SECRET] = ""
    assert [row["relayed"] for row in (await _listed(store))["connections"]] == [False, False]
    assert kept.reads == []


# -- adding one -------------------------------------------------------------------------


async def test_adding_an_offered_model_verifies_it_with_the_saved_key(kept, verifier):
    store = _Store()
    view = await _create(store)
    verifier.calls.clear()
    kept.models = ["kept-b"]
    checks = len(store.model_connections.checks)

    response = await _add(store, view["id"], "kept-b")

    assert response.status_code == 200, response.text
    assert response.json()["models"] == ["gpt-4.1", "openai/gpt-4.1", "kept-b"]
    # That one model is verified, at the saved Base URL with the saved key: one check.
    assert verifier.calls == [{"base_url": _BASE_URL, "api_key": _KEY, "model": "kept-b"}]
    assert len(store.model_connections.checks) == checks + 1
    # It is listed now, so it is no longer offered.
    assert await _offers(store) == []


async def test_a_model_already_listed_changes_nothing(verifier):
    store = _Store()
    view = await _create(store)
    verifier.calls.clear()
    checks = len(store.model_connections.checks)

    response = await _add(store, view["id"], " gpt-4.1 ")

    assert response.status_code == 200, response.text
    assert response.json()["models"] == ["gpt-4.1", "openai/gpt-4.1"]
    assert verifier.calls == []
    assert len(store.model_connections.checks) == checks


async def test_a_model_no_agent_can_use_is_not_added(verifier):
    store = _Store()
    view = await _create(store)
    verifier.answers["kept-b"] = _UNUSABLE

    response = await _add(store, view["id"], "kept-b")

    assert response.status_code == 422
    assert _error(response) == "model_connection_verification_failed"
    assert store.model_connections.rows[view["id"]]["models"] == ["gpt-4.1", "openai/gpt-4.1"]


async def test_a_full_connection_is_refused_before_any_check(verifier):
    store = _Store()
    view = await _create(store, models=[f"model-{n}" for n in range(MAX_MODELS)])
    verifier.calls.clear()
    checks = len(store.model_connections.checks)

    response = await _add(store, view["id"], "kept-b")

    assert response.status_code == 422
    assert _error(response) == "model_connection_full"
    assert verifier.calls == []
    assert len(store.model_connections.checks) == checks


async def test_a_model_on_another_connection_is_refused(verifier):
    store = _Store()
    view = await _create(store)
    await _create(store, name="Elsewhere", base_url="https://other.example/v1", models=["kept-b"])
    verifier.calls.clear()

    response = await _add(store, view["id"], "kept-b")

    assert response.status_code == 409
    assert _error(response) == "model_connection_model_taken"
    assert verifier.calls == []


async def test_it_adds_to_the_list_as_it_is_now(verifier):
    store = _Store()
    view = await _create(store)
    # Removed in another tab after the offer was shown.
    await _patch(store, view["id"], {"models": ["gpt-4.1"]})

    response = await _add(store, view["id"], "kept-b")

    assert response.status_code == 200, response.text
    assert response.json()["models"] == ["gpt-4.1", "kept-b"]


async def test_a_change_made_while_it_was_verified_stands(verifier):
    store = _Store()
    view = await _create(store)
    rows = store.model_connections.rows

    async def remove_meanwhile(kwargs):
        rows[view["id"]]["models"] = ["gpt-4.1"]
        verifier.during = None

    verifier.during = remove_meanwhile
    response = await _add(store, view["id"], "kept-b")

    assert response.status_code == 409
    assert _error(response) == "model_connection_changed"
    assert rows[view["id"]]["models"] == ["gpt-4.1"]


async def test_someone_elses_or_an_unknown_connection_is_not_found(verifier):
    store = _Store()
    view = await _create(store)
    verifier.calls.clear()

    theirs = await _add(store, view["id"], "kept-b", owner="owner-2")
    unknown = await _add(store, "mconn_" + "0" * 32, "kept-b")

    assert theirs.status_code == unknown.status_code == 404
    assert verifier.calls == []


async def test_adding_is_refused_while_connections_are_turned_off(monkeypatch, verifier):
    store = _Store()
    view = await _create(store)
    monkeypatch.setenv("AGENT_MODEL_CONNECTIONS_ENABLED", "false")
    verifier.calls.clear()

    response = await _add(store, view["id"], "kept-b")

    assert response.status_code == 403
    assert _error(response) == "model_connections_disabled"
    assert verifier.calls == []


async def test_a_model_id_that_is_not_one_is_refused(verifier):
    store = _Store()
    view = await _create(store)
    verifier.calls.clear()

    response = await _add(store, view["id"], "not a model id")

    assert response.status_code == 422
    error = response.json()["error"]
    assert error["type"] == "invalid_model_connection"
    assert [field["field"] for field in error["fields"]] == ["model"]
    assert verifier.calls == []

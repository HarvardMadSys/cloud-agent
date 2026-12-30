"""A one-click setup that is usable from its first verified model on, and says how far it is."""

from __future__ import annotations

import asyncio
import copy
import json
from typing import Any

import pytest
from tests.servers.test_model_account_api import (  # noqa: F401 -- autouse fixtures
    ACCOUNT,
    _app,
    _client,
    _configure,
    _set_up,
    _Store,
    configured,
    endpoint,
    verifier,
)
from tests.servers.test_model_connections_api import _UNUSABLE, _encryption, _facts  # noqa: F401

from cloud_agent import settings
from cloud_agent.application.models import model_connection_save
from cloud_agent.application.models.model_connections import model_connection_cipher

_STREAM = {"Accept": "text/event-stream"}


class Gate:
    """Holds each model's check until the test lets it end."""

    def __init__(self, *models: str) -> None:
        self._held = {model: asyncio.Event() for model in models}

    async def __call__(self, kwargs: dict[str, Any]) -> None:
        if kwargs["model"] in self._held:
            await self._held[kwargs["model"]].wait()

    def open(self, model: str) -> None:
        self._held[model].set()


def _offer(models: str) -> None:
    settings.reset_settings()
    _configure(**{"model_sign_in.models": models})


async def _until(check: Any) -> None:
    async with asyncio.timeout(5):
        while not check():
            await asyncio.sleep(0.005)


def _models(store: _Store) -> list[str] | None:
    rows = [r for r in store.model_connections.rows.values() if r["deleted_at"] is None]
    return list(rows[0]["models"]) if rows else None


async def test_the_connection_is_there_from_the_first_usable_model_on(verifier):  # noqa: F811
    _offer("slow, quick, broken")
    gate = verifier.during = Gate("slow", "quick", "broken")
    verifier.answers["broken"] = _UNUSABLE
    store = _Store()
    setup = asyncio.create_task(_set_up(store))

    gate.open("broken")
    await asyncio.sleep(0.05)
    assert _models(store) is None  # no agent can use it, so there is nothing to save yet

    gate.open("quick")
    await _until(lambda: _models(store) == ["quick"])
    assert not setup.done()

    gate.open("slow")
    response = await setup
    assert response.status_code == 201, response.text
    # In the operator's order, whichever was found first.
    assert response.json()["connection"]["models"] == ["slow", "quick"]
    assert response.json()["skipped_models"] == ["broken"]
    [row] = store.model_connections.rows.values()
    assert set(row["model_checks"]) == {"slow", "quick"}
    assert row["credential_revision"] == 1
    assert store.model_connections.claimed == {}


async def test_the_owners_own_changes_meanwhile_stand(verifier):  # noqa: F811
    _offer("a, b, c")
    gate = verifier.during = Gate("b", "c")
    store = _Store()
    repo = store.model_connections
    setup = asyncio.create_task(_set_up(store))
    await _until(lambda: _models(store) == ["a"])
    gate.open("b")
    await _until(lambda: _models(store) == ["a", "b"])
    [connection] = repo.rows
    await repo.update_model_connection(
        user_id="owner-1", connection_id=connection, changes={"models": ["b"], "name": "Mine"}
    )
    gate.open("c")

    view = (await setup).json()["connection"]
    # What the owner removed does not come back, and the name they gave stays.
    assert (view["name"], view["models"]) == ("Mine", ["b", "c"])


@pytest.mark.parametrize("change", ["deleted", "new key"])
async def test_nothing_is_added_once_the_connection_is_deleted_or_has_another_key(
    verifier,  # noqa: F811
    change,
):
    _offer("a, b")
    gate = verifier.during = Gate("b")
    store = _Store()
    repo = store.model_connections
    setup = asyncio.create_task(_set_up(store))
    await _until(lambda: _models(store) == ["a"])
    [(connection, row)] = repo.rows.items()
    if change == "deleted":
        await repo.delete_model_connection(user_id="owner-1", connection_id=connection)
    else:
        await repo.commit_verified_update(
            user_id="owner-1",
            connection_id=connection,
            expected=row,
            changes={"api_key_ciphertext": model_connection_cipher().encrypt("sk-another")},
            model_checks={"a": _facts()},
        )
    gate.open("b")
    response = await setup
    if change == "deleted":
        assert response.status_code == 409
        assert response.json()["detail"]["error"]["type"] == "model_sign_in_connection_deleted"
    else:
        assert response.json()["connection"]["models"] == ["a"]
    assert repo.rows[connection]["models"] == ["a"]
    assert repo.claimed == {}


@pytest.mark.parametrize("change", ["deleted", "new key"])
async def test_the_other_models_are_no_longer_checked_with_a_key_the_owner_took_away(
    verifier,  # noqa: F811
    change,
):
    _offer("a, b, asleep")
    gate = verifier.during = Gate("b", "asleep")
    store = _Store()
    repo = store.model_connections
    setup = asyncio.create_task(_set_up(store))
    await _until(lambda: _models(store) == ["a"])
    [(connection, row)] = repo.rows.items()
    if change == "deleted":
        await repo.delete_model_connection(user_id="owner-1", connection_id=connection)
    else:
        row["api_key_ciphertext"] = model_connection_cipher().encrypt("sk-another")
        row["credential_revision"] += 1
    gate.open("b")
    async with asyncio.timeout(5):  # `asleep` never answers
        await setup


async def test_a_check_the_owner_ran_again_meanwhile_stands(verifier):  # noqa: F811
    _offer("a, b")
    gate = verifier.during = Gate("b")
    store = _Store()
    repo = store.model_connections
    setup = asyncio.create_task(_set_up(store))
    await _until(lambda: _models(store) == ["a"])
    [(connection, row)] = repo.rows.items()
    newer = {**_facts(), "checked_at": "2099-01-01T00:00:00Z"}
    await repo.commit_verified_update(
        user_id="owner-1",
        connection_id=connection,
        expected=copy.deepcopy(row),
        changes={},
        model_checks={"a": newer},
    )
    gate.open("b")
    assert (await setup).json()["connection"]["models"] == ["a", "b"]
    assert repo.rows[connection]["model_checks"]["a"]["checked_at"] == "2099-01-01T00:00:00Z"


async def test_a_model_another_connection_took_is_left_to_it(verifier):  # noqa: F811
    _offer("a, b, c")
    gate = verifier.during = Gate("b", "c")
    store = _Store()
    setup = asyncio.create_task(_set_up(store))
    await _until(lambda: _models(store) == ["a"])
    await store.model_connections.create_model_connection(
        user_id="owner-1",
        values={
            "id": "mconn_" + "4" * 32,
            "name": "Elsewhere",
            "base_url": "https://other.example/v1",
            "models": ["b"],
            "api_key_ciphertext": model_connection_cipher().encrypt("sk-other"),
            "model_checks": {"b": _facts()},
        },
    )
    gate.open("b")
    gate.open("c")
    body = (await setup).json()
    assert body["connection"]["models"] == ["a", "c"]
    assert body["skipped_models"] == ["b"]


async def test_a_verification_that_runs_out_of_time_keeps_what_was_saved(
    monkeypatch,
    verifier,  # noqa: F811
):
    monkeypatch.setattr(model_connection_save, "SAVE_TIMEOUT_S", 0.3)
    _offer("a, asleep")
    verifier.during = Gate("asleep")
    response = await _set_up(_Store())
    assert response.status_code == 201, response.text
    assert response.json()["connection"]["models"] == ["a"]
    assert response.json()["skipped_models"] == ["asleep"]


def _events(text: str) -> list[tuple[str, dict[str, Any]]]:
    frames = [frame.split("\n") for frame in text.strip().split("\n\n")]
    return [
        (lines[0].removeprefix("event: "), json.loads(lines[1].removeprefix("data: ")))
        for lines in frames
        if lines[0].startswith("event: ")
    ]


async def test_a_client_that_streams_is_told_each_stage_and_what_is_saved():
    store = _Store()
    async with await _client(_app(store)) as client:
        response = await client.post(ACCOUNT, headers=_STREAM)
    assert response.headers["content-type"].startswith("text/event-stream")
    events = _events(response.text)
    assert events[0] == ("progress", {"stage": "key"})
    progress = [data for name, data in events[1:-1] if name == "progress"]
    assert {update["stage"] for update in progress} == {"models"}
    assert progress[0]["saved"] == []
    assert progress[-1]["saved"] == ["model-a", "model-b"]
    assert [m["state"] for m in progress[-1]["models"]] == ["checked", "checked"]
    name, answer = events[-1]
    assert (name, answer["status"]) == ("answer", 201)
    assert answer["body"]["connection"]["models"] == ["model-a", "model-b"]


async def test_a_refusal_before_the_key_is_asked_for_is_a_plain_answer():
    store = _Store()
    store.model_connections.checks = ["owner-1"] * 20
    async with await _client(_app(store)) as client:
        response = await client.post(ACCOUNT, headers=_STREAM)
    assert response.status_code == 429
    assert response.headers["content-type"].startswith("application/json")

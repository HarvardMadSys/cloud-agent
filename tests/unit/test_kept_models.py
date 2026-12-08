"""What the sign-in provider keeps for this deployment, and what an owner is offered to add.

The provider is an ``httpx.MockTransport`` behind the real listing code, and
the deployment's settings are stood in for as an administrator saved them. What
is pinned: a kept model is one the key is listed with the secret and not
without it; the read sends the secret to the provider's origin only, and its
second listing leaves it out; each connection is read at most once a while,
one read at a time; and an owner is offered only what none of their
connections lists, on connections that could add it.
"""

from __future__ import annotations

import asyncio
from datetime import UTC, datetime, timedelta
from typing import Any

import httpx
import pytest

from cloud_agent.application import kept_models, model_sign_in_secret as secret
from cloud_agent.application.kept_models import (
    CACHE_SECONDS,
    FAILURE_SECONDS,
    MAX_CONNECTIONS,
    KeptModelCache,
    kept_by_provider,
    kept_model_offers,
    readable_connections,
)
from cloud_agent.application.model_connection_check import CheckStop
from cloud_agent.crypto.credential_cipher import CredentialCipherError
from cloud_agent.domain.model_sign_in import KEY_BASE_URL, KEY_SECRET
from cloud_agent_shared.model_connections import MAX_MODELS

_SECRET = "s3cret-" + "a" * 32
_BASE_URL = "https://api.provider.example/v1"
_KEY = "pk-owner-key-0123456789"


@pytest.fixture
def configured(monkeypatch):
    """The provider's Base URL and the deployment's secret, as an administrator saved them."""
    values = {KEY_BASE_URL: _BASE_URL, KEY_SECRET: _SECRET}
    monkeypatch.setattr(secret, "text_setting", lambda key: values.get(key, ""))
    return values


@pytest.fixture(autouse=True)
def _fresh_cache():
    kept_models.kept_model_cache().clear()
    yield
    kept_models.kept_model_cache().clear()


async def _public(host: str, port: int) -> list[str]:
    return ["93.184.216.34"]


class _Listings:
    """The provider's ``GET /models``: what it lists with the secret, and without it."""

    def __init__(
        self,
        with_secret: list[str],
        without: list[str],
        *,
        status_without: int = 200,
    ) -> None:
        self.with_secret = with_secret
        self.without = without
        self.status_without = status_without
        self.requests: list[httpx.Request] = []

    def handle(self, request: httpx.Request) -> httpx.Response:
        self.requests.append(request)
        if "x-application-secret" in request.headers:
            return httpx.Response(200, json={"data": [{"id": m} for m in self.with_secret]})
        if self.status_without != 200:
            return httpx.Response(self.status_without, json={})
        return httpx.Response(200, json={"data": [{"id": m} for m in self.without]})

    def transport(self) -> httpx.MockTransport:
        return httpx.MockTransport(self.handle)


async def _read(listings: _Listings, base_url: str = _BASE_URL) -> list[str]:
    return await kept_by_provider(
        base_url=base_url, api_key=_KEY, resolve=_public, transport=listings.transport()
    )


# -- the read -------------------------------------------------------------------------


@pytest.mark.asyncio
async def test_a_kept_model_is_one_listed_with_the_secret_and_not_without_it(configured) -> None:
    listings = _Listings(["open-a", "kept-b", "open-c", "kept-d"], ["open-a", "open-c"])

    assert await _read(listings) == ["kept-b", "kept-d"]

    # One listing with the secret, then the same one without it; the key both times.
    first, second = listings.requests
    assert first.url == second.url == httpx.URL(_BASE_URL + "/models")
    assert first.headers["x-application-secret"] == _SECRET
    assert "x-application-secret" not in second.headers
    assert first.headers["authorization"] == second.headers["authorization"] == f"Bearer {_KEY}"


@pytest.mark.asyncio
async def test_a_provider_that_keeps_nothing_offers_nothing(configured) -> None:
    listings = _Listings(["open-a", "open-c"], ["open-a", "open-c"])
    assert await _read(listings) == []


@pytest.mark.asyncio
async def test_another_origin_is_never_sent_the_secret(configured) -> None:
    listings = _Listings(["model-a"], ["model-a"])
    assert await _read(listings, base_url="https://other.example/v1") == []
    assert all("x-application-secret" not in r.headers for r in listings.requests)


@pytest.mark.asyncio
async def test_a_listing_that_fails_without_the_secret_says_nothing_is_known(configured) -> None:
    # Refused alone: which models need the secret cannot be told, so none is offered.
    listings = _Listings(["kept-b"], [], status_without=401)
    with pytest.raises(CheckStop):
        await _read(listings)


# -- the cache ------------------------------------------------------------------------


class _Clock:
    def __init__(self) -> None:
        self.now = 1000.0

    def __call__(self) -> float:
        return self.now


class _Reader:
    def __init__(self, *answers: Any) -> None:
        self.answers = list(answers)
        self.calls = 0
        self.gate: asyncio.Event | None = None

    async def __call__(self) -> list[str]:
        self.calls += 1
        if self.gate is not None:
            await self.gate.wait()
        answer = self.answers.pop(0) if len(self.answers) > 1 else self.answers[0]
        if isinstance(answer, BaseException):
            raise answer
        return list(answer)


_CONNECTION = ("mconn_a", 1, _BASE_URL)


@pytest.mark.asyncio
async def test_an_answer_is_kept_until_it_is_due_again() -> None:
    clock = _Clock()
    cache = KeptModelCache(clock=clock)
    reader = _Reader(["kept-b"], ["kept-b", "kept-e"])

    assert await cache.models(_CONNECTION, reader) == ("kept-b",)
    clock.now += CACHE_SECONDS - 1
    assert await cache.models(_CONNECTION, reader) == ("kept-b",)
    assert reader.calls == 1

    clock.now += 1
    assert await cache.models(_CONNECTION, reader) == ("kept-b", "kept-e")
    assert reader.calls == 2


@pytest.mark.asyncio
async def test_a_new_key_or_base_url_is_read_anew() -> None:
    cache = KeptModelCache(clock=_Clock())
    reader = _Reader(["kept-b"])
    await cache.models(_CONNECTION, reader)
    await cache.models(("mconn_a", 2, _BASE_URL), reader)
    await cache.models(("mconn_a", 2, "https://api.provider.example/v2"), reader)
    assert reader.calls == 3


@pytest.mark.parametrize(
    "failure",
    [CheckStop("unreachable"), TimeoutError(), CredentialCipherError("unreadable")],
)
@pytest.mark.asyncio
async def test_a_read_that_fails_offers_nothing_for_a_shorter_while(failure) -> None:
    clock = _Clock()
    cache = KeptModelCache(clock=clock)
    reader = _Reader(failure, ["kept-b"])

    assert await cache.models(_CONNECTION, reader) == ()
    clock.now += FAILURE_SECONDS - 1
    assert await cache.models(_CONNECTION, reader) == ()
    assert reader.calls == 1

    clock.now += 1
    assert await cache.models(_CONNECTION, reader) == ("kept-b",)


@pytest.mark.asyncio
async def test_requests_at_once_share_one_read() -> None:
    cache = KeptModelCache(clock=_Clock())
    reader = _Reader(["kept-b"])
    reader.gate = asyncio.Event()

    waiting = [asyncio.ensure_future(cache.models(_CONNECTION, reader)) for _ in range(3)]
    await asyncio.sleep(0)
    reader.gate.set()

    assert await asyncio.gather(*waiting) == [("kept-b",)] * 3
    assert reader.calls == 1


@pytest.mark.asyncio
async def test_a_request_that_goes_away_does_not_stop_the_read_for_the_others() -> None:
    cache = KeptModelCache(clock=_Clock())
    reader = _Reader(["kept-b"])
    reader.gate = asyncio.Event()

    gone = asyncio.ensure_future(cache.models(_CONNECTION, reader))
    staying = asyncio.ensure_future(cache.models(_CONNECTION, reader))
    await asyncio.sleep(0)
    gone.cancel()
    reader.gate.set()

    assert await staying == ("kept-b",)
    assert reader.calls == 1


@pytest.mark.asyncio
async def test_the_cache_is_bounded(monkeypatch) -> None:
    monkeypatch.setattr(kept_models, "MAX_ENTRIES", 2)
    clock = _Clock()
    cache = KeptModelCache(clock=clock)
    reader = _Reader(["kept-b"])
    for number in range(3):
        await cache.models((f"mconn_{number}", 1, _BASE_URL), reader)
    # The oldest answer made room for the newest.
    await cache.models(("mconn_2", 1, _BASE_URL), reader)
    assert reader.calls == 3
    await cache.models(("mconn_0", 1, _BASE_URL), reader)
    assert reader.calls == 4


# -- which connections are read ---------------------------------------------------------


def _row(number: int, **changes: Any) -> dict[str, Any]:
    return {
        "id": f"mconn_{number}",
        "name": f"Connection {number}",
        "base_url": _BASE_URL,
        "models": [f"model-{number}"],
        "enabled": True,
        "deleted_at": None,
        "api_key_ciphertext": "ciphertext",
        "credential_revision": 1,
        "created_at": datetime(2026, 12, 1, tzinfo=UTC) + timedelta(minutes=number),
        **changes,
    }


def test_only_live_enabled_connections_on_the_providers_origin_are_read(configured) -> None:
    rows = [
        _row(0),
        _row(1, enabled=False),
        _row(2, deleted_at=datetime(2026, 12, 2, tzinfo=UTC)),
        _row(3, base_url="https://other.example/v1"),
        _row(4, api_key_ciphertext=None),
        _row(5, base_url="https://api.provider.example/v2"),
    ]
    assert [row["id"] for row in readable_connections(rows)] == ["mconn_0", "mconn_5"]


def test_without_the_secret_no_connection_is_read(configured) -> None:
    configured[KEY_SECRET] = ""
    assert readable_connections([_row(0)]) == []


def test_at_most_the_first_few_connections_are_read(configured) -> None:
    """The first few as the store lists them: oldest first."""
    rows = [_row(number) for number in range(MAX_CONNECTIONS + 2)]
    assert [row["id"] for row in readable_connections(rows)] == [
        f"mconn_{number}" for number in range(MAX_CONNECTIONS)
    ]


# -- the offer --------------------------------------------------------------------------


@pytest.fixture
def provider(monkeypatch) -> dict[str, list[str]]:
    """What the provider keeps, by key; records the keys it was read with."""
    kept: dict[str, list[str]] = {"_calls": []}

    async def fake(*, base_url: str, api_key: str) -> list[str]:
        kept["_calls"].append(api_key)
        return list(kept.get(api_key, []))

    monkeypatch.setattr(kept_models, "kept_by_provider", fake)
    return kept


@pytest.fixture
def connections_on(monkeypatch):
    monkeypatch.setenv("AGENT_MODEL_CONNECTIONS_ENABLED", "true")


def _key_for(row: dict[str, Any]) -> str:
    return f"key-{row['id']}"


@pytest.mark.asyncio
async def test_an_owner_is_offered_what_none_of_their_connections_lists(
    configured, connections_on, provider
) -> None:
    provider["key-mconn_0"] = ["kept-b", "model-1", "kept-c", "model-0"]
    rows = [_row(0), _row(1, base_url="https://other.example/v1")]

    offers = await kept_model_offers(rows, key_for=_key_for)

    assert len(offers) == 1
    offer = offers[0]
    assert (offer.connection_id, offer.connection_name) == ("mconn_0", "Connection 0")
    # In the provider's order, less what this and every other connection lists.
    assert offer.models == ("kept-b", "kept-c")
    assert offer.room == MAX_MODELS - 1


@pytest.mark.asyncio
async def test_a_connection_with_nothing_new_is_not_offered_anything(
    configured, connections_on, provider
) -> None:
    provider["key-mconn_0"] = ["model-0"]
    assert await kept_model_offers([_row(0)], key_for=_key_for) == []


@pytest.mark.asyncio
async def test_a_full_connection_is_offered_with_no_room(configured, connections_on, provider):
    provider["key-mconn_0"] = ["kept-b"]
    full = _row(0, models=[f"model-{n}" for n in range(MAX_MODELS)])
    [offer] = await kept_model_offers([full], key_for=_key_for)
    assert offer.room == 0


@pytest.mark.asyncio
async def test_the_key_is_read_only_when_the_provider_is(configured, connections_on, provider):
    provider["key-mconn_0"] = ["kept-b"]
    decrypted: list[str] = []

    def key_for(row: dict[str, Any]) -> str:
        decrypted.append(row["id"])
        return _key_for(row)

    await kept_model_offers([_row(0)], key_for=key_for)
    await kept_model_offers([_row(0)], key_for=key_for)
    assert decrypted == ["mconn_0"]
    assert provider["_calls"] == ["key-mconn_0"]


@pytest.mark.asyncio
async def test_nothing_is_offered_while_connections_are_turned_off(
    configured, monkeypatch, provider
) -> None:
    monkeypatch.setenv("AGENT_MODEL_CONNECTIONS_ENABLED", "false")
    provider["key-mconn_0"] = ["kept-b"]
    assert await kept_model_offers([_row(0)], key_for=_key_for) == []
    assert provider["_calls"] == []

"""Setting up models in one click, where the provider makes the owner's account itself.

The provider's account URL is an ``httpx.MockTransport`` behind the real
request; the repository is the in-memory stand-in every connection test uses,
and model verification is their fake. What is pinned: the provider is sent the
application secret, this deployment's host and a random handle, and nothing
that says who the owner is; the same owner is always the same handle; only one
setup of an owner runs at a time, and its claim is given back however it ends;
everything that can be refused without a key is refused before one is asked
for; and the trip's routes and this one each refuse where the other is what is
configured.
"""

from __future__ import annotations

import asyncio
import json
import secrets
from datetime import UTC, datetime, timedelta
from typing import Any

import httpx
import pytest
from fastapi import FastAPI
from httpx import ASGITransport, AsyncClient
from tests.servers.test_model_connections_api import (  # noqa: F401 -- autouse fixtures
    _UNUSABLE,
    FakeModelConnections,
    _encryption,
    _facts,
    _Provider,
)

from cloud_agent import settings
from cloud_agent.api import model_connections as connections_api, model_sign_in as api
from cloud_agent.api._owner_auth import require_agent_owner
from cloud_agent.api.deps import get_storage
from cloud_agent.application import model_connection_check as check, model_sign_in as flow
from cloud_agent.application.model_connections import model_connection_cipher
from cloud_agent.domain.errors import Unavailable

ACCOUNT = "/v1/agent/model-sign-in/account"
_ISSUED_KEY = "pk-issued-for-the-made-account-0123456789"
#: Drawn per run: a fixed value here would read as a committed credential.
_SECRET = secrets.token_urlsafe(32)
_WEB = "https://agents.example.org"
_PROVIDER = {
    "model_sign_in.name": "Example Inference",
    "model_sign_in.base_url": "https://api.provider.example/v1/",
    "model_sign_in.models": "model-a, model-b",
    "model_sign_in.account_url": "https://api.provider.example/v1/auth/accounts",
    "model_sign_in.secret": _SECRET,
}


def _configure(**overrides: str) -> None:
    settings.apply_settings(
        1,
        settings.encode_changes(
            {
                "web_base_url": _WEB,
                "source_control_encryption_key": "model-connection-test-encryption-key-0123",
                **_PROVIDER,
                **overrides,
            }
        ),
    )


@pytest.fixture(autouse=True)
def verifier(monkeypatch) -> _Provider:
    """Every verification answers Chat Completions working, unless a test says otherwise."""
    fake = _Provider()
    monkeypatch.setattr(check, "verify_model", fake)
    return fake


@pytest.fixture(autouse=True)
def configured(monkeypatch):
    monkeypatch.setenv("AGENT_SETTINGS_ENCRYPTION_KEY", "settings-root-key-for-account-tests-01")
    _configure()
    yield
    settings.reset_settings()


class AccountEndpoint:
    """The provider's account URL: records each request and answers as told."""

    def __init__(self) -> None:
        self.requests: list[dict[str, Any]] = []
        self.status = 200
        self.body: Any = {"key": _ISSUED_KEY}

    def handler(self, request: httpx.Request) -> httpx.Response:
        self.requests.append(
            {
                "url": str(request.url),
                "headers": dict(request.headers),
                "json": json.loads(request.content),
            }
        )
        if isinstance(self.body, bytes):
            return httpx.Response(self.status, content=self.body)
        return httpx.Response(self.status, json=self.body)


@pytest.fixture(autouse=True)
def endpoint(monkeypatch) -> AccountEndpoint:
    """The request dials this endpoint instead of the network; the address check passes."""
    account = AccountEndpoint()

    async def public(url, *, resolve=None):
        return None

    monkeypatch.setattr(flow, "guard_base_url", public)
    monkeypatch.setattr(flow, "pinned_transport", lambda: httpx.MockTransport(account.handler))
    return account


class _Store:
    def __init__(self) -> None:
        self.model_connections = FakeModelConnections()
        self.source_control = None
        self.host_pool = None


def _app(store: _Store, owner: str = "owner-1") -> FastAPI:
    app = FastAPI()
    app.include_router(api.router)
    app.include_router(connections_api.router)
    app.dependency_overrides[get_storage] = lambda: store
    app.dependency_overrides[require_agent_owner] = lambda: {"user_id": owner}
    return app


async def _client(app: FastAPI) -> AsyncClient:
    return AsyncClient(transport=ASGITransport(app=app), base_url="http://test")


async def _set_up(store: _Store, owner: str = "owner-1") -> httpx.Response:
    async with await _client(_app(store, owner)) as client:
        return await client.post(ACCOUNT)


def _error(response: httpx.Response) -> str:
    return response.json()["detail"]["error"]["type"]


async def test_one_click_sends_the_secret_and_a_random_handle_and_saves_a_verified_connection(
    endpoint, verifier
):
    store = _Store()
    response = await _set_up(store)

    assert response.status_code == 201, response.text
    assert response.headers["Cache-Control"] == "no-store"
    [request] = endpoint.requests
    assert request["url"] == _PROVIDER["model_sign_in.account_url"]
    assert request["headers"]["x-application-secret"] == _SECRET
    # This deployment's host and the handle, and nothing that says who the owner is.
    assert set(request["json"]) == {"application", "handle"}
    assert request["json"]["application"] == "agents.example.org"
    handle = request["json"]["handle"]
    assert len(handle) == 43
    assert "owner-1" not in json.dumps(request)

    assert _ISSUED_KEY not in response.text
    body = response.json()
    assert body["skipped_models"] == []
    view = body["connection"]
    assert view["name"] == "Example Inference"
    assert view["base_url"] == "https://api.provider.example/v1"
    assert view["models"] == ["model-a", "model-b"]
    assert {(call["api_key"], call["model"]) for call in verifier.calls} == {
        (_ISSUED_KEY, "model-a"),
        (_ISSUED_KEY, "model-b"),
    }
    assert store.model_connections.checks == ["owner-1", "owner-1"]
    stored = store.model_connections.rows[view["id"]]
    assert model_connection_cipher().decrypt(stored["api_key_ciphertext"]) == _ISSUED_KEY
    assert store.model_connections.handles == {"owner-1": handle}
    assert store.model_connections.claimed == {}

    # Set up now: the Models page offers nothing more, and a second click refuses.
    async with await _client(_app(store)) as client:
        listed = (await client.get("/v1/agent/model-connections")).json()
        again = await client.post(ACCOUNT)
    assert listed["sign_in"] is None
    assert again.status_code == 409
    assert _error(again) == "model_sign_in_connected"
    assert len(endpoint.requests) == 1


async def test_an_owner_is_always_the_same_handle_and_two_owners_are_two(endpoint):
    store = _Store()
    first = await _set_up(store)
    assert first.status_code == 201, first.text
    async with await _client(_app(store)) as client:
        deleted = await client.delete(
            f"/v1/agent/model-connections/{first.json()['connection']['id']}"
        )
    assert deleted.status_code == 204, deleted.text

    again = await _set_up(store)
    other = await _set_up(store, owner="owner-2")

    assert again.status_code == 201, again.text
    assert other.status_code == 201, other.text
    handles = [request["json"]["handle"] for request in endpoint.requests]
    assert handles[0] == handles[1]
    assert handles[2] != handles[0]


async def test_a_setup_already_running_refuses_before_anything_is_asked_or_reserved(endpoint):
    store = _Store()
    running = datetime.now(UTC) + timedelta(minutes=5)
    store.model_connections.claimed["owner-1"] = running

    response = await _set_up(store)

    assert response.status_code == 409
    assert _error(response) == "model_sign_in_in_progress"
    assert endpoint.requests == []
    assert store.model_connections.checks == []
    # The running setup's claim is its own to give back.
    assert store.model_connections.claimed == {"owner-1": running}


async def test_a_setup_gives_back_only_its_own_claim(monkeypatch, endpoint):
    store = _Store()
    later = datetime.now(UTC) + timedelta(minutes=20)

    def answer(request: httpx.Request) -> httpx.Response:
        # While this setup waited on the provider, its claim ran out and a
        # second setup took the owner's claim.
        store.model_connections.claimed["owner-1"] = later
        return httpx.Response(200, json={"key": _ISSUED_KEY})

    monkeypatch.setattr(endpoint, "handler", answer)

    response = await _set_up(store)

    assert response.status_code == 201, response.text
    assert store.model_connections.claimed == {"owner-1": later}


class _Trickle(httpx.AsyncByteStream):
    """An answer that sends a byte every few milliseconds and never ends."""

    async def __aiter__(self):
        while True:
            yield b" "
            await asyncio.sleep(0.01)


async def test_a_provider_that_trickles_its_answer_is_given_up_on_as_a_whole(
    monkeypatch, endpoint, verifier
):
    # httpx bounds each wait, and a byte every 10 ms never trips that: only the
    # request's bound in all does.
    monkeypatch.setattr(flow, "_REQUEST_SECONDS", 0.2)
    monkeypatch.setattr(endpoint, "handler", lambda request: httpx.Response(200, stream=_Trickle()))
    store = _Store()

    response = await _set_up(store)

    assert response.status_code == 503
    assert _error(response) == "model_sign_in_unavailable_upstream"
    assert store.model_connections.rows == {}
    assert verifier.calls == []
    assert store.model_connections.claimed == {}


async def test_a_setup_that_outlasts_its_time_saves_nothing_and_gives_the_claim_back(
    monkeypatch, endpoint
):
    monkeypatch.setattr(flow, "SETUP_SECONDS", 0.2)

    async def stalls(**_kwargs: Any) -> dict[str, dict[str, Any]]:
        await asyncio.sleep(30)
        raise AssertionError("the setup's time ran out first")

    monkeypatch.setattr(flow, "verify_endpoint", stalls)
    store = _Store()

    response = await _set_up(store)

    assert response.status_code == 503
    assert _error(response) == "model_sign_in_unavailable_upstream"
    assert len(endpoint.requests) == 1
    assert store.model_connections.rows == {}
    assert store.model_connections.claimed == {}


@pytest.mark.parametrize(
    ("status", "body"),
    [
        (401, {"error": "invalid_client"}),
        (429, {"error": "rate_limited"}),
        (200, {"key": "two words"}),
        (200, {"no": "key"}),
        (200, b"<html>not json</html>"),
        (503, {"key": _ISSUED_KEY}),
    ],
)
async def test_an_answer_without_a_usable_key_saves_nothing_and_gives_the_claim_back(
    endpoint, verifier, status, body
):
    endpoint.status, endpoint.body = status, body
    store = _Store()

    response = await _set_up(store)

    assert response.status_code == 503
    assert _error(response) == "model_sign_in_unavailable_upstream"
    assert "Nothing was saved" in response.json()["detail"]["error"]["message"]
    assert store.model_connections.rows == {}
    assert verifier.calls == []
    assert store.model_connections.claimed == {}


async def test_a_key_no_model_verifies_with_saves_nothing_and_gives_the_claim_back(verifier):
    verifier.answers["model-a"] = _UNUSABLE
    verifier.answers["model-b"] = _UNUSABLE
    store = _Store()

    response = await _set_up(store)

    assert response.status_code == 422
    error = response.json()["detail"]["error"]
    assert error["type"] == "model_connection_verification_failed"
    # The owner never sees the provider's account, so nothing points them there.
    assert "provider" not in error["message"]
    assert store.model_connections.rows == {}
    assert store.model_connections.claimed == {}


async def test_the_hourly_check_limit_refuses_before_a_key_is_asked_for(endpoint):
    store = _Store()
    store.model_connections.checks = ["owner-1"] * 19

    response = await _set_up(store)

    assert response.status_code == 429
    assert _error(response) == "model_connection_check_limit"
    assert endpoint.requests == []
    assert store.model_connections.claimed == {}


async def test_models_on_another_connection_are_left_to_it(endpoint):
    store = _Store()
    await store.model_connections.create_model_connection(
        user_id="owner-1",
        values={
            "id": "mconn_" + "4" * 32,
            "name": "Typed by hand",
            "base_url": "https://other.example/v1",
            "models": ["model-a"],
            "api_key_ciphertext": model_connection_cipher().encrypt("sk-typed"),
            "model_checks": {"model-a": _facts()},
        },
    )

    response = await _set_up(store)

    assert response.status_code == 201, response.text
    assert response.json()["connection"]["models"] == ["model-b"]
    assert response.json()["skipped_models"] == ["model-a"]


async def test_the_offer_says_the_provider_makes_the_account():
    async with await _client(_app(_Store())) as client:
        listed = (await client.get("/v1/agent/model-connections")).json()
    assert listed["sign_in"] == {
        "name": "Example Inference",
        "base_url": "https://api.provider.example/v1",
        "creates_account": True,
    }


async def test_where_the_provider_makes_accounts_the_trip_refuses_and_the_other_way_round(
    endpoint,
):
    store = _Store()
    async with await _client(_app(store)) as client:
        started = await client.post("/v1/agent/model-sign-in")
        finished = await client.post(
            "/v1/agent/model-sign-in/finish", json={"code": "c", "state": "s"}
        )
    assert started.status_code == 404
    assert _error(started) == "model_sign_in_unavailable"
    assert finished.status_code == 404

    settings.reset_settings()
    _configure(
        **{
            "model_sign_in.account_url": "",
            "model_sign_in.authorize_url": "https://console.provider.example/authorize/key",
            "model_sign_in.key_url": "https://console.provider.example/v1/auth/keys",
        }
    )
    response = await _set_up(store)
    assert response.status_code == 404
    assert _error(response) == "model_sign_in_unavailable"
    assert endpoint.requests == []
    assert store.model_connections.handles == {}


@pytest.mark.parametrize(
    "overrides",
    [
        {"model_sign_in.secret": ""},
        {"model_sign_in.account_url": "https://elsewhere.example/v1/auth/accounts"},
        {"web_base_url": ""},
    ],
)
async def test_without_the_secret_its_origin_or_the_web_app_nothing_is_offered_or_asked(
    endpoint, overrides
):
    settings.reset_settings()
    _configure(**overrides)
    store = _Store()
    async with await _client(_app(store)) as client:
        listed = (await client.get("/v1/agent/model-connections")).json()
        response = await client.post(ACCOUNT)
    assert listed["sign_in"] is None
    assert response.status_code == 404
    assert endpoint.requests == []


async def test_switched_off_connections_set_nothing_up(monkeypatch, endpoint):
    monkeypatch.setenv("AGENT_MODEL_CONNECTIONS_ENABLED", "false")
    response = await _set_up(_Store())
    assert response.status_code == 403
    assert _error(response) == "model_connections_disabled"
    assert endpoint.requests == []


async def test_the_account_request_never_dials_an_address_a_sandbox_could_not_reach(
    monkeypatch,
):
    # The real address check, which the autouse endpoint lets every other test past.
    monkeypatch.setattr(flow, "guard_base_url", check.guard_base_url)
    sent: list[httpx.Request] = []
    provider = flow.sign_in_provider()
    assert provider is not None and provider.creates_account

    async def private(host: str, port: int) -> list[str]:
        return ["10.0.0.5"]

    with pytest.raises(Unavailable):
        await flow.request_account_key(
            provider,
            handle=flow.new_account_handle(),
            resolve=private,
            transport=httpx.MockTransport(lambda request: sent.append(request)),
        )
    assert sent == []

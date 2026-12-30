"""One account at a service that both signs people in and serves their models, end to end.

HTTP, real Postgres and the service in memory: it makes accounts for handles, binds a handle
to an account whose owner allowed it, and names the account of each key it issues.
"""

from __future__ import annotations

import itertools
import json
import secrets
from datetime import UTC, datetime, timedelta
from typing import Any
from urllib.parse import parse_qs, urlsplit

import httpx
import jwt
import pytest
from tests.integration.servers.test_provider_sign_in_flow import (
    _ISSUER,
    Provider,
    _browser,
    _configure,
    _continue_with,
    _finish,
    _rows,
    env as env,
    signing_key as signing_key,
)
from tests.servers.test_model_connections_api import _Provider as Verifier
from tests.support.local_accounts import PASSWORD, make_account

from cloud_agent.application.accounts import sign_in_provider as flow
from cloud_agent.application.models import model_connection_check as check, model_sign_in
from cloud_agent.application.models.model_connections import model_connection_cipher
from cloud_agent.domain.errors import Unavailable
from cloud_agent.storage.repositories.account_credentials import _clear_claimants_details

pytestmark = [pytest.mark.dbtest, pytest.mark.asyncio]

_SECRET = secrets.token_urlsafe(32)
_MODELS = {
    "model_sign_in.name": "Example Inference",
    "model_sign_in.base_url": "https://gateway.example/v1",
    "model_sign_in.models": "model-a",
    "model_sign_in.account_url": "https://gateway.example/v1/auth/application-accounts",
    "model_sign_in.secret": _SECRET,
}
_SET_UP = "/v1/agent/model-sign-in/account"


class Service(Provider):
    """The sign-in provider, which also makes accounts for the application's handles."""

    def __init__(self, key: Any) -> None:
        super().__init__(key)
        self.made: dict[str, str] = {}
        self.links: dict[str, str] = {}
        self.keys: dict[str, str] = {}
        self.opened: set[str] = set()
        self.down: set[str] = set()
        #: Actions the service has no address for, as before it could link accounts.
        self.missing: set[str] = set()
        self._numbers = itertools.count(1)

    def token(self, subject: str, **claims: Any) -> str:
        now = datetime.now(UTC)
        body = {
            "iss": _ISSUER,
            "aud": "cloud-agent",
            "sub": subject,
            "iat": now,
            "exp": now + timedelta(minutes=10),
            **claims,
        }
        return jwt.encode(body, self.key, algorithm="RS256", headers={"kid": "k1"})

    def handler(self, request: httpx.Request) -> httpx.Response:
        head, _, action = request.url.path.partition("/application-accounts")
        if head == request.url.path:
            return super().handler(request)
        assert request.headers["x-application-secret"] == _SECRET
        if action in self.missing:
            return httpx.Response(404, json={"detail": "Not Found"})
        if action in self.down:
            return httpx.Response(503, json={})
        body = json.loads(request.content)
        handle = body["handle"]
        if action == "/link":
            if not body["identity_token"]:
                return httpx.Response(400, json={"error": "invalid_grant"})
            claims = jwt.decode(
                body["identity_token"], self.key.public_key(), ["RS256"], audience="cloud-agent"
            )
            if claims.get("scope") != "api_key":
                return httpx.Response(400, json={"error": "invalid_grant"})
            self.links[handle] = claims["sub"]
            return httpx.Response(200, json={"linked": True})
        if action == "/open":
            if handle not in self.links and handle not in self.made:
                return httpx.Response(409, json={"error": "no_account"})
            if handle in self.links or self.made[handle] in self.opened:
                return httpx.Response(409, json={"error": "already_open"})
            url = "https://console.gateway.example/open-account?token=one-time"
            return httpx.Response(200, json={"url": url})
        if body.get("unlink"):
            self.links.pop(handle, None)
        subject = self.links.get(handle)
        if subject is None:
            subject = self.made.setdefault(handle, f"made-{next(self._numbers)}")
        key = f"key-{next(self._numbers)}-for-{subject}-0123456789abcdef"
        self.keys[key] = subject
        return httpx.Response(200, json={"key": key, "identity_token": self.token(subject)})


@pytest.fixture
def provider(signing_key, monkeypatch) -> Service:
    fake = Service(signing_key)

    async def public(url, *, resolve=None):
        return None

    monkeypatch.setattr(model_sign_in, "guard_base_url", public)
    monkeypatch.setattr(
        "cloud_agent.outbound.clients.pinned_transport",
        lambda **_: httpx.MockTransport(fake.handler),
    )
    monkeypatch.setattr(flow, "PROVIDER_KEYS", flow.ProviderKeys())
    monkeypatch.setattr(check, "verify_model", Verifier())
    return fake


async def _owner(app, http: httpx.AsyncClient, email: str) -> str:
    """An approved owner signed in to ``http``, on a deployment where the service is one."""
    _configure(**_MODELS)
    account_id = await make_account(app.state.services.storage, email, admission="approved")
    signed_in = await http.post("/v1/auth/login", json={"identifier": email, "password": PASSWORD})
    assert signed_in.status_code == 200, signed_in.text
    return account_id


async def _link(http: httpx.AsyncClient, provider: Service, subject: str) -> httpx.Response:
    started = await http.post("/v1/auth/provider/link", json={"password": PASSWORD})
    assert started.status_code == 200, started.text
    url = started.json()["authorization_url"]
    # The provider signs what its page asked for into the token.
    provider.claims = {"scope": parse_qs(urlsplit(url).query)["scope"][0]}
    return await _finish(http, *provider.authorize(url, subject))


async def _served_by(app, provider: Service, account_id: str) -> str:
    """The provider account whose key the owner's one connection holds."""
    [row] = await app.state.services.storage.model_connections.list_model_connections(
        user_id=account_id
    )
    return provider.keys[model_connection_cipher().decrypt(row["api_key_ciphertext"])]


async def _models(http: httpx.AsyncClient) -> str:
    answer = await http.get("/v1/auth/provider/account")
    assert answer.status_code == 200, answer.text
    return answer.json()["models"]


async def _unlink(http: httpx.AsyncClient) -> None:
    gone = await http.request("DELETE", "/v1/auth/account/provider", json={"password": PASSWORD})
    assert gone.status_code == 200, gone.text


async def test_one_click_links_the_account_it_makes(env, pool, provider):
    async with _browser(env) as http:
        account_id = await _owner(env, http, "ann@example.org")
        assert await _models(http) == "off"

        saved = await http.post(_SET_UP)

        assert saved.status_code == 201, saved.text
        assert (await http.get("/v1/auth/account")).json()["provider_linked"] is True
        assert await _models(http) == "given"
        assert await _served_by(env, provider, account_id) == "made-1"
    audit = await _rows(
        pool,
        "SELECT details FROM agent_admin_audit_log WHERE target_user_id = $1 "
        "AND action = 'agent.local_account.link_provider'",
        account_id,
    )
    assert [json.loads(row["details"])["by"] for row in audit] == ["model_setup"]


async def test_a_linked_account_serves_the_models(env, provider):
    async with _browser(env) as http:
        account_id = await _owner(env, http, "bo@example.org")
        assert (await _link(http, provider, "own-bo")).json() == {"outcome": "linked"}
        assert await _models(http) == "given"

        assert (await http.post(_SET_UP)).status_code == 201

        assert await _served_by(env, provider, account_id) == "own-bo"
    assert provider.made == {}


async def test_an_owner_moves_their_models_to_an_account_of_their_own(env, provider):
    async with _browser(env) as http:
        account_id = await _owner(env, http, "cat@example.org")
        assert (await http.post(_SET_UP)).status_code == 201
        await _unlink(http)
        assert await _models(http) == "off"

        assert (await _link(http, provider, "own-cat")).status_code == 200

        # The same connection, on the other account from its next request on.
        assert await _served_by(env, provider, account_id) == "own-cat"
        assert await _models(http) == "given"


async def test_after_an_unlink_one_click_comes_back_to_the_account_it_made(env, pool, provider):
    async with _browser(env) as http:
        account_id = await _owner(env, http, "di@example.org")
        assert (await _link(http, provider, "own-di")).status_code == 200
        await _unlink(http)

        assert (await http.post(_SET_UP)).status_code == 201

        assert await _served_by(env, provider, account_id) == "made-1"
        assert (await http.get("/v1/auth/account")).json()["provider_linked"] is True
        assert await _models(http) == "given"


async def test_an_account_linked_without_the_permission_is_asked_for_it(env, provider):
    async with _browser(env) as http:
        account_id = await _owner(env, http, "eve@example.org")
        provider.down = {"/link"}
        assert (await _link(http, provider, "own-eve")).json() == {"outcome": "linked"}
        assert await _models(http) == "needed"

        refused = await http.post(_SET_UP)
        assert refused.status_code == 409
        assert refused.json()["detail"]["error"]["type"] == "model_account_permission_needed"
        assert provider.made == {}, "no second account is made behind the linked one"

        provider.down = set()
        # Only the account that is linked can be allowed.
        other = await _link(http, provider, "own-another")
        assert other.status_code == 409
        assert (await _link(http, provider, "own-eve")).status_code == 200
        assert (await http.post(_SET_UP)).status_code == 201
        assert await _served_by(env, provider, account_id) == "own-eve"


async def test_a_connection_added_by_hand_keeps_its_key(env, provider):
    async with _browser(env) as http:
        account_id = await _owner(env, http, "flo@example.org")
        # A link that failed leaves a handle behind, and no setup.
        provider.down = {"/link"}
        await _link(http, provider, "own-flo")
        provider.down = set()
        added = await http.post(
            "/v1/agent/model-connections",
            json={
                "name": "Mine",
                "base_url": _MODELS["model_sign_in.base_url"],
                "api_key": "a-key-of-my-own-0123456789",
                "models": ["model-a"],
            },
        )
        assert added.status_code == 201, added.text
        assert (await _link(http, provider, "own-flo")).status_code == 200
        [row] = await env.state.services.storage.model_connections.list_model_connections(
            user_id=account_id
        )
        key = model_connection_cipher().decrypt(row["api_key_ciphertext"])
        assert key == "a-key-of-my-own-0123456789"


async def test_an_owner_opens_the_account_made_for_them(env, provider):
    async with _browser(env) as http:
        await _owner(env, http, "gus@example.org")
        early = await http.post("/v1/auth/provider/open", json={"password": PASSWORD})
        assert early.status_code == 409
        await http.post(_SET_UP)
        assert (await http.post("/v1/auth/provider/open", json={})).status_code == 400

        opened = await http.post("/v1/auth/provider/open", json={"password": PASSWORD})
        assert opened.json() == {
            "authorization_url": "https://console.gateway.example/open-account?token=one-time"
        }
        provider.opened.add("made-1")
        again = await http.post("/v1/auth/provider/open", json={"password": PASSWORD})
        assert again.json() == {"authorization_url": "https://console.gateway.example/"}


async def test_the_provider_signs_nobody_up_where_accounts_are_made_here(env, pool, provider):
    _configure(**{"sign_in_provider.create_accounts": False})
    async with _browser(env) as http:
        options = (await http.get("/v1/auth/options")).json()
        assert options["sign_in_provider"] == {"name": "Example Inference"}
        assert options["provider_signup_enabled"] is False
        refused = await _continue_with(http, provider, "stranger")
        assert refused.status_code == 403
        assert refused.json()["detail"]["error"]["type"] == "provider_not_linked_here"
    assert await _rows(pool, "SELECT 1 FROM agent_local_accounts") == []


async def test_two_services_are_kept_apart(env, provider):
    async with _browser(env) as http:
        await _owner(env, http, "hal@example.org")
        _configure(**{**_MODELS, "sign_in_provider.token_url": "https://id.example/token"})
        assert (await http.post(_SET_UP)).status_code == 201
        assert (await http.get("/v1/auth/account")).json()["provider_linked"] is False
        started = await http.post("/v1/auth/provider/link", json={"password": PASSWORD})
        assert "scope" not in parse_qs(urlsplit(started.json()["authorization_url"]).query)


async def test_an_account_nobody_opened_is_no_way_in(env, pool, provider):
    """Before the first sign-in with it, giving up the phone would lock the owner out."""
    async with _browser(env) as http:
        account_id = await _owner(env, http, "ida@example.org")
        assert (await http.post(_SET_UP)).status_code == 201
        accounts = env.state.services.storage.local_accounts
        await accounts.bind_phone(account_id=account_id, phone="+15550100123")
        async with pool.acquire() as conn:
            await conn.execute(
                "DELETE FROM agent_local_password_credentials WHERE account_id = $1", account_id
            )
        remove = {"account_id": account_id, "keep_session_id": None}
        assert await accounts.remove_phone(**remove) == "last_method"

        assert (await _continue_with(http, provider, "made-1")).json()["outcome"] == "signed_in"

        assert await accounts.remove_phone(**remove) == "removed"


async def test_a_service_that_cannot_link_still_sets_a_linked_owner_up(env, provider):
    provider.missing = {"/link", "/open"}
    async with _browser(env) as http:
        account_id = await _owner(env, http, "jo@example.org")
        assert (await _link(http, provider, "own-jo")).json() == {"outcome": "linked"}
        assert (await http.post(_SET_UP)).status_code == 201
        assert await _served_by(env, provider, account_id) == "made-1"


async def test_a_token_that_cannot_be_checked_forgets_nothing(env, provider, monkeypatch):
    async with _browser(env) as http:
        account_id = await _owner(env, http, "kim@example.org")
        assert (await http.post(_SET_UP)).status_code == 201
        connections = env.state.services.storage.model_connections
        [row] = await connections.list_model_connections(user_id=account_id)
        await http.delete(f"/v1/agent/model-connections/{row['id']}")

        async def unchecked(*_args: Any, **_kwargs: Any) -> str:
            raise Unavailable("provider_sign_in_unavailable", "down")

        with monkeypatch.context() as outage:
            outage.setattr(flow, "verified_subject", unchecked)
            assert (await http.post(_SET_UP)).status_code == 503
        assert await _models(http) == "given"
        assert (await http.post(_SET_UP)).status_code == 201
        assert await _served_by(env, provider, account_id) == "made-1"


async def test_an_account_linked_during_a_setup_is_not_left_behind(env, provider, monkeypatch):
    async with _browser(env) as http:
        account_id = await _owner(env, http, "lee@example.org")
        request_key = model_sign_in.request_account_key

        async def slow(*args: Any, **kwargs: Any) -> Any:
            await _link(http, provider, "own-lee")
            return await request_key(*args, **kwargs)

        with monkeypatch.context() as during:
            during.setattr(model_sign_in, "request_account_key", slow)
            assert (await http.post(_SET_UP)).status_code == 409
        connections = env.state.services.storage.model_connections
        assert await connections.list_model_connections(user_id=account_id) == []
        assert await _models(http) == "needed"
        assert (await _link(http, provider, "own-lee")).status_code == 200
        assert (await http.post(_SET_UP)).status_code == 201
        assert await _served_by(env, provider, account_id) == "own-lee"


async def test_an_account_disconnected_at_the_service_is_asked_for_again(env, provider):
    async with _browser(env) as http:
        await _owner(env, http, "mia@example.org")
        assert (await _link(http, provider, "own-mia")).status_code == 200
        provider.links.clear()
        gone = await http.post("/v1/auth/provider/open", json={"password": PASSWORD})
        assert gone.status_code == 409
        assert gone.json()["detail"]["error"]["type"] == "model_account_permission_needed"
        assert await _models(http) == "needed"


async def test_an_address_taken_back_leaves_the_claimants_account_behind(env, pool, provider):
    """The claimant can open the account their setup made: no model of the holder runs on it."""
    async with _browser(env) as http:
        account_id = await _owner(env, http, "ned@example.org")
        assert (await http.post(_SET_UP)).status_code == 201
    async with pool.acquire() as conn, conn.transaction():
        await _clear_claimants_details(conn, account_id)
    connections = env.state.services.storage.model_connections
    assert await connections.list_model_connections(user_id=account_id) == []
    assert await _rows(pool, "SELECT 1 FROM agent_model_account_handles") == []

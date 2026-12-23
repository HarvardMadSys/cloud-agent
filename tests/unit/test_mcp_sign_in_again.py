"""Signing in to a server again, after its issuer may have dropped the client it knew us by."""

from __future__ import annotations

import json
from typing import TYPE_CHECKING, Any
from urllib.parse import parse_qs, urlsplit

import httpx
import pytest
from tests.unit.test_mcp_connections_api import _ENCRYPTION_KEY, FakeStore, _client, _seed

from cloud_agent.mcp import net_policy, transports
from cloud_agent.mcp.registry import oauth_cipher

if TYPE_CHECKING:
    from fastapi.testclient import TestClient

_ISSUER = "https://auth.example.com"
_URL = "https://mcp.example.com/mcp"


class Issuer:
    """An authorization server that registers clients, and may forget them."""

    def __init__(self) -> None:
        self.known: set[str] = set()
        self.secrets: dict[str, str] = {}
        self.registered = 0
        self.registers = True
        #: What a registration is answered with, in place of a client.
        self.registration_answer: httpx.Response | httpx.HTTPError | None = None
        #: What every token request is answered with, in place of a decision.
        self.token_answer: httpx.Response | httpx.HTTPError | None = None
        self.client_secret: str | None = None

    def __call__(self, request: httpx.Request) -> httpx.Response:
        path = request.url.path
        if path.startswith("/.well-known/oauth-protected-resource"):
            return httpx.Response(200, json={"resource": _URL, "authorization_servers": [_ISSUER]})
        if path.startswith("/.well-known/"):
            return httpx.Response(200, json=self._metadata())
        if path == "/register":
            if isinstance(self.registration_answer, httpx.HTTPError):
                raise self.registration_answer
            if self.registration_answer is not None:
                return self.registration_answer
            self.registered += 1
            client = f"automatic-{self.registered}"
            self.known.add(client)
            answer = {"client_id": client}
            if self.client_secret:
                answer["client_secret"] = self.client_secret
                answer["token_endpoint_auth_method"] = "client_secret_post"
                self.secrets[client] = self.client_secret
            return httpx.Response(201, json=answer)
        assert path == "/token"
        return self._token(parse_qs(request.content.decode()))

    def _metadata(self) -> dict[str, Any]:
        metadata: dict[str, Any] = {
            "issuer": _ISSUER,
            "authorization_endpoint": f"{_ISSUER}/authorize",
            "token_endpoint": f"{_ISSUER}/token",
            "code_challenge_methods_supported": ["S256"],
            "token_endpoint_auth_methods_supported": ["none", "client_secret_post"],
        }
        if self.registers:
            metadata["registration_endpoint"] = f"{_ISSUER}/register"
        return metadata

    def _token(self, form: dict[str, list[str]]) -> httpx.Response:
        if isinstance(self.token_answer, httpx.HTTPError):
            raise self.token_answer
        if self.token_answer is not None:
            return self.token_answer
        client = form["client_id"][0]
        secret = form.get("client_secret", [None])[0]
        if client not in self.known or secret != self.secrets.get(client):
            return httpx.Response(401, json={"error": "invalid_client"})
        if form["code"][0] != "consented-code":
            return httpx.Response(400, json={"error": "invalid_grant"})
        return httpx.Response(200, json={"access_token": "access", "refresh_token": "refresh"})


@pytest.fixture()
def issuer(monkeypatch: pytest.MonkeyPatch) -> Issuer:
    monkeypatch.setenv("AGENT_SOURCE_CONTROL_ENCRYPTION_KEY", _ENCRYPTION_KEY)
    monkeypatch.setenv("AGENT_MCP_PUBLIC_BASE_URL", "https://agents.example.com/api")
    built = Issuer()

    async def resolved(*_: Any) -> None:
        return None

    for module in (net_policy, transports):
        monkeypatch.setattr(module, "resolve_checked", resolved)
    monkeypatch.setattr(
        transports,
        "pinned_client",
        lambda timeout: httpx.AsyncClient(transport=httpx.MockTransport(built), timeout=timeout),
    )
    return built


@pytest.fixture()
def store() -> FakeStore:
    return FakeStore()


def _connection(store: FakeStore, **overrides: Any) -> int:
    row = {"url": _URL, "auth_kind": "oauth", "auth_config": {}, "access_token_ciphertext": None}
    return _seed(store, **{**row, **overrides})


def _start(client: TestClient, connection_id: int, **supplied: str) -> dict[str, str]:
    """Press Sign in, and return the query the browser takes to the issuer."""
    response = client.post(
        f"/v1/agent/mcp/connections/{connection_id}/authorize", json=supplied or None
    )
    assert response.status_code == 200, response.text
    query = parse_qs(urlsplit(response.json()["authorization_url"]).query)
    return {key: values[0] for key, values in query.items()}


def _sign_in(client: TestClient, connection_id: int, **supplied: str) -> str:
    """Sign in to the end, and return the client id it was done as."""
    query = _start(client, connection_id, **supplied)
    callback = client.get(
        f"/v1/agent/mcp/oauth/callback/{connection_id}",
        params={"state": query["state"], "code": "consented-code"},
        follow_redirects=False,
    )
    assert "mcp_authorized=1" in callback.headers["location"], callback.headers["location"]
    return query["client_id"]


def test_a_client_registered_for_one_sign_in_is_not_offered_at_the_next(issuer, store) -> None:
    """The issuer dropped it, as one does with an idle client or when its store is reset."""
    connection_id = _connection(store)
    with _client(store) as client:
        assert _sign_in(client, connection_id) == "automatic-1"
        for client_id in ("automatic-2", "automatic-3"):
            issuer.known.clear()
            assert _sign_in(client, connection_id) == client_id
    row = store.connections[connection_id]
    assert row["registration"] == "dcr"
    assert row["auth_config"]["client_id"] == "automatic-3"


def test_an_automatic_client_is_used_again_where_none_can_be_registered(issuer, store) -> None:
    """The issuer no longer registers clients, and the one it registered may still work."""
    connection_id = _connection(store)
    with _client(store) as client:
        _sign_in(client, connection_id)
        issuer.registers = False
        assert _start(client, connection_id)["client_id"] == "automatic-1"


@pytest.mark.parametrize("secret", [None, "issued-secret"], ids=["public", "confidential"])
@pytest.mark.parametrize(
    "answer",
    [
        httpx.Response(429, text="slow down"),
        httpx.Response(400, json={"error": "invalid_client_metadata"}),
        httpx.Response(503),
        httpx.ConnectError("refused"),
        httpx.Response(201, json={}),
    ],
    ids=["rate-limited", "client-limit", "outage", "unreachable", "no-client"],
)
def test_an_automatic_client_is_used_again_while_registering_fails(
    issuer, store, answer, secret
) -> None:
    """It still works, so a limit on registrations does not stop its owner from signing in."""
    issuer.client_secret = secret
    connection_id = _connection(store)
    with _client(store) as client:
        _sign_in(client, connection_id)
        issuer.registration_answer = answer
        assert _sign_in(client, connection_id) == "automatic-1"
        # It is still the automatic one, which the next sign-in replaces.
        assert store.connections[connection_id]["registration"] == "dcr"
        issuer.registration_answer = None
        assert _sign_in(client, connection_id) == "automatic-2"


@pytest.mark.parametrize("why", ["forgotten", "secret-refused"])
def test_a_stored_client_of_no_use_leaves_the_registrations_failure(issuer, store, why) -> None:
    """The issuer's error page would say less than the reason it registers none."""
    issuer.client_secret = "issued-secret" if why == "secret-refused" else None
    connection_id = _connection(store)
    with _client(store) as client:
        _sign_in(client, connection_id)
        issuer.registration_answer = httpx.Response(429)
        if why == "forgotten":
            issuer.known.clear()
        else:
            issuer.secrets["automatic-1"] = "another-secret"
        response = client.post(f"/v1/agent/mcp/connections/{connection_id}/authorize")
    assert response.status_code == 400
    assert "answered 429 to registration" in response.text


def test_a_client_its_owner_supplied_is_kept(issuer, store) -> None:
    """Also at an issuer that would register one, and also when the sign-in was not finished."""
    issuer.known.add("the-owners")
    connection_id = _connection(store)
    with _client(store) as client:
        _sign_in(client, connection_id)
        _start(client, connection_id, client_id="the-owners")
        assert _start(client, connection_id)["client_id"] == "the-owners"
        assert _sign_in(client, connection_id) == "the-owners"
        assert _start(client, connection_id)["client_id"] == "the-owners"
    assert issuer.registered == 1


def test_a_confidential_client_is_kept_whatever_the_issuer_says(issuer, store) -> None:
    """``invalid_client`` may be about its secret, which its owner can correct."""
    connection_id = _connection(
        store,
        auth_config={"client_id": "the-owners"},
        client_secret_ciphertext=oauth_cipher(_ENCRYPTION_KEY).encrypt("secret"),
        registration="preregistered",
    )
    with _client(store) as client:
        assert _start(client, connection_id)["client_id"] == "the-owners"
    assert issuer.registered == 0


@pytest.mark.parametrize("known", [True, False])
def test_a_row_that_does_not_say_whose_client_it_holds_asks_the_issuer(
    issuer, store, known: bool
) -> None:
    """A second sign-in once stored an automatic client as one the owner supplied."""
    if known:
        issuer.known.add("either")
    connection_id = _connection(
        store, auth_config={"client_id": "either"}, registration="preregistered"
    )
    with _client(store) as client:
        assert _sign_in(client, connection_id) == ("either" if known else "automatic-1")
    assert store.connections[connection_id]["registration"] == ("preregistered" if known else "dcr")


@pytest.mark.parametrize(
    "answer",
    [
        httpx.ConnectError("refused"),
        httpx.Response(503, json={"error": "invalid_client"}),
        httpx.Response(429, text="slow down"),
        httpx.Response(400, json={"error": "invalid_request"}),
        httpx.Response(400, json=["invalid_client"]),
    ],
    ids=["unreachable", "outage", "rate-limited", "another-error", "not-an-object"],
)
def test_only_a_plain_answer_replaces_such_a_client(issuer, store, answer) -> None:
    issuer.token_answer = answer
    connection_id = _connection(
        store, auth_config={"client_id": "either"}, registration="preregistered"
    )
    with _client(store) as client:
        assert _start(client, connection_id)["client_id"] == "either"
    assert issuer.registered == 0


def test_a_replaced_clients_secret_is_not_kept_for_the_next_client(issuer, store) -> None:
    """Some issuers give a secret to a client that asked for none, and may stop doing so."""
    issuer.client_secret = "first-secret"
    connection_id = _connection(store)
    with _client(store) as client:
        _sign_in(client, connection_id)
        assert store.connections[connection_id]["client_secret_ciphertext"]
        issuer.client_secret = None
        _sign_in(client, connection_id)
    assert store.connections[connection_id]["client_secret_ciphertext"] is None
    assert "first-secret" not in json.dumps(store.connections[connection_id], default=str)

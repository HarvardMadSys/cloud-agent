"""Signing in to a server again, after its issuer may have dropped the client it knew us by."""

from __future__ import annotations

import asyncio
import json
from typing import TYPE_CHECKING, Any
from urllib.parse import parse_qs, urlsplit

import httpx
import pytest
from fastapi import HTTPException
from tests.support.observers import open_streams
from tests.unit.test_mcp_connections_api import (
    _ENCRYPTION_KEY,
    _OWNER,
    FakeStore,
    _client,
    _seed,
)

from cloud_agent.api._stream_slots import MCP_SIGN_IN_SLOTS
from cloud_agent.api.mcp_authorization import authorize_connection
from cloud_agent.mcp import transports
from cloud_agent.mcp.registry import oauth_cipher
from cloud_agent.outbound import addresses

if TYPE_CHECKING:
    from fastapi.testclient import TestClient

_ISSUER = "https://auth.example.com"
_URL = "https://mcp.example.com/mcp"


class Issuer:
    """An authorization server that registers clients, and may forget them."""

    def __init__(self) -> None:
        self.url = _ISSUER
        #: Every request to this issuer: its host, and what it sent.
        self.received: list[tuple[str, str]] = []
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
        credentials = request.headers.get("authorization", "") + request.content.decode()
        self.received.append((str(request.url.host), credentials))
        if path.startswith("/.well-known/oauth-protected-resource"):
            return httpx.Response(200, json={"resource": _URL, "authorization_servers": [self.url]})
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
        if str(request.url) == _URL:  # Its server, which names nothing to a caller with no token.
            return httpx.Response(401)
        assert path == "/token"
        return self._token(parse_qs(request.content.decode()))

    def _metadata(self) -> dict[str, Any]:
        metadata: dict[str, Any] = {
            "issuer": self.url,
            "authorization_endpoint": f"{self.url}/authorize",
            "token_endpoint": f"{self.url}/token",
            "code_challenge_methods_supported": ["S256"],
            "token_endpoint_auth_methods_supported": ["none", "client_secret_post"],
        }
        if self.registers:
            metadata["registration_endpoint"] = f"{self.url}/register"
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

    for module in (addresses, transports):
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


async def test_an_account_starts_two_sign_ins_at_a_time(
    issuer, store, monkeypatch: pytest.MonkeyPatch
) -> None:
    """One can be started again while the server keeps the first waiting."""
    connection_id = _connection(store)
    waiting, answered = asyncio.Semaphore(0), asyncio.Event()

    async def slow(*_: Any) -> None:
        waiting.release()
        await answered.wait()

    monkeypatch.setattr(transports, "resolve_checked", slow)

    def start() -> asyncio.Task[Any]:
        return asyncio.create_task(
            authorize_connection(connection_id, user={"user_id": _OWNER}, store=store)
        )

    first, second = start(), start()
    for _ in range(2):
        await asyncio.wait_for(waiting.acquire(), timeout=10)
    with pytest.raises(HTTPException) as refused:
        await asyncio.wait_for(start(), timeout=10)
    assert (refused.value.status_code, refused.value.headers) == (429, {"Retry-After": "5"})
    assert refused.value.detail["error"]["type"] == "too_many_mcp_sign_ins"

    first.cancel()
    with pytest.raises(asyncio.CancelledError):
        await first
    answered.set()
    assert (await second).authorization_url
    assert open_streams(MCP_SIGN_IN_SLOTS, _OWNER) == 0


def test_a_server_that_answers_at_too_great_length_is_refused_in_words(
    issuer, store, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr(transports, "MAX_EXCHANGE_BYTES", 64)
    connection_id = _connection(store)
    with _client(store) as client:
        for _ in range(3):  # A place that a refused start kept would end them with a 429.
            answer = client.post(f"/v1/agent/mcp/connections/{connection_id}/authorize")
            assert answer.status_code == 400
            assert "sent more data than the platform will read" in answer.text


def test_an_automatic_client_is_used_again_where_none_can_be_registered(issuer, store) -> None:
    """The issuer no longer registers clients, and the one it registered may still work."""
    connection_id = _connection(store)
    with _client(store) as client:
        _sign_in(client, connection_id)
        issuer.registers = False
        assert _start(client, connection_id)["client_id"] == "automatic-1"


@pytest.mark.parametrize(
    ("answer", "secret"),
    [
        (httpx.Response(429, text="slow down"), None),
        (httpx.Response(429, text="slow down"), "issued-secret"),
        (httpx.Response(400, json={"error": "invalid_client_metadata"}), None),
        (httpx.Response(503), None),
        (httpx.ConnectError("refused"), None),
        (httpx.Response(201, json={}), None),
    ],
    ids=["rate-limited", "confidential", "client-limit", "outage", "unreachable", "no-client"],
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


_NEW_ISSUER = "https://new-auth.example.com"


def _sent_to_new_issuer(issuer: Issuer) -> str:
    return " ".join(sent for host, sent in issuer.received if host == "new-auth.example.com")


@pytest.mark.parametrize("registering", ["works", "fails"])
def test_a_client_registered_here_is_replaced_when_the_server_changes_issuer(
    issuer, store, registering: str
) -> None:
    """The former one is not offered to the new issuer either while that registers none."""
    issuer.client_secret = "former-secret"
    connection_id = _connection(store)
    with _client(store) as client:
        _sign_in(client, connection_id)
        issuer.url, issuer.client_secret = _NEW_ISSUER, None
        if registering == "fails":
            issuer.registration_answer = httpx.Response(503)
            response = client.post(f"/v1/agent/mcp/connections/{connection_id}/authorize")
            assert response.status_code == 400
        else:
            assert _sign_in(client, connection_id) == "automatic-2"
            row = store.connections[connection_id]
            assert (row["issuer"], row["token_endpoint"]) == (_NEW_ISSUER, f"{_NEW_ISSUER}/token")
            assert row["client_secret_ciphertext"] is None
    assert "former-secret" not in _sent_to_new_issuer(issuer)
    assert "automatic-1" not in _sent_to_new_issuer(issuer)


def test_a_client_its_owner_supplied_is_asked_for_again_when_the_server_changes_issuer(
    issuer, store
) -> None:
    """Its secret belongs to the former issuer, and the new one's never reaches the former."""
    issuer.known.add("the-owners")
    issuer.secrets["the-owners"] = "former-secret"
    connection_id = _connection(store)
    with _client(store) as client:
        _sign_in(client, connection_id, client_id="the-owners", client_secret="former-secret")
        former = dict(store.connections[connection_id])
        issuer.url = _NEW_ISSUER
        asked = client.post(f"/v1/agent/mcp/connections/{connection_id}/authorize").json()
        assert asked["needs_client_id"] is True
        assert "another authorization server" in asked["message"]

        # The same id without a secret: the former secret does not come along.
        issuer.secrets.clear()
        _start(client, connection_id, client_id="the-owners")
        # Until the sign-in ends, a refresh uses the former issuer's endpoint and client.
        held = store.connections[connection_id]
        for column in ("issuer", "token_endpoint", "auth_config", "client_secret_ciphertext"):
            assert held[column] == former[column]
        assert _sign_in(client, connection_id, client_id="the-owners") == "the-owners"
    row = store.connections[connection_id]
    assert row["issuer"] == _NEW_ISSUER
    assert row["client_secret_ciphertext"] is None
    assert "former-secret" not in _sent_to_new_issuer(issuer)


def test_an_unfinished_sign_in_keeps_the_client_to_the_issuer_it_was_supplied_for(
    issuer, store
) -> None:
    connection_id = _connection(store)
    with _client(store) as client:
        _start(client, connection_id, client_id="the-owners", client_secret="former-secret")
        issuer.url = _NEW_ISSUER
        asked = client.post(f"/v1/agent/mcp/connections/{connection_id}/authorize").json()
    assert asked["needs_client_id"] is True
    assert _sent_to_new_issuer(issuer) == ""


def test_a_client_supplied_before_any_issuer_was_found_stays_with_the_first_one(
    issuer, store
) -> None:
    connection_id = _connection(store)
    with _client(store) as client:
        issuer.url = ""
        refused = client.post(
            f"/v1/agent/mcp/connections/{connection_id}/authorize",
            json={"client_id": "the-owners", "client_secret": "the-secret"},
        )
        assert refused.status_code == 400
        issuer.url = _ISSUER
        assert _start(client, connection_id)["client_id"] == "the-owners"
        assert store.connections[connection_id]["issuer"] == _ISSUER
        issuer.url = _NEW_ISSUER
        asked = client.post(f"/v1/agent/mcp/connections/{connection_id}/authorize").json()
    assert asked["needs_client_id"] is True
    assert _sent_to_new_issuer(issuer) == ""


def test_an_address_edited_during_discovery_does_not_start_the_old_ones_sign_in(
    issuer, store, monkeypatch: pytest.MonkeyPatch
) -> None:
    connection_id = _connection(store)
    write = store.set_mcp_client_registration

    async def edited_first(**kwargs: Any) -> bool:
        store.connections[connection_id]["config_revision"] += 1
        return await write(**kwargs)

    monkeypatch.setattr(store, "set_mcp_client_registration", edited_first)
    with _client(store) as client:
        response = client.post(
            f"/v1/agent/mcp/connections/{connection_id}/authorize", json={"client_id": "ours"}
        )
    assert response.status_code == 409

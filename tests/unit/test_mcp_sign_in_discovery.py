"""Signing in to servers that say where to sign in, and register clients, in the ways in use."""

from __future__ import annotations

import base64
import json
from typing import Any
from urllib.parse import parse_qs

import httpx
import pytest
from tests.unit.test_mcp_connections_api import _client
from tests.unit.test_mcp_sign_in_again import (
    _URL,
    Issuer,
    _connection,
    _sign_in,
    issuer as issuer,
    store as store,
)

_ORIGIN = "https://mcp.example.com"
_ELSEWHERE = "https://mcp.example.com/about/sign-in.json"


class Server(Issuer):
    """An MCP server and its issuer, which registers a client only for a method that it lists."""

    def __init__(self) -> None:
        super().__init__()
        self.methods = ["none"]
        #: The resource documents by their address. Any other address is answered with ``missing``.
        self.documents: dict[str, dict[str, Any]] = {}
        self.missing = 404
        #: The ``WWW-Authenticate`` headers of a request without a token.
        self.challenges: list[str] = []
        self.refusal: int | httpx.HTTPError = 401
        self.asked_for: list[str] = []

    def __call__(self, request: httpx.Request) -> httpx.Response:
        url, path = str(request.url), request.url.path
        if url in self.documents:
            return httpx.Response(200, json=self.documents[url])
        if path.startswith("/.well-known/oauth-protected-resource") or url == _ELSEWHERE:
            return httpx.Response(self.missing)
        if url == _URL:
            assert "authorization" not in request.headers
            if isinstance(self.refusal, httpx.HTTPError):
                raise self.refusal
            headers = [("www-authenticate", value) for value in self.challenges]
            return httpx.Response(self.refusal, headers=headers)
        if path.startswith("/.well-known/"):
            if f"{request.url.scheme}://{request.url.host}" != self.url:
                return httpx.Response(404)
            return httpx.Response(200, json=self._metadata())
        if path == "/register" and self.registration_answer is None:
            return self._registered(request)
        if path == "/token" and "authorization" in request.headers:
            encoded = request.headers["authorization"].removeprefix("Basic ")
            _, secret = base64.b64decode(encoded).decode().split(":")
            assert "client_secret_basic" in self.methods
            form = parse_qs(request.content.decode())
            assert "client_secret" not in form, "a secret is sent in one place only"
            return self._token({**form, "client_secret": [secret]})
        return super().__call__(request)

    def _metadata(self) -> dict[str, Any]:
        return {**super()._metadata(), "token_endpoint_auth_methods_supported": self.methods}

    def _registered(self, request: httpx.Request) -> httpx.Response:
        method = json.loads(request.content)["token_endpoint_auth_method"]
        self.asked_for.append(method)
        if method not in self.methods:
            return httpx.Response(400, json={"error": "invalid_client_metadata"})
        self.known.add("c1")
        answer = {"client_id": "c1", "token_endpoint_auth_method": method}
        if method != "none":
            self.secrets["c1"] = answer["client_secret"] = "issued-secret"
        return httpx.Response(201, json=answer)


@pytest.fixture()
def server(monkeypatch: pytest.MonkeyPatch, issuer: Issuer) -> Server:
    from cloud_agent.mcp import transports

    built = Server()
    monkeypatch.setattr(
        transports,
        "pinned_client",
        lambda timeout: httpx.AsyncClient(transport=httpx.MockTransport(built), timeout=timeout),
    )
    return built


def _document(**changes: Any) -> dict[str, Any]:
    return {"resource": _URL, "authorization_servers": ["https://auth.example.com"], **changes}


def _well_known(path: str = "/mcp") -> str:
    return f"{_ORIGIN}/.well-known/oauth-protected-resource{path}"


@pytest.mark.parametrize(
    ("methods", "asked_for"),
    [
        (["client_secret_post", "client_secret_basic"], "client_secret_basic"),
        (["client_secret_post"], "client_secret_post"),
        (["client_secret_post", "none"], "none"),
    ],
)
def test_a_client_is_registered_for_a_method_the_server_lists(
    server, store, methods, asked_for
) -> None:
    """The Python SDK lists the first two for every server that registers clients."""
    server.documents[_well_known()] = _document()
    server.methods = methods
    connection_id = _connection(store)
    with _client(store) as client:
        assert _sign_in(client, connection_id) == "c1"
        assert _sign_in(client, connection_id) == "c1"
    # Registered again for the second sign-in, as every automatic client is.
    assert server.asked_for == [asked_for] * 2
    assert store.connections[connection_id]["client_auth_method"] == asked_for


def _authorize(client: Any, connection_id: int) -> httpx.Response:
    return client.post(f"/v1/agent/mcp/connections/{connection_id}/authorize")


@pytest.mark.parametrize("status", [403, 503])
def test_a_client_with_a_secret_is_asked_for_where_registration_is_refused(
    server, store, status
) -> None:
    server.documents[_well_known()] = _document()
    server.methods = ["client_secret_basic"]
    server.registration_answer = httpx.Response(status)
    with _client(store) as client:
        answer = _authorize(client, _connection(store))
    if status == 403:
        assert answer.json()["needs_client_id"] is True
        assert "Provide a client id and secret" in answer.json()["message"]
    else:
        assert answer.status_code == 400, "an outage is not a reason to register by hand"
        assert "answered 503 to registration" in answer.text


def test_a_client_its_owner_supplied_without_a_secret_is_not_replaced(server, store) -> None:
    server.documents[_well_known()] = _document()
    server.methods = ["client_secret_basic"]
    connection_id = _connection(
        store, auth_config={"client_id": "own"}, registration="preregistered"
    )
    with _client(store) as client:
        answer = _authorize(client, connection_id)
    assert "requires a client secret" in answer.json()["message"]
    assert not server.asked_for


def test_a_server_without_a_resource_document_signs_in_at_its_own_origin(server, store) -> None:
    """MCP before 2025-06-18, which had no such document."""
    server.url = _ORIGIN
    connection_id = _connection(store)
    with _client(store) as client:
        assert _sign_in(client, connection_id) == "c1"
    assert store.connections[connection_id]["issuer"] == _ORIGIN
    assert store.connections[connection_id]["resource"] == _URL


def test_a_server_that_answers_410_has_no_document_either(server, store) -> None:
    server.url, server.missing = _ORIGIN, 410
    with _client(store) as client:
        assert _sign_in(client, _connection(store)) == "c1"


def _refused(server: Server, store: Any) -> None:
    """Nothing is registered at the origin, and nothing is saved, while a document may exist."""
    server.url = _ORIGIN
    connection_id = _connection(store)
    with _client(store) as client:
        answer = _authorize(client, connection_id)
    assert answer.status_code == 400, answer.text
    assert "could not find this server's authorization server metadata" in answer.text
    assert not server.known
    assert not store.connections[connection_id].get("issuer")


@pytest.mark.parametrize("status", [401, 403, 408, 429, 503])
def test_a_well_known_address_that_fails_is_no_sign_that_nothing_is_there(
    server, store, status
) -> None:
    server.missing = status
    _refused(server, store)


@pytest.mark.parametrize(
    "refusal", [403, 429, 503, 307, httpx.ConnectError("refused"), httpx.ReadTimeout("silent")]
)
def test_a_server_that_was_not_heard_may_have_named_a_document(server, store, refusal) -> None:
    server.refusal = refusal
    _refused(server, store)


@pytest.mark.parametrize(
    "document",
    [None, [], _document(resource=f"{_ORIGIN}/other")],
    ids=["missing", "no document", "another resource"],
)
def test_a_named_document_of_no_use_is_not_passed_over(server, store, document) -> None:
    server.challenges = [f'Bearer resource_metadata="{_ELSEWHERE}"']
    if document is not None:
        server.documents[_ELSEWHERE] = document
    _refused(server, store)


def test_a_well_known_address_that_is_named_and_missing_is_not_passed_over(server, store) -> None:
    server.challenges = [f'Bearer resource_metadata="{_well_known()}"']
    _refused(server, store)


def test_a_document_that_describes_the_origin_is_refused(server, store) -> None:
    server.documents[_well_known("")] = _document(resource=_ORIGIN)
    _refused(server, store)


@pytest.mark.parametrize(
    "address",
    [
        "https://mcp.example.com/a\x01b",
        "https://mcp.example.com/" + "a" * 70_000,
        "https://xn--a.example.com/x",
        "https://xn--zz--9999.example.com/x",
        "https://[x",
        "/about/sign-in.json",
    ],
    ids=["control", "long", "bad-codepoint", "bad-label", "no-url", "relative"],
)
def test_an_address_nobody_can_ask_is_refused_in_words(server, store, address) -> None:
    server.challenges = [f'Bearer resource_metadata="{address}"']
    _refused(server, store)


@pytest.mark.parametrize(
    "challenges",
    [
        [f'Bearer error="invalid_token", resource_metadata="{_ELSEWHERE}", scope="a b"'],
        [f"bearer Resource_Metadata={_ELSEWHERE}, realm=mcp"],
        ['Basic realm="old"', f'Bearer resource_metadata = "{_ELSEWHERE}"'],
    ],
    ids=["quoted", "bare", "second-header"],
)
def test_the_document_is_read_where_a_refused_request_names_it(server, store, challenges) -> None:
    server.documents[_ELSEWHERE] = _document()
    server.challenges = challenges
    connection_id = _connection(store)
    with _client(store) as client:
        assert _sign_in(client, connection_id) == "c1"
    assert store.connections[connection_id]["issuer"] == "https://auth.example.com"

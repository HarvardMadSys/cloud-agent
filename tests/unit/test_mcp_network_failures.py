"""A network failure reaches an MCP connection's owner in plain words.

The owner reads these on the connection's card, in a test's result and in a
failed tool call. They used to end in the operating system's or a library's
text -- ``[Errno -2] Name or service not known``, ``All connection attempts
failed``, ``[SSL: CERTIFICATE_VERIFY_FAILED] ... (_ssl.c:1006)`` -- which reads
as a crash and names nothing the owner can change.
"""

from __future__ import annotations

import errno
import json
import socket
import ssl
from typing import Any

import httpx
import pytest
from tests.unit.test_mcp_connections_api import FakeStore, _client, _seed

from cloud_agent.api import mcp_authorization
from cloud_agent.domain.errors import Refused
from cloud_agent.mcp import oauth, oauth_authorization, refresh
from cloud_agent.mcp.models import AuthKind, AuthProfile
from cloud_agent.mcp.net_policy import EgressPolicy, normalize_url
from cloud_agent.mcp.network_failure import network_failure
from cloud_agent.mcp.transports import (
    HttpMetadataFetcher,
    RemoteTransportConfig,
    StreamableHttpTransport,
    TransportError,
    build_client,
)

#: Wording that belongs to the operating system or a library, never to a message.
_RAW = ("errno", "name or service not known", "connect call failed", "all connection", "_ssl.c")
#: A loopback server over plain HTTP: a deployment that runs MCP servers on its
#: own network widens the policy the same way.
_LOCAL = EgressPolicy(allow_private=True, allow_plain_http=True)
_REFUSED = "the connection was refused; check that the server is running at that address"
#: A site's home page, where the MCP server's JSON was expected.
_WEB_PAGE = b"<!doctype html><html><head><title>Example</title></head><body>Welcome</body></html>"
_NOT_JSON = (
    "this address answered with something other than an MCP server's JSON (a web "
    "page, for example): check that it is the MCP server's address"
)


def _plain(message: str) -> str:
    """The message, once it is known to quote nothing raw."""
    assert not any(raw in message.lower() for raw in _RAW), message
    return message


def _from(error: BaseException, cause: BaseException) -> BaseException:
    """``error`` as it arrives, raised from ``cause``."""
    error.__cause__ = cause
    return error


def _verification(code: int, reason: str) -> ssl.SSLCertVerificationError:
    """The certificate failure OpenSSL reports, with its verify result."""
    failure = ssl.SSLCertVerificationError(
        1, f"[SSL: CERTIFICATE_VERIFY_FAILED] certificate verify failed: {reason} (_ssl.c:1006)"
    )
    failure.verify_code = code
    failure.verify_message = reason
    return failure


def _closed_port() -> int:
    """A loopback port nothing listens on, so a dial is refused."""
    with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as probe:
        probe.bind(("127.0.0.1", 0))
        return int(probe.getsockname()[1])


def _transport(
    url: str, policy: EgressPolicy, client: httpx.AsyncClient | None = None
) -> StreamableHttpTransport:
    """A connection to ``url`` with ``client``, or else the client production builds for it."""
    config = RemoteTransportConfig(
        endpoint=normalize_url(url),
        auth=AuthProfile(kind=AuthKind.NONE),
        policy=policy,
        secret=None,
        headers={},
        protocol_version="",
    )
    return StreamableHttpTransport(config, client or build_client(config), owns_client=True)


def _refused_dial() -> BaseException:
    """What httpx raises when every address refused the dial."""
    inner = _from(
        OSError("All connection attempts failed"),
        ConnectionRefusedError(errno.ECONNREFUSED, "Connect call failed ('127.0.0.1', 9)"),
    )
    return _from(httpx.ConnectError("All connection attempts failed"), inner)


@pytest.mark.parametrize(
    ("error", "said"),
    [
        (
            socket.gaierror(socket.EAI_NONAME, "Name or service not known"),
            "that name does not exist or has no address",
        ),
        (
            socket.gaierror(socket.EAI_AGAIN, "Temporary failure in name resolution"),
            "the name could not be looked up right now; try again later",
        ),
        (_refused_dial(), _REFUSED),
        (httpx.ConnectTimeout("timed out"), "the connection was not accepted in time"),
        (
            _from(
                httpx.ConnectError("[Errno 101] Network is unreachable"),
                OSError(errno.ENETUNREACH, "Network is unreachable"),
            ),
            "there is no network route to that address",
        ),
        (
            _from(
                httpx.ReadError("[Errno 104] Connection reset by peer"),
                ConnectionResetError(errno.ECONNRESET, "Connection reset by peer"),
            ),
            "the connection was closed unexpectedly",
        ),
        (httpx.ReadTimeout("The read operation timed out"), "no answer arrived in time"),
        (
            httpx.RemoteProtocolError("Server disconnected without sending a response."),
            "the server ended the connection without a complete answer",
        ),
        (
            _from(httpx.ConnectError("certificate verify failed"), _verification(10, "expired")),
            "its certificate has expired",
        ),
        (
            _from(
                httpx.ConnectError("certificate verify failed"),
                _verification(62, "Hostname mismatch, certificate is not valid for 'a.test'."),
            ),
            "its certificate is not valid for that name",
        ),
        (
            _from(
                httpx.ConnectError("certificate verify failed"),
                _verification(18, "self-signed certificate"),
            ),
            "its certificate is self-signed or from an authority this platform does not trust",
        ),
        (
            # httpx can carry OpenSSL's verdict as text alone.
            httpx.ConnectError(
                "[SSL: CERTIFICATE_VERIFY_FAILED] certificate verify failed: "
                "unable to get local issuer certificate (_ssl.c:1006)"
            ),
            "its certificate could not be verified",
        ),
        (
            _from(
                httpx.ConnectError("[SSL: WRONG_VERSION_NUMBER] wrong version number"),
                ssl.SSLError(1, "[SSL: WRONG_VERSION_NUMBER] wrong version number (_ssl.c:1006)"),
            ),
            "a secure connection could not be set up; check that the address's port serves HTTPS",
        ),
        (
            httpx.ProxyError("[Errno 99] Cannot assign requested address"),
            "the network connection failed",
        ),
    ],
)
def test_each_failure_is_named_in_fixed_words(error: BaseException, said: str) -> None:
    assert _plain(network_failure(error)) == said


def test_the_platforms_own_refusal_of_a_compressed_reply_keeps_its_words() -> None:
    refusal = "the server sent a compressed response despite the request for identity encoding"
    assert network_failure(httpx.DecodingError(refusal)) == refusal


async def test_a_server_name_that_does_not_exist() -> None:
    transport = _transport("https://mcp.example.invalid/mcp", EgressPolicy())
    try:
        with pytest.raises(TransportError) as raised:
            await transport.request("tools/list")
    finally:
        await transport.aclose()
    assert _plain(str(raised.value)) == (
        "mcp.example.invalid could not be resolved: that name does not exist or has no address"
    )
    assert raised.value.kind == "unreachable"


async def test_a_server_that_refuses_the_connection() -> None:
    transport = _transport(f"http://127.0.0.1:{_closed_port()}/mcp", _LOCAL)
    try:
        with pytest.raises(TransportError) as raised:
            await transport.request("tools/list")
    finally:
        await transport.aclose()
    assert _plain(str(raised.value)) == f"the server could not be reached: {_REFUSED}"
    assert raised.value.kind == "unreachable"


async def test_a_metadata_document_on_a_port_that_refuses() -> None:
    origin = f"http://127.0.0.1:{_closed_port()}"
    with pytest.raises(TransportError) as raised:
        await HttpMetadataFetcher().fetch_json(
            f"{origin}/.well-known/oauth-protected-resource", policy=_LOCAL
        )
    assert _plain(str(raised.value)) == f"{origin} could not be reached: {_REFUSED}"


@pytest.mark.parametrize("body", [b"<!doctype html><title>Sign in</title>", b"\x80 not text"])
async def test_a_metadata_document_that_is_not_json(body: bytes) -> None:
    """Said in plain words, not in the parser's: ``Expecting value: line 1 column 1 (char 0)``."""
    async with httpx.AsyncClient(
        transport=httpx.MockTransport(lambda _request: httpx.Response(200, content=body))
    ) as client:
        with pytest.raises(oauth.OAuthError) as raised:
            await oauth.discover_authorization_server(
                HttpMetadataFetcher(client=client),
                resource_url="https://127.0.0.1:9/mcp",
                policy=EgressPolicy(allow_private=True),
            )
    assert str(raised.value) == (
        "could not find this server's authorization server metadata: "
        "that metadata document is not JSON"
    )


async def test_a_token_endpoint_that_refuses_the_connection() -> None:
    request = oauth.TokenRequest(
        url=f"http://127.0.0.1:{_closed_port()}/token",
        data={"grant_type": "refresh_token", "refresh_token": "r"},
        client=oauth.ClientIdentity(client_id="c", registration="preregistered"),
    )
    with pytest.raises(refresh.RefreshRefused) as raised:
        await refresh._post(request, policy=_LOCAL, fetcher=None)
    assert _plain(str(raised.value)) == f"the token endpoint could not be reached: {_REFUSED}"
    assert not raised.value.uncertain


async def test_a_token_exchange_whose_endpoint_refuses_the_connection() -> None:
    """The sign-in callback's own exchange, which reports on the page it returns to."""
    request = oauth.TokenRequest(
        url=f"http://127.0.0.1:{_closed_port()}/token",
        data={"grant_type": "authorization_code", "code": "c"},
        client=oauth.ClientIdentity(client_id="c", registration="preregistered"),
    )
    with pytest.raises(TransportError) as raised:
        await mcp_authorization._post_form(request, policy=_LOCAL)
    assert _plain(str(raised.value)) == f"the token endpoint could not be reached: {_REFUSED}"


async def test_a_registration_endpoint_that_refuses_the_connection() -> None:
    body: dict[str, Any] = {"client_name": "Cloud Agent"}
    with pytest.raises(Refused) as raised:
        await oauth_authorization.post_json(
            None, f"http://127.0.0.1:{_closed_port()}/register", body, policy=_LOCAL
        )
    assert _plain(str(raised.value.message)) == (
        f"the authorization server could not be reached: {_REFUSED}"
    )


def _answering(body: bytes) -> httpx.AsyncClient:
    """A client whose every request is answered 200 with ``body``, as a web server answers."""
    return httpx.AsyncClient(
        transport=httpx.MockTransport(
            lambda _request: httpx.Response(
                200, content=body, headers={"content-type": "text/html"}
            )
        )
    )


@pytest.mark.parametrize(
    ("body", "parsed"),
    [(_WEB_PAGE, json.JSONDecodeError), (b"\x80 not text", UnicodeDecodeError)],
    ids=["web page", "not text"],
)
async def test_a_reply_that_is_not_json_is_said_plainly(body: bytes, parsed: type) -> None:
    """Not in the parser's words: ``invalid JSON: Expecting value: line 1 column 1 (char 0)``."""
    transport = _transport(
        "https://127.0.0.1:9/mcp", EgressPolicy(allow_private=True), _answering(body)
    )
    try:
        with pytest.raises(TransportError) as raised:
            await transport.request("tools/list")
    finally:
        await transport.aclose()
    assert str(raised.value) == _NOT_JSON
    assert raised.value.kind == "protocol_incompatible"
    # Raised from the parser's error, so a logged traceback keeps its words.
    assert isinstance(raised.value.__cause__, parsed)


@pytest.mark.parametrize("body", [_WEB_PAGE, b"\x80 not text"], ids=["web page", "not text"])
def test_testing_an_address_that_answers_with_a_web_page(
    monkeypatch: pytest.MonkeyPatch, body: bytes
) -> None:
    """Test, through the host and the transport production uses, answers in plain words."""
    store = FakeStore()
    connection_id = _seed(
        store,
        url="https://127.0.0.1:9/mcp",
        auth_kind="none",
        auth_config={},
        access_token_ciphertext=None,
    )
    monkeypatch.setenv("AGENT_MCP_ALLOW_PRIVATE_TARGETS", "1")
    monkeypatch.setattr("cloud_agent.mcp.transports.build_client", lambda config: _answering(body))
    with _client(store) as client:
        result = client.post(f"/v1/agent/mcp/connections/{connection_id}/test").json()

    assert (result["ok"], result["error_kind"], result["message"]) == (
        False,
        "protocol_incompatible",
        _NOT_JSON,
    )
    # The connection's card reads the same words.
    assert store.connections[connection_id]["error_detail"] == _NOT_JSON

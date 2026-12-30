"""What the control plane's requests to outside addresses do on the network, one row a place.

Each row runs the function that sends the request, down to the transport, and holds how long it
waits, whether it uses the proxy that the environment names, what its connection pool keeps, whether
it dials only an address that was checked, and what its caller makes of a timeout, a redirect and an
answer that is too large. A place that follows an address a person wrote is also given a private
one, and a name that answers the second lookup differently.
"""

from __future__ import annotations

import socket
from contextlib import nullcontext
from dataclasses import dataclass, field
from typing import TYPE_CHECKING, Any, NamedTuple
from unittest.mock import AsyncMock

import asyncpg
import httpcore
import httpx
import pytest
from fastapi import FastAPI

from cloud_agent.accounts.captcha import verify_captcha
from cloud_agent.accounts.tencent_cloud import call_tencent_cloud
from cloud_agent.api.admin_database import pgadmin_client
from cloud_agent.application.compute.runtime_upgrades import RegistryClient
from cloud_agent.application.integrations.github_app_manifest import convert_code
from cloud_agent.application.models.model_connection_check import discover_listing
from cloud_agent.application.models.model_sign_in import bounded_request
from cloud_agent.bootstrap import lifespan as lifespan_module
from cloud_agent.environments.environment_source import resolve_test_commit
from cloud_agent.mcp.net_policy import policy_from_environment
from cloud_agent.mcp.package_pins import Releases
from cloud_agent.mcp.transports import build_client, fetch_metadata
from cloud_agent.providers.alert_webhook import ENV_ALERT_WEBHOOK, send_test_alert
from cloud_agent.providers.compute.cloud_common import exchange
from cloud_agent.providers.compute.sandbox_image import pin_sandbox_image
from cloud_agent.providers.compute.sandbox_provenance import SandboxProvenance
from cloud_agent.providers.weather import current_weather
from cloud_agent.providers.web_search import search
from cloud_agent.relays.github import relay as github_relay
from cloud_agent.relays.model import relay as model_relay
from cloud_agent.settings import reset_settings
from cloud_agent.skills.imports import fetch_github_skill
from cloud_agent.source_control.github_app import AppConfig, GitHubAppCredentials
from cloud_agent.source_control.source_control import (
    GitLabOAuthClient,
    GitLabOAuthConfig,
    SourceControlCipher,
)

if TYPE_CHECKING:
    from collections.abc import AsyncIterator, Awaitable, Callable

pytestmark = pytest.mark.asyncio

_PUBLIC = "93.184.216.34"
_COMMIT = "a" * 40


class _Sent(NamedTuple):
    """One request as its transport was given it."""

    #: Seconds to connect, to read, to write and to wait for a place in the pool.
    waits: tuple[float | None, ...]
    #: Connections in all, idle ones kept, and the seconds an idle one is kept.
    pool: tuple[int | None, int | None, float | None]
    proxied: bool
    pinned: bool


@dataclass
class _Network:
    """Stands in for the network under every client, and answers each request with ``answer``."""

    answer: Callable[[httpx.Request], httpx.Response]
    urls: list[httpx.URL] = field(default_factory=list)
    sent: list[_Sent] = field(default_factory=list)
    #: The TLS context each request was sent with.
    tls: list[Any] = field(default_factory=list)

    def take(self, transport: Any, request: httpx.Request) -> httpx.Response:
        pool = vars(transport)["_pool"]
        self.urls.append(request.url)
        self.tls.append(pool._ssl_context)
        self.sent.append(
            _Sent(
                waits=tuple(request.extensions["timeout"].values()),
                pool=(
                    pool._max_connections,
                    pool._max_keepalive_connections,
                    pool._keepalive_expiry,
                ),
                proxied=type(pool).__name__ in {"AsyncHTTPProxy", "HTTPProxy"},
                pinned=type(pool._network_backend).__name__ == "_PinnedNetworkBackend",
            )
        )
        return self.answer(request)


@pytest.fixture
def network(monkeypatch: pytest.MonkeyPatch) -> _Network:
    """No request leaves this process, and the environment names a proxy."""

    def timed_out(request: httpx.Request) -> httpx.Response:
        raise httpx.ReadTimeout("no answer in this test", request=request)

    network = _Network(timed_out)

    async def handle(transport: Any, request: httpx.Request) -> httpx.Response:
        return network.take(transport, request)

    def take(transport: Any, request: httpx.Request) -> httpx.Response:
        return network.take(transport, request)

    monkeypatch.setattr(httpx.AsyncHTTPTransport, "handle_async_request", handle)
    monkeypatch.setattr(httpx.HTTPTransport, "handle_request", take)
    for name in ("ALL_PROXY", "NO_PROXY"):
        monkeypatch.delenv(name, raising=False)
        monkeypatch.delenv(name.lower(), raising=False)
    monkeypatch.setenv("HTTPS_PROXY", "http://proxy.invalid:3128")
    monkeypatch.setenv("HTTP_PROXY", "http://proxy.invalid:3128")
    return network


@pytest.fixture(autouse=True)
def _deployment(monkeypatch: pytest.MonkeyPatch) -> None:
    """The settings that the calls below need, and a resolver that answers with a public address."""
    for name, value in {
        "AGENT_TURNSTILE_SECRET_KEY": "synthetic",
        "AGENT_TENCENT_CLOUD_SECRET_ID": "synthetic",
        "AGENT_TENCENT_CLOUD_SECRET_KEY": "synthetic",
        "WEB_SEARCH_PROVIDER": "serper",
        "SERPER_API_KEY": "synthetic-key",
        ENV_ALERT_WEBHOOK: "https://named.example/hook",
    }.items():
        monkeypatch.setenv(name, value)
    monkeypatch.delenv("AGENT_EGRESS_PROTECTED_CIDRS", raising=False)
    _resolving(monkeypatch, _PUBLIC)


def _resolving(monkeypatch: pytest.MonkeyPatch, *answers: str) -> list[str]:
    """Answer each lookup with the next of ``answers``, the last one repeated."""
    asked: list[str] = []

    def lookup(host: str, port: Any, *_args: Any, **_kwargs: Any) -> list[Any]:
        address = answers[min(len(asked), len(answers) - 1)]
        asked.append(host)
        family = socket.AF_INET6 if ":" in address else socket.AF_INET
        return [(family, socket.SOCK_STREAM, 6, "", (address, port or 0))]

    monkeypatch.setattr(socket, "getaddrinfo", lookup)
    return asked


async def _get(client: httpx.AsyncClient, url: str) -> int:
    async with client:
        return (await client.get(url)).status_code


async def _captcha() -> Any:
    return await verify_captcha("token", None)


async def _tencent() -> Any:
    return call_tencent_cloud("sms", "SendSms", "2021-01-11", "ap-guangzhou", {})


async def _pgadmin() -> Any:
    return await _get(pgadmin_client(), "http://pgadmin.invalid/misc/ping")


async def _github_relay() -> Any:
    return await _get(github_relay.relay_client(), "https://api.github.com/user")


async def _model_relay() -> Any:
    client = model_relay.relay_client()
    async with client:
        await model_relay.get_endpoint_guard()("https://named.example/v1")
        return (await client.get("https://named.example/v1/models")).status_code


async def _app_manifest() -> Any:
    return await convert_code(_COMMIT)


async def _model_listing() -> Any:
    return await discover_listing(base_url="https://named.example/v1", api_key="synthetic")


async def _model_sign_in() -> Any:
    return await bounded_request("GET", "https://named.example/keys")


async def _agent_registry() -> Any:
    return await RegistryClient().latest("some-agent")


async def _alert() -> Any:
    return await send_test_alert()


async def _environment_source() -> Any:
    return await resolve_test_commit("owner/name", "main", None)


async def _mcp_session() -> Any:
    return await _get(build_client(), "https://named.example/mcp")


async def _mcp_metadata() -> Any:
    return await fetch_metadata(
        "https://named.example/.well-known/x", policy=policy_from_environment()
    )


async def _package_pin() -> Any:
    return await Releases().current("npm", "package", "latest")


async def _cloud_provider() -> Any:
    answer = await exchange(None, "GET", "https://cloud.invalid/v1", {}, None)
    return answer.status, len(answer.body), answer.too_large


async def _sandbox_image() -> Any:
    return await pin_sandbox_image("registry.invalid.org/owner/image:tag", _COMMIT)


async def _provenance() -> Any:
    return await SandboxProvenance().verify("sha256:" + "b" * 64, _COMMIT)


async def _weather() -> Any:
    return await current_weather((1.0, 2.0))


async def _web_search() -> Any:
    return await search({"query": "weather"})


async def _skill() -> Any:
    return await fetch_github_skill("https://github.com/owner/name")


async def _github_app() -> Any:
    credentials = GitHubAppCredentials(AppConfig(app_id="1", private_key=""))
    try:
        return await credentials.user_profile("token")
    finally:
        await credentials.aclose()


async def _retired_github_app() -> Any:
    """A call that began before an administrator replaced the App's configuration."""
    credentials = GitHubAppCredentials(AppConfig(app_id="1", private_key=""))
    credentials.retire()
    return await credentials.user_profile("token")


async def _gitlab() -> Any:
    config = GitLabOAuthConfig("client", "secret", "https://app.example/callback")
    client = GitLabOAuthClient(config, cipher=SourceControlCipher("synthetic"))
    return await client.verify_user("token")


#: httpx's own limits of a pool.
_DEFAULT_POOL = (100, 20, 5.0)
_NO_APP = (
    "Unavailable: GitHub could not be reached to finish creating the App. If GitHub shows the "
    "App, delete it there and start again."
)
_NO_SKILL = "SkillError: GitHub could not return this skill. Check access or try again later."
_NO_METADATA = "Unavailable: Repository metadata is unavailable; retry after checking access"
_DIGEST = "sha256:" + "b" * 64


class _Place(NamedTuple):
    """One place that builds a client."""

    call: Callable[[], Awaitable[Any]]
    waits: tuple[float | None, ...]
    #: What the caller makes of an answer that does not come in time, and of a redirect.
    timed_out: str
    redirected: str
    proxied: bool = True
    pinned: bool = False
    pool: tuple[int, int, float] = _DEFAULT_POOL
    #: Whether two calls use one TLS context.
    shared_tls: bool = False


_PLACES = {
    "captcha": _Place(_captcha, (5.0,) * 4, "False", "False", shared_tls=True),
    "text message": _Place(
        _tencent,
        (10,) * 4,
        "TencentCloudError: TransportError",
        "TencentCloudError: TransportError",
    ),
    "pgAdmin": _Place(
        _pgadmin, (5, 3600, 3600, 5), "ReadTimeout: no answer in this test", "302", proxied=False
    ),
    "GitHub relay": _Place(
        _github_relay,
        (15.0, 600.0, 600.0, 15.0),
        "ReadTimeout: no answer in this test",
        "302",
        pool=(1000, 1000, 5.0),
    ),
    "model relay": _Place(
        _model_relay,
        (15.0, 600.0, 600.0, 15.0),
        "ReadTimeout: no answer in this test",
        "302",
        proxied=False,
        pinned=True,
        pool=(1000, 1000, 5.0),
    ),
    "GitHub App manifest": _Place(
        _app_manifest, (10.0, 30.0, 30.0, 30.0), _NO_APP, _NO_APP, shared_tls=True
    ),
    "model listing": _Place(
        _model_listing,
        (10.0, 60.0, 60.0, 60.0),
        "CheckStop: unreachable",
        "CheckStop: redirected",
        proxied=False,
        pinned=True,
        shared_tls=True,
    ),
    "model sign-in": _Place(
        _model_sign_in,
        (10.0, 30.0, 30.0, 30.0),
        "NoAnswer: unreachable",
        "(302, None)",
        proxied=False,
        pinned=True,
        shared_tls=True,
    ),
    "agent registry": _Place(
        _agent_registry,
        (10.0,) * 4,
        "(None, 'could not reach the npm registry: ReadTimeout')",
        "(None, 'npm answered 302 for some-agent')",
        shared_tls=True,
    ),
    "alert webhook": _Place(
        _alert,
        (5,) * 4,
        "AlertAnswer(delivered=False, message='Not delivered: no answer arrived in time.', "
        "status=None)",
        "AlertAnswer(delivered=False, message='Not delivered: the receiver answered 302 Found. "
        "Alerts follow no redirect: save the address it leads to.', status=302)",
        proxied=False,
        pinned=True,
        shared_tls=True,
    ),
    "environment source": _Place(
        _environment_source, (15,) * 4, _NO_METADATA, _NO_METADATA, shared_tls=True
    ),
    "MCP session": _Place(
        _mcp_session,
        (10.0, 120.0, 120.0, 120.0),
        "ReadTimeout: no answer in this test",
        "302",
        proxied=False,
        pinned=True,
        shared_tls=True,
    ),
    "MCP metadata": _Place(
        _mcp_metadata,
        (20.0,) * 4,
        "TransportError: https://named.example could not be reached: no answer arrived in time",
        "{}",
        proxied=False,
        pinned=True,
        shared_tls=True,
    ),
    "package pin": _Place(_package_pin, (5.0,) * 4, "None", "None", shared_tls=True),
    "cloud provider": _Place(
        _cloud_provider, (60.0,) * 4, "ReadTimeout: no answer in this test", "(302, 0, False)"
    ),
    "sandbox image": _Place(
        _sandbox_image,
        (10.0,) * 4,
        "ProvenanceRefused: The registry could not be asked for "
        "registry.invalid.org/owner/image:tag",
        "ProvenanceRefused: The registry has no image registry.invalid.org/owner/image:tag (302)",
        shared_tls=True,
    ),
    "image provenance": _Place(
        _provenance,
        (15.0,) * 4,
        f"ProvenanceRefused: {_DIGEST}'s attestations could not be read from GitHub (ReadTimeout)",
        f"ProvenanceRefused: GitHub answered 302 for {_DIGEST}'s attestations",
        shared_tls=True,
    ),
    "weather": _Place(
        _weather,
        (4.0,) * 4,
        "WeatherUnavailable: timeout",
        "WeatherUnavailable: http_302",
        shared_tls=True,
    ),
    "web search": _Place(
        _web_search,
        (20.0,) * 4,
        "WebSearchError: Web search timed out. Try again.",
        "WebSearchError: Web search returned an unexpected redirect.",
    ),
    "skill import": _Place(
        _skill,
        (15,) * 4,
        "SkillError: Could not read SKILL.md from GitHub. Check the file and try again.",
        _NO_SKILL,
        proxied=False,
    ),
    "GitHub App": _Place(
        _github_app,
        (30.0,) * 4,
        "ReadTimeout: no answer in this test",
        "JSONDecodeError: Expecting value: line 1 column 1 (char 0)",
    ),
    "replaced GitHub App": _Place(
        _retired_github_app,
        (30.0,) * 4,
        "ReadTimeout: no answer in this test",
        "JSONDecodeError: Expecting value: line 1 column 1 (char 0)",
    ),
    "GitLab": _Place(
        _gitlab,
        (20.0,) * 4,
        "SourceControlError: GitLab API request failed",
        "SourceControlError: GitLab API returned an invalid response",
        shared_tls=True,
    ),
}


async def _outcome(call: Callable[[], Awaitable[Any]]) -> str:
    """What ``call`` answers or raises, as text."""
    try:
        return repr(await call())
    except Exception as error:
        return f"{type(error).__name__}: {error}"


@pytest.mark.parametrize("name", _PLACES)
async def test_a_place_keeps_its_limits_and_its_way_out(network: _Network, name: str) -> None:
    place = _PLACES[name]
    assert [await _outcome(place.call) for _ in range(2)] == [place.timed_out] * 2
    assert network.sent == [_Sent(place.waits, place.pool, place.proxied, place.pinned)] * 2
    assert (network.tls[0] is network.tls[1]) is place.shared_tls


@pytest.mark.parametrize("name", _PLACES)
async def test_a_redirect_to_a_private_address_is_not_followed(
    network: _Network, name: str
) -> None:
    def redirect(request: httpx.Request) -> httpx.Response:
        elsewhere = {"location": "https://169.254.169.254/latest"}
        return httpx.Response(302, headers=elsewhere, request=request)

    network.answer = redirect
    place = _PLACES[name]
    assert await _outcome(place.call) == place.redirected
    assert len(network.urls) == 1
    assert network.urls[0].host != "169.254.169.254"


class _Body(httpx.AsyncByteStream):
    """An answer of ``size`` bytes, which notes how many were read."""

    def __init__(self, size: int) -> None:
        self.left = size
        self.read = 0

    async def __aiter__(self) -> AsyncIterator[bytes]:
        while self.left:
            chunk = b" " * min(self.left, 64 * 1024)
            self.left -= len(chunk)
            self.read += len(chunk)
            yield chunk


#: The places that read an answer only so far and had no test of it: how far, and what they say then.
_MOST_READ = {
    "model listing": (1024 * 1024, "CheckStop: too_large"),
    "model sign-in": (64 * 1024, "NoAnswer: too_large"),
    "environment source": (
        2 * 1024 * 1024,
        "EnvironmentInputError: Repository metadata exceeds size limit",
    ),
    "package pin": (4 * 1024 * 1024, "None"),
    "cloud provider": (4 * 1024 * 1024, "(200, 0, True)"),
}


@pytest.mark.parametrize("name", _MOST_READ)
async def test_an_answer_that_is_too_large_is_not_read_to_its_end(
    network: _Network, name: str
) -> None:
    limit, said = _MOST_READ[name]
    bodies: list[_Body] = []

    def large(request: httpx.Request) -> httpx.Response:
        bodies.append(_Body(limit + 10 * 1024 * 1024))
        return httpx.Response(200, stream=bodies[-1], request=request)

    network.answer = large
    assert await _outcome(_PLACES[name].call) == said
    [body] = bodies
    assert limit < body.read <= limit + 64 * 1024


#: What each place that follows an address a person wrote says of a private one.
_PERSON_NAMED = {
    "model relay": "CheckStop: blocked_address",
    "model listing": "CheckStop: blocked_address",
    "model sign-in": "NoAnswer: blocked_address",
    "alert webhook": 'AlertAnswer(delivered=False, message="Nothing was sent: {reason}.", '
    "status=None)",
    "MCP metadata": "TransportError: {reason}.",
}


@pytest.fixture
def dialled(monkeypatch: pytest.MonkeyPatch) -> list[tuple[str, int]]:
    """Where a connection was tried, beneath every client. None is made."""
    tried: list[tuple[str, int]] = []

    async def connect_tcp(_backend: Any, host: str, port: int, **_kwargs: Any) -> Any:
        tried.append((host, port))
        raise httpcore.ConnectError("not connected in a test")

    monkeypatch.setattr("httpcore._backends.auto.AutoBackend.connect_tcp", connect_tcp)
    return tried


@pytest.mark.parametrize("name", _PERSON_NAMED)
@pytest.mark.parametrize("address", ["10.0.0.5", "127.0.0.1", "::ffff:127.0.0.1"])
async def test_a_name_that_leads_to_a_private_address_is_refused(
    monkeypatch: pytest.MonkeyPatch, dialled: list[tuple[str, int]], name: str, address: str
) -> None:
    asked = _resolving(monkeypatch, address)
    reason = (
        f"{address.removeprefix('::ffff:')} is a private or loopback address, which this "
        "deployment does not dial. Use the server's public URL"
    )
    assert await _outcome(_PLACES[name].call) == _PERSON_NAMED[name].format(reason=reason)
    assert asked == ["named.example"]
    assert dialled == []


@pytest.mark.parametrize("name", _PERSON_NAMED)
async def test_a_name_that_answers_differently_later_is_dialled_where_it_was_checked(
    monkeypatch: pytest.MonkeyPatch, dialled: list[tuple[str, int]], name: str
) -> None:
    asked = _resolving(monkeypatch, _PUBLIC, "10.0.0.5")
    await _outcome(_PLACES[name].call)
    assert asked == ["named.example"]
    assert dialled == [(_PUBLIC, 443)]


async def test_a_session_dials_nothing_that_was_not_checked(dialled: list[tuple[str, int]]) -> None:
    """The MCP client by itself, before anything checked the name in this task."""
    assert await _outcome(_mcp_session) == (
        "UncheckedTarget: named.example was not checked before it was dialled, so it will not be "
        "dialled"
    )
    assert dialled == []


async def test_the_shared_client_of_a_listener(
    monkeypatch: pytest.MonkeyPatch, network: _Network
) -> None:
    """Web search, the MCP directory and the cloud providers use it, each with its own deadline."""
    monkeypatch.setenv("AGENT_DATABASE_URL", "postgresql://test-only")
    monkeypatch.setattr(asyncpg, "create_pool", AsyncMock())
    monkeypatch.setattr("cloud_agent.settings.initialize_settings", AsyncMock())
    monkeypatch.setattr("cloud_agent.bootstrap.identity.bind_identity_source", AsyncMock())
    monkeypatch.setattr(lifespan_module, "_startup_heap_frozen", nullcontext)
    monkeypatch.setattr(lifespan_module, "RELAY_LOOPS", ())

    def answer(request: httpx.Request) -> httpx.Response:
        return httpx.Response(302, headers={"set-cookie": "a=b; Path=/", "location": "/next"})

    network.answer = answer
    app = FastAPI()
    try:
        async with lifespan_module.lifespan(app, background=False):
            client = app.state.services.http
            for _ in range(2):
                response = await client.get("https://provider.invalid/")
                assert response.status_code == 302
                assert "cookie" not in response.request.headers
    finally:
        reset_settings()
    assert client.is_closed
    assert network.sent == [_Sent((5.0,) * 4, _DEFAULT_POOL, proxied=True, pinned=False)] * 2

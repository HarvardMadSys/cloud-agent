"""The one TLS context the per-session and per-stream HTTP clients share.

Building an SSL context loads the whole CA bundle, so the clients built for
each MCP session, OAuth metadata fetch and sandbox manager request or stream
now share one per process. These pin that nothing verified is relaxed: the
shared context is the one httpx builds by default, a real handshake still
requires a certificate the bundle trusts and checks the host name, the address
pin still decides where a checked name is dialled, and the clients that share
the context keep their own pools and pins.
"""

from __future__ import annotations

import asyncio
import contextlib
import socket
import ssl
from datetime import UTC, datetime, timedelta
from types import SimpleNamespace
from typing import TYPE_CHECKING, Any

import httpcore
import httpx
import pytest
from cryptography import x509
from cryptography.hazmat.primitives import hashes, serialization
from cryptography.hazmat.primitives.asymmetric import ec
from cryptography.x509.oid import NameOID

from cloud_agent.accounts import captcha
from cloud_agent.application.compute.runtime_upgrades import RegistryClient
from cloud_agent.application.integrations import github_app_manifest
from cloud_agent.application.models import model_connection_check, model_sign_in
from cloud_agent.application.models.model_sign_in import NoAnswer
from cloud_agent.domain.errors import Unavailable
from cloud_agent.environments import environment_source
from cloud_agent.mcp.package_pins import Releases
from cloud_agent.mcp.transports import (
    TransportError,
    build_client,
    fetch_metadata,
)
from cloud_agent.outbound import clients
from cloud_agent.outbound.addresses import EgressPolicy
from cloud_agent.outbound.pinned_dial import _PinnedNetworkBackend
from cloud_agent.outbound.tls import shared_tls_context
from cloud_agent.providers import alert_webhook, weather
from cloud_agent.providers.compute import sandbox_image
from cloud_agent.providers.compute.sandbox_provenance import ProvenanceRefused, SandboxProvenance
from cloud_agent.sandbox_manager import sandbox_manager_client
from cloud_agent.sandbox_manager.sandbox_manager_client import SandboxManagerClient
from cloud_agent.source_control.source_control import (
    GitLabOAuthClient,
    GitLabOAuthConfig,
    SourceControlCipher,
    SourceControlError,
)

if TYPE_CHECKING:
    from collections.abc import AsyncIterator, Awaitable, Callable, Iterator
    from pathlib import Path

_HOST = "pinned.test"
_DOCUMENT = b'{"issuer": "https://pinned.test"}'


@pytest.fixture
def fresh_context() -> Iterator[None]:
    """Build the shared context again in this test, and again for whatever runs next."""
    shared_tls_context.cache_clear()
    yield
    shared_tls_context.cache_clear()


@pytest.fixture(scope="module")
def tls_files(tmp_path_factory: pytest.TempPathFactory) -> SimpleNamespace:
    """A test CA, and a certificate it signed for the checked name and one for another."""
    directory = tmp_path_factory.mktemp("shared-tls")
    now = datetime.now(UTC)
    ca_key = ec.generate_private_key(ec.SECP256R1())
    ca_name = x509.Name([x509.NameAttribute(NameOID.COMMON_NAME, "Shared TLS Test CA")])
    ca = (
        x509.CertificateBuilder()
        .subject_name(ca_name)
        .issuer_name(ca_name)
        .public_key(ca_key.public_key())
        .serial_number(x509.random_serial_number())
        .not_valid_before(now - timedelta(days=1))
        .not_valid_after(now + timedelta(days=1))
        .add_extension(x509.BasicConstraints(ca=True, path_length=None), critical=True)
        .add_extension(
            x509.KeyUsage(False, False, False, False, False, True, True, False, False),
            critical=True,
        )
        .add_extension(x509.SubjectKeyIdentifier.from_public_key(ca_key.public_key()), False)
        .sign(ca_key, hashes.SHA256())
    )
    (directory / "ca.pem").write_bytes(ca.public_bytes(serialization.Encoding.PEM))

    def signed(name: str) -> tuple[Path, Path]:
        key = ec.generate_private_key(ec.SECP256R1())
        certificate = (
            x509.CertificateBuilder()
            .subject_name(x509.Name([x509.NameAttribute(NameOID.COMMON_NAME, name)]))
            .issuer_name(ca_name)
            .public_key(key.public_key())
            .serial_number(x509.random_serial_number())
            .not_valid_before(now - timedelta(days=1))
            .not_valid_after(now + timedelta(days=1))
            .add_extension(x509.SubjectAlternativeName([x509.DNSName(name)]), False)
            .add_extension(
                x509.AuthorityKeyIdentifier.from_issuer_public_key(ca_key.public_key()), False
            )
            .sign(ca_key, hashes.SHA256())
        )
        paths = directory / f"{name}.pem", directory / f"{name}.key"
        paths[0].write_bytes(certificate.public_bytes(serialization.Encoding.PEM))
        paths[1].write_bytes(
            key.private_bytes(
                serialization.Encoding.PEM,
                serialization.PrivateFormat.PKCS8,
                serialization.NoEncryption(),
            )
        )
        return paths

    return SimpleNamespace(
        ca=directory / "ca.pem", checked=signed(_HOST), other=signed("other.test")
    )


def _record_pools(monkeypatch: pytest.MonkeyPatch) -> list[httpcore.AsyncConnectionPool]:
    """Record each connection pool httpcore builds from here on, proxy pools included.

    A pool holds the context it hands every TLS handshake. Recording the pools
    as they are built reaches them without a handle on a transport's private
    pool.
    """
    built: list[httpcore.AsyncConnectionPool] = []
    real = httpcore.AsyncConnectionPool.__init__

    def recording(self: httpcore.AsyncConnectionPool, *args: Any, **kwargs: Any) -> None:
        real(self, *args, **kwargs)
        built.append(self)

    monkeypatch.setattr(httpcore.AsyncConnectionPool, "__init__", recording)
    return built


@contextlib.asynccontextmanager
async def _tls_server(certificate: tuple[Path, Path], served: list[str]) -> AsyncIterator[int]:
    """Answer one JSON document over TLS on 127.0.0.1, presenting ``certificate``."""
    tls = ssl.create_default_context(ssl.Purpose.CLIENT_AUTH)
    tls.load_cert_chain(*certificate)

    async def answer(reader: asyncio.StreamReader, writer: asyncio.StreamWriter) -> None:
        with contextlib.suppress(ConnectionError, asyncio.IncompleteReadError, ssl.SSLError):
            served.append((await reader.readuntil(b"\r\n")).decode().strip())
            await reader.readuntil(b"\r\n\r\n")
            writer.write(
                b"HTTP/1.1 200 OK\r\ncontent-type: application/json\r\n"
                b"content-length: %d\r\nconnection: close\r\n\r\n%s" % (len(_DOCUMENT), _DOCUMENT)
            )
            await writer.drain()
        writer.close()

    server = await asyncio.start_server(answer, "127.0.0.1", 0, ssl=tls)
    try:
        yield server.sockets[0].getsockname()[1]
    finally:
        server.close()
        await server.wait_closed()


@pytest.fixture
def resolver(monkeypatch: pytest.MonkeyPatch) -> list[str]:
    """Answer the checked name with loopback, and record every lookup of it."""
    asked: list[str] = []
    real = socket.getaddrinfo

    def lookup(host: str, port: Any, *args: Any, **kwargs: Any) -> Any:
        if host != _HOST:
            return real(host, port, *args, **kwargs)
        asked.append(host)
        return [(socket.AF_INET, socket.SOCK_STREAM, 6, "", ("127.0.0.1", int(port)))]

    monkeypatch.setattr(socket, "getaddrinfo", lookup)
    return asked


async def _fetch(port: int) -> Any:
    return await fetch_metadata(
        f"https://{_HOST}:{port}/.well-known/oauth-authorization-server",
        policy=EgressPolicy(allow_private=True),
    )


def _verification_error(error: BaseException) -> ssl.SSLCertVerificationError | None:
    """The certificate failure somewhere in ``error``'s chain of causes."""
    seen: BaseException | None = error
    while seen is not None:
        if isinstance(seen, ssl.SSLCertVerificationError):
            return seen
        seen = seen.__cause__ or seen.__context__
    return None


def test_the_shared_context_is_the_one_httpx_builds_by_default(fresh_context: None) -> None:
    shared = shared_tls_context()
    default = httpx.create_ssl_context()

    assert shared.verify_mode == ssl.CERT_REQUIRED
    assert shared.check_hostname is True
    assert shared.get_ca_certs(), "the CA bundle was loaded"
    assert shared.get_ca_certs() == default.get_ca_certs()
    assert [cipher["name"] for cipher in shared.get_ciphers()] == [
        cipher["name"] for cipher in default.get_ciphers()
    ]
    settings = ("protocol", "options", "verify_flags", "minimum_version", "maximum_version")
    assert [getattr(shared, name) for name in settings] == [
        getattr(default, name) for name in settings
    ]
    assert shared_tls_context() is shared, "built once per process"


async def test_clients_built_in_a_row_share_it_and_keep_their_own_pools_and_pins(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    for name in ("NO_PROXY", "no_proxy", "ALL_PROXY", "all_proxy"):
        monkeypatch.delenv(name, raising=False)
    monkeypatch.setenv("HTTPS_PROXY", "http://proxy.invalid:3128")
    pools = _record_pools(monkeypatch)
    sessions = [build_client(), build_client()]
    session_pools = list(pools)
    streams = [sandbox_manager_client._stream_client(), sandbox_manager_client._stream_client()]
    try:
        async with SandboxManagerClient("http://sandbox-manager", "secret")._http(3.0) as request:
            clients = [*sessions, *streams, request]
            # A stream dials the manager itself, to check the address it reaches.
            assert not any(client._mounts for client in streams)
            # A request client of no pool still honours a proxy the environment
            # names; its proxy transport verifies the far end with the same context.
            mounted = list(request._mounts.values())
            assert len(mounted) == 1
            # One pool per transport, each client's own and each proxy's, and
            # every one hands its handshakes the shared context.
            assert len(pools) == len(clients) + len(mounted)
            assert all(pool._ssl_context is shared_tls_context() for pool in pools)
    finally:
        for client in [*sessions, *streams]:
            await client.aclose()
    # Only the context is shared: each session has its own pool, pinned.
    assert len(session_pools) == len(sessions)
    assert session_pools[0] is not session_pools[1]
    assert all(isinstance(pool._network_backend, _PinnedNetworkBackend) for pool in session_pools)
    # httpcore sets the context's ALPN before each handshake from its pool's
    # HTTP/2 setting. Every client sharing the context speaks HTTP/1.1 only,
    # so every one of them sets the same value.
    assert all(pool._http2 is False for pool in pools)


async def test_a_certificate_the_bundle_does_not_trust_is_refused(
    fresh_context: None, tls_files: SimpleNamespace, resolver: list[str]
) -> None:
    served: list[str] = []
    async with _tls_server(tls_files.checked, served) as port:
        with pytest.raises(TransportError) as refused:
            await _fetch(port)

    failure = _verification_error(refused.value)
    assert failure is not None, refused.value
    assert failure.verify_message == "unable to get local issuer certificate"
    assert served == [], "no request was sent over an unverified connection"


async def test_a_trusted_certificate_for_another_name_is_refused(
    fresh_context: None,
    tls_files: SimpleNamespace,
    resolver: list[str],
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """Trust the test CA the way httpx reads one, so only the name can fail."""
    monkeypatch.setenv("SSL_CERT_FILE", str(tls_files.ca))
    monkeypatch.delenv("SSL_CERT_DIR", raising=False)
    served: list[str] = []
    async with _tls_server(tls_files.other, served) as port:
        with pytest.raises(TransportError) as refused:
            await _fetch(port)

    failure = _verification_error(refused.value)
    assert failure is not None, refused.value
    assert failure.verify_message.startswith("Hostname mismatch"), failure.verify_message
    assert served == []


async def test_the_checked_name_is_dialled_at_its_pinned_address_and_verified_by_its_name(
    fresh_context: None,
    tls_files: SimpleNamespace,
    resolver: list[str],
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setenv("SSL_CERT_FILE", str(tls_files.ca))
    monkeypatch.delenv("SSL_CERT_DIR", raising=False)
    shared: list[Any] = []
    real = clients.pinned_transport

    def recording(**kwargs: Any) -> httpx.AsyncHTTPTransport:
        shared.append(kwargs.get("verify"))
        return real(**kwargs)

    monkeypatch.setattr(clients, "pinned_transport", recording)
    served: list[str] = []
    async with _tls_server(tls_files.checked, served) as port:
        document = await _fetch(port)

    assert document == {"issuer": "https://pinned.test"}
    assert served == ["GET /.well-known/oauth-authorization-server HTTP/1.1"]
    assert resolver == [_HOST], "the dial resolved the name again instead of using its pin"
    assert shared == [shared_tls_context()]


async def _public_address(host: str, port: int) -> list[str]:
    return ["93.184.216.34"]


async def _checks_a_model_endpoint() -> None:
    async with model_connection_check._client(None) as client:
        await client.get("https://models.example.org/v1/models")


async def _signs_in_at_a_provider() -> None:
    await model_sign_in.bounded_request(
        "POST", "https://provider.example.org/key", resolve=_public_address
    )


async def _posts_an_alert() -> None:
    await alert_webhook._post({"text": "x"})


async def _lists_gitlab_projects() -> None:
    client = GitLabOAuthClient(
        GitLabOAuthConfig("client", "secret", "https://example.org/callback"),
        cipher=SourceControlCipher("server-secret"),
    )
    await client.list_projects("token")


async def _asks_npm_for_a_runtime() -> None:
    async with RegistryClient()._client("https://npm.example.org") as client:
        await client.get("/agent/latest")


async def _asks_npm_for_a_program() -> None:
    await Releases()._lookup("npm", "program", "latest", 1.0)


async def _reads_a_repository() -> None:
    await environment_source._get("owner/name", "", None)


async def _checks_a_captcha() -> None:
    # It answers no rather than failing.
    if not await captcha.verify_captcha("token", None):
        raise NoAnswer


async def _reads_the_weather() -> None:
    await weather.current_weather((1.0, 2.0))


async def _asks_a_registry_for_an_image() -> None:
    await sandbox_image._registry_digest("ghcr.io/owner/image", "latest", None)


async def _reads_an_images_provenance() -> None:
    await SandboxProvenance()._bundles("sha256:" + "0" * 64)


async def _creates_a_github_app() -> None:
    await github_app_manifest.convert_code("code")


@pytest.mark.parametrize(
    ("call", "pinned"),
    [
        (_checks_a_model_endpoint, True),
        (_signs_in_at_a_provider, True),
        (_posts_an_alert, True),
        (_lists_gitlab_projects, False),
        (_asks_npm_for_a_runtime, False),
        (_asks_npm_for_a_program, False),
        (_reads_a_repository, False),
        (_checks_a_captcha, False),
        (_reads_the_weather, False),
        (_asks_a_registry_for_an_image, False),
        (_reads_an_images_provenance, False),
        (_creates_a_github_app, False),
    ],
)
async def test_the_clients_built_per_request_share_it_and_a_pinned_one_stays_pinned(
    monkeypatch: pytest.MonkeyPatch, call: Callable[[], Awaitable[None]], pinned: bool
) -> None:
    async def checked(url: str) -> SimpleNamespace:
        return SimpleNamespace(url=url)

    async def unreachable(self: httpx.AsyncClient, request: httpx.Request, **_: Any) -> None:
        assert self.follow_redirects is False
        raise httpx.ConnectError("no network in this test", request=request)

    monkeypatch.setenv(alert_webhook.ENV_ALERT_WEBHOOK, "https://alerts.example.org/hook")
    monkeypatch.setattr(alert_webhook, "guard_webhook", checked)
    monkeypatch.setattr(captcha, "_secret_key", lambda: "secret")
    monkeypatch.setattr(httpx.AsyncClient, "send", unreachable)
    pools = _record_pools(monkeypatch)

    failures = (
        httpx.ConnectError,
        NoAnswer,
        ProvenanceRefused,
        SourceControlError,
        Unavailable,
        weather.WeatherUnavailable,
    )
    with pytest.raises(failures):
        await call()

    assert pools
    assert all(pool._ssl_context is shared_tls_context() for pool in pools)
    assert all(pool._http2 is False for pool in pools)
    assert all(isinstance(pool._network_backend, _PinnedNetworkBackend) is pinned for pool in pools)

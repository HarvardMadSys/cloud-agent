"""One request through each relay's whole listener: what is checked, in which order, and what is held.

Every test asks an application that ``cloud_agent.app`` builds, as a sandbox does, and names no
module of a relay. So it holds however the relays are put together.
"""

from __future__ import annotations

import asyncio
import base64
import gc
import inspect
import json
import logging
import time
import traceback
from contextlib import asynccontextmanager
from types import SimpleNamespace
from typing import TYPE_CHECKING, Any
from urllib.parse import unquote

import httpx
import pytest
from tests.servers import (
    test_github_relay as github_tests,
    test_mcp_relay_host as mcp_tests,
    test_model_relay as model_tests,
)
from tests.support.services import started_kind, use_services
from tests.support.storage import OneFake
from tests.unit.test_mcp_refresh import FakeStore as _McpCredentials

from cloud_agent import app as app_module
from cloud_agent.api.deps import get_agent_app_credentials
from cloud_agent.mcp import refresh, runtime as mcp_runtime, transports
from cloud_agent.mcp.host import McpHost
from cloud_agent.mcp.net_policy import policy_from_environment
from cloud_agent.mcp.registry import mcp_cipher, oauth_cipher
from cloud_agent.providers import web_search
from cloud_agent.source_control.github_app import GITHUB_API
from cloud_agent.source_control.source_control import SourceControlError
from cloud_agent.tokens import (
    mint_residency_github_token,
    mint_residency_mcp_token,
    mint_residency_model_token,
    mint_worker_token,
)
from cloud_agent_shared.shared_protocol import RESIDENCY_MCP_CREDENTIAL_PREFIX

if TYPE_CHECKING:
    from collections.abc import AsyncIterator, Awaitable, Callable, Iterable

    from fastapi import FastAPI

pytestmark = pytest.mark.asyncio

_API = "api.github.com"
_WEB = "github.com"
#: Public, and a number, so that the check of the address looks nothing up. Nothing dials it.
_PROVIDER = "https://1.1.1.1/v1"
_OWNER_TOKEN = "ghu_owner_token"
_PROVIDER_KEY = "sk-deployment-key-0123456789"
#: Also what its owner pasted, for a connection without a sign-in.
_MCP_TOKEN = "mcp-token-0123456789"
_MCP_RENEWED_TOKEN = "mcp-renewed-token-0123456789"
_MCP_REFRESH_TOKEN = "mcp-refresh-token-0123456789"
_MCP_CLIENT_SECRET = "mcp-client-secret-0123456789"

_MODEL_CALL = json.dumps({"model": "model-1", "messages": []}).encode()
_TOOL_CALL = json.dumps(
    mcp_tests._rpc("tools/call", name="docs__search", arguments={"q": "nsi"})
).encode()
_NEW_PULL = json.dumps({"title": "Fix", "head": "fix", "base": "dev"}).encode()


class _Clock:
    """The monotonic clock, which a test can put ahead."""

    def __init__(self) -> None:
        self.ahead = 0.0
        self._read = time.monotonic

    def __call__(self) -> float:
        return self._read() + self.ahead


@pytest.fixture
def clock(monkeypatch: pytest.MonkeyPatch) -> _Clock:
    """The clock the relays and the event loop read."""
    ahead = _Clock()
    monkeypatch.setattr(time, "monotonic", ahead)
    return ahead


@pytest.fixture(autouse=True)
def _settings(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("AGENT_CONTROL_TOKEN_SECRET", "relay-requests-test-secret-32-byte")
    monkeypatch.setenv("AGENT_SETTINGS_ENCRYPTION_KEY", model_tests._ROOT)
    monkeypatch.setenv("AGENT_SOURCE_CONTROL_ENCRYPTION_KEY", mcp_tests._ENCRYPTION_KEY)
    monkeypatch.delenv("AGENT_WEB_APP_NAME", raising=False)
    monkeypatch.setattr(web_search, "configured", lambda: False)


class _Call:
    """One request to a listener, driven by hand: its body comes in parts, and its caller can leave."""

    def __init__(
        self,
        app: FastAPI,
        method: str,
        path: str,
        *,
        host: str = "relay",
        query: bytes = b"",
        headers: dict[str, str] | None = None,
        body: bytes | AsyncIterator[bytes] = b"",
        stops_at: bytes | None = None,
    ) -> None:
        if isinstance(body, bytes):
            body = _parts(body)
        #: Once this has come, the caller reads nothing more until it leaves.
        self._stops_at = stops_at
        self.stopped = asyncio.Event()
        self._body: AsyncIterator[bytes] | None = body
        self._left = asyncio.Event()
        self.sent: list[dict[str, Any]] = []
        #: Set once part of the answer's body has come.
        self.heard = asyncio.Event()
        #: Set once the relay has the whole request.
        self.taken = asyncio.Event()
        named = {"host": host, **(headers or {})}
        scope = {
            "type": "http",
            "asgi": {"version": "3.0", "spec_version": "2.3"},
            "http_version": "1.1",
            "method": method,
            "scheme": "http",
            "path": unquote(path),
            "raw_path": path.encode(),
            "query_string": query,
            "root_path": "",
            "server": ("relay", 80),
            "client": ("192.0.2.1", 40000),
            "headers": [(name.lower().encode(), value.encode()) for name, value in named.items()],
        }
        self.task = asyncio.ensure_future(app(scope, self._receive, self._send))

    async def _receive(self) -> dict[str, Any]:
        if self._body is not None and not self._left.is_set():
            part = await anext(self._body, None)
            if part is not None:
                return {"type": "http.request", "body": part, "more_body": True}
            self._body = None
            self.taken.set()
            return {"type": "http.request", "body": b"", "more_body": False}
        await self._left.wait()
        return {"type": "http.disconnect"}

    async def _send(self, message: dict[str, Any]) -> None:
        if self._left.is_set():
            return
        self.sent.append(message)
        if message["type"] == "http.response.body" and message.get("body"):
            self.heard.set()
            if self._stops_at is not None and self._stops_at in message["body"]:
                self.stopped.set()
                await self._left.wait()

    def leave(self) -> None:
        """Close the caller's connection."""
        self._left.set()

    async def ended(self) -> BaseException | None:
        """Wait for the relay to finish with this request; what it raised, if anything."""
        async with asyncio.timeout(20):
            await asyncio.wait({self.task})
        return self.task.exception()

    async def answer(self) -> _Answer:
        """The whole answer."""
        raised = await self.ended()
        if raised is not None:
            raise raised
        assert self.complete
        return self.so_far()

    def so_far(self) -> _Answer:
        """What has come of the answer."""
        start, *rest = self.sent
        return _Answer(
            start["status"],
            {name.decode().lower(): value.decode() for name, value in start["headers"]},
            b"".join(message.get("body", b"") for message in rest),
        )

    @property
    def complete(self) -> bool:
        """Whether the answer was ended, as one is that its reader may take for the whole."""
        last = self.sent[-1] if self.sent else {}
        return last.get("type") == "http.response.body" and not last.get("more_body", False)


class _Answer(SimpleNamespace):
    """One answer: its status, headers and body."""

    def __init__(self, status: int, headers: dict[str, str], body: bytes) -> None:
        super().__init__(status=status, headers=headers, body=body)

    @property
    def said(self) -> tuple[int, str | None, Any]:
        """What a client acts on: the status, when to try again, and the body."""
        try:
            body = json.loads(self.body)
        except ValueError:
            body = self.body.decode()
        return self.status, self.headers.get("retry-after"), body


async def _parts(*parts: bytes) -> AsyncIterator[bytes]:
    for part in parts:
        yield part


class _Network(httpx.AsyncBaseTransport):
    """The network of a relay's client: ``answer`` gets each request with its body still to come."""

    def __init__(self, answer: Callable[[httpx.Request], Awaitable[httpx.Response]]) -> None:
        self._answer = answer

    async def handle_async_request(self, request: httpx.Request) -> httpx.Response:
        return await self._answer(request)


class _Upstream:
    """GitHub, a provider or a connected server: it answers once it may, and says what it got."""

    def __init__(self, status: int = 200, body: bytes = b'{"ok": true}') -> None:
        self.status, self.body = status, body
        self.requests: list[httpx.Request] = []
        self.bodies: list[bytes] = []
        self.asked = asyncio.Semaphore(0)
        self.may_answer = asyncio.Event()
        self.may_answer.set()
        self.unreachable = False
        #: Called at each request, before it is answered.
        self.on_request: Callable[[], None] = lambda: None

    async def handle(self, request: httpx.Request) -> httpx.Response:
        self.requests.append(request)
        self.bodies.append(await request.aread())
        self.on_request()
        self.asked.release()
        await self.may_answer.wait()
        if self.unreachable:
            raise httpx.ConnectError("no route", request=request)
        return httpx.Response(
            self.status,
            headers={"content-type": "application/json"},
            stream=httpx.ByteStream(self.body),
        )


class _Relay:
    """One relay's listener over a fake store and a fake upstream."""

    #: How many requests one chat may have at once.
    places = 32

    def __init__(self, monkeypatch: pytest.MonkeyPatch, upstream: Any = None) -> None:
        self.monkeypatch = monkeypatch
        self.upstream = upstream or _Upstream()
        self.placeholder = self.mint()
        self.app: FastAPI
        self.store: Any

    def mint(self) -> str:
        """The placeholder of the running turn's sandbox."""
        raise NotImplementedError

    def build(self) -> FastAPI:
        """The listener's application."""
        raise NotImplementedError

    def call(self, **changes: Any) -> _Call:
        """An ordinary request of the running turn, with these changes."""
        raise NotImplementedError

    def set_running(self, running: bool) -> None:
        """Whether the chat has a running turn."""
        raise NotImplementedError

    def storage(self) -> Any:
        """The store, as the services hold it."""
        return self.store

    @asynccontextmanager
    async def started(self) -> AsyncIterator[_Relay]:
        """The listener as its process starts and stops it, reaching ``upstream`` for the network."""

        @asynccontextmanager
        async def services(app: Any, **kwargs: Any) -> AsyncIterator[None]:
            use_services(app, started_kind(**kwargs), storage=self.storage())
            yield

        self.monkeypatch.setattr(app_module, "lifespan", services)
        self.app = self.build()
        async with (
            self.app.router.lifespan_context(self.app),
            httpx.AsyncClient(transport=_Network(self.upstream.handle)) as client,
        ):
            if hasattr(self.app.state.services, "upstream"):
                use_services(self.app, upstream=client)
            yield self

    async def full(self) -> list[_Call]:
        """Take every place of the chat; the calls that hold them."""
        self.upstream.may_answer.clear()
        held = [self.call() for _ in range(self.places)]
        async with asyncio.timeout(20):
            for _ in held:
                await self.upstream.asked.acquire()
        return held

    async def let_go(self, held: Iterable[_Call]) -> None:
        """Let the upstream answer ``held``."""
        self.upstream.may_answer.set()
        for call in held:
            await call.answer()


class _GitHub(_Relay):
    """The GitHub relay, for a turn of ``athr_1`` on ``owner/repo``."""

    def __init__(self, monkeypatch: pytest.MonkeyPatch, upstream: Any = None) -> None:
        super().__init__(monkeypatch, upstream)
        self.running, self.connected, self.configured = True, True, True
        self.reads = 0
        running, connected = github_tests._Store(), github_tests._Store()
        relay = self

        class Turns:
            async def resolve_github_caller(self, **residency: Any) -> dict[str, Any] | None:
                relay.reads += 1
                if not relay.running:
                    return None
                return await running.github_relay.resolve_github_caller(**residency)

            async def record_pull_request(self, **row: Any) -> None:
                return None

        class Accounts:
            async def get_github_account(self, **owner: Any) -> dict[str, Any] | None:
                if not relay.connected:
                    return None
                return await connected.source_control.get_github_account(**owner)

            async def clear_github_tokens(self, **_account: Any) -> bool:
                return True

        self.store = SimpleNamespace(github_relay=Turns(), source_control=Accounts())
        self.decrypt: Callable[[str], str] = lambda _ciphertext: _OWNER_TOKEN

    def mint(self) -> str:
        return mint_residency_github_token(thread_id="athr_1", residency_generation=2)

    def build(self) -> FastAPI:
        app = app_module.create_github_relay_app()
        credentials = SimpleNamespace(
            api_address=GITHUB_API,
            cipher=SimpleNamespace(decrypt=lambda text: self.decrypt(text)),
            request_timeout_s=30.0,
        )
        app.dependency_overrides[get_agent_app_credentials] = lambda: (
            credentials if self.configured else None
        )
        return app

    def call(self, **changes: Any) -> _Call:
        credential = changes.pop("credential", self.placeholder)
        headers = {
            **({} if credential is None else {"authorization": f"token {credential}"}),
            **changes.pop("headers", {}),
        }
        asked = {"method": "GET", "path": "/repos/owner/repo/pulls", "host": _API, **changes}
        return _Call(self.app, asked.pop("method"), asked.pop("path"), headers=headers, **asked)

    def set_running(self, running: bool) -> None:
        self.running = running


class _Model(_Relay):
    """The model relay, for a turn of ``athr_1`` on a provided connection."""

    def __init__(self, monkeypatch: pytest.MonkeyPatch, upstream: Any = None) -> None:
        super().__init__(
            monkeypatch, upstream or _Upstream(body=json.dumps(model_tests._ANSWER).encode())
        )
        self.reads = 0
        relay = self

        class Store(model_tests._Store):
            async def resolve_model_relay_caller(self, **residency: Any) -> dict[str, Any] | None:
                relay.reads += 1
                return await super().resolve_model_relay_caller(**residency)

        self.store = Store()
        self.store.connection["base_url"] = _PROVIDER

    def mint(self) -> str:
        return mint_residency_model_token(thread_id="athr_1", residency_generation=2)

    def build(self) -> FastAPI:
        return app_module.create_model_relay_app()

    def call(self, **changes: Any) -> _Call:
        credential = changes.pop("credential", self.placeholder)
        headers = {
            "content-type": "application/json",
            **({} if credential is None else {"authorization": f"Bearer {credential}"}),
            **changes.pop("headers", {}),
        }
        asked = {"path": "/v1/chat/completions", "body": _MODEL_CALL, **changes}
        return _Call(self.app, "POST", asked.pop("path"), headers=headers, **asked)

    def set_running(self, running: bool) -> None:
        self.store.running = running


class _Mcp(_Relay):
    """The MCP relay, for a turn with two connections, whose servers answer once they may."""

    places = 64

    def __init__(self, monkeypatch: pytest.MonkeyPatch, upstream: Any = None) -> None:
        super().__init__(monkeypatch, upstream)
        self.reads = 0
        relay, answers = self, self.upstream

        class Store(mcp_tests.FakeStore):
            async def resolve_residency_attempt(self, **residency: Any) -> dict[str, Any] | None:
                relay.reads += 1
                return await super().resolve_residency_attempt(**residency)

        class Host(mcp_tests.StubHost):
            async def call_tool(self, session: Any, **kwargs: Any) -> Any:
                answers.on_request()
                answers.asked.release()
                await answers.may_answer.wait()
                return await super().call_tool(session, **kwargs)

        self.store, self.host = Store(), Host()
        monkeypatch.setattr(mcp_runtime, "_HOST_INSTANCE", self.host)

    def mint(self) -> str:
        return mint_residency_mcp_token(
            thread_id=mcp_tests._THREAD, residency_generation=mcp_tests._RESIDENCY
        )

    def build(self) -> FastAPI:
        return app_module.create_mcp_app()

    def storage(self) -> Any:
        return OneFake(self.store)

    def call(self, **changes: Any) -> _Call:
        credential = changes.pop("credential", self.placeholder)
        headers = {
            **({} if credential is None else {"authorization": f"Bearer {credential}"}),
            **changes.pop("headers", {}),
        }
        asked = {"body": _TOOL_CALL, **changes}
        return _Call(self.app, "POST", "/v1/agent/mcp", headers=headers, **asked)

    def set_running(self, running: bool) -> None:
        turn = (mcp_tests._JOB, mcp_tests._ATTEMPT, mcp_tests._LEASE)
        self.store.residency_turn = turn if running else None


# -- the order of the checks -------------------------------------------------------


def _late(relay: _Relay, clock: _Clock, body: bytes) -> AsyncIterator[bytes]:
    """``body``, which takes two seconds to arrive, while the turn that sent it ends."""

    async def arriving() -> AsyncIterator[bytes]:
        yield body[:10]
        relay.set_running(False)
        clock.ahead += 2.0
        yield body[10:]

    return arriving()


def _break_github(relay: _GitHub, faults: set[str], clock: _Clock) -> dict[str, Any]:
    """Break these rules of the GitHub relay; the request that breaks the others."""
    relay.running = "turn" not in faults
    relay.configured = "app" not in faults
    relay.connected = "connection" not in faults
    asked: dict[str, Any] = {"method": "POST", "body": _NEW_PULL}
    asked["path"] = "/repos/%6Fwner/repo/pulls" if "path" in faults else "/repos/owner/repo/pulls"
    if "host" in faults:
        asked["host"] = "example.com"
    if "placeholder" in faults:
        asked["credential"] = "agh.e30.AAAA"
    if "policy" in faults:
        asked["query"] = b"x=1"
    if "late" in faults:
        asked["body"] = _late(relay, clock, _NEW_PULL)
    if "length" in faults:
        asked["headers"] = {"content-length": str((1 << 20) + 1)}
    return asked


def _break_model(relay: _Model, faults: set[str], clock: _Clock) -> dict[str, Any]:
    """Break these rules of the model relay; the request that breaks the others."""
    relay.store.running = "turn" not in faults
    relay.store.connection["enabled"] = "connection" not in faults
    if "key" in faults:
        relay.store.connection["api_key_ciphertext"] = "unreadable"
    body = json.dumps({"model": "model-9"}).encode() if "model" in faults else _MODEL_CALL
    asked: dict[str, Any] = {"body": _late(relay, clock, body) if "late" in faults else body}
    headers = asked["headers"] = {}
    if "placeholder" in faults:
        asked["credential"] = "amd.e30.AAAA"
    if "path" in faults:
        asked["path"] = "/v1/embeddings"
    if "query" in faults:
        asked["query"] = b"x=1"
    if "type" in faults:
        headers["content-type"] = "text/plain"
    if "length" in faults:
        headers["content-length"] = str((32 << 20) + 1)
    return asked


def _break_mcp(relay: _Mcp, faults: set[str], clock: _Clock) -> dict[str, Any]:
    """Break these rules of the MCP relay; the request that breaks the others."""
    relay.set_running("turn" not in faults)
    relay.store.live = "attempt" not in faults
    body = b"{" + _TOOL_CALL if "json" in faults else _TOOL_CALL
    asked: dict[str, Any] = {"body": _late(relay, clock, body) if "late" in faults else body}
    if "placeholder" in faults:
        asked["credential"] = f"{RESIDENCY_MCP_CREDENTIAL_PREFIX}e30.AAAA"
    if "length" in faults:
        asked["headers"] = {"content-length": str((4 << 20) + 1)}
    return asked


def _model_error(message: str, code: str) -> dict[str, Any]:
    kind = "cloud_agent_model_relay"
    return {"error": {"message": message, "type": kind, "param": None, "code": code}}


def _mcp_error(message: str) -> dict[str, Any]:
    return {"detail": {"error": {"type": "invalid_request_error", "message": message}}}


def _rpc_error(message: str, code: int = -32600) -> dict[str, Any]:
    return {"jsonrpc": "2.0", "id": None, "error": {"code": code, "message": message}}


#: What each relay checks, in this order: the fault, then the status, when to try again and the body
#: of the answer to it.
_GITHUB_CHECKS: list[tuple[str, int, str | None, Any]] = [
    ("host", 421, None, "This relay serves github.com and api.github.com only.\n"),
    (
        "path",
        400,
        None,
        {"message": "Encoded or dot path segments, and fragments, are not relayed."},
    ),
    (
        "signing key",
        503,
        "5",
        {"message": "GitHub is briefly unavailable here. Try again shortly."},
    ),
    (
        "placeholder",
        401,
        None,
        {"message": "This GitHub credential is not one this relay issued."},
    ),
    ("database", 503, None, {"message": "GitHub is unavailable without a configured database."}),
    (
        "turn",
        401,
        None,
        {"message": "This chat has no running turn, so it cannot reach GitHub as its owner."},
    ),
    ("policy", 403, None, {"message": "a query string is not relayed with POST /pulls"}),
    ("app", 503, None, {"message": "GitHub is not configured on this deployment."}),
    (
        "connection",
        403,
        None,
        {
            "message": "The owner of this chat has not connected GitHub, or must reconnect it, in "
            "Cloud Agent before this chat can act on GitHub as them."
        },
    ),
    (
        "places",
        429,
        "5",
        {
            "message": "This chat already has 32 requests at GitHub. Try again when one of them "
            "ends."
        },
    ),
    ("length", 400, None, {"message": "the request body is too large"}),
    (
        "late",
        401,
        None,
        {
            "message": "This chat's turn ended or changed while the request arrived, so it was not "
            "sent to GitHub."
        },
    ),
    ("unreachable", 502, None, {"message": "GitHub could not be reached from the relay."}),
]
_NO_TURN = _model_error(
    "This chat has no running turn, so it cannot reach a model.", "no_running_turn"
)
_MODEL_CHECKS: list[tuple[str, int, str | None, Any]] = [
    (
        "signing key",
        503,
        "5",
        _model_error(
            "The model relay cannot verify credentials at the moment. Try again shortly.",
            "relay_unavailable",
        ),
    ),
    (
        "placeholder",
        401,
        None,
        _model_error("This credential is not one this relay issued.", "invalid_credential"),
    ),
    (
        "database",
        503,
        None,
        _model_error("The model relay has no database configured.", "relay_unavailable"),
    ),
    # Before the turn is looked up, unlike the other two relays.
    (
        "places",
        429,
        "5",
        _model_error("This task already has 32 model requests in flight.", "relay_busy"),
    ),
    ("turn", 409, None, _NO_TURN),
    (
        "connection",
        403,
        None,
        _model_error(
            "This deployment no longer provides the model source this task runs on.",
            "provided_unavailable",
        ),
    ),
    ("path", 404, None, _model_error("This relay does not forward that path.", "not_found")),
    (
        "query",
        400,
        None,
        _model_error(
            "This relay does not forward the query parameter 'x' on this path.",
            "query_not_allowed",
        ),
    ),
    (
        "type",
        415,
        None,
        _model_error(
            "The request body must be sent as JSON (Content-Type: application/json).",
            "unsupported_media_type",
        ),
    ),
    (
        "length",
        413,
        None,
        _model_error("The request body is too large to relay.", "request_too_large"),
    ),
    ("late", 409, None, _NO_TURN),
    (
        "model",
        403,
        None,
        _model_error(
            "This deployment does not provide that model to this task.", "model_not_allowed"
        ),
    ),
    (
        "key",
        503,
        None,
        _model_error("This deployment cannot read the provider key.", "relay_unavailable"),
    ),
    (
        "unreachable",
        502,
        None,
        _model_error(
            "The model provider could not be reached from the relay.", "provider_unreachable"
        ),
    ),
]
_NO_ATTEMPT = _mcp_error("This credential is no longer valid for tool calls.")
_MCP_CHECKS: list[tuple[str, int, str | None, Any]] = [
    (
        "database",
        503,
        None,
        _mcp_error("MCP is unavailable without a configured database."),
    ),
    (
        "signing key",
        503,
        "5",
        {
            "detail": {
                "error": {
                    "type": "server_error",
                    "message": "Tools are unavailable at the moment. Try again shortly.",
                }
            }
        },
    ),
    ("placeholder", 401, None, _mcp_error("bad signature")),
    ("turn", 401, None, _mcp_error("This chat has no running turn for tool calls.")),
    ("attempt", 401, None, _NO_ATTEMPT),
    (
        "places",
        429,
        "5",
        _rpc_error("This task already has 64 MCP requests in flight. Try again shortly."),
    ),
    ("length", 413, None, _rpc_error("An MCP request body is limited to 4194304 bytes.")),
    (
        "json",
        400,
        None,
        _rpc_error(
            "invalid JSON: Expecting property name enclosed in double quotes: "
            "line 1 column 2 (char 1)",
            -32700,
        ),
    ),
    ("late", 401, None, _NO_ATTEMPT),
]


@pytest.mark.parametrize(
    ("kind", "breaks", "checks", "first"),
    [
        pytest.param(kind, breaks, checks, first, id=f"{kind.__name__[1:].lower()}-{fault}")
        for kind, breaks, checks in (
            (_GitHub, _break_github, _GITHUB_CHECKS),
            (_Model, _break_model, _MODEL_CHECKS),
            (_Mcp, _break_mcp, _MCP_CHECKS),
        )
        for first, fault in enumerate([*(check[0] for check in checks), "nothing"])
    ],
)
async def test_a_request_is_answered_for_the_first_check_it_fails(
    monkeypatch: pytest.MonkeyPatch,
    clock: _Clock,
    kind: type[_Relay],
    breaks: Callable[..., dict[str, Any]],
    checks: list[tuple[str, int, str | None, Any]],
    first: int,
) -> None:
    """It fails this check and every later one, so an answer tells the order as well."""
    faults = {check[0] for check in checks[first:]}
    relay = kind(monkeypatch)
    async with relay.started():
        held = await relay.full() if "places" in faults else []
        asked = breaks(relay, faults, clock)
        if "signing key" in faults:
            monkeypatch.delenv("AGENT_CONTROL_TOKEN_SECRET")
        if "database" in faults:
            use_services(relay.app, storage=None)
        relay.upstream.unreachable = "unreachable" in faults
        before = len(relay.upstream.requests)

        answer = await relay.call(**asked).answer()

        if faults:
            assert answer.said == checks[first][1:]
        else:
            assert answer.status == 200
        # Only a provider that cannot be reached is asked, of all these.
        if faults - {"unreachable"}:
            assert len(relay.upstream.requests) == before
        relay.upstream.unreachable = False
        await relay.let_go(held)


# -- the credentials ---------------------------------------------------------------


@pytest.mark.parametrize("other", ["github", "model", "mcp", "worker", "none"])
@pytest.mark.parametrize("kind", [_GitHub, _Model, _Mcp])
async def test_a_placeholder_works_at_its_own_relay_only(
    monkeypatch: pytest.MonkeyPatch, kind: type[_Relay], other: str
) -> None:
    """The others refuse it unread, and GitHub's relay passes it on as it does any credential."""
    credential = {
        "github": mint_residency_github_token(thread_id="athr_1", residency_generation=2),
        "model": mint_residency_model_token(thread_id="athr_1", residency_generation=2),
        "mcp": mint_residency_mcp_token(
            thread_id=mcp_tests._THREAD, residency_generation=mcp_tests._RESIDENCY
        ),
        "worker": mint_worker_token(job_id="ajob_1", attempt_id=1, lease_generation=1),
        "none": None,
    }[other]
    relay = kind(monkeypatch)
    async with relay.started():
        answer = await relay.call(credential=credential).answer()

    if other == kind.__name__[1:].lower():
        assert (answer.status, relay.reads) == (200, 1)
        return
    # Nobody's turn was looked up, and nobody's credential was used.
    assert relay.reads == 0
    if kind is _GitHub:
        [sent] = relay.upstream.requests
        assert sent.headers.get("authorization") == (credential and f"token {credential}")
        return
    assert relay.upstream.requests == []
    assert answer.said == (
        401,
        None,
        _model_error("This relay accepts only a task's own credential.", "invalid_credential")
        if kind is _Model
        else _mcp_error("This endpoint takes a chat's MCP credential."),
    )


async def test_requests_to_github_without_a_placeholder_share_five_hundred_places(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    relay = _GitHub(monkeypatch)
    relay.places = 500
    async with relay.started():
        relay.placeholder, own = None, relay.placeholder  # type: ignore[assignment]
        held = await relay.full()
        refused = await relay.call(host=_WEB, path="/other/repo.git/info/refs").answer()
        assert refused.said == (
            429,
            "5",
            "The GitHub relay is already forwarding as many requests without a session credential "
            "as it may. Try again shortly.\n",
        )
        as_the_owner = relay.call(credential=own)
        await relay.let_go(held)
        assert (await as_the_owner.answer()).status == 200


@pytest.mark.parametrize("unread", ["Basic not-base64", "Digest name", "Basic Og=="])
async def test_a_credential_that_github_s_relay_cannot_read_is_not_sent_on(
    monkeypatch: pytest.MonkeyPatch, unread: str
) -> None:
    relay = _GitHub(monkeypatch)
    async with relay.started():
        call = relay.call(
            host=_WEB, path="/other/repo.git/info/refs", headers={"authorization": unread}
        )
        assert (await call.answer()).status == 200
    [sent] = relay.upstream.requests
    assert "authorization" not in sent.headers


def _logged(caplog: pytest.LogCaptureFixture) -> str:
    """Everything the records hold: messages, fields and tracebacks."""
    lines = []
    for record in caplog.records:
        lines.append(repr(vars(record)))
        if record.exc_info and record.exc_info[0] is not None:
            lines.extend(traceback.format_exception(*record.exc_info))
    return "\n".join(lines)


@pytest.mark.parametrize("kind", [_GitHub, _Model])
@pytest.mark.parametrize("ending", ["served", "refused", "unreachable", "unreadable", "cut"])
async def test_a_real_credential_is_in_no_answer_and_no_log_line(
    monkeypatch: pytest.MonkeyPatch,
    caplog: pytest.LogCaptureFixture,
    kind: type[_Relay],
    ending: str,
) -> None:
    caplog.set_level(logging.DEBUG)
    # The listeners install the process's logging, which would take pytest's handler away.
    monkeypatch.setattr(app_module, "configure_process_logging", lambda: None)
    cut = _CutStream()

    async def cut_off(_request: httpx.Request) -> httpx.Response:
        return httpx.Response(200, headers={"content-type": "text/event-stream"}, stream=cut)

    relay = kind(monkeypatch)
    if ending == "refused":
        relay.upstream.status = 401
    relay.upstream.unreachable = ending == "unreachable"
    if ending == "cut":
        relay.upstream.handle = cut_off
    if ending == "unreadable" and isinstance(relay, _GitHub):

        def unreadable(_text: str) -> str:
            raise SourceControlError("the ciphertext does not open")

        relay.decrypt = unreadable
    elif ending == "unreadable":
        relay.store.connection["api_key_ciphertext"] = "unreadable"
    async with relay.started():
        call = relay.call()
        raised = await call.ended()

    assert (raised is not None) == (ending == "cut")
    assert (
        call.so_far().status
        == {
            "served": 200,
            "refused": 502 if kind is _Model else 401,
            "unreachable": 502,
            "unreadable": 503 if kind is _Model else 403,
            "cut": 200,
        }[ending]
    )
    if ending in {"served", "refused"}:
        sent = relay.upstream.requests[0].headers["authorization"]
        assert sent == f"Bearer {_PROVIDER_KEY if kind is _Model else _OWNER_TOKEN}"
    told = repr(call.sent) + repr(raised) + _logged(caplog)
    basic = base64.b64encode(f"x-access-token:{_OWNER_TOKEN}".encode()).decode()
    for secret in (_OWNER_TOKEN, basic, _PROVIDER_KEY, relay.placeholder):
        assert secret not in told


class _McpServer(_Upstream):
    """A connected server and the issuer of its tokens; an HTTP error repeats what it was sent."""

    def __init__(self, ending: str, *, opens: bool) -> None:
        super().__init__()
        self.ending, self.opens = ending, opens
        self.sent = ""

    async def handle(self, request: httpx.Request) -> httpx.Response:
        self.requests.append(request)
        body = (await request.aread()).decode()
        sent = f"{dict(request.headers)} {body}"
        self.sent += sent
        if request.url.path == "/token":
            if self.ending == "refused":
                renewed = {"access_token": _MCP_RENEWED_TOKEN, "token_type": "Bearer"}
                return httpx.Response(200, json=renewed)
            refusal = {"error": "invalid_grant", "error_description": sent}
            return httpx.Response(400, json=refusal)
        asked = json.loads(body)
        if self.ending == "served" or (self.opens and asked["method"] != "tools/call"):
            result = {
                "supportedVersions": ["2026-07-28"],
                "capabilities": {"tools": {}},
                "content": [{"type": "text", "text": "done"}],
            }
            return httpx.Response(200, json={"jsonrpc": "2.0", "id": asked["id"], "result": result})
        if self.ending == "unreachable":
            raise httpx.ConnectError("no route", request=request)
        if self.ending == "cut":
            events = {"content-type": "text/event-stream"}
            return httpx.Response(200, headers=events, stream=_CutStream())
        error = {"jsonrpc": "2.0", "id": asked["id"], "error": {"code": 1, "message": sent}}
        return httpx.Response(400 if self.ending == "failed" else 401, json=error)


#: What the answer to a call says, by how the call ends.
_MCP_SAID = {
    "served": '"done"',
    "refused": "the server rejected this connection's credential",
    "not-renewed": "the server rejected this connection's credential",
    "failed": "the server answered 400 to",
    "unreachable": "the server could not be reached",
    "cut": "the server stopped answering while it was replying",
    "unreadable": "is not one of this session's tools",
}


def _connected(relay: _Mcp, auth: str) -> dict[str, Any]:
    """Have ``relay`` reach its upstream for the connection it calls, which holds these secrets."""
    network = _Network(relay.upstream.handle)
    relay.monkeypatch.setattr(
        transports, "pinned_client", lambda timeout: httpx.AsyncClient(transport=network)
    )
    row = relay.store.connections[8]
    row.update(
        url="https://1.1.1.1/mcp",
        auth_config={"header_name": "X-Api-Key", "scheme": ""},
        access_token_ciphertext=mcp_cipher().encrypt(_MCP_TOKEN),
    )
    if auth == "sign-in":
        row.update(
            auth_kind="oauth",
            auth_config={"client_id": "client-1"},
            refresh_token_ciphertext=mcp_cipher().encrypt(_MCP_REFRESH_TOKEN),
            client_secret_ciphertext=oauth_cipher().encrypt(_MCP_CLIENT_SECRET),
            client_auth_method="client_secret_post",
            issuer="https://1.1.1.1",
            resource="https://1.1.1.1/mcp",
            token_endpoint="https://1.1.1.1/token",
            refresh_generation=0,
        )
        credentials = _McpCredentials(row)
        for name in (
            "claim_mcp_refresh",
            "release_mcp_refresh_claim",
            "set_mcp_credential",
            "set_mcp_connection_status",
        ):
            setattr(relay.store, name, getattr(credentials, name))
    return row


@pytest.mark.parametrize(
    ("auth", "accept"),
    [("header", "application/json"), ("sign-in", "application/json, text/event-stream")],
    ids=["header", "sign-in"],
)
@pytest.mark.parametrize(
    ("ending", "opens"),
    [
        pytest.param(ending, opens, id=f"{ending}-{'at-the-call' if opens else 'at-the-opening'}")
        for ending in _MCP_SAID
        for opens in (True, False)
        # These two end no differently at the opening.
        if opens or ending not in {"served", "unreadable"}
    ],
)
async def test_the_secrets_of_a_connection_are_in_no_answer_and_no_log_line(
    monkeypatch: pytest.MonkeyPatch,
    caplog: pytest.LogCaptureFixture,
    ending: str,
    auth: str,
    opens: bool,
    accept: str,
) -> None:
    """Its header or its tokens, also when an HTTP error of its server or issuer repeats them."""
    caplog.set_level(logging.DEBUG)
    monkeypatch.setattr(app_module, "configure_process_logging", lambda: None)
    monkeypatch.setattr(refresh, "_refused_renewals", {})
    monkeypatch.setattr(refresh, "_unanswered", {})
    server = _McpServer(ending, opens=opens)
    relay = _Mcp(monkeypatch, server)
    host = McpHost(policy=policy_from_environment)
    monkeypatch.setattr(mcp_runtime, "_HOST_INSTANCE", host)
    connection = _connected(relay, auth)
    if ending == "unreadable":
        connection["access_token_ciphertext"] = "unreadable"
    async with relay.started():
        call = relay.call(headers={"accept": accept})
        answer = await call.answer()
        await host.aclose()

    assert answer.status == 200 and _MCP_SAID[ending] in answer.body.decode()
    used = set() if ending == "unreadable" else {_MCP_TOKEN}
    if auth == "sign-in" and ending in {"refused", "not-renewed"}:
        used |= {_MCP_REFRESH_TOKEN, _MCP_CLIENT_SECRET}
        used |= {_MCP_RENEWED_TOKEN} if ending == "refused" else set()
    secrets = {_MCP_TOKEN, _MCP_RENEWED_TOKEN, _MCP_REFRESH_TOKEN, _MCP_CLIENT_SECRET}
    assert {secret for secret in secrets if secret in server.sent} == used
    assert relay.placeholder not in server.sent
    told = repr(call.sent) + repr(connection["error_detail"]) + _logged(caplog)
    for secret in (*secrets, relay.placeholder):
        assert secret not in told


@pytest.mark.parametrize("kind", [_GitHub, _Model])
@pytest.mark.parametrize("status", [302, 307])
async def test_a_redirect_is_answered_and_never_followed(
    monkeypatch: pytest.MonkeyPatch, kind: type[_Relay], status: int
) -> None:
    """The next address would be sent the credential, and the upstream chose it."""
    relay = kind(monkeypatch)

    async def elsewhere(request: httpx.Request) -> httpx.Response:
        relay.upstream.requests.append(request)
        location = {"location": "https://elsewhere.example/v1/messages"}
        return httpx.Response(status, headers=location, stream=httpx.ByteStream(b"moved"))

    relay.upstream.handle = elsewhere
    async with relay.started():
        answer = await relay.call().answer()

    assert (answer.status, answer.body) == (status, b"moved")
    assert len(relay.upstream.requests) == 1


# -- waiting -----------------------------------------------------------------------


async def test_a_model_request_that_waited_to_be_read_is_checked_against_its_turn_again(
    monkeypatch: pytest.MonkeyPatch, clock: _Clock
) -> None:
    """A chat's large bodies are read one after another, and its turn may end meanwhile."""
    large = json.dumps({"model": "model-1", "messages": ["x" * (64 << 10)]}).encode()
    relay = _Model(monkeypatch)
    async with relay.started():
        calls = [relay.call(body=large) for _ in range(2)]
        # Both have arrived whole. The process that reads them has not started yet.
        await asyncio.gather(*(call.taken.wait() for call in calls))
        relay.set_running(False)
        clock.ahead += 2.0
        answers = [await call.answer() for call in calls]
    assert [answer.said for answer in answers] == [(409, None, _NO_TURN)] * 2
    assert relay.upstream.requests == []


async def test_a_list_of_tools_that_waited_for_another_is_checked_against_its_turn_again(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """A chat gets one list at a time, and its turn may end while the next one waits."""
    relay = _Mcp(monkeypatch)
    began, go = asyncio.Event(), asyncio.Event()
    read = relay.store.get_mcp_connection

    async def slowly(**asked: Any) -> Any:
        began.set()
        await go.wait()
        return await read(**asked)

    monkeypatch.setattr(relay.store, "get_mcp_connection", slowly)
    listing = json.dumps(mcp_tests._rpc("tools/list")).encode()
    async with relay.started():
        first = relay.call(body=listing)
        await began.wait()
        second = relay.call(body=listing)
        await second.taken.wait()
        for _ in range(100):
            await asyncio.sleep(0)
        assert not second.sent
        relay.set_running(False)
        go.set()
        assert (await first.answer()).status == 200
        assert (await second.answer()).said == (401, None, _NO_ATTEMPT)


@pytest.mark.parametrize("kind", [_GitHub, _Model, _Mcp])
async def test_a_request_past_its_chat_s_places_does_not_wait_for_one(
    monkeypatch: pytest.MonkeyPatch, kind: type[_Relay]
) -> None:
    """It is refused unread, however its turn ends, and the next is served once a place is free."""
    relay = kind(monkeypatch)
    async with relay.started():
        held = await relay.full()
        never = asyncio.Event()

        async def endless() -> AsyncIterator[bytes]:
            await never.wait()
            yield b""

        refused = relay.call(body=endless())
        assert (await refused.answer()).status == 429
        assert not refused.taken.is_set()
        await relay.let_go(held)
        assert (await relay.call().answer()).status == 200


# -- a caller that leaves, and an answer that is cut ---------------------------------


class _CutStream(httpx.AsyncByteStream):
    """An answer that begins, and that its sender breaks off once it is told to, or at once."""

    def __init__(self, *, waits: bool = False) -> None:
        self.go = asyncio.Event()
        if not waits:
            self.go.set()
        self.closed = False

    async def __aiter__(self) -> AsyncIterator[bytes]:
        yield b"data: first\n\n"
        await self.go.wait()
        raise httpx.ReadError("the sender went away")

    async def aclose(self) -> None:
        self.closed = True


class _Cut(_Upstream):
    """An upstream that begins every answer and never ends one."""

    def __init__(self, *, waits: bool) -> None:
        super().__init__()
        self.waits = waits
        self.streams: list[_CutStream] = []

    async def handle(self, request: httpx.Request) -> httpx.Response:
        answer = await super().handle(request)
        self.streams.append(_CutStream(waits=self.waits))
        return httpx.Response(200, headers=answer.headers, stream=self.streams[-1])


@pytest.mark.parametrize("kind", [_GitHub, _Model])
async def test_an_answer_that_is_cut_does_not_look_whole_and_frees_its_place(
    monkeypatch: pytest.MonkeyPatch, kind: type[_Relay]
) -> None:
    relay = kind(monkeypatch, _Cut(waits=False))
    async with relay.started():
        for _ in range(relay.places + 1):
            call = relay.call()
            assert isinstance(await call.ended(), httpx.ReadError)
            assert call.so_far().body == b"data: first\n\n"
            assert not call.complete
    assert all(stream.closed for stream in relay.upstream.streams)


@pytest.mark.parametrize("kind", [_GitHub, _Model])
async def test_a_caller_that_leaves_mid_answer_frees_its_place(
    monkeypatch: pytest.MonkeyPatch, kind: type[_Relay]
) -> None:
    relay = kind(monkeypatch, _Cut(waits=True))
    async with relay.started():
        calls = [relay.call() for _ in range(relay.places)]
        await asyncio.gather(*(call.heard.wait() for call in calls))
        assert (await relay.call().answer()).status == 429
        for call in calls:
            call.leave()
        assert [await call.ended() for call in calls] == [None] * relay.places
        assert all(stream.closed for stream in relay.upstream.streams)
        after = relay.call()
        await after.heard.wait()
        after.leave()
        await after.ended()


async def test_a_caller_of_github_that_leaves_before_the_answer_keeps_its_place_until_it(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """GitHub may have done what was asked, so the request is not cut."""
    relay = _GitHub(monkeypatch)
    async with relay.started():
        held = await relay.full()
        for call in held:
            call.leave()
        for _ in range(100):
            await asyncio.sleep(0)
        assert not any(call.task.done() for call in held)
        assert (await relay.call().answer()).status == 429
        relay.upstream.may_answer.set()
        assert [await call.ended() for call in held] == [None] * relay.places
        assert (await relay.call().answer()).status == 200


async def test_a_caller_of_a_model_that_leaves_before_the_answer_frees_its_place_at_once(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    relay = _Model(monkeypatch)
    async with relay.started():
        held = await relay.full()
        for call in held:
            call.leave()
        assert [await call.ended() for call in held] == [None] * relay.places
        relay.upstream.may_answer.set()
        assert (await relay.call().answer()).status == 200


# -- a push to GitHub ----------------------------------------------------------------


def _push(ref: str, *, old: str = "0" * 40) -> bytes:
    return github_tests._pkt(f"{old} {'a' * 40} {ref}\0report-status\n") + b"0000PACK"


async def test_a_push_goes_to_github_as_it_comes_and_is_never_held(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """A repository can be larger than the memory the relay has."""
    piece, pieces = b"\xa5" * (1 << 20), 256
    given = taken = 0
    behind: list[int] = []

    async def pack() -> AsyncIterator[bytes]:
        nonlocal given
        yield _push("refs/heads/fix")
        for _ in range(pieces):
            given += 1
            behind.append(given - taken)
            yield piece

    class GitHub(_Upstream):
        async def handle(self, request: httpx.Request) -> httpx.Response:
            nonlocal taken
            self.requests.append(request)
            stream = request.stream
            assert isinstance(stream, httpx.AsyncByteStream)
            parts = aiter(stream)
            assert await anext(parts) == _push("refs/heads/fix")
            async for part in parts:
                if part:  # the request's end is an empty one
                    assert part == piece
                    taken += 1
            return httpx.Response(200, stream=httpx.ByteStream(b"unpack ok"))

    relay = _GitHub(monkeypatch, GitHub())
    async with relay.started():
        push = relay.call(
            method="POST", host=_WEB, path="/owner/repo.git/git-receive-pack", body=pack()
        )
        assert (await push.answer()).body == b"unpack ok"
    assert (given, taken) == (pieces, pieces)
    assert max(behind) == 1
    [sent] = relay.upstream.requests
    basic = base64.b64encode(f"x-access-token:{_OWNER_TOKEN}".encode()).decode()
    assert sent.headers["authorization"] == f"Basic {basic}"


async def test_a_caller_that_leaves_while_it_pushes_frees_its_place(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    relay = _GitHub(monkeypatch)

    async def stalled() -> AsyncIterator[bytes]:
        yield _push("refs/heads/fix")
        yield b"pack"
        push.leave()

    async with relay.started():
        for _ in range(relay.places + 1):
            push = relay.call(
                method="POST", host=_WEB, path="/owner/repo.git/git-receive-pack", body=stalled()
            )
            await push.ended()
            assert not push.sent
        assert (await relay.call().answer()).status == 200


async def test_four_refused_pushes_of_a_chat_are_read_to_their_end_and_no_more(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """git shows a refusal once it has sent its pack, and the relay reads that for a few only."""
    relay = _GitHub(monkeypatch)
    read_on, rest = asyncio.Semaphore(0), asyncio.Event()

    async def tag() -> AsyncIterator[bytes]:
        yield _push("refs/tags/v1")
        read_on.release()
        await rest.wait()

    def push() -> _Call:
        path = "/owner/repo.git/git-receive-pack"
        return relay.call(method="POST", host=_WEB, path=path, body=tag())

    async with relay.started():
        read = [push() for _ in range(4)]
        async with asyncio.timeout(20):
            for _ in read:
                await read_on.acquire()
        assert b"ng refs/tags/v1 " in (await push().answer()).body
        assert not any(call.sent for call in read)
        rest.set()
        for call in read:
            assert b"ng refs/tags/v1 " in (await call.answer()).body
    assert relay.upstream.requests == []


# -- the database ------------------------------------------------------------------


class _InUse:
    """A store that says how many of its calls are under way."""

    def __init__(self, inner: Any, count: list[int]) -> None:
        self._inner, self._count = inner, count

    def __getattr__(self, name: str) -> Any:
        found = getattr(self._inner, name)
        if not callable(found):
            return _InUse(found, self._count) if hasattr(found, "__dict__") else found
        if not inspect.iscoroutinefunction(found):
            return found

        async def counted(*args: Any, **kwargs: Any) -> Any:
            self._count.append(1)
            try:
                await asyncio.sleep(0)
                return await found(*args, **kwargs)
            finally:
                self._count.pop()

        return counted


@pytest.mark.parametrize("kind", [_GitHub, _Model, _Mcp])
async def test_the_database_is_not_in_use_while_an_upstream_answers(
    monkeypatch: pytest.MonkeyPatch, kind: type[_Relay]
) -> None:
    relay = kind(monkeypatch)
    in_use: list[int] = []
    seen: list[int] = []
    storage = relay.storage()
    monkeypatch.setattr(relay, "storage", lambda: _InUse(storage, in_use))
    relay.upstream.on_request = lambda: seen.append(len(in_use))
    async with relay.started():
        assert (await relay.call().answer()).status == 200
    assert relay.reads == 1
    assert seen == [0]


async def test_a_place_is_free_when_its_request_ends_and_not_once_python_collects_it(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    gc.disable()
    try:
        relay = _GitHub(monkeypatch)
        async with relay.started():
            for _ in range(relay.places + 1):
                assert (await relay.call().answer()).status == 200
    finally:
        gc.enable()

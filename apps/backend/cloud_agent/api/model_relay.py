"""The model relay: a sandbox's agent calls a provided model without holding its key.

A connection the deployment provides keeps its key in the control plane. A
member's CLI on one is told its provider is this relay (the connection's own
path on the host's model tunnel) and holds a residency's ``amd.`` placeholder
(:func:`cloud_agent.tokens.mint_residency_model_token`) as its API key, which
no provider accepts. On every request this relay resolves the placeholder to
the running turn it speaks for, forwards the request to the connection's own
endpoint with the deployment's key, and records for the turn's owner what the
answer says it used.

**The placeholder is fenced like the other relays' credentials.** It buys
something only while its residency is the chat's hot one and is serving a
running, leased, unstopped turn on an enrolled host
(``OperatorModelRepository.resolve_relay_caller``), and only for the provided
connection that turn runs on, at the revision the member's process was started
on. Stop, a superseded attempt, a rotated residency, a removed host, and a
connection disabled, deleted or moved to another Base URL all take effect on
the next request, with nothing to revoke anywhere.

**It is not a proxy.** The destination is the connection's Base URL and
nothing a request says changes it. Only the inference and listing paths an
agent CLI calls under that URL are forwarded, matched whole
(:func:`cloud_agent.domain.operator_models.relay_route`), and only for a model
the connection lists. A credential that is not a placeholder is refused, not
passed on: no sandbox presents a provider key here. Of a request's headers
only a short list goes on (``_FORWARDED_HEADERS``): a sandbox borrows the
deployment's key, not what a header can make that key do. Of its query string
only the parameters an agent CLI sends on that path go on; one that names a
model or a route is refused, as in the body, because a gateway may serve the
model a query names over the one its body names (``_forwarded_query``).

**A body is read only for a caller that buys something.** The placeholder is
resolved to its running turn first, so one whose turn has ended is refused
before the relay holds or decodes a byte of the body, and again once the body
has arrived, so a turn stopped meanwhile buys nothing. A body has
:data:`BODY_TIMEOUT_S` to arrive, and the bodies still arriving hold at most
:data:`MAX_BUFFERED_BYTES` of this process between them: past that a request
is answered 503, to be tried again shortly, rather than let slow uploads take
the memory every turn's requests share.

**A request's use is recorded here, outside the sandbox.** The answer to an
inference request names the tokens it used (``domain.model_usage``); when it
ends, they are added to what the owner used today (``record_operator_request``),
with what they cost at the model's listed prices, by the gateway's formula and
rounding. An answer that named no usage, or was cut short before it could, is
recorded by estimate, as the gateway bills a stream its client closed: the
request's text as input, and the text the answer produced so far as output
(``domain.model_usage``). A request the provider did not serve (unreachable,
or answered with an error) records nothing. A record that could not be
written is written again later (``_model_relay_charges``).

**An owner's own connection comes this way in one case.** While the
deployment holds a secret its sign-in provider must be sent
(``application.model_sign_in_secret``), a turn on an owner's connection to
that provider is launched here too. The fence is the same, and the connection
is the owner's own, read scoped to the turn's owner. The request goes on with
the owner's key and the deployment's secret, neither of which the sandbox
holds. Nothing is recorded for it: the owner's provider bills the owner. And
the provider's answer is relayed as it is, a refusal of the owner's key
included.

**Nothing here limits use.** No budget, quota or cap on requests in flight is
kept per owner or per model: the provider's own limits on the deployment's key
are what bound spending, and a turn reaches the relay only while it runs. The
bound on bodies still arriving is the process's memory, not anyone's share.

**Nothing of a request or an answer is stored or logged.** A request body is
read once to find the model it names and forwarded unchanged; an answer is
streamed back as it arrives, the provider's errors included, and read only
for its usage record. The provider is asked for no content encoding, so that
record can be read. The client every request is forwarded with keeps no
cookie from one answer to the next.

**A caller that leaves ends its request.** A stopped turn's CLI closes its
connection; from then on the provider is no longer waited for, and the
provider's connection is closed, whether or not an answer had begun.

See "Provided models" in ``docs/developer/operations.md``.
"""

from __future__ import annotations

import asyncio
import json
import re
import time
from dataclasses import dataclass
from datetime import UTC, datetime
from http.cookiejar import CookieJar, DefaultCookiePolicy
from typing import TYPE_CHECKING, Any, Protocol
from urllib.parse import unquote_plus, urlencode

import httpx
from fastapi import APIRouter, Depends, Request
from fastapi.responses import JSONResponse, Response, StreamingResponse

from cloud_agent.api._model_relay_charges import (
    Charge,
    PendingCharges,
    report,
    write_charge,
)
from cloud_agent.api.deps import get_storage
from cloud_agent.application.model_connection_check import guard_base_url
from cloud_agent.application.model_connection_stream import CheckStop
from cloud_agent.application.model_connections import (
    model_connection_cipher,
    operator_connection_cipher,
)
from cloud_agent.application.model_sign_in_secret import secret_headers
from cloud_agent.crypto.credential_cipher import CredentialCipherError
from cloud_agent.domain.model_usage import TokenUsage, UsageReader, estimated_prompt_tokens
from cloud_agent.domain.operator_models import is_messages_path, relay_route, request_cost
from cloud_agent.logging_utils import get_logger
from cloud_agent.mcp.transports import pinned_transport
from cloud_agent.ports.operator_models import ChargeOutcomeUnknown
from cloud_agent.tokens import InvalidAgentToken, parse_residency_model_token
from cloud_agent_shared.shared_protocol import is_residency_model_credential

if TYPE_CHECKING:
    from collections.abc import AsyncIterator, Awaitable, Callable, Coroutine

    from starlette.types import Receive, Scope, Send

    from cloud_agent.domain.operator_models import ModelPrices, RelayRoute
    from cloud_agent.ports import OperatorModelRepository

logger = get_logger("cloud_agent.model_relay")

router = APIRouter()

#: Never forwarded in either direction: they describe this hop, not the request.
_HOP_HEADERS = frozenset(
    {
        "connection",
        "keep-alive",
        "proxy-authenticate",
        "proxy-authorization",
        "te",
        "trailer",
        "transfer-encoding",
        "upgrade",
        "host",
        "content-length",
    }
)
#: The only headers of a client's request that go on to the provider, beside
#: the key and the content encoding the relay writes itself. A
#: provider reads some headers as instructions about the key: which
#: organization or project to bill, which application a call is attributed to,
#: where it claims to come from. A sandbox is lent the key's use, not that
#: authority, so a header is forwarded only when an agent CLI needs the
#: provider to see it.
_FORWARDED_HEADERS = frozenset(
    {
        "accept",
        "content-type",
        "user-agent",
        "anthropic-version",
        "anthropic-beta",
        "openai-beta",
    }
)
#: An answer can stream for minutes; a stalled connection still ends.
_UPSTREAM_TIMEOUT = httpx.Timeout(connect=15.0, read=600.0, write=600.0, pool=15.0)
#: Connections to providers. A streamed answer holds one for as long as it
#: streams, and this process forwards every running turn's requests, so this is
#: how many model calls the deployment makes at once: at httpx's default of
#: 100, the next call waited up to the pool timeout for one to come free, then
#: was answered 502. Each is a file descriptor, beside the caller's own (the
#: ``model-relay`` service's ``ulimits``).
#:
#: Of those whose calls ended it keeps httpx's default of twenty, for httpx's
#: five seconds: no later than uvicorn, which many endpoints run on, closes an
#: idle one itself. Not more. httpcore 1.0's pool walks every connection it
#: holds, once for each idle one, whenever a call starts or ends; keeping all
#: of 150 made the next 150 calls take four seconds to dispatch, and of 300,
#: thirty, all of it on this process's one event loop. It also closes every
#: idle connection once it holds more than that many in all, so a larger number
#: would only ever keep connections while the relay is nearly idle.
_UPSTREAM_LIMITS = httpx.Limits(
    max_connections=1000, max_keepalive_connections=20, keepalive_expiry=5.0
)
#: The largest request body read and forwarded. A model request carries the
#: whole conversation, images included; a provider refuses far smaller ones.
MAX_BODY_BYTES = 32 * 1024 * 1024
#: How long a request body may take to arrive, from when the relay starts
#: reading it. A CLI sends its request as fast as its connection carries it,
#: the largest in seconds; a caller that stops sending would otherwise keep
#: what it sent held here for as long as it kept the connection open.
BODY_TIMEOUT_S = 60.0
#: The most bytes of request bodies this process holds while they arrive, all
#: requests together: room for eight of the largest at once. The bodies CLIs
#: send arrive in moments, so this many arrive at once only when something is
#: holding them back.
MAX_BUFFERED_BYTES = 8 * MAX_BODY_BYTES
#: What a request refused for want of that room is told to wait, in seconds.
_RETRY_AFTER_S = 5
#: Logged for a request whose caller left before the provider answered. Nobody
#: reads the response.
_CALLER_LEFT = 499
#: The Anthropic error type a refusal of each status is answered as.
_ANTHROPIC_TYPES = {
    401: "authentication_error",
    403: "permission_error",
    404: "not_found_error",
    413: "request_too_large",
    400: "invalid_request_error",
}


class _RelayStorage(Protocol):
    operator_models: OperatorModelRepository


class _Refused(Exception):
    """This request is not forwarded; ``code`` names why in the relay's vocabulary."""

    def __init__(
        self, status: int, code: str, message: str, *, retry_after: int | None = None
    ) -> None:
        super().__init__(message)
        self.status = status
        self.code = code
        self.message = message
        #: Seconds the caller is told to wait before it tries again, if any.
        self.retry_after = retry_after


class _Arriving:
    """The bytes of request bodies this process holds while they arrive."""

    def __init__(self) -> None:
        self.held = 0

    def hold(self, size: int) -> None:
        """Count ``size`` more bytes held, or refuse the request they would take past the bound."""
        if self.held + size > MAX_BUFFERED_BYTES:
            raise _Refused(
                503,
                "relay_busy",
                "The model relay is receiving as much as it can hold at once. Try again shortly.",
                retry_after=_RETRY_AFTER_S,
            )
        self.held += size

    def release(self, size: int) -> None:
        """Count ``size`` bytes no longer held."""
        self.held -= size


#: This process's request bodies still arriving (:data:`MAX_BUFFERED_BYTES`).
_ARRIVING = _Arriving()

#: This process's records not written yet. A test replaces it through
#: :func:`get_pending`.
_PENDING = PendingCharges()


def get_pending() -> PendingCharges:
    """Dependency: the process's charges not written yet."""
    return _PENDING


async def close_pending(timeout: float = 10.0) -> None:
    """Before the process stops: try each charge not written yet once more."""
    await _PENDING.close(timeout)


def get_relay_client(request: Request) -> httpx.AsyncClient | None:
    """Dependency: the listener's upstream client; ``None`` opens one for the request."""
    return getattr(request.app.state, "model_relay_http", None)


def get_endpoint_guard() -> Callable[[str], Awaitable[None]]:
    """Dependency: the check every upstream dial passes first.

    The control plane's own rule for an inference endpoint: public IPv4 only,
    and the dial that follows is pinned to the addresses checked.
    """
    return guard_base_url


def relay_client(transport: httpx.AsyncBaseTransport | None = None) -> httpx.AsyncClient:
    """The client the relay forwards with: pinned dials, no proxy, no redirects, no cookies.

    One client forwards every owner's requests, so it keeps nothing between
    them. Left to itself it would store a cookie an answer set and send it
    with the next request to that host, another owner's included. Its pool's
    limits are the transport's: given a transport, httpx ignores a client's.
    ``transport`` replaces the pinned dial in a test.
    """
    return httpx.AsyncClient(
        transport=transport if transport is not None else pinned_transport(limits=_UPSTREAM_LIMITS),
        follow_redirects=False,
        trust_env=False,
        timeout=_UPSTREAM_TIMEOUT,
        cookies=CookieJar(policy=DefaultCookiePolicy(allowed_domains=[])),
    )


#: Charge writes still running after their request was cancelled, held so the
#: loop does not drop them before they end.
_settling: set[asyncio.Task[None]] = set()


@dataclass
class _Admitted:
    """One request this relay will forward, and whose use it is recorded as."""

    store: _RelayStorage
    pending: PendingCharges
    caller: dict[str, Any]
    #: The path's route; ``None`` until the caller's connection is known.
    route: RelayRoute | None = None
    #: The query string the provider is sent (:func:`_forwarded_query`).
    query: str = ""
    model: str | None = None
    prices: ModelPrices | None = None
    #: The request's text as input tokens: what is recorded as its input
    #: when the answer names none.
    estimated_tokens: int = 0
    charged: bool = False
    #: Whether the request was handed to the provider, which may then have
    #: served it whatever happened here afterwards.
    sent: bool = False

    @property
    def connection(self) -> dict[str, Any]:
        """The connection the turn runs on."""
        connection: dict[str, Any] = self.caller["connection"]
        return connection

    @property
    def owned(self) -> bool:
        """Whether that connection is the turn owner's own, not one the deployment provides."""
        return bool(self.caller.get("owned"))

    async def charge(self, used: TokenUsage, *, estimated: bool) -> None:
        """Add what the request used, and what that cost, to its owner's use today, once.

        ``used`` is what the answer named, or the estimate of it
        (``estimated``). A request that is not an inference call is never
        recorded, and neither is one on the owner's own connection, which the
        owner's provider bills. A model with no listed prices is recorded by its tokens, at
        no cost. A write that failed is kept and written later; one whose
        outcome is unknown is reported, not written twice.
        """
        if self.charged or self.model is None or self.owned:
            return
        self.charged = True
        charge = Charge(
            connection_id=str(self.connection["id"]),
            user_id=str(self.caller["user_id"]),
            model=self.model,
            day=datetime.now(UTC).date(),
            cost_microusd=0 if self.prices is None else request_cost(self.prices, used),
            used=used,
            estimated=estimated,
            job_id=self.caller.get("job_id"),
        )
        write = asyncio.get_running_loop().create_task(write_charge(self.store, charge))
        try:
            # Shielded: a request cancelled while its charge is written, as
            # when the server stops while an answer ends, leaves the write to
            # finish rather than abandoning it half sent.
            await asyncio.shield(write)
        except ChargeOutcomeUnknown:
            report("agent_model_relay_charge_unknown", charge, error=True)
            return
        except asyncio.CancelledError:
            _settling.add(write)
            write.add_done_callback(lambda done: self._settle(charge, done))
            raise
        except Exception:
            # The answer was relayed: its record is kept and written later
            # rather than failing the turn or being let go.
            logger.warning(
                "agent_model_relay_charge_retry",
                extra={"event": "agent_model_relay_charge_retry", **charge.facts()},
                exc_info=True,
            )
            self.pending.keep(self.store, charge)
            return
        report("agent_model_relay_charged", charge)

    def _settle(self, charge: Charge, write: asyncio.Task[None]) -> None:
        """Say how a charge ended whose request was cancelled while it was written."""
        _settling.discard(write)
        failure = None if write.cancelled() else write.exception()
        if write.cancelled() or isinstance(failure, ChargeOutcomeUnknown):
            report("agent_model_relay_charge_unknown", charge, error=True)
        elif failure is not None:
            logger.warning(
                "agent_model_relay_charge_retry",
                extra={"event": "agent_model_relay_charge_retry", **charge.facts()},
            )
            self.pending.keep(self.store, charge)
        else:
            report("agent_model_relay_charged", charge)

    async def charge_estimate(self) -> None:
        """Record a request whose answer was never read: its input, by estimate."""
        await self.charge(TokenUsage(prompt=self.estimated_tokens), estimated=True)


def _refusal(raw_path: str, refused: _Refused) -> Response:
    """A refusal in the error dialect of the API the path belongs to."""
    body: dict[str, Any]
    if is_messages_path(raw_path):
        body = {
            "type": "error",
            "error": {
                "type": _ANTHROPIC_TYPES.get(refused.status, "api_error"),
                "message": refused.message,
                "code": refused.code,
            },
        }
    else:
        body = {
            "error": {
                "message": refused.message,
                "type": "cloud_agent_model_relay",
                "param": None,
                "code": refused.code,
            }
        }
    wait = None if refused.retry_after is None else {"Retry-After": str(refused.retry_after)}
    return JSONResponse(body, status_code=refused.status, headers=wait)


def _presented(request: Request) -> tuple[str, str] | None:
    """The credential a request carries and how: ``("bearer" | "x-api-key", value)``."""
    key = (request.headers.get("x-api-key") or "").strip()
    if key:
        return "x-api-key", key
    scheme, _, value = (request.headers.get("authorization") or "").partition(" ")
    if scheme.lower() == "bearer" and value.strip():
        return "bearer", value.strip()
    return None


async def _bounded_body(request: Request) -> bytes:
    """The request body, refused past :data:`MAX_BODY_BYTES` before it is all read.

    Refused too once it has taken :data:`BODY_TIMEOUT_S` to arrive, or when it
    would take the bodies this process holds while they arrive past
    :data:`MAX_BUFFERED_BYTES`. What it held is let go however the read ends.
    """
    declared = request.headers.get("content-length")
    if declared is not None and declared.isdigit() and int(declared) > MAX_BODY_BYTES:
        raise _Refused(413, "request_too_large", "The request body is too large to relay.")
    chunks: list[bytes] = []
    size = 0
    try:
        async with asyncio.timeout(BODY_TIMEOUT_S):
            async for chunk in request.stream():
                if size + len(chunk) > MAX_BODY_BYTES:
                    raise _Refused(
                        413, "request_too_large", "The request body is too large to relay."
                    )
                _ARRIVING.hold(len(chunk))
                size += len(chunk)
                chunks.append(chunk)
            return b"".join(chunks)
    except TimeoutError:
        raise _Refused(408, "request_timeout", "The request body did not arrive in time.") from None
    finally:
        _ARRIVING.release(size)


def _decoded(body: bytes) -> tuple[Any, list[str]]:
    """A request body as JSON, and the keys of its top-level object as written.

    The keys keep every repeat, in order, where the decoded object keeps only
    the last of each. They are ``[]`` when the top level is not an object, and
    the whole is ``(None, [])`` when the body is not JSON, or is nested too
    deep to read.
    """
    written: list[tuple[str, Any]] = []

    def members(pairs: list[tuple[str, Any]]) -> dict[str, Any]:
        nonlocal written
        # Objects are decoded innermost first, so the top-level one comes last.
        written = pairs
        return dict(pairs)

    try:
        document = json.loads(body, object_pairs_hook=members)
    except (ValueError, RecursionError):
        return None, []
    return document, [key for key, _ in written] if isinstance(document, dict) else []


def _named_model(document: Any) -> str | None:
    """The top-level ``model`` of a decoded request body; ``None`` when it names none."""
    model = document.get("model") if isinstance(document, dict) else None
    return model if isinstance(model, str) and model else None


def _live_connection(caller: dict[str, Any]) -> dict[str, Any]:
    """The connection this residency's process may still use, or refuse."""
    connection = caller.get("connection")
    current = (
        connection is not None
        and connection.get("deleted_at") is None
        and connection.get("enabled")
        and caller.get("bound_revision") == connection.get("credential_revision")
    )
    if not current and caller.get("owned"):
        raise _Refused(
            403,
            "model_connection_unusable",
            "The model connection this task runs on was changed, disabled or deleted.",
        )
    if not current:
        raise _Refused(
            403,
            "provided_unavailable",
            "This deployment no longer provides the model source this task runs on.",
        )
    assert connection is not None
    return connection


#: Body fields with which a routing gateway serves another model than the
#: top-level ``model``: OpenRouter's ``models`` and ``route``, and LiteLLM
#: proxy's per-request ``fallbacks``, ``context_window_fallbacks`` and
#: ``content_policy_fallbacks`` (as their request-body documentation lists them
#: in 2026-12), the ``router_settings_override`` its proxy also reads those
#: three from, and its ``user_config``, from which the proxy builds a router of
#: the request's own with whatever model list it carries (as LiteLLM 1.112's
#: proxy reads them). No agent CLI sends them. Checked only at the top level,
#: which is the only place a gateway reads them, in any letter case
#: (:func:`_names_one_model`); a gateway that adds another such field belongs
#: here.
_MODEL_ROUTING_FIELDS = frozenset(
    {
        "models",
        "route",
        "fallbacks",
        "context_window_fallbacks",
        "content_policy_fallbacks",
        "router_settings_override",
        "user_config",
    }
)


def _names_one_model(keys: list[str]) -> bool:
    """Whether a body's top-level ``keys`` name a model only as ``model``, and once.

    The relay reads the exact name, and forwards the body unchanged to a
    gateway that may not: Go's ``encoding/json`` fills a field from any letter
    case of its name (``Model``, ``FALLBACKS``, a long s for an ``s``), so the
    names are compared case-folded.
    """
    folded = [key.casefold() for key in keys]
    return folded.count("model") == 1 and _MODEL_ROUTING_FIELDS.isdisjoint(folded)


def _admit_inference(
    admitted: _Admitted, model: str | None, document: Any, keys: list[str]
) -> None:
    """Check the request names a model the connection lists, and only that one, or refuse.

    ``keys`` are the body's top-level keys as written (:func:`_decoded`).
    """
    if model is None:
        raise _Refused(400, "invalid_request", "The request body must be JSON naming a model.")
    if len(set(keys)) != len(keys):
        # Python keeps the last of repeated keys, and a gateway may keep the
        # first: the two could read different models from one body.
        raise _Refused(400, "invalid_request", "The request body repeats a field.")
    if not _names_one_model(keys):
        raise _Refused(
            403,
            "model_not_allowed",
            "A request may name only its one model; model fallbacks and routes are not relayed.",
        )
    if model not in admitted.connection["models"]:
        raise _Refused(
            403,
            "model_not_allowed",
            "The model connection this task runs on does not list that model."
            if admitted.owned
            else "This deployment does not provide that model to this task.",
        )
    admitted.model = model
    admitted.prices = admitted.caller.get("prices")
    admitted.estimated_tokens = estimated_prompt_tokens(document)


#: Query parameters a gateway may read a model from, as it reads the body's
#: fields: LiteLLM's proxy serves the ``model`` in a Chat Completions request's
#: query over the one its body names (``resolve_inference_model`` in 1.113).
_MODEL_PARAMETERS = _MODEL_ROUTING_FIELDS | {"model"}


def _forwarded_query(query: str, route: RelayRoute) -> str:
    """The query string the provider is sent: of ``query``, the parameters ``route`` passes on.

    ``query`` is the request's, as written. A parameter that names a model or
    a route is refused, whatever its escapes or letter case, as a body's is:
    the relay checks the model its body names, and a gateway may serve the
    query's. Any other parameter the route does not pass on is dropped, as a
    header no agent CLI needs is: no CLI is refused for a parameter a new
    version sends, and none reaches the provider. Fields are split at ``;``
    as well as ``&``, as some servers split them, and the ones kept are
    written again, escaped, so that none can carry another.
    """
    kept: list[tuple[str, str]] = []
    for field in re.split("[&;]", query):
        written, _, value = field.partition("=")
        name = unquote_plus(written)
        if name.casefold() in _MODEL_PARAMETERS:
            raise _Refused(
                403,
                "model_not_allowed",
                "A request names its model in its body only; "
                "a model or route in its query is not relayed.",
            )
        if name in route.query:
            kept.append((name, unquote_plus(value)))
    return urlencode(kept)


def _upstream_headers(
    request: Request, *, style: str, api_key: str, base_url: str
) -> dict[str, str]:
    """The headers the provider is sent: the client's few that matter, and the key.

    And the deployment's secret, when ``base_url`` is on the sign-in
    provider's origin (``secret_headers``). It is written after the client's
    headers, so nothing a sandbox sends stands in for it.
    """
    headers = {
        name: value for name, value in request.headers.items() if name.lower() in _FORWARDED_HEADERS
    }
    headers.update(secret_headers(base_url))
    # The answer is streamed back as the provider sent it and read for its
    # usage record on the way, so the provider is asked not to encode it.
    headers["accept-encoding"] = "identity"
    if style == "x-api-key":
        headers["x-api-key"] = api_key
    else:
        headers["authorization"] = f"Bearer {api_key}"
    return headers


def _downstream_headers(response: httpx.Response) -> dict[str, str]:
    return {
        name: value
        for name, value in response.headers.items()
        if name.lower() not in _HOP_HEADERS or name.lower() == "content-length"
    }


@router.api_route("/{path:path}", methods=["GET", "POST"], include_in_schema=False)
async def relay(
    path: str,
    request: Request,
    store: _RelayStorage | None = Depends(get_storage),
    http: httpx.AsyncClient | None = Depends(get_relay_client),
    pending: PendingCharges = Depends(get_pending),
    guard: Callable[[str], Awaitable[None]] = Depends(get_endpoint_guard),
) -> Response:
    """Forward one model request with the key the sandbox does not hold, or refuse it."""
    del path  # The route is decided from the path exactly as it was sent.
    raw_path = (request.scope.get("raw_path") or b"/").split(b"?", 1)[0].decode("latin-1")
    started = time.monotonic()
    admitted: _Admitted | None = None
    try:
        admitted, style, body = await _admit(request, store, pending, raw_path)
        response = await _forward(request, http, guard, admitted, style, body, raw_path)
    except _Refused as refused:
        _log(admitted, request, raw_path, refused.status, started, refused.code)
        return _refusal(raw_path, refused)
    except BaseException:
        if admitted is not None and admitted.sent:
            # The provider had the request and may have served it, whatever
            # failed here afterwards: it is recorded by estimate. One that
            # never left records nothing.
            await admitted.charge_estimate()
        raise
    _log(admitted, request, raw_path, response.status_code, started, None)
    return response


async def _admit(
    request: Request,
    store: _RelayStorage | None,
    pending: PendingCharges,
    raw_path: str,
) -> tuple[_Admitted, str, bytes]:
    """Resolve the placeholder to its turn and settle whether this request may go on.

    The turn is settled before any of the body is read, so a placeholder that
    buys nothing costs the relay none of the memory, or the decoding, a body
    would. It is settled again once the body has arrived, when the request
    goes on, with the model the body names: a turn stopped while its body
    arrived buys nothing, and the model's prices are read.
    """
    presented = _presented(request)
    if presented is None or not is_residency_model_credential(presented[1]):
        raise _Refused(
            401, "invalid_credential", "This relay accepts only a task's own credential."
        )
    try:
        residency = parse_residency_model_token(presented[1])
    except InvalidAgentToken:
        raise _Refused(
            401, "invalid_credential", "This credential is not one this relay issued."
        ) from None
    if store is None:
        raise _Refused(503, "relay_unavailable", "The model relay has no database configured.")
    admitted, route = await _admit_caller(request, store, pending, raw_path, residency, None)
    if request.method != "POST":
        return admitted, presented[0], b""
    body = await _bounded_body(request)
    document, keys = _decoded(body) if route.inference and body else (None, [])
    model = _named_model(document)
    admitted, route = await _admit_caller(request, store, pending, raw_path, residency, model)
    if route.inference:
        _admit_inference(admitted, model, document, keys)
    return admitted, presented[0], body


async def _admit_caller(
    request: Request,
    store: _RelayStorage,
    pending: PendingCharges,
    raw_path: str,
    residency: dict[str, Any],
    model: str | None,
) -> tuple[_Admitted, RelayRoute]:
    """The running turn ``residency`` speaks for, and the route of this request on its connection.

    Refused when the placeholder buys nothing now, when the connection the
    turn runs on can no longer be used, or when that connection forwards
    nothing at this path or with this query. The turn's prices are those of
    ``model``, read only when it is named.
    """
    caller = await store.operator_models.resolve_model_relay_caller(
        thread_id=residency["thread_id"],
        residency_generation=residency["residency_generation"],
        model=model,
    )
    if caller is None:
        raise _Refused(
            401, "invalid_credential", "This chat has no running turn, so it cannot reach a model."
        )
    admitted = _Admitted(store=store, pending=pending, caller=caller)
    connection = _live_connection(caller)
    route = relay_route(str(connection["base_url"]), request.method, raw_path)
    if route is None:
        raise _Refused(404, "not_found", "This relay does not forward that path.")
    admitted.route = route
    admitted.query = _forwarded_query(
        request.scope.get("query_string", b"").decode("latin-1"), route
    )
    return admitted, route


async def _send(
    request: Request,
    client: httpx.AsyncClient,
    guard: Callable[[str], Awaitable[None]],
    admitted: _Admitted,
    style: str,
    body: bytes,
    raw_path: str,
) -> httpx.Response | None:
    """Hand the request to the connection's endpoint: its answer, or ``None`` once the caller left."""
    connection = admitted.connection
    base_url = str(connection["base_url"])
    cipher = model_connection_cipher() if admitted.owned else operator_connection_cipher()
    try:
        api_key = cipher.decrypt(str(connection["api_key_ciphertext"]))
    except CredentialCipherError:
        raise _Refused(
            503, "relay_unavailable", "This deployment cannot read the provider key."
        ) from None
    unreachable = _Refused(
        502, "provider_unreachable", "The model provider could not be reached from the relay."
    )
    try:
        await guard(base_url)
    except CheckStop:
        raise unreachable from None
    origin = httpx.URL(base_url).copy_with(raw_path=b"/")
    target = raw_path + (f"?{admitted.query}" if admitted.query else "")
    try:
        upstream = client.build_request(
            request.method,
            origin.copy_with(raw_path=target.encode("latin-1")),
            headers=_upstream_headers(request, style=style, api_key=api_key, base_url=base_url),
            content=body if request.method == "POST" else None,
            timeout=_UPSTREAM_TIMEOUT,
        )
        admitted.sent = True
        return await _unless_left(
            request, client.send(upstream, stream=True, follow_redirects=False)
        )
    except httpx.HTTPError:
        raise unreachable from None


async def _forward(
    request: Request,
    http: httpx.AsyncClient | None,
    guard: Callable[[str], Awaitable[None]],
    admitted: _Admitted,
    style: str,
    body: bytes,
    raw_path: str,
) -> Response:
    """Send the request to the connection's endpoint and stream its answer back."""
    client = http if http is not None else relay_client()

    async def close_client() -> None:
        if http is None:
            await client.aclose()

    try:
        answer = await _send(request, client, guard, admitted, style, body, raw_path)
    except BaseException:
        await close_client()
        raise
    if answer is None:
        # The provider had the request and may bill for it: recorded by estimate.
        try:
            await admitted.charge_estimate()
        finally:
            await close_client()
        return Response(status_code=_CALLER_LEFT)

    reader = _usage_reader(admitted, answer)

    async def close() -> None:
        try:
            await answer.aclose()
        finally:
            try:
                if reader is not None:
                    used, estimated = reader.billed(admitted.estimated_tokens)
                    await admitted.charge(used, estimated=estimated)
            finally:
                await close_client()

    try:
        await _settle(admitted, answer.status_code)
    except BaseException:
        # The answer is not relayed, so its usage is never read. A refusal
        # records nothing; after a failure the caller records an estimate.
        reader = None
        await close()
        raise
    return _Relayed(answer, _metered(answer, reader), on_end=close)


def _usage_reader(admitted: _Admitted, answer: httpx.Response) -> UsageReader | None:
    """What reads the usage out of ``answer``; ``None`` for an answer that is not recorded.

    Only an inference request the provider served is recorded: its error or
    its redirect, like a listing or a token count, is not.
    """
    route = admitted.route
    if route is None or not route.inference or not 200 <= answer.status_code < 300:
        return None
    return UsageReader(
        route.api,
        content_type=answer.headers.get("content-type", ""),
        content_encoding=answer.headers.get("content-encoding", ""),
    )


async def _metered(answer: httpx.Response, reader: UsageReader | None) -> AsyncIterator[bytes]:
    """The answer's bytes as they arrive, shown to ``reader`` on the way."""
    async for chunk in answer.aiter_raw():
        if reader is not None:
            reader.feed(chunk)
        yield chunk


async def _left(request: Request) -> None:
    """Return once the caller's connection has closed."""
    while (await request.receive())["type"] != "http.disconnect":
        pass


async def _unless_left(
    request: Request, sending: Coroutine[Any, Any, httpx.Response]
) -> httpx.Response | None:
    """The provider's answer to ``sending``, or ``None`` once the caller has left.

    Until there is a response to stream, nothing else watches the caller's
    connection. A provider can take minutes to begin an answer, and a turn
    stopped meanwhile would go on holding the provider's connection until it
    answered or the read timed out. Cancelling the send closes the provider's
    connection, which is all a provider is ever told.
    """
    answer = asyncio.ensure_future(sending)
    left = asyncio.ensure_future(_left(request))
    try:
        await asyncio.wait({answer, left}, return_when=asyncio.FIRST_COMPLETED)
    finally:
        # Reached when this request is itself cancelled, too.
        left.cancel()
        if not answer.done():
            answer.cancel()
        await asyncio.wait({answer, left})
    return None if answer.cancelled() else answer.result()


class _Relayed(StreamingResponse):
    """A provider's answer streamed back, and closed however that ends.

    Starlette stops pulling a body when its caller leaves, a send fails or
    its task is cancelled, and runs a background task only when nothing was
    raised. The provider's connection is closed and the use recorded here in
    every case.
    """

    def __init__(
        self,
        answer: httpx.Response,
        body: AsyncIterator[bytes],
        *,
        on_end: Callable[[], Awaitable[None]],
    ) -> None:
        """Stream ``body``, the bytes of ``answer`` as received; ``on_end`` runs once it is over."""
        super().__init__(
            body,
            status_code=answer.status_code,
            headers=_downstream_headers(answer),
        )
        self._on_end = on_end

    async def __call__(self, scope: Scope, receive: Receive, send: Send) -> None:
        """Send the response, then close what it held."""
        try:
            await super().__call__(scope, receive, send)
        finally:
            await self._on_end()


async def _settle(admitted: _Admitted, status: int) -> None:
    """Act on the provider's status before its answer is relayed.

    A 401 is the provider refusing the deployment's key, which the member's
    CLI must not read as its own credential being wrong: it is answered as a
    502 and remembered for the administrator.

    On the owner's own connection nothing is acted on. The key is the
    owner's, so the provider's answer about it is theirs to read.
    """
    if admitted.owned:
        return
    connection = admitted.connection
    connection_id = str(connection["id"])
    if status == 401:
        await admitted.store.operator_models.mark_operator_key_refused(
            connection_id=connection_id, refused=True
        )
        logger.error(
            "agent_model_relay_key_refused",
            extra={"event": "agent_model_relay_key_refused", "connection_id": connection_id},
        )
        raise _Refused(
            502,
            "provider_refused_credential",
            "The model provider refused this deployment's key. Its administrator has to fix it.",
        )
    if status < 400 and connection.get("key_refused_at") is not None:
        await admitted.store.operator_models.mark_operator_key_refused(
            connection_id=connection_id, refused=False
        )


def _log(
    admitted: _Admitted | None,
    request: Request,
    raw_path: str,
    status: int,
    started: float,
    refusal: str | None,
) -> None:
    """One structured line per request: who, which model, what happened. Never content."""
    caller = admitted.caller if admitted is not None else {}
    logger.info(
        "agent_model_relay_request",
        extra={
            "event": "agent_model_relay_request",
            "job_id": caller.get("job_id"),
            "thread_id": caller.get("thread_id"),
            "user_id": caller.get("user_id"),
            "connection_id": caller.get("model_connection_id"),
            "model": admitted.model if admitted is not None else None,
            "method": request.method,
            "route": raw_path.rsplit("/", 1)[-1][:32],
            "status": status,
            "refusal": refusal,
            "duration_ms": int((time.monotonic() - started) * 1000),
        },
    )


__all__ = [
    "BODY_TIMEOUT_S",
    "MAX_BODY_BYTES",
    "MAX_BUFFERED_BYTES",
    "PendingCharges",
    "close_pending",
    "get_endpoint_guard",
    "get_pending",
    "get_relay_client",
    "relay_client",
    "router",
]

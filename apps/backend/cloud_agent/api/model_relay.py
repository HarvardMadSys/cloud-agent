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
(:func:`cloud_agent.domain.operator_models.relay_route`), and a request whose
body names a model, a count of tokens as well as an inference call, only for
one the connection lists and an agent can use there
(``domain.model_connections.model_paths``). A credential that is not a
placeholder is refused, not passed on: no sandbox presents a provider key
here. The key goes on the way the connection's check sent it for that API,
whichever way the client carried its placeholder, but on the one listing both
APIs share, where it goes as the client carried it. Of a request's headers only
a short list goes on (``_FORWARDED_HEADERS``), and of its query only the
parameters an agent CLI sends on that path, rewritten from what was checked
(:func:`cloud_agent.domain.operator_models.relay_query`); any other parameter
is refused. A sandbox borrows the deployment's key, not what a header or a
query parameter can make that key do: a gateway may take a ``model`` from the
query over the one the body names.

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

**What the relay holds at once is bounded, not what anybody uses.** A running
turn's sandbox sends what it likes, and every turn's requests share this one
process. So a placeholder is checked against its turn before any of the
request's body is read: one from a turn that is over (a placeholder never
expires) costs a lookup and nothing more. The requests in flight, per
residency and in all, are counted from before that lookup, and the bodies
read as they arrive, until each is handed to the provider; a request past a
bound is answered 429 with ``Retry-After`` at once, and a body that has not
arrived by a deadline 408. A large body is decoded in a process of its own,
so the event loop goes on relaying every other answer meanwhile
(``_model_relay_limits``). No budget or quota is kept per owner or per model:
the provider's own limits on the deployment's key are what bound spending.

**Nothing of a request or an answer is stored or logged.** A request body is
read once to find the model it names and forwarded unchanged, as JSON: a
body sent as any other type is refused (``_sent_as_json``). An answer is
streamed back as it arrives, the provider's errors included, and read only
for its usage record. The provider is asked for no content encoding, so that
record can be read. The client every request is forwarded with keeps no
cookie from one answer to the next, and of an answer's headers only those an
agent CLI reads go back (``_ANSWER_HEADERS``): never a cookie, nor the
organization or project the key belongs to.

**A refused key is the administrator's, and only when it is the key.** A 401
from the provider is answered as a 502, which no CLI reads as its own
credential being wrong. It marks the deployment's key refused only when the
provider refuses the key again on a request the sandbox had no part in
(``_model_relay_key``).

**A caller that leaves ends its request.** A stopped turn's CLI closes its
connection; from then on the provider is no longer waited for, and the
provider's connection is closed, whether or not an answer had begun.

See "Provided models" in ``docs/developer/operations.md``.
"""

from __future__ import annotations

import asyncio
import time
from dataclasses import dataclass
from datetime import UTC, datetime
from http.cookiejar import CookieJar, DefaultCookiePolicy
from typing import TYPE_CHECKING, Any, Protocol

import httpx
from fastapi import APIRouter, Depends, Request
from fastapi.responses import JSONResponse, Response, StreamingResponse

from cloud_agent.api._model_relay_charges import (
    Charge,
    PendingCharges,
    report,
    write_charge,
)
from cloud_agent.api._model_relay_key import check_key, key_checks, key_refused
from cloud_agent.api._model_relay_limits import (
    BODY_DEADLINE_S,
    MAX_BODY_BYTES,
    MAX_IN_FLIGHT,
    RETRY_AFTER_S,
    ReadFailed,
    RelayBusy,
    RelayLimits,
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
from cloud_agent.domain.model_connections import model_paths
from cloud_agent.domain.model_usage import TokenUsage, UsageReader
from cloud_agent.domain.operator_models import (
    RelayQueryRefused,
    is_messages_path,
    relay_query,
    relay_route,
    request_cost,
)
from cloud_agent.logging_utils import get_logger
from cloud_agent.mcp.transports import pinned_transport
from cloud_agent.ports.operator_models import ChargeOutcomeUnknown
from cloud_agent.tokens import InvalidAgentToken, parse_residency_model_token
from cloud_agent_shared.shared_protocol import is_residency_model_credential

if TYPE_CHECKING:
    from collections.abc import AsyncIterator, Awaitable, Callable, Coroutine

    from starlette.types import Receive, Scope, Send

    from cloud_agent.api._model_relay_limits import RelaySlot
    from cloud_agent.domain.model_request import ModelRequest
    from cloud_agent.domain.operator_models import ModelPrices, RelayRoute
    from cloud_agent.ports import OperatorModelRepository

logger = get_logger("cloud_agent.model_relay")

router = APIRouter()

#: The only headers of a provider's answer that go back to the sandbox: what
#: the agent CLIs read of an answer to decode it, tell its errors apart and
#: back off. Claude Code reads ``request-id``, ``retry-after``,
#: ``retry-after-ms``, ``x-should-retry`` and the rate-limit headers; Codex
#: ``x-request-id``, ``x-oai-request-id``, ``request-id``, ``cf-ray``,
#: ``retry-after``, ``openai-model``, ``x-reasoning-included`` and
#: ``x-models-etag``; the OpenAI SDK and AI SDK the others run on, the request
#: id and the retry headers. Codex also reads ``x-codex-turn-state``, only to
#: send it back, which the relay does not forward (``_FORWARDED_HEADERS``).
#:
#: Whatever else a provider says goes no further: a cookie, the organization
#: or project the deployment's key belongs to, its gateway's account of the
#: key's spend or of where it routed the call, a redirect's destination.
_ANSWER_HEADERS = frozenset(
    {
        "content-type",
        "content-length",
        "content-encoding",
        "request-id",
        "x-request-id",
        "x-oai-request-id",
        "cf-ray",
        "retry-after",
        "retry-after-ms",
        "x-should-retry",
        "openai-model",
        "x-reasoning-included",
        "x-models-etag",
    }
)
#: And the rate-limit headers, Anthropic's and OpenAI's, by their prefixes.
_ANSWER_HEADER_PREFIXES = ("anthropic-ratelimit-", "x-ratelimit-")
#: The only headers of a client's request that go on to the provider, beside
#: the key, the content encoding and the body's type, which the relay writes
#: itself. A
#: provider reads some headers as instructions about the key: which
#: organization or project to bill, which application a call is attributed to,
#: where it claims to come from. A sandbox is lent the key's use, not that
#: authority, so a header is forwarded only when an agent CLI needs the
#: provider to see it.
_FORWARDED_HEADERS = frozenset(
    {
        "accept",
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
#:
#: As many as the requests the relay lets be in flight at once
#: (``_model_relay_limits``), so that none of them waits for a connection.
_UPSTREAM_LIMITS = httpx.Limits(
    max_connections=MAX_IN_FLIGHT, max_keepalive_connections=20, keepalive_expiry=5.0
)
#: Logged for a request whose caller left before the provider answered. Nobody
#: reads the response.
_CALLER_LEFT = 499
#: The Anthropic error type a refusal of each status is answered as.
_ANTHROPIC_TYPES = {
    401: "authentication_error",
    403: "permission_error",
    404: "not_found_error",
    408: "timeout_error",
    413: "request_too_large",
    415: "invalid_request_error",
    429: "rate_limit_error",
    400: "invalid_request_error",
}


class _RelayStorage(Protocol):
    operator_models: OperatorModelRepository


class _Refused(Exception):
    """This request is not forwarded; ``code`` names why in the relay's vocabulary.

    A refusal that a later try may not meet carries ``retry_after``: the
    seconds the caller is asked to wait before it tries again.
    """

    def __init__(
        self, status: int, code: str, message: str, *, retry_after: int | None = None
    ) -> None:
        super().__init__(message)
        self.status = status
        self.code = code
        self.message = message
        self.headers = None if retry_after is None else {"Retry-After": str(retry_after)}


def _busy(busy: RelayBusy) -> _Refused:
    """The refusal of a request past one of the relay's limits."""
    return _Refused(429, "relay_busy", busy.message, retry_after=RETRY_AFTER_S)


#: This process's records not written yet. A test replaces it through
#: :func:`get_pending`.
_PENDING = PendingCharges()


def get_pending() -> PendingCharges:
    """Dependency: the process's charges not written yet."""
    return _PENDING


#: What this process holds at once, and the bounds on it. A test replaces it
#: through :func:`get_limits`.
_LIMITS = RelayLimits()


def get_limits() -> RelayLimits:
    """Dependency: the process's requests in flight and the bodies it holds."""
    return _LIMITS


def close_limits() -> None:
    """Before the process stops: end the process large bodies are decoded in."""
    _LIMITS.close()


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
    #: The query forwarded with the path, as the relay wrote it; empty for none.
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
    #: The request's place in what the relay holds at once.
    slot: RelaySlot | None = None

    def release(self) -> None:
        """Give back the request's place in the relay's limits. Idempotent."""
        if self.slot is not None:
            self.slot.release()

    @property
    def connection(self) -> dict[str, Any]:
        """The connection the turn runs on."""
        connection: dict[str, Any] = self.caller["connection"]
        return connection

    @property
    def owned(self) -> bool:
        """Whether that connection is the turn owner's own, not one the deployment provides."""
        return bool(self.caller.get("owned"))

    @property
    def recorded(self) -> bool:
        """Whether what the request uses is recorded: an inference call on a provided connection."""
        return (
            self.model is not None
            and not self.owned
            and self.route is not None
            and self.route.inference
        )

    async def charge(self, used: TokenUsage, *, estimated: bool) -> None:
        """Add what the request used, and what that cost, to its owner's use today, once.

        ``used`` is what the answer named, or the estimate of it
        (``estimated``). A request that is not an inference call, a count of
        tokens included, is never recorded, and neither is one on the owner's
        own connection, which the owner's provider bills. A model with no
        listed prices is recorded by its tokens, at no cost. A write that
        failed is kept and written later; one whose outcome is unknown is
        reported, not written twice.
        """
        if self.charged or not self.recorded:
            return
        assert self.model is not None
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
    return JSONResponse(body, status_code=refused.status, headers=refused.headers)


def _presented(request: Request) -> str | None:
    """The credential a request carries, as ``x-api-key`` or a bearer token.

    How it was carried decides how the key goes on only on the listing both
    APIs share (``_upstream_headers``).
    """
    key = (request.headers.get("x-api-key") or "").strip()
    if key:
        return key
    scheme, _, value = (request.headers.get("authorization") or "").partition(" ")
    if scheme.lower() == "bearer" and value.strip():
        return value.strip()
    return None


async def _bounded_body(request: Request, slot: RelaySlot) -> bytes:
    """The request body as it arrives, counted in ``slot``.

    Refused past :data:`MAX_BODY_BYTES`, before it is read when it says it is
    larger, past what its residency or the relay may hold, and when it has not
    all arrived by :data:`BODY_DEADLINE_S`.
    """
    declared = request.headers.get("content-length")
    if declared is not None and declared.isdigit() and int(declared) > MAX_BODY_BYTES:
        raise _Refused(413, "request_too_large", "The request body is too large to relay.")
    chunks: list[bytes] = []
    size = 0
    try:
        async with asyncio.timeout(BODY_DEADLINE_S):
            async for chunk in request.stream():
                size += len(chunk)
                if size > MAX_BODY_BYTES:
                    raise _Refused(
                        413, "request_too_large", "The request body is too large to relay."
                    )
                try:
                    slot.hold(size)
                except RelayBusy as busy:
                    raise _busy(busy) from None
                chunks.append(chunk)
    except TimeoutError:
        raise _Refused(408, "request_timeout", "The request body did not arrive in time.") from None
    return b"".join(chunks)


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


def _admit_model(admitted: _Admitted, read: ModelRequest) -> None:
    """Check the request names one model an agent can use on the connection, and only it.

    Or refuse. A model the connection lists but no agent can use there (never
    verified, verified on an earlier key or Base URL, or verified with no API
    an agent speaks) is refused as an unlisted one is: no turn was offered it.
    """
    if read.model is None:
        raise _Refused(400, "invalid_request", "The request body must be JSON naming a model.")
    if read.repeats_a_field:
        # Python keeps the last of repeated keys, and a gateway may keep the
        # first: the two could read different models from one body.
        raise _Refused(400, "invalid_request", "The request body repeats a field.")
    if not read.names_one_model:
        raise _Refused(
            403,
            "model_not_allowed",
            "A request may name only its one model; model fallbacks and routes are not relayed.",
        )
    if not model_paths(admitted.connection, read.model):
        raise _Refused(
            403,
            "model_not_allowed",
            "No agent can use that model on the model connection this task runs on."
            if admitted.owned
            else "This deployment does not provide that model to this task.",
        )
    admitted.model = read.model
    admitted.prices = (admitted.caller.get("prices") or {}).get(read.model)
    admitted.estimated_tokens = read.estimated_tokens


def _upstream_headers(
    request: Request, *, route: RelayRoute, api_key: str, base_url: str
) -> dict[str, str]:
    """The headers the provider is sent: the client's few that matter, and the key.

    The key goes as the path's API takes it, as the connection's check sent
    it: ``x-api-key`` on an Anthropic path, a bearer token on any other,
    whichever way the client carried its placeholder. On the one listing both
    APIs share (``RelayRoute.either_api``) it goes as the client carried it,
    since Claude Code lists with ``x-api-key`` and an OpenAI client with a
    bearer token there, and a provider may take only its own API's. A 401 a
    sandbox earns by how it carried its placeholder marks nothing: the key is
    marked refused only when the provider refuses it on a listing nothing from
    the sandbox is part of (``_model_relay_key``).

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
    carried_as_api_key = bool((request.headers.get("x-api-key") or "").strip())
    if route.anthropic or (route.either_api and carried_as_api_key):
        headers["x-api-key"] = api_key
    else:
        headers["authorization"] = f"Bearer {api_key}"
    return headers


def _downstream_headers(response: httpx.Response) -> dict[str, str]:
    """The headers of the provider's answer that go back to the sandbox (``_ANSWER_HEADERS``)."""
    return {
        name: value
        for name, value in response.headers.items()
        if name.lower() in _ANSWER_HEADERS or name.lower().startswith(_ANSWER_HEADER_PREFIXES)
    }


@router.api_route("/{path:path}", methods=["GET", "POST"], include_in_schema=False)
async def relay(
    path: str,
    request: Request,
    store: _RelayStorage | None = Depends(get_storage),
    http: httpx.AsyncClient | None = Depends(get_relay_client),
    pending: PendingCharges = Depends(get_pending),
    guard: Callable[[str], Awaitable[None]] = Depends(get_endpoint_guard),
    limits: RelayLimits = Depends(get_limits),
) -> Response:
    """Forward one model request with the key the sandbox does not hold, or refuse it."""
    del path  # The route is decided from the path exactly as it was sent.
    raw_path = (request.scope.get("raw_path") or b"/").split(b"?", 1)[0].decode("latin-1")
    started = time.monotonic()
    admitted: _Admitted | None = None
    try:
        admitted = await _admit(request, store, pending, limits, raw_path)
        body = await _read(request, admitted)
        response = await _forward(request, http, guard, admitted, body, raw_path)
    except _Refused as refused:
        if admitted is not None:
            admitted.release()
        _log(admitted, request, raw_path, refused.status, started, refused.code)
        return _refusal(raw_path, refused)
    except BaseException:
        if admitted is not None:
            try:
                if admitted.sent:
                    # The provider had the request and may have served it,
                    # whatever failed here afterwards: it is recorded by
                    # estimate. One that never left records nothing.
                    await admitted.charge_estimate()
            finally:
                admitted.release()
        raise
    if not isinstance(response, _Relayed):
        # Nothing is streamed back. An answer that is gives the request's
        # place back when it ends.
        admitted.release()
    _log(admitted, request, raw_path, response.status_code, started, None)
    return response


async def _admit(
    request: Request,
    store: _RelayStorage | None,
    pending: PendingCharges,
    limits: RelayLimits,
    raw_path: str,
) -> _Admitted:
    """Resolve the placeholder to its turn and settle whether this request may go on.

    Before any of its body is read: a placeholder whose turn is over, a path or
    query the relay does not forward, and a request past the relay's limits
    cost no more than this.
    """
    presented = _presented(request)
    if presented is None or not is_residency_model_credential(presented):
        raise _Refused(
            401, "invalid_credential", "This relay accepts only a task's own credential."
        )
    try:
        residency = parse_residency_model_token(presented)
    except InvalidAgentToken:
        raise _Refused(
            401, "invalid_credential", "This credential is not one this relay issued."
        ) from None
    if store is None:
        raise _Refused(503, "relay_unavailable", "The model relay has no database configured.")
    try:
        slot = limits.admit((residency["thread_id"], residency["residency_generation"]))
    except RelayBusy as busy:
        raise _busy(busy) from None
    try:
        caller = await store.operator_models.resolve_model_relay_caller(
            thread_id=residency["thread_id"],
            residency_generation=residency["residency_generation"],
        )
        if caller is None:
            raise _Refused(
                401,
                "invalid_credential",
                "This chat has no running turn, so it cannot reach a model.",
            )
        connection = _live_connection(caller)
        route = relay_route(str(connection["base_url"]), request.method, raw_path)
        if route is None:
            raise _Refused(404, "not_found", "This relay does not forward that path.")
        query = _query(route, request.url.query)
    except BaseException:
        slot.release()
        raise
    return _Admitted(
        store=store, pending=pending, caller=caller, route=route, query=query, slot=slot
    )


async def _read(request: Request, admitted: _Admitted) -> _HeldBody:
    """The request's body, held in the relay's limits; checked when it names a model."""
    slot = admitted.slot
    assert slot is not None
    if request.method == "POST" and not _sent_as_json(request):
        raise _Refused(
            415,
            "unsupported_media_type",
            "The request body must be sent as JSON (Content-Type: application/json).",
        )
    body = await _bounded_body(request, slot) if request.method == "POST" else b""
    if admitted.route is not None and admitted.route.names_model:
        try:
            read = await slot.read(body)
        except ReadFailed:
            logger.warning(
                "agent_model_relay_read_failed",
                extra={"event": "agent_model_relay_read_failed"},
                exc_info=True,
            )
            raise _Refused(
                503,
                "relay_unavailable",
                "The model relay could not read this request. Try again.",
                retry_after=RETRY_AFTER_S,
            ) from None
        _admit_model(admitted, read)
    return _HeldBody(body, slot)


def _sent_as_json(request: Request) -> bool:
    """Whether a request's body is sent as ``application/json``, with any parameters, or untyped.

    The relay reads a body as JSON to find the model it names, and the provider
    must read the same document: a gateway that takes a form, say, would read a
    ``model`` from ``{"x": "&model=other&", "model": "listed"}`` that the relay
    never saw. So nothing else is relayed, and the provider is told the body is
    JSON whatever the client said (``_send``). A body with no type is read and
    sent as JSON the same way. Unlike the GitHub relay, no ``application/*+json``
    is taken: no agent CLI sends one, and a gateway may read it another way.
    """
    content_type = request.headers.get("content-type")
    if content_type is None:
        return True
    return content_type.split(";", 1)[0].strip().lower() == "application/json"


class _HeldBody:
    """A request body read, counted in the relay's limits until it is handed to the provider."""

    __slots__ = ("_body", "_slot", "size")

    def __init__(self, body: bytes, slot: RelaySlot) -> None:
        """Hold ``body``, which ``slot`` counts."""
        self._body = body
        self._slot = slot
        self.size = len(body)

    async def stream(self) -> AsyncIterator[bytes]:
        """The body, once: let go of here, and in the count, as soon as it has gone."""
        body, self._body = self._body, b""
        yield body
        del body
        self._slot.sent()


def _query(route: RelayRoute, query: str) -> str:
    """The query to forward with ``route``'s path, or refuse the request."""
    try:
        return relay_query(route, query)
    except RelayQueryRefused as refused:
        raise _Refused(
            400,
            "query_not_allowed",
            f"This relay does not forward the query parameter {refused.parameter[:64]!r} "
            "on this path.",
        ) from None


def _provider_key(admitted: _Admitted) -> str:
    """The key the request goes on with: the deployment's, or the owner's own."""
    cipher = model_connection_cipher() if admitted.owned else operator_connection_cipher()
    try:
        return cipher.decrypt(str(admitted.connection["api_key_ciphertext"]))
    except CredentialCipherError:
        raise _Refused(
            503, "relay_unavailable", "This deployment cannot read the provider key."
        ) from None


async def _send(
    request: Request,
    client: httpx.AsyncClient,
    guard: Callable[[str], Awaitable[None]],
    admitted: _Admitted,
    api_key: str,
    body: _HeldBody,
    raw_path: str,
) -> httpx.Response | None:
    """Hand the request to the connection's endpoint: its answer, or ``None`` once the caller left."""
    base_url = str(admitted.connection["base_url"])
    route = admitted.route
    assert route is not None
    unreachable = _Refused(
        502, "provider_unreachable", "The model provider could not be reached from the relay."
    )
    try:
        await guard(base_url)
    except CheckStop:
        raise unreachable from None
    origin = httpx.URL(base_url).copy_with(raw_path=b"/")
    target = raw_path + (f"?{admitted.query}" if admitted.query else "")
    headers = _upstream_headers(request, route=route, api_key=api_key, base_url=base_url)
    content = None
    if request.method == "POST":
        # Its length written out, as the client sent it, and not chunked. Its
        # type is the one it was read as (``_sent_as_json``), never the client's.
        headers["content-length"] = str(body.size)
        headers["content-type"] = "application/json"
        content = body.stream()
    try:
        upstream = client.build_request(
            request.method,
            origin.copy_with(raw_path=target.encode("latin-1")),
            headers=headers,
            content=content,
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
    body: _HeldBody,
    raw_path: str,
) -> Response:
    """Send the request to the connection's endpoint and stream its answer back."""
    client = http if http is not None else relay_client()

    async def close_client() -> None:
        if http is None:
            await client.aclose()

    try:
        api_key = _provider_key(admitted)
        answer = await _send(request, client, guard, admitted, api_key, body, raw_path)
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
            # The answer has been relayed: the request holds nothing more here.
            admitted.release()
            try:
                if reader is not None:
                    used, estimated = reader.billed(admitted.estimated_tokens)
                    await admitted.charge(used, estimated=estimated)
            finally:
                await close_client()

    async def refused() -> bool | None:
        base_url = str(admitted.connection["base_url"])
        return await key_checks(request.app.state).refused(
            check_key(str(admitted.connection["id"]), base_url, api_key),
            lambda: key_refused(client, guard, base_url=base_url, api_key=api_key),
        )

    try:
        await _settle(admitted, answer.status_code, refused)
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


async def _settle(
    admitted: _Admitted, status: int, refused: Callable[[], Awaitable[bool | None]]
) -> None:
    """Act on the provider's status before its answer is relayed.

    A 401 is answered as a 502: the member's CLI must not read it as its own
    credential being wrong. It is the provider refusing the deployment's key
    only when ``refused`` finds the key refused on a request the sandbox had
    no part in (``_model_relay_key``); then it is remembered for the
    administrator. Otherwise the request itself was refused, and nothing is.

    On the owner's own connection nothing is acted on. The key is the
    owner's, so the provider's answer about it is theirs to read.
    """
    if admitted.owned:
        return
    connection = admitted.connection
    connection_id = str(connection["id"])
    if status == 401:
        if not await refused():
            raise _Refused(
                502,
                "provider_refused_request",
                "The model provider refused to authorize this request.",
            )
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
    "MAX_BODY_BYTES",
    "PendingCharges",
    "RelayLimits",
    "close_limits",
    "close_pending",
    "get_endpoint_guard",
    "get_limits",
    "get_pending",
    "get_relay_client",
    "relay_client",
    "router",
]

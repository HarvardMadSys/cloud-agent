"""The model relay: a sandbox's agent calls a provided model without holding its key.

A member's CLI holds a residency's ``amd.`` placeholder as its API key. On every request the
relay resolves it to the running, leased turn it speaks for, forwards the request to the
connection's own endpoint with the deployment's key, and records for the turn's owner what the
answer says it used, by estimate when it named nothing.

It is not a proxy: the destination is the connection's Base URL, only the inference and listing
paths an agent CLI calls are forwarded, only for a model the connection lists and an agent can
use there, and only listed headers and query parameters go on, because a gateway may take a
``model`` from the query over the one the body names. A credential that is not a placeholder is
refused.

An owner's own connection comes this way while the deployment holds a secret its sign-in
provider must be sent: with the owner's key and the deployment's secret, neither of which the
sandbox holds, and nothing is recorded.

Nothing of a request or an answer is stored or logged. A provider's 401 is answered as a 502,
which no CLI reads as its own credential being wrong. See "Provided models" in
``docs/developer/operations.md``.
"""

from __future__ import annotations

import asyncio
import time
from dataclasses import dataclass, field
from datetime import UTC, datetime
from http.cookiejar import CookieJar, DefaultCookiePolicy
from typing import TYPE_CHECKING, Any, Protocol

import httpx
from fastapi import APIRouter, Depends, Request
from fastapi.responses import JSONResponse, Response

from cloud_agent.api._model_relay_charges import (
    CUT_REQUESTS_S,
    Charge,
    PendingCharges,
    end_tasks,
    report,
    report_unfinished,
    write_charge,
)
from cloud_agent.api._model_relay_key import check_key, key_refused
from cloud_agent.api._model_relay_limits import (
    BODY_DEADLINE_S,
    MAX_BODY_BYTES,
    MAX_IN_FLIGHT,
    RETRY_AFTER_S,
    ReadFailed,
    RelayBusy,
    RelayLimits,
)
from cloud_agent.api._relay_pool import limit_idle_connections
from cloud_agent.api._relay_response import RelayedAnswer
from cloud_agent.api.deps import bearer_token, get_storage
from cloud_agent.api.services import ModelRelayServices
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
from cloud_agent.outbound.pinned_dial import pinned_transport
from cloud_agent.ports.operator_models import ChargeOutcomeUnknown
from cloud_agent.tokens import InvalidAgentToken, SigningKeyMissing, parse_residency_model_token
from cloud_agent.workers.process_services import services_of
from cloud_agent_shared import log_context
from cloud_agent_shared.shared_protocol import is_residency_model_credential

if TYPE_CHECKING:
    from collections.abc import AsyncIterator, Awaitable, Callable, Coroutine

    from starlette.types import Scope

    from cloud_agent.api._model_relay_limits import RelaySlot
    from cloud_agent.domain.model_request import ModelRequest
    from cloud_agent.domain.operator_models import ModelPrices, RelayRoute
    from cloud_agent.ports import OperatorModelRepository

logger = get_logger("cloud_agent.model_relay")

router = APIRouter()

#: The only headers of a provider's answer that go back to the sandbox: what the agent CLIs read
#: to decode it, tell its errors apart and back off. Never a cookie, the organization or project
#: the deployment's key belongs to, or a redirect's destination.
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
#: The only headers of a client's request that go on to the provider, beside the ones the relay
#: writes itself. A provider reads some headers as instructions about the key (which
#: organization to bill, for one), and a sandbox is lent the key's use, not that authority.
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
#: Connections to providers, as many as the requests let in flight at once
#: (``_model_relay_limits``), so none waits for one. Few idle ones are kept
#: (``_relay_pool``): httpcore 1.0's pool walks every connection per idle one, and keeping 150
#: made the next 150 calls take four seconds to dispatch on this one event loop.
_UPSTREAM_LIMITS = httpx.Limits(
    max_connections=MAX_IN_FLIGHT, max_keepalive_connections=20, keepalive_expiry=5.0
)
#: A request goes on by what its turn was when it came in, unless reading its body took longer
#: than this: then the turn and its connection are read again first.
_TURN_FRESH_S = 1.0
#: Logged for a request whose caller left before the provider answered.
_CALLER_LEFT = 499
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
    """This request is not forwarded; ``code`` names why, and ``retry_after`` when to try again.

    ``lasting`` says that trying again does not help, which Claude Code reads from the header.
    """

    def __init__(
        self,
        status: int,
        code: str,
        message: str,
        *,
        retry_after: int | None = None,
        lasting: bool = False,
    ) -> None:
        super().__init__(message)
        self.status = status
        self.code = code
        self.message = message
        self.headers: dict[str, str] = {}
        if retry_after is not None:
            self.headers["Retry-After"] = str(retry_after)
        if lasting:
            self.headers["X-Should-Retry"] = "false"


def _busy(busy: RelayBusy) -> _Refused:
    """The refusal of a request past one of the relay's limits."""
    return _Refused(429, "relay_busy", busy.message, retry_after=RETRY_AFTER_S)


#: A test replaces it through :func:`get_pending`.
_PENDING = PendingCharges()


def get_pending() -> PendingCharges:
    """Dependency: the process's charges not written yet."""
    return _PENDING


#: A test replaces it through :func:`get_limits`.
_LIMITS = RelayLimits()


def get_limits() -> RelayLimits:
    """Dependency: the process's requests in flight and the bodies it holds."""
    return _LIMITS


def close_limits() -> None:
    """Before the process stops: end the process large bodies are decoded in."""
    _LIMITS.close()


async def close_pending() -> None:
    """Before the process stops, while its database is open: record what it still owes.

    That is every request the stop cut, then the charges that could not be written before.
    """
    await end_tasks(SERVING, timeout=CUT_REQUESTS_S)
    await end_tasks(_settling, timeout=CUT_REQUESTS_S)
    report_unfinished(_settling)
    await _PENDING.close()


def get_relay_client(request: Request) -> httpx.AsyncClient:
    """Dependency: the listener's upstream client."""
    return services_of(request.app, ModelRelayServices).upstream


def get_endpoint_guard() -> Callable[[str], Awaitable[None]]:
    """Dependency: public IPv4 only, and the dial is pinned to the addresses checked."""
    return guard_base_url


def relay_client(transport: httpx.AsyncBaseTransport | None = None) -> httpx.AsyncClient:
    """The client the relay forwards with: pinned dials, no proxy, no redirects, no cookies.

    It forwards every owner's requests: a kept cookie would be sent with another owner's next
    request. The pool's limits are the transport's, because httpx ignores a client's when given
    one. ``transport`` replaces the pinned dial in a test.
    """
    client = httpx.AsyncClient(
        transport=transport if transport is not None else pinned_transport(limits=_UPSTREAM_LIMITS),
        follow_redirects=False,
        trust_env=False,
        timeout=_UPSTREAM_TIMEOUT,
        cookies=CookieJar(policy=DefaultCookiePolicy(allowed_domains=[])),
    )
    return client if transport is not None else limit_idle_connections(client)


#: The requests this process is serving (``HoldRequests``).
SERVING: set[asyncio.Task[Any]] = set()

#: Charge writes still running after their request was cancelled, held so the loop does not drop
#: them, each with what it writes.
_settling: dict[asyncio.Task[None], Charge] = {}


@dataclass
class _Admitted:
    """One request this relay will forward, and whose use it is recorded as."""

    store: _RelayStorage
    pending: PendingCharges
    caller: dict[str, Any]
    #: The residency its placeholder names, and when ``caller`` was asked for it.
    residency: dict[str, Any] = field(default_factory=dict)
    resolved_at: float = 0.0
    #: ``None`` until the caller's connection is known.
    route: RelayRoute | None = None
    #: The query forwarded with the path, as the relay wrote it.
    query: str = ""
    model: str | None = None
    prices: ModelPrices | None = None
    #: The request's text as input tokens: recorded when the answer names none.
    estimated_tokens: int = 0
    charged: bool = False
    #: Whether the provider was handed the request, and so may have served it.
    sent: bool = False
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

        Never for a request that is not inference, or on the owner's own connection. A write
        that failed is kept and written later; one whose outcome is unknown is reported, not
        written twice.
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
            # Shielded: a request cancelled while its charge is written leaves the write to
            # finish.
            await asyncio.shield(write)
        except ChargeOutcomeUnknown:
            report("agent_model_relay_charge_unknown", charge, error=True)
            return
        except asyncio.CancelledError:
            _settling[write] = charge
            write.add_done_callback(lambda done: self._settle(charge, done))
            raise
        except Exception:
            # The answer was relayed, so its record is written later rather than failing the
            # turn.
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
        if _settling.pop(write, None) is None:
            return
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


def _raw_path(scope: Scope) -> str:
    """The path exactly as it was sent, without its query."""
    return (scope.get("raw_path") or b"/").split(b"?", 1)[0].decode("latin-1")


def database_unavailable_response(scope: Scope) -> Response:
    """The relay's answer while its database is out of reach: a refusal to retry."""
    return _refusal(
        _raw_path(scope),
        _Refused(
            503,
            "relay_unavailable",
            "The model relay is briefly unavailable. Try again shortly.",
            retry_after=RETRY_AFTER_S,
        ),
    )


def _presented(request: Request) -> str | None:
    """The credential a request carries, as ``x-api-key`` or a bearer token."""
    key = (request.headers.get("x-api-key") or "").strip()
    if key:
        return key
    return bearer_token(request.headers.get("authorization"), any_case=True)


async def _bounded_body(request: Request, slot: RelaySlot) -> bytes:
    """The request body as it arrives, counted in ``slot``, or a refusal."""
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
    """Check the request names one model, which an agent can use on the connection."""
    if read.model is None:
        raise _Refused(400, "invalid_request", "The request body must be JSON naming a model.")
    if read.repeats_a_field:
        # Python keeps the last of repeated keys, and a gateway may keep the first.
        raise _Refused(400, "invalid_request", "The request body repeats a field.")
    if not read.names_one_model:
        raise _Refused(
            403,
            "model_not_allowed",
            "A request may name only its one model; model fallbacks, routes and extra_body are "
            "not relayed.",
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

    The key goes as the path's API takes it, whichever way the client carried its placeholder;
    on the one listing both APIs share it goes as the client carried it. The deployment's secret
    is written after the client's headers, so nothing a sandbox sends stands in for it.
    """
    headers = {
        name: value for name, value in request.headers.items() if name.lower() in _FORWARDED_HEADERS
    }
    headers.update(secret_headers(base_url))
    # The answer is read for its usage on the way back, so the provider is asked not to encode
    # it.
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
    raw_path = _raw_path(request.scope)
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
                    # The provider may have served it, whatever failed here afterwards.
                    await admitted.charge_estimate()
            finally:
                admitted.release()
        raise
    if not isinstance(response, RelayedAnswer):
        # An answer that is streamed gives the request's place back when it ends.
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

    Before any of its body is read, so one that may not costs no more than this.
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
    except SigningKeyMissing:
        # Not a 401, which a CLI reports as a bad API key and does not retry.
        raise _Refused(
            503,
            "relay_unavailable",
            "The model relay cannot verify credentials at the moment. Try again shortly.",
            retry_after=RETRY_AFTER_S,
        ) from None
    if store is None:
        raise _Refused(503, "relay_unavailable", "The model relay has no database configured.")
    try:
        slot = limits.admit((residency["thread_id"], residency["residency_generation"]))
    except RelayBusy as busy:
        raise _busy(busy) from None
    resolved_at = time.monotonic()
    try:
        caller = await _running_turn(store, residency)
        log_context.add(
            job_id=caller.get("job_id"),
            attempt_id=caller.get("attempt_id"),
            thread_id=caller.get("thread_id"),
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
        store=store,
        pending=pending,
        caller=caller,
        residency=residency,
        resolved_at=resolved_at,
        route=route,
        query=query,
        slot=slot,
    )


async def _running_turn(store: _RelayStorage, residency: dict[str, Any]) -> dict[str, Any]:
    """The running turn ``residency`` speaks for, or refuse."""
    caller = await store.operator_models.resolve_model_relay_caller(
        thread_id=residency["thread_id"],
        residency_generation=residency["residency_generation"],
    )
    if caller is None:
        # Not a 401, which a CLI reports as a bad API key.
        raise _Refused(
            409,
            "no_running_turn",
            "This chat has no running turn, so it cannot reach a model.",
        )
    return caller


async def _recheck_turn(admitted: _Admitted) -> None:
    """Read the turn and its connection again if the body took a while, never another turn's.

    The route stays: a connection moved to another Base URL has another credential revision.
    """
    if time.monotonic() - admitted.resolved_at < _TURN_FRESH_S:
        return
    caller = await _running_turn(admitted.store, admitted.residency)
    if caller["attempt_id"] != admitted.caller["attempt_id"]:
        raise _Refused(
            409, "no_running_turn", "The turn that sent this request ended before it arrived."
        )
    _live_connection(caller)
    admitted.caller = caller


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
    read = None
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
    await _recheck_turn(admitted)
    if read is not None:
        _admit_model(admitted, read)
    return _HeldBody(body, slot)


def _sent_as_json(request: Request) -> bool:
    """Whether a request's body is sent as ``application/json``, with any parameters, or untyped.

    The provider must read the same document the relay did: a gateway that takes a form would
    read a ``model`` the relay never saw.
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
        # Its length written out, not chunked, and its type the one it was read as, never the
        # client's.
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
        # The provider may bill for it.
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
            admitted.release()
            try:
                if reader is not None and not reader.refused:
                    used, estimated = reader.billed(admitted.estimated_tokens)
                    await admitted.charge(used, estimated=estimated)
            finally:
                await close_client()

    async def refused() -> bool | None:
        base_url = str(admitted.connection["base_url"])
        return await services_of(request.app, ModelRelayServices).key_checks.refused(
            check_key(str(admitted.connection["id"]), base_url, api_key),
            lambda: key_refused(client, guard, base_url=base_url, api_key=api_key),
        )

    try:
        await _settle(admitted, answer.status_code, refused)
    except BaseException:
        # A refusal records nothing; after a failure the caller records an estimate.
        reader = None
        await close()
        raise
    return RelayedAnswer(
        _metered(answer, reader),
        status_code=answer.status_code,
        headers=_downstream_headers(answer),
        on_end=close,
    )


def _usage_reader(admitted: _Admitted, answer: httpx.Response) -> UsageReader | None:
    """What reads the usage out of ``answer``; ``None`` for an answer that is not recorded."""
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

    A provider can take minutes to begin an answer; cancelling the send closes its connection.
    """
    answer = asyncio.ensure_future(sending)
    left = asyncio.ensure_future(_left(request))
    try:
        await asyncio.wait({answer, left}, return_when=asyncio.FIRST_COMPLETED)
    finally:
        left.cancel()
        if not answer.done():
            answer.cancel()
        await asyncio.wait({answer, left})
    return None if answer.cancelled() else answer.result()


async def _settle(
    admitted: _Admitted, status: int, refused: Callable[[], Awaitable[bool | None]]
) -> None:
    """Act on the provider's status before its answer is relayed.

    A 401 is answered as a 502. It marks the deployment's key refused only when ``refused``
    finds so on a request the sandbox had no part in. On the owner's own connection nothing is
    acted on: the answer about their key is theirs to read.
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
            lasting=True,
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

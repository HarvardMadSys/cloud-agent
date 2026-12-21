"""Checking an owner's model connection the way an agent will use it.

A ``GET /models`` that answers says the key opens *something*; it says nothing
about whether the agent's CLI can stream a reply and call a tool through it,
which is all the CLI does. So a check runs exactly that, for one model and
one protocol, in that protocol's own wire format and at the URL the CLI will
call: a streaming request offering one tool, then a second streaming request
carrying the tool's result back. Verifying a model (``verify_model``) runs the
native check of each protocol side by side and keeps only those facts; which
agents reach the model through the compatibility helper is derived from them.
Chat Completions and Responses are read here; Anthropic Messages in
``model_connection_anthropic``.

``check_connection`` can also check a *translated* plan -- Codex or Claude
Code on Chat Completions -- through the compatibility layer the member will
run (``cloud_agent_shared.protocol_compat``): the client's probe passes the
same gate, goes to ``/chat/completions`` with the connection's bearer key, and
the upstream's stream comes back through the same converter, to be read by
the client protocol's own parser. Verification does not: it stores upstream
facts only, and the translator is proven by its own tests. Only both steps
succeeding is ``supported``. A provider that answers but cannot do one of them is
``unsupported``; one that cannot be reached, refuses the key or fails is
``failed``, with a category the owner can act on.

The control plane dials an address the owner typed, so the same rules the MCP
connections use apply, plus the sandbox's own: HTTPS only; every address the
name resolves to checked, the connection pinned to the checked addresses so a
second lookup cannot answer differently; IPv4 only, since a sandbox reaches no
IPv6; no redirect followed; no proxy from the environment. Nothing the
upstream sends is echoed back -- its bodies may repeat the key or carry
anything else -- only the HTTP status and what was parsed out of the stream.

A verification spends the owner's own quota upstream, so it runs only when they
press the button, within an hourly limit every replica reserves from atomically.
The reservation bounds how many checks run, not how many run at once.

A provider often rate limits a key minted moments before its first save, for a
few seconds only, and a stored ``rate_limited`` keeps the model from every
agent on that API until the next save. So a check asks again, at most
``_RATE_LIMIT_RETRIES`` times per request, after the ``Retry-After`` the
provider sent or a short doubling back-off, each wait with a random part so
the checks one save runs side by side do not all ask again at once. A provider
that asks for longer than ``_MAX_RATE_LIMIT_WAIT_S`` is not asked again, and
one check waits ``_RATE_LIMIT_WAIT_BUDGET_S`` in all at most, so a save's
deadline is not spent waiting; the check then ends ``rate_limited`` as before.
A check that cannot finish (``INCONCLUSIVE_FAILURES``) is still no verdict on
the API: the owner's per-model re-check asks again, and keeps what an earlier
check found for any API it cannot finish either.

The checks one save runs share a pace toward the provider (``_Pace``). A rate
limit any of them meets slows the whole save: from then on it verifies at most
``_FEWEST_MODELS_AT_ONCE`` models at a time instead of ``VERIFY_CONCURRENCY``,
and the wait it asks again after holds every request of the save, so the other
checks do not each run into the same limit and spend their repeats on it. A
save that has no rate limit keeps its full pace and its deadline. The save
holds its requests ``_SAVE_RATE_LIMIT_WAIT_S`` in all at most.
"""

from __future__ import annotations

import asyncio
import ipaddress
import json
import secrets
from contextlib import asynccontextmanager
from dataclasses import dataclass, field
from datetime import UTC, datetime
from email.utils import parsedate_to_datetime
from typing import TYPE_CHECKING, Any

import httpx

from cloud_agent.application.model_connection_anthropic import (
    MessagesTurn,
    anthropic_headers,
    messages_event,
    messages_requests,
    messages_url,
    models_url,
    settle_messages,
)
from cloud_agent.application.model_connection_stream import (
    CheckStop,
    StreamedCall,
    StreamedTurn,
    event_items,
    sse_events,
)
from cloud_agent.application.model_sign_in_secret import add_secret
from cloud_agent.domain.model_connections import FAILED, SUPPORTED, UNSUPPORTED
from cloud_agent.logging_utils import get_logger
from cloud_agent.mcp.http_body import IDENTITY_ENCODING_HEADERS, iter_response_bytes
from cloud_agent.mcp.net_policy import (
    EndpointRejected,
    check_addresses,
    dial_host,
    protected_policy,
    validate_endpoint,
)
from cloud_agent.mcp.transports import pinned_transport
from cloud_agent_shared.model_connections import (
    ANTHROPIC_MESSAGES,
    CHAT_COMPLETIONS,
    COMPAT_UPSTREAMS,
    MODEL_ID,
    PROTOCOLS,
    RESPONSES,
    ProtocolPlan,
)
from cloud_agent_shared.protocol_compat.gate import CompatRejected, Prepared, prepare
from cloud_agent_shared.protocol_compat.stream import ClientStream, parse_frames
from cloud_agent_shared.ssh_access import SshAccessError, require_public_ipv4

if TYPE_CHECKING:
    from collections.abc import AsyncIterator, Awaitable, Callable, Iterable

logger = get_logger(__name__)

#: How many checks one owner may run in an hour, across replicas.
CHECKS_PER_HOUR = 20
#: Models one save verifies side by side; each is three checks of two requests.
VERIFY_CONCURRENCY = 4
#: Models one save verifies side by side once the provider has rate limited it.
_FEWEST_MODELS_AT_ONCE = 2
_CONNECT_TIMEOUT_S = 10.0
_READ_TIMEOUT_S = 60.0
_CHECK_TIMEOUT_S = 150.0
#: How many times one request is asked again after the provider rate limits it.
_RATE_LIMIT_RETRIES = 2
#: The wait before the first repeat when the provider names none; it doubles.
_RATE_LIMIT_BACKOFF_S = 2.0
#: The longest ``Retry-After`` honoured; a provider asking for more is not asked again.
_MAX_RATE_LIMIT_WAIT_S = 10.0
#: Up to this much is added at random to each wait, within ``_MAX_RATE_LIMIT_WAIT_S``.
_RATE_LIMIT_JITTER_S = 1.0
#: The most one check waits for rate limits in all, across its requests.
_RATE_LIMIT_WAIT_BUDGET_S = 12.0
#: The most one save holds all its requests for rate limits, in all.
_SAVE_RATE_LIMIT_WAIT_S = 30.0
#: How early the event loop may wake from a wait; a hold this close to over is over.
_CLOCK_SLACK_S = 0.01
_MAX_MODELS_BYTES = 1024 * 1024
_MAX_DISCOVERED = 200
_TOOL_NAME = "cloud_agent_check"
_TOOL_DESCRIPTION = "Report the check value back to the platform."
_TOOL_PARAMETERS = {
    "type": "object",
    "properties": {"value": {"type": "string", "description": "The value to report."}},
    "required": ["value"],
    "additionalProperties": False,
}

#: Owner-facing sentences, by category. None repeats anything the upstream said.
CHECK_MESSAGES: dict[str, str] = {
    "supported": "Streaming and a tool call round trip both worked.",
    "blocked_address": (
        "That address cannot be used: it resolves to a private, reserved or protected "
        "address, or has no public IPv4 address a sandbox can reach."
    ),
    "unreachable": "The provider could not be reached, or did not answer in time.",
    "tls": "The provider's TLS certificate could not be verified.",
    "redirected": "The provider redirected the request. Enter the final Base URL instead.",
    "auth": "The provider refused the API key (401/403).",
    "rate_limited": "The provider is rate limiting this key (429). Try again later.",
    "upstream_error": "The provider failed to answer (5xx). Try again later.",
    "too_large": "The provider's answer was larger than a check reads.",
    "endpoint_missing": (
        "The provider has no such endpoint or model (404). Check the Base URL, the model "
        "id, and that the provider offers this protocol."
    ),
    "request_rejected": (
        "The provider rejected a streaming request with a tool (400/422). The model or "
        "provider may not support tool calls in this protocol."
    ),
    "not_streaming": "The provider did not answer with a stream in this protocol.",
    "no_tool_call": "The model did not call the offered tool exactly once.",
    "missing_call_id": "The model's tool call carried no call id to answer it with.",
    "wrong_tool_arguments": "The model called the tool, but not with the value it was asked for.",
    "no_final_answer": "The model's answer after the tool result did not repeat that result.",
    "stream_error": "The provider reported an error, or cut the answer short, inside the stream.",
    "incomplete_stream": "The provider's stream ended before the answer finished.",
    "unexpected_status": "The provider answered with an unexpected HTTP status.",
    "invalid_response": "The provider's answer could not be read in the expected format.",
}
#: Failures that say only that a check could not finish this time, never
#: whether the API works: the provider rate limited it, did not answer in time
#: or failed (5xx); answered with a status no category names (a 402, 408 or
#: 409, say); reported an error inside the stream (an overloaded model) or
#: cut its answer short; ended the stream before the answer finished; or sent
#: more than a check reads. A re-check keeps the outcome an API had before for
#: any of these (``model_connection_save.rechecked_entry``).
INCONCLUSIVE_FAILURES = frozenset(
    {
        "rate_limited",
        "unreachable",
        "upstream_error",
        "unexpected_status",
        "stream_error",
        "incomplete_stream",
        "too_large",
    }
)
#: Failures of the connection itself rather than of one check: its address
#: is not one a sandbox may reach, its certificate does not verify, it
#: redirects, or the provider refuses the key. An agent would meet the same
#: failure on every request, so a re-check takes one for a verdict and stores
#: it over whatever an earlier check found.
_CONNECTION_FAILURES = frozenset({"blocked_address", "tls", "redirected", "auth"})
_FAILED = INCONCLUSIVE_FAILURES | _CONNECTION_FAILURES


@dataclass
class CheckResult:
    """What a check found, as stored on the connection and shown to its owner."""

    #: The client protocol tested: what the runtime's CLI speaks.
    protocol: str
    model: str
    category: str
    #: What the request went out as; empty is ``protocol`` itself (direct).
    upstream_protocol: str = ""
    streaming: bool = False
    tool_call: bool = False
    final_answer: bool = False
    http_status: int | None = None
    checked_at: str = field(default_factory=lambda: datetime.now(UTC).isoformat())

    @property
    def plan(self) -> ProtocolPlan:
        """The plan this check tested."""
        return ProtocolPlan(self.protocol, self.upstream_protocol or self.protocol)

    @property
    def status(self) -> str:
        """``supported``, ``unsupported`` or ``failed``."""
        if self.category == "supported":
            return SUPPORTED
        return FAILED if self.category in _FAILED else UNSUPPORTED

    def as_dict(self) -> dict[str, Any]:
        """The stored and answered form."""
        return {
            "status": self.status,
            "category": self.category,
            "message": CHECK_MESSAGES[self.category],
            "protocol": self.protocol,
            "upstream_protocol": self.plan.upstream_protocol,
            "mode": self.plan.mode,
            "model": self.model,
            "streaming": self.streaming,
            "tool_call": self.tool_call,
            "final_answer": self.final_answer,
            "http_status": self.http_status,
            "checked_at": self.checked_at,
        }


async def _system_resolve(host: str, port: int) -> list[str]:
    loop = asyncio.get_running_loop()
    infos = await asyncio.wait_for(
        loop.getaddrinfo(dial_host(host), port, type=0), _CONNECT_TIMEOUT_S
    )
    return [str(info[4][0]).split("%", 1)[0] for info in infos]


async def guard_base_url(
    base_url: str,
    *,
    resolve: Callable[[str, int], Awaitable[Iterable[str]]] | None = None,
) -> None:
    """Refuse a Base URL whose host a sandbox could not, or must not, reach.

    Every resolved address must pass the MCP connection policy (public only,
    never metadata, platform or the deployment's protected ranges) and, for
    IPv4, the sandbox's protected ranges; at least one must be IPv4. The dial
    that follows in this task is pinned to the checked IPv4 addresses only.
    """
    policy = protected_policy()
    try:
        endpoint = validate_endpoint(base_url, policy)
    except EndpointRejected:
        raise CheckStop("blocked_address") from None
    try:
        addresses = list(await (resolve or _system_resolve)(endpoint.host, endpoint.port))
    except (OSError, TimeoutError):
        raise CheckStop("unreachable") from None
    try:
        check_addresses(endpoint.host, addresses, policy)
        ipv4 = [
            require_public_ipv4(address, policy.protected)
            for address in addresses
            if ipaddress.ip_address(address).version == 4
        ]
    except (EndpointRejected, SshAccessError, ValueError):
        raise CheckStop("blocked_address") from None
    if not ipv4:
        raise CheckStop("blocked_address")
    # Pin the dial to the IPv4 addresses alone, which is all a sandbox reaches.
    check_addresses(endpoint.host, ipv4, policy)


def _client(
    transport: httpx.AsyncBaseTransport | None, *, secret: bool = True
) -> httpx.AsyncClient:
    return httpx.AsyncClient(
        transport=transport or pinned_transport(),
        follow_redirects=False,
        trust_env=False,
        timeout=httpx.Timeout(_READ_TIMEOUT_S, connect=_CONNECT_TIMEOUT_S),
        headers=IDENTITY_ENCODING_HEADERS,
        # A request to the sign-in provider carries the deployment's secret,
        # as a turn's does through the model relay: a model the provider keeps
        # for this deployment must verify and list here as it will run there.
        # Only the second listing of the kept-model read goes without it
        # (``application.kept_models``), to see what the key reaches alone.
        event_hooks={"request": [add_secret] if secret else []},
    )


def _status_category(status: int) -> str | None:
    if 200 <= status < 300:
        return None
    if 300 <= status < 400:
        return "redirected"
    if status in (401, 403):
        return "auth"
    if status == 429:
        return "rate_limited"
    if status in (404, 405, 501):
        return "endpoint_missing"
    if status in (400, 413, 422):
        return "request_rejected"
    if status >= 500:
        return "upstream_error"
    return "unexpected_status"


def _retry_after(response: httpx.Response) -> float | None:
    """The seconds a ``Retry-After`` header asks for; ``None`` when absent or unreadable."""
    value = response.headers.get("retry-after", "").strip()
    if not value:
        return None
    if value.isascii() and value.isdigit():
        return float(value)
    try:
        when = parsedate_to_datetime(value)
    except (TypeError, ValueError, IndexError):
        return None
    if when.tzinfo is None:
        when = when.replace(tzinfo=UTC)
    return max(0.0, (when - datetime.now(UTC)).total_seconds())


def _rate_limit_wait(stop: CheckStop, attempt: int) -> float | None:
    """How long to wait before asking again after ``stop``; ``None`` keeps the stop."""
    if stop.category != "rate_limited" or attempt >= _RATE_LIMIT_RETRIES:
        return None
    wait = stop.retry_after
    if wait is None:
        wait = _RATE_LIMIT_BACKOFF_S * 2**attempt
    elif wait > _MAX_RATE_LIMIT_WAIT_S:
        return None
    jitter = _RATE_LIMIT_JITTER_S * secrets.randbelow(1001) / 1000
    return min(wait + jitter, _MAX_RATE_LIMIT_WAIT_S)


@dataclass
class _WaitBudget:
    """What is left of one check's ``_RATE_LIMIT_WAIT_BUDGET_S``."""

    seconds: float = _RATE_LIMIT_WAIT_BUDGET_S


async def _pause(seconds: float) -> None:
    """Wait before asking a rate-limited provider again."""
    await asyncio.sleep(seconds)


def _now() -> float:
    """The event loop's clock, which ``_pause`` waits on."""
    return asyncio.get_running_loop().time()


class _Pace:
    """How one save asks one provider: how many models at once, and when to send.

    Every check of a save shares one, so a rate limit that one of them meets
    slows them all (as the module says); a check run on its own has its own.
    """

    def __init__(self, models_at_once: int = VERIFY_CONCURRENCY) -> None:
        self.models_at_once = models_at_once
        self._running = 0
        self._turn = asyncio.Condition()
        #: When the save may send again, on ``_now``'s clock; past is now.
        self._hold_until = 0.0
        self._hold_left = _SAVE_RATE_LIMIT_WAIT_S

    @asynccontextmanager
    async def model(self) -> AsyncIterator[None]:
        """Hold one of the save's model places while a model is verified."""
        async with self._turn:
            await self._turn.wait_for(lambda: self._running < self.models_at_once)
            self._running += 1
        try:
            yield
        finally:
            async with self._turn:
                self._running -= 1
                self._turn.notify_all()

    async def ready(self) -> None:
        """Wait out a hold another check's rate limit started, before sending.

        Each held request adds its own random part, as a repeat does, so the
        save's requests do not all go out again at the same moment.
        """
        delay = self._hold_until - _now()
        if delay > _CLOCK_SLACK_S:
            await _pause(delay + _RATE_LIMIT_JITTER_S * secrets.randbelow(1001) / 1000)

    def rate_limited(self, wait: float | None) -> bool:
        """Note a 429; with ``wait``, hold every request that long, if the save can.

        Fewer models start at once from now on. ``False`` when the save has no
        hold left for ``wait``: the check keeps its rate limit then.
        """
        self.models_at_once = min(self.models_at_once, _FEWEST_MODELS_AT_ONCE)
        if wait is None:
            return False
        now = _now()
        until = now + wait
        longer = until - max(now, self._hold_until)
        # Within the clock's slack: a sum of float times is never exact.
        if longer > self._hold_left + _CLOCK_SLACK_S:
            return False
        if longer > 0:
            self._hold_left = max(0.0, self._hold_left - longer)
            self._hold_until = until
        return True


_CHAT_FINISHED = frozenset({"stop", "tool_calls", "function_call"})
_RESPONSES_FAILED = frozenset({"response.failed", "response.incomplete", "error"})


def _chat_event(turn: StreamedTurn, payload: dict[str, Any]) -> None:
    if payload.get("error") is not None:
        turn.failed = True
        return
    for choice in event_items(payload, "choices"):
        if not isinstance(choice, dict):
            continue
        reason = choice.get("finish_reason")
        if isinstance(reason, str) and reason in _CHAT_FINISHED:
            turn.finished = True
        elif reason is not None:
            # ``length``, ``content_filter`` and the like: an answer cut short.
            turn.failed = True
        delta = choice.get("delta")
        if not isinstance(delta, dict):
            continue
        if isinstance(delta.get("content"), str):
            turn.text += delta["content"]
        for position, call in enumerate(event_items(delta, "tool_calls")):
            if not isinstance(call, dict):
                continue
            index = call.get("index", position)
            current = turn.calls.setdefault(index if isinstance(index, int) else -1, StreamedCall())
            current.call_id = current.call_id or str(call.get("id") or "")
            function = call.get("function") or {}
            if isinstance(function, dict):
                current.name += str(function.get("name") or "")
                current.arguments += str(function.get("arguments") or "")


def _responses_event(turn: StreamedTurn, payload: dict[str, Any]) -> None:
    kind = payload.get("type")
    if not isinstance(kind, str):
        raise CheckStop("invalid_response", http_status=200)
    if kind == "response.output_text.delta" and isinstance(payload.get("delta"), str):
        turn.text += payload["delta"]
    elif kind == "response.output_item.done":
        item = payload.get("item")
        if isinstance(item, dict):
            turn.output.append(item)
    elif kind == "response.completed":
        response = payload.get("response")
        status = response.get("status") if isinstance(response, dict) else None
        if status not in (None, "completed"):
            turn.failed = True
            return
        turn.finished = True
        output = response.get("output") if isinstance(response, dict) else None
        if isinstance(output, list) and output and all(isinstance(i, dict) for i in output):
            # The response's own record of its output is the authority.
            turn.output = list(output)
    elif kind in _RESPONSES_FAILED:
        turn.failed = True


def _responses_calls(turn: StreamedTurn) -> None:
    for item in turn.output:
        if item.get("type") == "function_call":
            turn.calls[len(turn.calls)] = StreamedCall(
                call_id=str(item.get("call_id") or ""),
                name=str(item.get("name") or ""),
                arguments=str(item.get("arguments") or ""),
            )


@dataclass(frozen=True)
class _Dialect:
    """How one protocol is asked, authenticated, read and settled."""

    url: Callable[[str], str]
    headers: Callable[[str], dict[str, str]]
    new_turn: Callable[[], StreamedTurn]
    event: Callable[[StreamedTurn, dict[str, Any]], None]
    settle: Callable[[StreamedTurn], None]
    #: The client protocol to translate from onto Chat Completions; empty is direct.
    translate: str = ""


def _bearer(api_key: str) -> dict[str, str]:
    return {"authorization": f"Bearer {api_key}"}


def _no_settle(turn: StreamedTurn) -> None:
    del turn


_DIALECTS: dict[str, _Dialect] = {
    CHAT_COMPLETIONS: _Dialect(
        url=lambda base: base + "/chat/completions",
        headers=_bearer,
        new_turn=StreamedTurn,
        event=_chat_event,
        settle=_no_settle,
    ),
    RESPONSES: _Dialect(
        url=lambda base: base + "/responses",
        headers=_bearer,
        new_turn=StreamedTurn,
        event=_responses_event,
        settle=_responses_calls,
    ),
    ANTHROPIC_MESSAGES: _Dialect(
        url=messages_url,
        headers=anthropic_headers,
        new_turn=MessagesTurn,
        event=messages_event,
        settle=settle_messages,
    ),
}


def _translated_dialect(client: str) -> _Dialect:
    """``client``'s parser, reading a Chat Completions upstream through the converter."""
    own = _DIALECTS[client]
    return _Dialect(
        url=lambda base: base + "/chat/completions",
        headers=_bearer,
        new_turn=own.new_turn,
        event=own.event,
        settle=own.settle,
        translate=client,
    )


def _dialect(plan: ProtocolPlan) -> _Dialect:
    return (
        _translated_dialect(plan.client_protocol)
        if plan.translated
        else _DIALECTS[plan.client_protocol]
    )


def _wire_body(dialect: _Dialect, body: dict[str, Any], model: str) -> Prepared:
    """What goes upstream: the probe itself, or its Chat Completions translation."""
    if not dialect.translate:
        return Prepared(chat=body)
    try:
        return prepare(dialect.translate, body, model)
    except CompatRejected:
        raise CheckStop("request_rejected") from None


async def _read_events(
    response: httpx.Response,
    turn: StreamedTurn,
    dialect: _Dialect,
    converter: ClientStream | None,
    observe: Callable[[bytes], None] | None = None,
) -> None:
    """Every event of the answer into ``turn``, converted first on a translated plan."""
    async for payload in sse_events(response, observe=observe):
        turn.events += 1
        if converter is None:
            if payload is not None:
                dialect.event(turn, payload)
            continue
        if payload is None:
            # ``[DONE]``: the member's helper stops reading here too.
            break
        for converted in parse_frames(converter.feed(payload)):
            dialect.event(turn, converted)
    if converter is not None:
        for converted in parse_frames(converter.finish()):
            dialect.event(turn, converted)


async def _stream(
    client: httpx.AsyncClient,
    url: str,
    api_key: str,
    body: dict[str, Any],
    dialect: _Dialect,
    *,
    model: str = "",
    observe: Callable[[bytes], None] | None = None,
) -> StreamedTurn:
    """One streamed answer, refused unless it ended successfully."""
    turn = dialect.new_turn()
    headers = {**dialect.headers(api_key), "accept": "text/event-stream"}
    wire = _wire_body(dialect, body, model)
    converter = (
        ClientStream(dialect.translate, model=model, request_body=body, names=wire.names)
        if dialect.translate
        else None
    )
    try:
        async with client.stream("POST", url, json=wire.chat, headers=headers) as response:
            category = _status_category(response.status_code)
            if category is not None:
                raise CheckStop(
                    category,
                    http_status=response.status_code,
                    retry_after=_retry_after(response) if category == "rate_limited" else None,
                )
            await _read_events(response, turn, dialect, converter, observe)
    except httpx.ConnectError as exc:
        tls = "CERTIFICATE" in str(exc).upper() or "SSL" in str(exc).upper()
        raise CheckStop("tls" if tls else "unreachable") from None
    except (httpx.DecodingError, UnicodeDecodeError):
        raise CheckStop("invalid_response", http_status=200) from None
    except (httpx.TimeoutException, httpx.NetworkError, httpx.RemoteProtocolError, OSError):
        raise CheckStop("unreachable") from None
    if turn.events == 0:
        raise CheckStop("not_streaming", http_status=200)
    if turn.failed:
        raise CheckStop("stream_error", http_status=200)
    dialect.settle(turn)
    if not turn.finished:
        raise CheckStop("incomplete_stream", http_status=200)
    return turn


async def _stream_retrying(
    client: httpx.AsyncClient,
    url: str,
    api_key: str,
    body: dict[str, Any],
    dialect: _Dialect,
    *,
    model: str,
    budget: _WaitBudget,
    pace: _Pace,
) -> StreamedTurn:
    """``_stream``, asked again after a rate limit the check can still wait out.

    The wait also holds the save's other requests (``_Pace``), and every
    request first waits out a hold another check started.
    """
    attempt = 0
    while True:
        await pace.ready()
        try:
            return await _stream(client, url, api_key, body, dialect, model=model)
        except CheckStop as stop:
            if stop.category != "rate_limited":
                raise
            wait = _rate_limit_wait(stop, attempt)
            if wait is not None and wait > budget.seconds:
                wait = None
            held = pace.rate_limited(wait)
            if wait is None or not held:
                raise
            budget.seconds -= wait
            await _pause(wait)
        attempt += 1


def _the_call(turn: StreamedTurn, nonce: str) -> StreamedCall:
    """The one call to the offered tool, with a real id and the value asked for.

    Exactly one call, and to the offered tool: a call to anything else, beside
    it or instead of it, is not the round trip the agent depends on.
    """
    calls = list(turn.calls.values())
    if len(calls) != 1 or calls[0].name != _TOOL_NAME:
        raise CheckStop("no_tool_call")
    call = calls[0]
    if not call.call_id:
        raise CheckStop("missing_call_id")
    try:
        arguments = json.loads(call.arguments or "null")
    except ValueError:
        raise CheckStop("wrong_tool_arguments") from None
    if not isinstance(arguments, dict) or arguments.get("value") != nonce:
        raise CheckStop("wrong_tool_arguments")
    return call


def _requests(
    protocol: str, model: str, nonce: str
) -> tuple[dict[str, Any], Callable[[StreamedTurn, StreamedCall], dict[str, Any]]]:
    """The first body, and how to build the second from the first answer."""
    ask = (
        f"This is a connectivity check. Call the {_TOOL_NAME} tool exactly once with "
        f'value "{nonce}". Do not answer in text.'
    )
    then = "Reply with the tool's result, verbatim, and nothing else."
    if protocol == ANTHROPIC_MESSAGES:
        tool = {
            "name": _TOOL_NAME,
            "description": _TOOL_DESCRIPTION,
            "parameters": _TOOL_PARAMETERS,
        }
        return messages_requests(model, nonce, ask=ask, then=then, tool=tool)
    if protocol == CHAT_COMPLETIONS:
        tool = {
            "type": "function",
            "function": {
                "name": _TOOL_NAME,
                "description": _TOOL_DESCRIPTION,
                "parameters": _TOOL_PARAMETERS,
            },
        }
        # Usage is asked for as the member's helper and the Chat clients ask
        # for it, so a provider refusing that is found here, not mid-task.
        usage = {"include_usage": True}
        first = {
            "model": model,
            "stream": True,
            "stream_options": usage,
            "messages": [{"role": "user", "content": ask}],
        }
        first["tools"] = [tool]

        def second(turn: StreamedTurn, call: StreamedCall) -> dict[str, Any]:
            del turn
            return {
                "model": model,
                "stream": True,
                "stream_options": usage,
                "tools": [tool],
                "messages": [
                    {"role": "user", "content": ask},
                    {
                        "role": "assistant",
                        "content": None,
                        "tool_calls": [
                            {
                                "id": call.call_id,
                                "type": "function",
                                "function": {"name": call.name, "arguments": call.arguments},
                            }
                        ],
                    },
                    {"role": "tool", "tool_call_id": call.call_id, "content": nonce},
                    {"role": "user", "content": then},
                ],
            }

        return first, second
    tool = {
        "type": "function",
        "name": _TOOL_NAME,
        "description": _TOOL_DESCRIPTION,
        "parameters": _TOOL_PARAMETERS,
    }
    user = {"role": "user", "content": ask}
    first = {"model": model, "stream": True, "input": [user], "tools": [tool]}

    def second_responses(turn: StreamedTurn, call: StreamedCall) -> dict[str, Any]:
        # Every output item goes back as it came, reasoning included: a
        # reasoning model refuses a tool result whose reasoning context is gone.
        return {
            "model": model,
            "stream": True,
            "tools": [tool],
            "input": [
                user,
                *turn.output,
                {"type": "function_call_output", "call_id": call.call_id, "output": nonce},
                {"role": "user", "content": then},
            ],
        }

    return first, second_responses


async def _run(
    result: CheckResult,
    base_url: str,
    api_key: str,
    *,
    transport: httpx.AsyncBaseTransport | None,
    pace: _Pace,
) -> None:
    nonce = f"check-{secrets.token_hex(4)}"
    first, second = _requests(result.protocol, result.model, nonce)
    dialect = _dialect(result.plan)
    url = dialect.url(base_url)
    model = result.model
    budget = _WaitBudget()
    async with _client(transport) as client:
        turn = await _stream_retrying(
            client, url, api_key, first, dialect, model=model, budget=budget, pace=pace
        )
        result.streaming = True
        call = _the_call(turn, nonce)
        result.tool_call = True
        final = await _stream_retrying(
            client,
            url,
            api_key,
            second(turn, call),
            dialect,
            model=model,
            budget=budget,
            pace=pace,
        )
        # An answer that asks for another tool has not answered yet.
        if final.calls or nonce not in final.text:
            raise CheckStop("no_final_answer")
        result.final_answer = True


async def streamed_answer(
    *,
    base_url: str,
    api_key: str,
    protocol: str,
    body: dict[str, Any],
    observe: Callable[[bytes], None] | None = None,
    resolve: Callable[[str, int], Awaitable[Iterable[str]]] | None = None,
    transport: httpx.AsyncBaseTransport | None = None,
) -> StreamedTurn:
    """One streamed answer to ``body`` on a native ``protocol``, dialed as a check is.

    For a caller that asks a connection's model something other than the
    check's own question (``application.prompt_rewrite``). The same rules hold:
    the Base URL is guarded and the dial pinned to the checked addresses, no
    redirect is followed, the answer is bounded, and nothing the upstream sent
    is raised or logged, only a :class:`CheckStop` category. ``observe`` is
    shown the bytes of a served answer as they arrive. The caller bounds the
    time.
    """
    if protocol not in _DIALECTS:
        raise ValueError("unknown protocol")
    dialect = _DIALECTS[protocol]
    await guard_base_url(base_url, resolve=resolve)
    async with _client(transport) as client:
        return await _stream(client, dialect.url(base_url), api_key, body, dialect, observe=observe)


async def check_connection(
    *,
    base_url: str,
    api_key: str,
    protocol: str,
    model: str,
    upstream_protocol: str | None = None,
    resolve: Callable[[str, int], Awaitable[Iterable[str]]] | None = None,
    transport: httpx.AsyncBaseTransport | None = None,
    pace: _Pace | None = None,
) -> CheckResult:
    """Run one check and say what it found; never raises for an upstream's behaviour.

    ``protocol`` is the client protocol tested; ``upstream_protocol``, when it
    differs, is the Chat Completions upstream of a translated plan. ``pace``
    is the save's, when the check is one of a save's; else its own.
    """
    upstream = upstream_protocol or protocol
    if protocol not in PROTOCOLS or not MODEL_ID.fullmatch(model):
        raise ValueError("unknown protocol or model id")
    if upstream != protocol and COMPAT_UPSTREAMS.get(protocol) != upstream:
        raise ValueError("no translated plan for that pair")
    result = CheckResult(
        protocol=protocol,
        model=model,
        category="supported",
        upstream_protocol=upstream if upstream != protocol else "",
    )
    try:
        async with asyncio.timeout(_CHECK_TIMEOUT_S):
            await guard_base_url(base_url, resolve=resolve)
            await _run(result, base_url, api_key, transport=transport, pace=pace or _Pace())
    except CheckStop as stop:
        result.category = stop.category
        result.http_status = stop.http_status
    except TimeoutError:
        result.category = "unreachable"
    return result


async def verify_model(
    *,
    base_url: str,
    api_key: str,
    model: str,
    resolve: Callable[[str, int], Awaitable[Iterable[str]]] | None = None,
    transport: httpx.AsyncBaseTransport | None = None,
    pace: _Pace | None = None,
) -> dict[str, Any]:
    """Which native APIs ``model`` streams a tool round trip on, as stored per model.

    One native check per API (``PROTOCOLS``), run side by side: at most three
    checks of two requests each, every one under ``check_connection``'s own
    timeout, address guard and pinned transport. Nothing is translated here;
    which agents reach the model through the helper is derived from these
    facts (``domain.model_connections.model_paths``). Each API's outcome is
    ``supported``, ``unsupported`` (the provider answered and could not) or
    ``failed`` (it could not be determined) -- a failure is never read as the
    API existing, nor as it missing. A rate-limited request is asked again
    first, as the module says; ``pace`` is the save's, else the model's own.
    """
    pace = pace or _Pace()
    results = await asyncio.gather(
        *(
            check_connection(
                base_url=base_url,
                api_key=api_key,
                protocol=protocol,
                model=model,
                resolve=resolve,
                transport=transport,
                pace=pace,
            )
            for protocol in PROTOCOLS
        )
    )
    return {
        "checked_at": datetime.now(UTC).isoformat(),
        "protocols": {
            result.protocol: {
                "status": result.status,
                "category": result.category,
                "http_status": result.http_status,
            }
            for result in results
        },
    }


async def verify_models(
    *,
    base_url: str,
    api_key: str,
    models: list[str],
    resolve: Callable[[str, int], Awaitable[Iterable[str]]] | None = None,
    transport: httpx.AsyncBaseTransport | None = None,
) -> dict[str, dict[str, Any]]:
    """``verify_model`` for each of ``models``, at most ``VERIFY_CONCURRENCY`` at a time.

    All share one ``_Pace``: once the provider rate limits any request, at most
    ``_FEWEST_MODELS_AT_ONCE`` models run at a time and the wait it names
    holds every request. The caller bounds ``models`` (``MAX_MODELS``) and has
    reserved one hourly check per model; every check is under its own timeout.
    """
    pace = _Pace()

    async def one(model: str) -> dict[str, Any]:
        async with pace.model():
            return await verify_model(
                base_url=base_url,
                api_key=api_key,
                model=model,
                resolve=resolve,
                transport=transport,
                pace=pace,
            )

    results = await asyncio.gather(*(one(model) for model in models))
    return dict(zip(models, results, strict=True))


async def bounded_get(
    *,
    client_transport: httpx.AsyncBaseTransport | None,
    url: str,
    headers: dict[str, str],
    secret: bool = True,
) -> bytes:
    """One authenticated GET, read only up to the model-list bound.

    ``secret=False`` leaves out the sign-in provider's secret, which every
    other request to its origin carries.
    """
    chunks: list[bytes] = []
    total = 0
    async with _client(client_transport, secret=secret) as client:
        try:
            async with client.stream("GET", url, headers=headers) as response:
                category = _status_category(response.status_code)
                if category is not None:
                    raise CheckStop(category, http_status=response.status_code)
                async for chunk in iter_response_bytes(response):
                    total += len(chunk)
                    if total > _MAX_MODELS_BYTES:
                        raise CheckStop("too_large", http_status=response.status_code)
                    chunks.append(chunk)
        except httpx.DecodingError:
            raise CheckStop("invalid_response", http_status=200) from None
        except (httpx.TimeoutException, httpx.NetworkError, httpx.RemoteProtocolError, OSError):
            raise CheckStop("unreachable") from None
    return b"".join(chunks)


def listing_requests(base_url: str, api_key: str) -> list[tuple[str, dict[str, str]]]:
    """Where to list models, and how to authenticate, in the order to try.

    An OpenAI-style ``GET /models`` under the Base URL, then the way the
    Anthropic CLI would ask, ``GET /v1/models`` with ``x-api-key``. The model
    relay asks the same to learn whether the provider refuses a key itself.
    """
    return [
        (base_url + "/models", _bearer(api_key)),
        (models_url(base_url), anthropic_headers(api_key)),
    ]


#: A first listing that fails this way may be the wrong API's: the next is tried.
_TRY_NEXT_LISTING = frozenset({"endpoint_missing", "auth", "invalid_response"})


@dataclass(frozen=True)
class ListedModel:
    """One model a provider's listing names, and what it says the model costs and takes, if anything."""

    id: str
    #: The entry's ``pricing`` object as listed; ``None`` when it has none.
    pricing: dict[str, Any] | None = None
    #: The entry's ``context_length`` as listed, unread; ``None`` when it has none.
    context_length: Any = None


async def discover_listing(
    *,
    base_url: str,
    api_key: str,
    resolve: Callable[[str, int], Awaitable[Iterable[str]]] | None = None,
    transport: httpx.AsyncBaseTransport | None = None,
    secret: bool = True,
) -> list[ListedModel]:
    """What the provider lists for this key, in its order, each with its listed pricing and context size.

    At most two requests, the second only when the first API's listing is
    missing; the same bounds as verification. ``secret=False`` asks without
    the sign-in provider's secret (``application.kept_models``). Raises
    ``CheckStop``.
    """
    attempts = listing_requests(base_url, api_key)
    async with asyncio.timeout(_CONNECT_TIMEOUT_S + _READ_TIMEOUT_S):
        await guard_base_url(base_url, resolve=resolve)
        for position, (url, headers) in enumerate(attempts):
            try:
                return _listed_entries(
                    await bounded_get(
                        client_transport=transport, url=url, headers=headers, secret=secret
                    )
                )
            except CheckStop as stop:
                if position + 1 == len(attempts) or stop.category not in _TRY_NEXT_LISTING:
                    raise
    raise CheckStop("invalid_response")  # pragma: no cover - the loop always returns or raises


async def discover_models(
    *,
    base_url: str,
    api_key: str,
    resolve: Callable[[str, int], Awaitable[Iterable[str]]] | None = None,
    transport: httpx.AsyncBaseTransport | None = None,
) -> list[str]:
    """The model ids the provider lists, for the owner to pick from.

    A convenience only: many providers have no such endpoint, and a list says
    nothing about whether a model can run an agent. At most two requests, the
    second only when the first API's listing is missing. Raises ``CheckStop``.
    """
    listed = await discover_listing(
        base_url=base_url, api_key=api_key, resolve=resolve, transport=transport
    )
    return [entry.id for entry in listed]


def _listed_entries(body: bytes) -> list[ListedModel]:
    try:
        listed = json.loads(body).get("data")
    except (ValueError, AttributeError, RecursionError):
        # Not JSON, not an object, or nested deeper than the parser recurses.
        raise CheckStop("invalid_response", http_status=200) from None
    if not isinstance(listed, list):
        raise CheckStop("invalid_response", http_status=200)
    entries: dict[str, ListedModel] = {}
    for entry in listed:
        model = entry.get("id") if isinstance(entry, dict) else None
        if isinstance(model, str) and MODEL_ID.fullmatch(model) and model not in entries:
            pricing = entry.get("pricing")
            entries[model] = ListedModel(
                model,
                pricing if isinstance(pricing, dict) else None,
                entry.get("context_length"),
            )
    return list(entries.values())[:_MAX_DISCOVERED]


__all__ = [
    "CHECKS_PER_HOUR",
    "CHECK_MESSAGES",
    "INCONCLUSIVE_FAILURES",
    "CheckResult",
    "CheckStop",
    "ListedModel",
    "bounded_get",
    "check_connection",
    "discover_listing",
    "discover_models",
    "guard_base_url",
    "listing_requests",
    "streamed_answer",
    "verify_model",
    "verify_models",
]

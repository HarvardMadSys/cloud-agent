"""Checking an owner's model connection the way an agent will use it.

A check is what the agent's CLI does, for one model on one native protocol: a
streaming request offering one tool, then a second carrying the tool's result.
Chat Completions and Responses are read here, Anthropic Messages in
``model_connection_anthropic``. Which agents reach the model through the
compatibility helper is derived from these facts elsewhere.

The control plane dials an address the owner typed: HTTPS only, every resolved
address checked, the connection pinned to the checked IPv4 ones (a sandbox
reaches no IPv6), no redirect followed and no proxy from the environment. Nothing
the upstream sends is echoed back, since its bodies may repeat the key.

Providers often rate limit a key minted moments before its first save, and a
stored ``rate_limited`` keeps the model from every agent on that API. So a
rate-limited request is asked again within bounds, and all the checks of one save
share a pace (``_Pace``).
"""

from __future__ import annotations

import asyncio
import contextlib
import ipaddress
import json
import secrets
from collections.abc import Callable
from dataclasses import dataclass
from datetime import UTC, datetime
from email.utils import parsedate_to_datetime
from typing import TYPE_CHECKING, Any, Literal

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
    answer_bytes,
    event_items,
    read_out,
    require_event_stream,
    sse_events,
)
from cloud_agent.application.model_sign_in_secret import add_secret
from cloud_agent.domain.model_connections import FAILED, SUPPORTED, UNSUPPORTED
from cloud_agent.domain.operator_models import entry_context_length
from cloud_agent.logging_utils import get_logger
from cloud_agent.mcp.http_body import IDENTITY_ENCODING_HEADERS, iter_response_bytes
from cloud_agent.mcp.net_policy import (
    EndpointRejected,
    check_addresses,
    dial_host,
    look_up,
    protected_policy,
    validate_endpoint,
)
from cloud_agent.mcp.tls import shared_tls_context
from cloud_agent.mcp.transports import pinned_transport
from cloud_agent_shared.model_connections import (
    ANTHROPIC_MESSAGES,
    CHAT_COMPLETIONS,
    MODEL_ID,
    PROTOCOLS,
    RESPONSES,
)
from cloud_agent_shared.protocol_compat import refusals
from cloud_agent_shared.ssh_access import SshAccessError, require_public_ipv4

if TYPE_CHECKING:
    from collections.abc import Awaitable, Coroutine, Iterable, Sequence

logger = get_logger(__name__)

#: How many checks one owner may run in an hour, across replicas.
CHECKS_PER_HOUR = 20
#: Models one save verifies side by side at first; each is three checks of two requests.
VERIFY_CONCURRENCY = 4
#: Models one save verifies side by side once the provider has accepted as many requests as
#: ``VERIFY_CONCURRENCY`` and rate limited none.
MOST_MODELS_AT_ONCE = 8
#: Models one save verifies side by side once the provider has rate limited ``VERIFY_CONCURRENCY``.
_FEWEST_MODELS_AT_ONCE = 2
#: Rate limits this soon after the save put its extra models back answer what those had asked.
#: Below the shortest wait before a repeat, so a repeat refused again does count.
_PUT_BACK_SETTLES_S = 1.5
#: Checks repeated because the save asked too much at once must end this long after it began,
#: well inside the save's own ``SAVE_TIMEOUT_S``.
_REPEAT_BY_S = 180.0
#: The period over which providers most often count requests.
_RATE_LIMIT_PERIOD_S = 60.0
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
_TOOL_NAME = "cloud_agent_check"
_TOOL_DESCRIPTION = "Report the check value back to the platform."
_TOOL_PARAMETERS = {
    "type": "object",
    "properties": {"value": {"type": "string", "description": "The value to report."}},
    "required": ["value"],
    "additionalProperties": False,
}

#: What each outcome of a check tells its reader. None repeats anything the upstream said.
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
    "tools_need_responses": (
        "The provider does not take tools for this model on Chat Completions while it "
        "reasons. Agents that use the Responses API, such as Codex, can work with it."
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
#: A longer refusal is not read for its reason.
_MAX_REFUSAL_BYTES = 64 * 1024
#: Failures that say only that a check could not finish this time. A re-check keeps the
#: outcome an API had before (``model_connection_save.rechecked_entry``).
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
#: Failures of the connection itself: an agent would meet them on every request, so a
#: re-check stores one over whatever an earlier check found.
_CONNECTION_FAILURES = frozenset({"blocked_address", "tls", "redirected", "auth"})
_FAILED = INCONCLUSIVE_FAILURES | _CONNECTION_FAILURES


@dataclass(frozen=True)
class CheckResult:
    """What a check of one API found."""

    protocol: str
    category: str
    http_status: int | None = None

    @property
    def status(self) -> str:
        """``supported``, ``unsupported`` or ``failed``."""
        if self.category == "supported":
            return SUPPORTED
        return FAILED if self.category in _FAILED else UNSUPPORTED


async def _system_resolve(host: str, port: int) -> list[str]:
    infos = await asyncio.wait_for(look_up(dial_host(host), port), _CONNECT_TIMEOUT_S)
    return [str(info[4][0]).split("%", 1)[0] for info in infos]


async def guard_base_url(
    base_url: str,
    *,
    resolve: Callable[[str, int], Awaitable[Iterable[str]]] | None = None,
) -> None:
    """Refuse a Base URL whose host a sandbox could not, or must not, reach.

    Every resolved address must pass the MCP connection policy and, for IPv4, the
    sandbox's protected ranges. The dial that follows in this task is pinned to the
    checked IPv4 addresses only.
    """
    policy = protected_policy()
    try:
        endpoint = validate_endpoint(base_url, policy)
    except EndpointRejected as exc:
        # A host that is no valid name is a mistyped address, not a refused one.
        category = "unreachable" if exc.kind == "unreachable" else "blocked_address"
        raise CheckStop(category) from None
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
    # Pins the dial.
    check_addresses(endpoint.host, ipv4, policy)


def _client(
    transport: httpx.AsyncBaseTransport | None, *, secret: bool = True
) -> httpx.AsyncClient:
    return httpx.AsyncClient(
        transport=transport or pinned_transport(verify=shared_tls_context()),
        follow_redirects=False,
        trust_env=False,
        timeout=httpx.Timeout(_READ_TIMEOUT_S, connect=_CONNECT_TIMEOUT_S),
        headers=IDENTITY_ENCODING_HEADERS,
        # The sign-in provider gets the deployment's secret, as in a turn. Only the
        # kept-model read's second listing leaves it out, to see what the key reaches alone.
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

    It starts with a few and verifies more once the provider takes them, which it says when
    its answers begin, long before they end. The first rate limit after that puts the newest
    models back in the queue and leaves the oldest ``VERIFY_CONCURRENCY`` running, so a provider
    that serves only those costs the save next to nothing. Any other rate limit slows every check
    for the rest of the save, so the others do not each run into it.
    """

    def __init__(self, *, careful: bool = False) -> None:
        """``careful`` starts as a save the provider has already rate limited."""
        self.models_at_once = _FEWEST_MODELS_AT_ONCE if careful else VERIFY_CONCURRENCY
        #: The models being verified, oldest first.
        self._running: list[asyncio.Task[Any]] = []
        self._put_back: set[asyncio.Task[Any]] = set()
        self._put_back_at: float | None = None
        self._accepted = 0
        #: When the provider last began an answer, on ``_now``'s clock.
        self.accepted_at = 0.0
        self._limited = careful
        #: Whether the save went past ``VERIFY_CONCURRENCY``.
        self.widened = False
        self._turn = asyncio.Condition()
        #: When the save may send again, on ``_now``'s clock; past is now.
        self._hold_until = 0.0
        self._hold_left = _SAVE_RATE_LIMIT_WAIT_S

    async def verify(
        self, model: Callable[[], Coroutine[Any, Any, dict[str, Any]]]
    ) -> dict[str, Any]:
        """Run ``model`` in one of the save's places, from the start again if it is put back."""
        task = asyncio.current_task()
        if task is None:
            raise RuntimeError("a save runs inside a task")
        others = task.cancelling()
        while True:
            async with self._turn:
                await self._turn.wait_for(lambda: len(self._running) < self.models_at_once)
                self._running.append(task)
            try:
                return await model()
            except asyncio.CancelledError:
                # Someone else's cancellation, alone or as well, ends the model.
                if task not in self._put_back or task.uncancel() > others:
                    raise
            finally:
                self._put_back.discard(task)
                self._running.remove(task)
                async with self._turn:
                    self._turn.notify_all()

    def puts_back(self) -> bool:
        """Whether the model of the current task is being put back in the queue."""
        return asyncio.current_task() in self._put_back

    async def ready(self) -> None:
        """Wait out a hold another check's rate limit started, with a random part of its own."""
        delay = self._hold_until - _now()
        if delay > _CLOCK_SLACK_S:
            await _pause(delay + _RATE_LIMIT_JITTER_S * secrets.randbelow(1001) / 1000)

    async def accepted(self) -> None:
        """Note a request the provider began to answer; enough of them let more models start."""
        self._accepted += 1
        self.accepted_at = _now()
        if self._limited or self._accepted != VERIFY_CONCURRENCY:
            return
        async with self._turn:
            # Waiting for the lock may have let a rate limit in.
            if not self._limited:
                self.models_at_once = MOST_MODELS_AT_ONCE
                self.widened = True
                self._turn.notify_all()

    def rate_limited(self, wait: float | None) -> bool:
        """Note a 429; with ``wait``, hold every request that long. ``False`` if it cannot."""
        now = _now()
        if self.models_at_once > VERIFY_CONCURRENCY:
            self.models_at_once = VERIFY_CONCURRENCY
            self._put_back_at = now
            for task in self._running[VERIFY_CONCURRENCY:]:
                self._put_back.add(task)
                task.cancel()
        elif self._put_back_at is None or now - self._put_back_at >= _PUT_BACK_SETTLES_S:
            self.models_at_once = _FEWEST_MODELS_AT_ONCE
        self._limited = True
        if wait is None:
            return False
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
        if isinstance(delta.get("reasoning_content"), str):
            turn.reasoning += delta["reasoning_content"]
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


def _encoded(body: dict[str, Any]) -> bytes:
    """``body`` as JSON. A second request holds items of the first answer, whatever they hold."""
    try:
        # Escaped, so that half of a surrogate pair goes back as it came.
        return json.dumps(body, allow_nan=False).encode("ascii")
    except (ValueError, RecursionError):
        raise CheckStop("invalid_response", http_status=200) from None


async def _refusal(response: httpx.Response) -> CheckStop | None:
    """Why ``response`` is no answer, if it is none; the text of a refusal is never kept."""
    category = _status_category(response.status_code)
    if category is None:
        return None
    said = await _reason(response) if category == "request_rejected" else b""
    if refusals.tools_need_responses(said):
        category = "tools_need_responses"
    return CheckStop(
        category,
        http_status=response.status_code,
        retry_after=_retry_after(response) if category == "rate_limited" else None,
        wants_reasoning=refusals.wants_reasoning(said),
    )


async def _reason(response: httpx.Response) -> bytes:
    """The body of a refusal, empty when it is too long or cannot be read."""
    said = b""
    with contextlib.suppress(CheckStop, httpx.HTTPError, OSError):
        async for chunk in answer_bytes(response):
            said += chunk
            if len(said) > _MAX_REFUSAL_BYTES:
                return b""
    return said


async def _stream(
    client: httpx.AsyncClient,
    url: str,
    api_key: str,
    body: dict[str, Any],
    dialect: _Dialect,
    *,
    observe: Callable[[bytes], None] | None = None,
    accepted: Callable[[], Awaitable[None]] | None = None,
) -> StreamedTurn:
    """One streamed answer, refused unless it ended successfully.

    ``accepted`` is told once the provider begins one, before any of it is read.
    """
    turn = dialect.new_turn()
    headers = {
        **dialect.headers(api_key),
        "accept": "text/event-stream",
        "content-type": "application/json",
    }
    content = _encoded(body)
    try:
        async with client.stream("POST", url, content=content, headers=headers) as response:
            if (refusal := await _refusal(response)) is not None:
                raise refusal
            if accepted is not None:
                await accepted()
            require_event_stream(response)
            chunks = answer_bytes(response, observe=observe)
            try:
                async for payload in sse_events(response, chunks):
                    turn.events += 1
                    if payload is not None:
                        dialect.event(turn, payload)
            except (CheckStop, UnicodeDecodeError):
                if observe is not None:
                    # What the answer used may be named after what it is refused for.
                    await read_out(chunks)
                raise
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
    budget: _WaitBudget,
    pace: _Pace,
) -> StreamedTurn:
    """``_stream``, asked again after a rate limit the check can still wait out."""
    attempt = 0
    while True:
        await pace.ready()
        try:
            return await _stream(client, url, api_key, body, dialect, accepted=pace.accepted)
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
    """The one call to the offered tool, with a real id and the value asked for."""
    calls = list(turn.calls.values())
    if len(calls) != 1 or calls[0].name != _TOOL_NAME:
        raise CheckStop("no_tool_call")
    call = calls[0]
    if not call.call_id:
        raise CheckStop("missing_call_id")
    try:
        arguments = json.loads(call.arguments or "null")
    except (ValueError, RecursionError):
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
        # The Chat clients ask for usage, so a provider refusing that is found here.
        usage = {"include_usage": True}
        first: dict[str, Any] = {
            "model": model,
            "stream": True,
            "stream_options": usage,
            "messages": [{"role": "user", "content": ask}],
            "tools": [tool],
        }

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
        # Every output item goes back: a reasoning model refuses a tool result whose
        # reasoning context is gone.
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
    *,
    base_url: str,
    api_key: str,
    protocol: str,
    model: str,
    transport: httpx.AsyncBaseTransport | None,
    pace: _Pace,
) -> None:
    """The round trip; a ``CheckStop`` says where it failed."""
    nonce = f"check-{secrets.token_hex(4)}"
    first, second = _requests(protocol, model, nonce)
    dialect = _DIALECTS[protocol]
    url = dialect.url(base_url)
    budget = _WaitBudget()
    async with _client(transport) as client:
        turn = await _stream_retrying(
            client, url, api_key, first, dialect, budget=budget, pace=pace
        )
        body = second(turn, _the_call(turn, nonce))
        try:
            final = await _stream_retrying(
                client, url, api_key, body, dialect, budget=budget, pace=pace
            )
        except CheckStop as stop:
            if not (stop.wants_reasoning and turn.reasoning):
                raise
            # Other providers refuse the field. The translator knows such a refusal by the same
            # words, so a model that passes here works there.
            body["messages"][1]["reasoning_content"] = turn.reasoning
            final = await _stream_retrying(
                client, url, api_key, body, dialect, budget=budget, pace=pace
            )
    # An answer that asks for another tool has not answered yet.
    if final.calls or nonce not in final.text:
        raise CheckStop("no_final_answer")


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

    Nothing the upstream sent is raised or logged, only a :class:`CheckStop`
    category. ``observe`` is shown the bytes of a served answer as they arrive. The
    caller bounds the time.
    """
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
    resolve: Callable[[str, int], Awaitable[Iterable[str]]] | None = None,
    transport: httpx.AsyncBaseTransport | None = None,
    pace: _Pace | None = None,
) -> CheckResult:
    """Run one check and say what it found; never raises for an upstream's behaviour."""
    if protocol not in PROTOCOLS or not MODEL_ID.fullmatch(model):
        raise ValueError("unknown protocol or model id")
    try:
        async with asyncio.timeout(_CHECK_TIMEOUT_S):
            await guard_base_url(base_url, resolve=resolve)
            await _run(
                base_url=base_url,
                api_key=api_key,
                protocol=protocol,
                model=model,
                transport=transport,
                pace=pace or _Pace(),
            )
    except CheckStop as stop:
        return CheckResult(protocol, stop.category, stop.http_status)
    except TimeoutError:
        return CheckResult(protocol, "unreachable")
    return CheckResult(protocol, "supported")


async def verify_model(
    *,
    base_url: str,
    api_key: str,
    model: str,
    pace: _Pace | None = None,
    protocols: Sequence[str] = PROTOCOLS,
) -> dict[str, Any]:
    """Which of ``protocols`` ``model`` streams a tool round trip on, as stored per model."""
    pace = pace or _Pace()
    results = await asyncio.gather(
        *(
            check_connection(
                base_url=base_url,
                api_key=api_key,
                protocol=protocol,
                model=model,
                pace=pace,
            )
            for protocol in protocols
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


#: How far a save is with one model. ``checked`` says that its check ended, not what it found.
CheckState = Literal["waiting", "checking", "checked"]

#: Takes a save's progress as the owner's browser may see it: each model with its ``CheckState``.
ReportProgress = Callable[[dict[str, Any]], None]

#: Takes a model and the facts found for it, each time its checks end.
FoundModel = Callable[[str, dict[str, Any]], None]


async def verify_models(
    *,
    base_url: str,
    api_key: str,
    models: list[str],
    report: ReportProgress | None = None,
    found: FoundModel | None = None,
) -> dict[str, dict[str, Any]]:
    """``verify_model`` for each of ``models``, all sharing one ``_Pace``.

    A save that went faster than ``VERIFY_CONCURRENCY`` may have used up what the provider allows
    in a minute. Its rate-limited checks are asked again, a few at a time, first at once and then
    after that minute, while time is left.

    ``report`` is given every model's state at the start and at each change, never what a
    check found. A model with a check to repeat is not ``checked`` yet, so none goes back.
    ``found`` is given what a model's checks found as they end, and again after a repeat.
    """
    repeat_by = _now() + _REPEAT_BY_S
    pace = _Pace()
    states: dict[str, CheckState] = dict.fromkeys(models, "waiting")

    def tell() -> None:
        if report is not None:
            report(
                {"models": [{"model": model, "state": state} for model, state in states.items()]}
            )

    def mark(model: str, state: CheckState) -> None:
        states[model] = state
        tell()

    async def one(model: str) -> dict[str, Any]:
        async def check() -> dict[str, Any]:
            mark(model, "checking")
            try:
                facts = await verify_model(
                    base_url=base_url, api_key=api_key, model=model, pace=pace
                )
            except asyncio.CancelledError:
                if pace.puts_back():
                    mark(model, "waiting")
                raise
            again = pace.widened and bool(_rate_limited_apis({model: facts}))
            mark(model, "waiting" if again else "checked")
            if found is not None:
                found(model, facts)
            return facts

        return await pace.verify(check)

    tell()

    results = dict(zip(models, await asyncio.gather(*(one(m) for m in models)), strict=True))
    if pace.widened:
        with contextlib.suppress(TimeoutError):
            async with asyncio.timeout(max(0.0, repeat_by - _now())):
                await _repeat_rate_limited(
                    results, base_url=base_url, api_key=api_key, mark=mark, found=found
                )
                if _rate_limited_apis(results):
                    await _pause(pace.accepted_at + _RATE_LIMIT_PERIOD_S - _now())
                    await _repeat_rate_limited(
                        results, base_url=base_url, api_key=api_key, mark=mark, found=found
                    )
        # What is still rate limited is not asked again.
        for model in [model for model, state in states.items() if state != "checked"]:
            mark(model, "checked")
    return results


def _rate_limited_apis(results: dict[str, dict[str, Any]]) -> dict[str, list[str]]:
    """The APIs of each model in ``results`` that were rate limited, where there are any."""
    limited = {
        model: [
            name for name, api in facts["protocols"].items() if api["category"] == "rate_limited"
        ]
        for model, facts in results.items()
    }
    return {model: protocols for model, protocols in limited.items() if protocols}


async def _repeat_rate_limited(
    results: dict[str, dict[str, Any]],
    *,
    base_url: str,
    api_key: str,
    mark: Callable[[str, CheckState], None],
    found: FoundModel | None = None,
) -> None:
    """Check each rate-limited API in ``results`` again, and store what it finds there."""
    pace = _Pace(careful=True)

    async def again(model: str, protocols: list[str]) -> None:
        async def check() -> dict[str, Any]:
            mark(model, "checking")
            return await verify_model(
                base_url=base_url, api_key=api_key, model=model, pace=pace, protocols=protocols
            )

        fresh = await pace.verify(check)
        results[model]["protocols"].update(fresh["protocols"])
        mark(model, "waiting" if _rate_limited_apis({model: results[model]}) else "checked")
        if found is not None:
            found(model, results[model])

    await asyncio.gather(*(again(m, names) for m, names in _rate_limited_apis(results).items()))


async def bounded_get(
    *,
    client_transport: httpx.AsyncBaseTransport | None,
    url: str,
    headers: dict[str, str],
    secret: bool = True,
) -> bytes:
    """One authenticated GET, read only up to the model-list bound."""
    chunks: list[bytes] = []
    total = 0
    async with _client(client_transport, secret=secret) as client:
        try:
            async with client.stream("GET", url, headers=headers) as response:
                category = _status_category(response.status_code)
                if category is not None:
                    raise CheckStop(
                        category,
                        http_status=response.status_code,
                        retry_after=_retry_after(response),
                    )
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


async def patient_get(
    *, client_transport: httpx.AsyncBaseTransport | None, url: str, headers: dict[str, str]
) -> bytes:
    """``bounded_get``, asked again after a rate limit as a check's requests are."""
    budget = _WaitBudget()
    attempt = 0
    while True:
        try:
            return await bounded_get(client_transport=client_transport, url=url, headers=headers)
        except CheckStop as stop:
            wait = _rate_limit_wait(stop, attempt)
            if wait is None or wait > budget.seconds:
                raise
            budget.seconds -= wait
            await _pause(wait)
        attempt += 1


def listing_requests(base_url: str, api_key: str) -> list[tuple[str, dict[str, str]]]:
    """Where to list models, and how to authenticate: the OpenAI way, then Anthropic's."""
    return [
        (base_url + "/models", _bearer(api_key)),
        (models_url(base_url), anthropic_headers(api_key)),
    ]


#: A first listing that fails this way may be the wrong API's: the next is tried.
_TRY_NEXT_LISTING = frozenset({"endpoint_missing", "auth", "invalid_response"})


@dataclass(frozen=True)
class ListedModel:
    """One model a provider's listing names."""

    id: str
    pricing: dict[str, Any] | None = None
    context_length: int | None = None


async def discover_listing(
    *,
    base_url: str,
    api_key: str,
    resolve: Callable[[str, int], Awaitable[Iterable[str]]] | None = None,
    transport: httpx.AsyncBaseTransport | None = None,
    secret: bool = True,
) -> list[ListedModel]:
    """What the provider lists for this key, in its order. Raises ``CheckStop``."""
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
    """The model ids the provider lists, for the owner to pick from. Raises ``CheckStop``."""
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
                entry_context_length(entry),
            )
    return list(entries.values())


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
    "patient_get",
    "streamed_answer",
    "verify_model",
    "verify_models",
]

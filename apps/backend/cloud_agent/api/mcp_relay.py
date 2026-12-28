"""The MCP relay: this service's own, and the only door to its tools.

A chat's process holds an MCP credential that names its residency, not a turn, and parses only
as itself: a leaked one buys no inference, event log, patch or terminal state. The fence
resolves it on every call to the turn that residency is running. An ``ajt`` worker token is
refused whatever its scope. The upstream's URL and credential never leave this process, and
whose tools are spent is read from the fence, never from the caller, which runs untrusted
repository content.
"""

from __future__ import annotations

import asyncio
import json
from functools import partial
from typing import TYPE_CHECKING, Any, Protocol, cast

from fastapi import APIRouter, Depends, Header, HTTPException, Request, Response
from fastapi.responses import JSONResponse

from cloud_agent.api._mcp_relay_callers import (
    authorize_fence,
    host_catalogue,
    read_again,
    recheck_authorized,
    recheck_fence,
    refresh_catalogue_entry,
    require_relay_store,
    residency_fence,
    resolve_live_binding,
    secret_in_force,
    with_renewed_token,
)
from cloud_agent.api._model_relay_limits import (
    BODY_DEADLINE_S,
    RETRY_AFTER_S,
    RelayBusy,
    RelayLimits,
)
from cloud_agent.api._progress_answer import accepts_event_stream
from cloud_agent.api._relay_response import HeldAnswer, RelayedAnswer
from cloud_agent.api.deps import app_http_client, get_storage
from cloud_agent.domain.agent_memory import MemoryTask
from cloud_agent.logging_utils import get_logger
from cloud_agent.mcp import protocol, sandbox_pictures, sandbox_tools
from cloud_agent.mcp.authorization import decide
from cloud_agent.mcp.host import ConnectionChanged, HostError, SessionKey, ran_without_result
from cloud_agent.mcp.jsonrpc import (
    INTERNAL_ERROR,
    INVALID_PARAMS,
    INVALID_REQUEST,
    MAX_MESSAGE_BYTES,
    PARSE_ERROR,
)
from cloud_agent.mcp.models import CapabilityKind
from cloud_agent.mcp.relay_surface import (
    error_reply,
    initialize_result,
    prompt_entry,
    resource_entry,
    result_reply,
    tool_entry,
)
from cloud_agent.mcp.resources import (
    ResourceResolutionError,
    resource_capability,
    scope_resource_result,
    split_resource_uri,
)
from cloud_agent.mcp.runtime import get_host as _host
from cloud_agent.memory import memory_tool
from cloud_agent.providers import web_search
from cloud_agent_shared.json_values import count_values
from cloud_agent_shared.storable_text import encodable_json

if TYPE_CHECKING:
    from collections.abc import AsyncIterator, Awaitable, Callable

    from cloud_agent.api._mcp_relay_callers import Authorized
    from cloud_agent.api._model_relay_limits import RelaySlot
    from cloud_agent.ports import (
        AgentMemoryRepository,
        CredentialQueries,
        McpConnectionRepository,
        WebSearchRepository,
    )


logger = get_logger(__name__)


class McpRelayStorage(Protocol):
    """The capabilities the relay reaches the store for."""

    agent_memory: AgentMemoryRepository
    credential_queries: CredentialQueries
    mcp: McpConnectionRepository
    web_search: WebSearchRepository


router = APIRouter(prefix="/v1/agent/mcp")


_HOST_KEEPALIVE_S = 15.0

_SSE_HEADERS = {
    "Content-Type": "text/event-stream; charset=utf-8",
    "Cache-Control": "no-cache, no-transform",
    "X-Accel-Buffering": "no",
}

#: Enforced on the declared length, and again while bytes arrive.
MAX_RELAY_BODY_BYTES = MAX_MESSAGE_BYTES

#: Checked before a body is decoded. 4 MiB of ordinary JSON, such as a list of tools, hold up to
#: 144,000.
MAX_RELAY_BODY_VALUES = 250_000

#: The most memory one value takes once decoded: a dictionary of one key.
_VALUE_BYTES = 200

#: The most messages one JSON-RPC batch may carry.
MAX_RELAY_BATCH_MESSAGES = 32

#: Once the answers to a batch hold more, the rest of it is not run: as much as one tool's
#: largest result.
MAX_BATCH_ANSWER_BYTES = MAX_MESSAGE_BYTES

#: A larger answer counts in :data:`_LIMITS` until it has been read. A smaller one is always sent.
_COUNTED_ANSWER_BYTES = 64 * 1024

#: The requests answered with everything the connected servers offer.
_LISTS = (
    protocol.TOOLS_LIST,
    protocol.RESOURCES_LIST,
    protocol.RESOURCES_TEMPLATES_LIST,
    protocol.PROMPTS_LIST,
)

#: What this process holds at once. A slow tool keeps its place for up to 24 minutes, so one person's
#: chats together have a quarter of the places. A request counts, with its body and what that takes once
#: decoded, until its answer has been read, however long its tool runs. A large answer to a call
#: counts with it. One residency may have 64: a dozen subagents calling several tools each at once.
#: Its 64 MiB is fifteen bodies or answers of the largest size, or one body with the most values.
_LIMITS = RelayLimits(
    name="MCP",
    per_residency=64,
    per_person=250,
    total=1000,
    residency_body_bytes=16 * MAX_RELAY_BODY_BYTES,
    body_bytes=128 * MAX_RELAY_BODY_BYTES,
)


class _BodyRefused(Exception):
    """A request this relay will not read or run, carrying the reply that says so."""

    def __init__(self, status_code: int, message: str, *, retry_after: int | None = None) -> None:
        """Build the JSON-RPC refusal, with the null id an unread request gets."""
        super().__init__(message)
        self.response = JSONResponse(
            error_reply(None, message, INVALID_REQUEST),
            status_code=status_code,
            headers=None if retry_after is None else {"Retry-After": str(retry_after)},
        )


def _busy(busy: RelayBusy) -> _BodyRefused:
    """A request past :data:`_LIMITS`: refused at once, with when to try again."""
    return _BodyRefused(429, f"{busy.message} Try again shortly.", retry_after=RETRY_AFTER_S)


def _require_body_size(size: int) -> None:
    """Refuse a body whose declared or received size is over :data:`MAX_RELAY_BODY_BYTES`."""
    if size > MAX_RELAY_BODY_BYTES:
        raise _BodyRefused(413, f"An MCP request body is limited to {MAX_RELAY_BODY_BYTES} bytes.")


async def _read_body(request: Request, slot: RelaySlot) -> bytes:
    """Read a POST body under :data:`MAX_RELAY_BODY_BYTES`, counted in ``slot``, or refuse it.

    Bounded again as the bytes stream in, because ``Content-Length`` is only the sender's claim.
    """
    declared = request.headers.get("content-length", "")
    if declared.isdigit():
        _require_body_size(int(declared))
    chunks: list[bytes] = []
    size = 0
    try:
        async with asyncio.timeout(BODY_DEADLINE_S):
            async for chunk in request.stream():
                size += len(chunk)
                _require_body_size(size)
                slot.hold(size)
                chunks.append(chunk)
    except RelayBusy as busy:
        raise _busy(busy) from None
    except TimeoutError:
        raise _BodyRefused(408, "The MCP request body did not arrive in time.") from None
    return b"".join(chunks)


def _decoded(body: bytes, slot: RelaySlot) -> Any:
    """The JSON of ``body``, whose values are counted in ``slot`` too, or a refusal."""
    text = body.decode("utf-8-sig")
    values = count_values(text)
    if values > MAX_RELAY_BODY_VALUES:
        raise _BodyRefused(
            413, f"An MCP request body is limited to {MAX_RELAY_BODY_VALUES:,} JSON values."
        )
    # One character past ASCII, escaped or not, can make each character of its string take four bytes.
    width = 1 if text.isascii() and "\\u" not in text else 4
    try:
        slot.hold(len(text) * width + values * _VALUE_BYTES)
    except RelayBusy as busy:
        raise _busy(busy) from None
    return json.loads(text)


def _bounded_batch(document: Any) -> Any:
    """Return a parsed document, refusing a batch over :data:`MAX_RELAY_BATCH_MESSAGES`."""
    if isinstance(document, list) and len(document) > MAX_RELAY_BATCH_MESSAGES:
        raise _BodyRefused(
            400, f"A JSON-RPC batch is limited to {MAX_RELAY_BATCH_MESSAGES} messages."
        )
    return document


def _binding_error(request_id: Any, exc: HTTPException) -> dict[str, Any]:
    """Return a selected-connection failure without taking down the merged endpoint."""
    detail = exc.detail
    if isinstance(detail, dict) and isinstance(detail.get("error"), dict):
        detail = detail["error"].get("message")
    return error_reply(request_id, str(detail or "This MCP connection is unavailable."))


# One URL presents every connection this job is bound to as a single MCP server, with tool names
# namespaced by binding alias: a runtime whose MCP allowlist it cannot extend at run time needs
# one name before the job starts.


async def _host_session(authorized: Authorized, store: McpRelayStorage) -> Any:
    """Open or reuse the host session for one connection, fenced to this attempt.

    The owner lease generation is part of the session key, so a takeover gets a new session
    rather than the old owner's upstream state.
    """
    key = SessionKey(
        connection_id=str(authorized.connection_id),
        member=f"{authorized.job_id}:{authorized.attempt_id or 0}",
        owner_lease_generation=authorized.lease_generation,
    )
    return await _host().open(
        authorized.connection,
        secret=authorized.secret,
        key=key,
        still_in_force=partial(recheck_authorized, authorized, store),
    )


async def _send_upstream[T](
    authorized: Authorized,
    send: Callable[[Any], Awaitable[T]],
    *,
    identity: dict[str, Any],
    store: McpRelayStorage,
) -> T:
    """Send one authorized request to its server, and once more if it refused an aged token.

    A second try is safe for a tool call: with a 401 the server refused the request before running
    it. Every other failure may follow a call that ran, so it is reported.
    """

    async def sent(caller: Authorized) -> T:
        try:
            session = await _host_session(caller, store)
            await recheck_authorized(caller, store)
        except ConnectionChanged:
            session = None
        if session is None or not session.reusable:
            # Another call's failure or a change of the connection ended it since, and nothing of
            # this one has been sent. The address and the secret may be old by now.
            caller = await read_again(caller, identity, store)
            session = await _host_session(caller, store)
            await recheck_authorized(caller, store)
        return await send(session)

    try:
        return await sent(authorized)
    except HostError as exc:
        renewed = await with_renewed_token(authorized, exc, identity, store)
        if renewed is None:
            raise
    return await sent(renewed)


async def _host_post(
    *,
    identity: dict[str, Any],
    store: McpRelayStorage,
    request: Request,
    slot: RelaySlot,
) -> Any:
    """Dispatch one JSON-RPC message addressed to the merged surface.

    An answer that is streamed gives ``slot`` back when it ends; any other leaves it to the caller.
    """
    try:
        body = await _read_body(request, slot)
        try:
            document = _bounded_batch(_decoded(body or b"{}", slot))
        except (ValueError, RecursionError) as exc:
            return JSONResponse(
                error_reply(None, f"invalid JSON: {exc}", PARSE_ERROR), status_code=400
            )
    except _BodyRefused as exc:
        return exc.response

    # The native HTTP stack can give up on a silent request before a slow tool answers, so
    # stream a response at once and keep its socket alive.
    if (
        isinstance(document, dict)
        and "id" in document
        and document.get("method")
        in {protocol.TOOLS_CALL, protocol.RESOURCES_READ, protocol.PROMPTS_GET}
        and accepts_event_stream(request)
    ):

        async def answered() -> None:
            slot.release()

        return RelayedAnswer(
            _host_call_stream(
                document=document,
                identity=identity,
                store=store,
                request=request,
                slot=slot,
            ),
            status_code=200,
            headers=_SSE_HEADERS,
            on_end=answered,
        )
    messages = document if isinstance(document, list) else [document]
    if any(isinstance(message, dict) and message.get("method") in _LISTS for message in messages):
        # One at a time: a list can be many times larger than the request for it.
        await slot.take_turn()
    return await _host_document(
        document=document,
        identity=identity,
        store=store,
        request=request,
        slot=slot,
    )


async def _host_call_stream(
    *,
    document: dict[str, Any],
    identity: dict[str, Any],
    store: McpRelayStorage,
    request: Request,
    slot: RelaySlot,
) -> AsyncIterator[bytes]:
    """Keep one request alive without dispatching it again or retaining it after disconnect."""
    task = asyncio.create_task(
        _host_document(
            document=document,
            identity=identity,
            store=store,
            request=request,
            slot=slot,
        )
    )
    try:
        yield b": MCP call in progress\n\n"
        while True:
            done, _ = await asyncio.wait({task}, timeout=_HOST_KEEPALIVE_S)
            if done:
                try:
                    response = task.result()
                    body = response.body
                except HTTPException as exc:
                    body = json.dumps(_binding_error(document["id"], exc)).encode()
                except Exception:
                    logger.exception("agent_mcp_stream_call_failed")
                    body = json.dumps(
                        error_reply(
                            document["id"],
                            "MCP relay could not confirm this call's result. Check external state before retrying a write.",
                            INTERNAL_ERROR,
                        )
                    ).encode()
                yield b"event: message\ndata: " + body + b"\n\n"
                return
            yield b": MCP call in progress\n\n"
    finally:
        if not task.done():
            task.cancel()
        # A cancelled call must finish releasing what it holds before this request disappears.
        await asyncio.gather(task, return_exceptions=True)


async def _host_document(
    *,
    document: Any,
    identity: dict[str, Any],
    store: McpRelayStorage,
    request: Request,
    slot: RelaySlot,
) -> Response:
    """Handle the already-bounded document for either JSON or SSE replies."""
    # Written out one by one: decoded, a result can take many times the size of its text.
    answers: list[bytes] = []
    for payload in document if isinstance(document, list) else [document]:
        full = sum(map(len, answers)) > MAX_BATCH_ANSWER_BYTES
        if full and isinstance(payload, dict) and "id" in payload:
            reply: dict[str, Any] | None = error_reply(
                payload["id"],
                "The answers to this batch are already as large as they may be. "
                "Send this message in another request.",
                INVALID_REQUEST,
            )
        else:
            reply = await _host_reply(payload, identity=identity, store=store, request=request)
        if reply is not None:
            answers.append(_counted_answer(reply, payload, slot))
    if not answers:
        # Notifications alone.
        return Response(status_code=202)
    body = b"[" + b",".join(answers) + b"]" if isinstance(document, list) else answers[0]
    return Response(body, media_type="application/json")


def _counted_answer(reply: dict[str, Any], payload: Any, slot: RelaySlot) -> bytes:
    """``reply`` as it is sent, or why it is left out when the residency holds as much as it may."""
    answer = bytes(JSONResponse(reply).body)
    # A list is not counted: a residency has one of them at a time.
    if len(answer) <= _COUNTED_ANSWER_BYTES or payload.get("method") in _LISTS:
        return answer
    try:
        slot.hold_more(len(answer))
    except RelayBusy:
        return bytes(JSONResponse(_without_result(reply, str(payload.get("method")))).body)
    return answer


def _without_result(reply: dict[str, Any], method: str) -> dict[str, Any]:
    """The reply that stands for one too large to keep beside the others not read yet."""
    reason = "the relay already holds as many unread answers as it may"
    result = reply.get("result")
    if method != protocol.TOOLS_CALL or not isinstance(result, dict):
        return error_reply(
            reply["id"], f"This answer is left out: {reason}. Try again shortly.", INTERNAL_ERROR
        )
    # A tool of the platform's own says nothing of an error when there was none.
    told = ran_without_result(reason, is_error=bool(result.get("isError"))).as_dict()
    return result_reply(reply["id"], told, stateless="resultType" in result)


async def _host_reply(
    payload: Any,
    *,
    identity: dict[str, Any],
    store: McpRelayStorage,
    request: Request,
) -> dict[str, Any] | None:
    """Answer one message; a notification has no answer."""
    if not isinstance(payload, dict):
        return error_reply(None, "every message must be an object", INVALID_REQUEST)
    # Reading the body or an earlier call in this batch may have outlived either fence.
    identity = await recheck_fence(identity, store)
    if "id" not in payload:
        return None
    request_id = payload["id"]
    params = payload.get("params")
    stateless = isinstance(params, dict) and isinstance(params.get("_meta"), dict)
    method = str(payload.get("method") or "")
    if method == protocol.INITIALIZE:
        return result_reply(request_id, await initialize_result(payload, identity), stateless=False)
    if method == protocol.PING:
        return result_reply(request_id, {}, stateless=stateless)
    if method == protocol.TOOLS_CALL:
        return await _host_call(
            payload,
            request_id=request_id,
            identity=identity,
            store=store,
            stateless=stateless,
            request=request,
        )
    if method in _LISTS:
        return await _host_listing(
            method, request_id=request_id, identity=identity, store=store, stateless=stateless
        )
    if method in (protocol.RESOURCES_READ, protocol.PROMPTS_GET):
        return await _host_fetch(
            payload,
            method=method,
            request_id=request_id,
            identity=identity,
            store=store,
            stateless=stateless,
        )
    if method == sandbox_tools.METHOD:  # the sandbox's gateway, reporting a program's tools
        return await sandbox_tools.reply(payload, identity, store)
    if method == sandbox_pictures.METHOD:  # the same, before it hands on a program's picture
        return await sandbox_pictures.reply(payload, identity, _host())
    return error_reply(request_id, f"this surface does not implement {method!r}")


async def _host_listing(
    method: str,
    *,
    request_id: Any,
    identity: dict[str, Any],
    store: McpRelayStorage,
    stateless: bool,
) -> dict[str, Any]:
    """Answer one of the catalogue reads; only what the binding enabled is listed."""
    if method == protocol.TOOLS_LIST:
        catalogue = await host_catalogue(identity, store)
        tools = [
            tool_entry(name, authorized.alias, capability)
            for name, (authorized, capability) in catalogue.items()
        ]
        if web_search.configured():
            tools.append(web_search.tool_definition())
        # Memory is offered to every task; a scope turned off refuses writes itself.
        tools.extend(memory_tool.TOOL_DEFINITIONS)
        tools.sort(key=lambda tool: str(tool["name"]))
        return result_reply(request_id, {"tools": tools}, stateless=stateless)
    if method == protocol.RESOURCES_LIST:
        catalogue = await host_catalogue(identity, store, CapabilityKind.RESOURCE)
        return result_reply(
            request_id,
            {
                "resources": [
                    resource_entry(capability, uri) for uri, (_, capability) in catalogue.items()
                ]
            },
            stateless=stateless,
        )
    if method == protocol.RESOURCES_TEMPLATES_LIST:
        catalogue = await host_catalogue(identity, store, CapabilityKind.RESOURCE_TEMPLATE)
        return result_reply(
            request_id,
            {
                "resourceTemplates": [
                    resource_entry(capability, uri) for uri, (_, capability) in catalogue.items()
                ]
            },
            stateless=stateless,
        )
    catalogue = await host_catalogue(identity, store, CapabilityKind.PROMPT)
    return result_reply(
        request_id,
        {
            "prompts": [
                prompt_entry(presented, capability)
                for presented, (_, capability) in sorted(catalogue.items())
            ]
        },
        stateless=stateless,
    )


def _refusal(
    authorized: Authorized, capability: Any, kind: CapabilityKind, request_id: Any
) -> dict[str, Any] | None:
    """The reply to a call its owner's selection refuses, or ``None`` when it may be dispatched."""
    decision = decide(
        connection=authorized.connection,
        binding=authorized.binding,
        capability=capability,
        kind=kind,
        name=capability.name,
        user_id=authorized.user_id,
    )
    if decision.allowed:
        return None
    logger.warning(
        "agent_mcp_tool_refused",
        extra={
            "event": "agent_mcp_tool_refused",
            "job_id": authorized.job_id,
            "alias": authorized.alias,
            "tool": capability.name,
            "code": decision.code,
        },
    )
    return error_reply(request_id, decision.message or "this tool is not enabled")


async def _host_fetch(  # noqa: PLR0912 complexity baseline, #771
    payload: dict[str, Any],
    *,
    method: str,
    request_id: Any,
    identity: dict[str, Any],
    store: McpRelayStorage,
    stateless: bool,
) -> dict[str, Any]:
    """Read one resource or fetch one prompt, under its own scope, decided as a tool call is."""
    params = payload.get("params")
    settings = params if isinstance(params, dict) else {}
    reading = method == protocol.RESOURCES_READ
    key = settings.get("uri" if reading else "name")
    if not isinstance(key, str) or not key:
        return error_reply(
            request_id, f"{method} needs a {'uri' if reading else 'name'}", INVALID_PARAMS
        )

    original_uri = ""
    if reading:
        try:
            connection_id, original_uri = split_resource_uri(key)
            binding = next(
                (
                    row
                    for row in identity.get("mcp_bindings") or []
                    if str(row.get("connection_id")) == connection_id
                ),
                None,
            )
            if binding is None:
                raise ResourceResolutionError(
                    "That resource connection is not bound to this session."
                )
            authorized = await resolve_live_binding(
                identity,
                str(binding.get("alias") or ""),
                store,
                attempt_id=identity["attempt_id"],
                lease_generation=identity["lease_generation"],
            )
            if str(authorized.connection_id) != connection_id:
                raise ResourceResolutionError("The selected resource connection changed.")
            capability = resource_capability(authorized.snapshot, authorized.binding, original_uri)
        except ResourceResolutionError as exc:
            return error_reply(request_id, str(exc))
        except HTTPException as exc:
            return _binding_error(request_id, exc)
        if capability is None:
            return error_reply(
                request_id, "That URI is not in this session's resource catalogue or templates."
            )
        kind = capability.kind
    else:
        kind = CapabilityKind.PROMPT
        catalogue = await host_catalogue(protocol.presenting(identity, key), store, kind)
        entry = catalogue.get(key)
        if entry is None:
            return error_reply(
                request_id,
                f"{key!r} is not one of this session's prompts. Call prompts/list for the current set.",
            )
        try:
            authorized, capability = await refresh_catalogue_entry(
                cast("tuple[Authorized, Any]", entry), identity, store
            )
        except HTTPException as exc:
            return _binding_error(request_id, exc)
    refused = _refusal(authorized, capability, kind, request_id)
    if refused is not None:
        return refused

    prompt_arguments = settings.get("arguments")
    fetch: Callable[[Any], Awaitable[dict[str, Any]]] = (
        partial(_host().read_resource, uri=original_uri)
        if reading
        else partial(
            _host().get_prompt,
            name=capability.name,
            arguments=prompt_arguments if isinstance(prompt_arguments, dict) else None,
        )
    )
    try:
        result = await _send_upstream(authorized, fetch, identity=identity, store=store)
    except HTTPException as exc:
        return _binding_error(request_id, exc)
    except HostError as exc:
        logger.warning(
            "agent_mcp_host_read_failed",
            extra={
                "event": "agent_mcp_host_read_failed",
                "job_id": authorized.job_id,
                "alias": authorized.alias,
                "kind": kind.value,
                "method": method,
                "detail": exc.kind,
            },
        )
        return error_reply(request_id, str(exc), INTERNAL_ERROR)
    return result_reply(
        request_id, scope_resource_result(result, authorized.connection_id), stateless=stateless
    )


async def _release_web_search(store: McpRelayStorage, *, call_id: str, job_id: str) -> None:
    """Release provider concurrency without ever replacing the call's outcome."""
    try:
        released = await store.web_search.release_web_search(call_id=call_id)
        if not released:
            logger.warning(
                "agent_web_search_release_missing",
                extra={"event": "agent_web_search_release_missing", "job_id": job_id},
            )
    except Exception:
        logger.exception(
            "agent_web_search_release_failed",
            extra={"event": "agent_web_search_release_failed", "job_id": job_id},
        )


async def _host_web_search(
    arguments: Any,
    *,
    request_id: Any,
    identity: dict[str, Any],
    store: McpRelayStorage,
    stateless: bool,
    client: Any = None,
) -> dict[str, Any]:
    """Dispatch the platform search tool without exposing its provider key."""
    search_arguments = arguments if isinstance(arguments, dict) else {}
    try:
        # Validate before consuming a shared-key admission slot.
        web_search.validate(
            search_arguments,
            provider=web_search.selected_provider(),
        )
    except web_search.WebSearchInputError as exc:
        return error_reply(request_id, str(exc), INVALID_PARAMS)

    attempt_id = identity["attempt_id"]
    lease_generation = identity["lease_generation"]
    if attempt_id is None or lease_generation <= 0:
        return result_reply(
            request_id,
            {
                "content": [
                    {
                        "type": "text",
                        "text": "Web search authorization expired. Retry in the active turn.",
                    }
                ],
                "isError": True,
            },
            stateless=stateless,
        )

    try:
        admission = await store.web_search.acquire_web_search(
            job_id=str(identity["job_id"]),
            attempt_id=attempt_id,
            lease_generation=lease_generation,
            **residency_fence(identity),
        )
    except Exception:
        logger.exception(
            "agent_web_search_admission_failed",
            extra={
                "event": "agent_web_search_admission_failed",
                "job_id": identity["job_id"],
            },
        )
        return result_reply(
            request_id,
            {
                "content": [
                    {
                        "type": "text",
                        "text": "Web search is temporarily unavailable. Try again.",
                    }
                ],
                "isError": True,
            },
            stateless=stateless,
        )

    if admission.call_id is None:
        message = (
            "Web search is busy. Try again shortly."
            if admission.reason == "concurrency_limited"
            else "Web search usage limit reached. Try again in a minute."
        )
        if admission.reason == "stale_fence":
            message = "Web search authorization expired. Retry in the active turn."
        logger.warning(
            "agent_web_search_limited",
            extra={
                "event": "agent_web_search_limited",
                "job_id": identity["job_id"],
                "kind": admission.reason,
            },
        )
        return result_reply(
            request_id,
            {"content": [{"type": "text", "text": message}], "isError": True},
            stateless=stateless,
        )

    try:
        await recheck_fence(identity, store)
        result = await web_search.search(search_arguments, client=client)
    except HTTPException as exc:
        return _binding_error(request_id, exc)
    except web_search.WebSearchError as exc:
        logger.warning(
            "agent_web_search_failed",
            extra={
                "event": "agent_web_search_failed",
                "job_id": identity["job_id"],
                "kind": exc.kind,
            },
        )
        return result_reply(
            request_id,
            {
                "content": [{"type": "text", "text": str(exc)}],
                "isError": True,
            },
            stateless=stateless,
        )
    else:
        return result_reply(
            request_id,
            {
                "content": [
                    {
                        "type": "text",
                        "text": json.dumps(
                            encodable_json(result), ensure_ascii=False, separators=(",", ":")
                        ),
                    }
                ]
            },
            stateless=stateless,
        )
    finally:
        await asyncio.shield(
            _release_web_search(store, call_id=admission.call_id, job_id=str(identity["job_id"]))
        )


async def _host_call(
    payload: dict[str, Any],
    *,
    request_id: Any,
    identity: dict[str, Any],
    store: McpRelayStorage,
    stateless: bool,
    request: Request | None = None,
) -> dict[str, Any]:
    """Authorize and dispatch one namespaced tool call."""
    params = payload.get("params")
    name = str(params.get("name") or "") if isinstance(params, dict) else ""
    arguments = params.get("arguments") if isinstance(params, dict) else None
    if name in memory_tool.TOOL_NAMES:
        # The owner and task come from the fence, never from the arguments; the write re-checks
        # the attempt in its own transaction.
        attempt_id = identity["attempt_id"]
        lease_generation = identity["lease_generation"]
        if attempt_id is None or lease_generation <= 0:
            result: dict[str, Any] = {
                "content": [{"type": "text", "text": "Memory authorization expired."}],
                "isError": True,
            }
        else:
            result = await memory_tool.call(
                name,
                arguments,
                task=MemoryTask(
                    user_id=str(identity["user_id"]),
                    job_id=str(identity["job_id"]),
                    attempt_id=attempt_id,
                    lease_generation=lease_generation,
                    residency_generation=identity.get("residency_generation"),
                ),
                repository=store.agent_memory,
            )
        return result_reply(request_id, result, stateless=stateless)
    if name == web_search.TOOL_NAME and web_search.configured():
        return await _host_web_search(
            arguments,
            request_id=request_id,
            identity=identity,
            store=store,
            stateless=stateless,
            client=app_http_client(request) if request is not None else None,
        )
    catalogue = await host_catalogue(protocol.presenting(identity, name), store)
    entry = catalogue.get(name)
    if entry is None:
        return error_reply(
            request_id,
            f"{name!r} is not one of this session's tools. Call tools/list for the current set.",
        )
    try:
        authorized, capability = await refresh_catalogue_entry(
            cast("tuple[Authorized, Any]", entry), identity, store
        )
    except HTTPException as exc:
        return _binding_error(request_id, exc)
    refused = _refusal(authorized, capability, CapabilityKind.TOOL, request_id)
    if refused is not None:
        return refused

    schema = getattr(capability, "input_schema", None)
    call = partial(
        _host().call_tool,
        name=capability.name,
        arguments=arguments if isinstance(arguments, dict) else {},
        input_schema=schema if isinstance(schema, dict) else None,
        secret_in_force=partial(secret_in_force, authorized, identity, store),
    )
    try:
        outcome = await _send_upstream(authorized, call, identity=identity, store=store)
    except HTTPException as exc:
        return _binding_error(request_id, exc)
    except HostError as exc:
        logger.warning(
            "agent_mcp_host_call_failed",
            extra={
                "event": "agent_mcp_host_call_failed",
                "job_id": authorized.job_id,
                "alias": authorized.alias,
                "tool": capability.name,
                "kind": exc.kind,
            },
        )
        return error_reply(request_id, str(exc), INTERNAL_ERROR)
    return result_reply(
        request_id,
        scope_resource_result(outcome.as_dict(), authorized.connection_id),
        stateless=stateless,
    )


@router.post("")
async def mcp_host_post(
    request: Request,
    authorization: str | None = Header(None),
    store: McpRelayStorage | None = Depends(get_storage),
) -> Any:
    """Serve every connection of one job from a single MCP endpoint."""
    store = require_relay_store(store)
    identity = await authorize_fence(authorization, store)
    try:
        slot = _LIMITS.admit(
            (identity["thread_id"], identity["residency_generation"]), person=identity["user_id"]
        )
    except RelayBusy as busy:
        return _busy(busy).response
    try:
        response = await _host_post(identity=identity, store=store, request=request, slot=slot)
    except BaseException:
        slot.release()
        raise
    return (
        response
        if isinstance(response, RelayedAnswer)
        else HeldAnswer(response, on_end=slot.release)
    )


@router.get("")
async def mcp_host_get() -> Any:
    """Refuse the server-initiated stream: this surface is request/response."""
    return JSONResponse(
        error_reply(
            None,
            "this endpoint answers requests only; it does not open a server-initiated stream",
        ),
        status_code=405,
    )

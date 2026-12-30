"""The control plane's client for the private agent sandbox manager."""

from __future__ import annotations

import copy
import json
from contextlib import asynccontextmanager
from dataclasses import dataclass, field
from typing import TYPE_CHECKING, Any, NamedTuple, overload
from urllib.parse import quote, urlsplit

import httpx
from pydantic import ValidationError

from cloud_agent.logging_utils import get_logger
from cloud_agent.outbound.http_body import (
    IDENTITY_ENCODING_HEADERS,
    iter_response_bytes,
)
from cloud_agent.outbound.tls import shared_tls_context
from cloud_agent.sandbox_manager.manager_address import manager_transport
from cloud_agent_shared import log_context
from cloud_agent_shared.contract.call import REFUSAL_HEADER, wrong_fields
from cloud_agent_shared.contract.manager_members import WORKSPACE_MISSING
from cloud_agent_shared.contract.manager_workspaces import RUNS_NOT_ENDED
from cloud_agent_shared.operation_profiling import (
    MAX_CONTEXT_CHARS,
    PROFILING_CONTEXT_HEADER,
    answer_from_headers,
)
from cloud_agent_shared.sandbox_manager_wire import member_manifest
from cloud_agent_shared.sandbox_restore import START_FENCE_HEADER
from cloud_agent_shared.shared_protocol import (
    FORK_FILES_MARGIN_S,
    FORK_FILES_S,
    SANDBOX_MANAGER_REFUSAL,
)

if TYPE_CHECKING:
    from collections.abc import AsyncIterator, Awaitable, Callable, Mapping
    from contextlib import AbstractAsyncContextManager

    from pydantic import BaseModel

    from cloud_agent_shared.contract.call import Bytes, Call, Refusal
    from cloud_agent_shared.fork_prompt import ForkPrompt
    from cloud_agent_shared.interrupted_runs import NumberedTurns

logger = get_logger(__name__)

SHARED_SESSION_FORK_TIMEOUT_S = 180.0
# A new member can install its selected plugins before opening the native CLI.
SHARED_PLUGIN_SESSION_FORK_TIMEOUT_S = 960.0
#: How long a shared-sandbox request that names no timeout waits, such as a registration.
SHARED_SANDBOX_TIMEOUT_S = 60.0
#: How long a host has to end a Fork that failed.
SHARED_FORK_END_TIMEOUT_S = 20.0

#: The most this process buffers from a reply, unless its call allows more. Native questions are
#: the largest of these, at most 8 MiB.
MAX_SANDBOX_MANAGER_CONTROL_BYTES = 16 * 1024 * 1024


def shared_fork_timeout_s(*, plugins: bool, own_files: bool) -> float:
    """How long a request to fork a session waits: longer than its host may work on it."""
    session = SHARED_PLUGIN_SESSION_FORK_TIMEOUT_S if plugins else SHARED_SESSION_FORK_TIMEOUT_S
    return session + (FORK_FILES_S + FORK_FILES_MARGIN_S if own_files else 0.0)


class _Words(NamedTuple):
    """What the owner reads when a kind of request fails."""

    unavailable: str
    oversized: str
    invalid: str


_WORKSPACE = _Words(
    "The live workspace is temporarily unavailable.",
    "The live workspace returned more data than the control plane accepts.",
    "The live workspace returned an invalid response.",
)
_CHAT_SANDBOX = _Words(
    "The chat's sandbox is not answering. Try again in a moment.",
    "The chat's sandbox returned more data than the control plane accepts.",
    "The chat's sandbox gave an answer that could not be read. Try again.",
)


#: What an owner reads while a host still refuses the control plane's credential.
HOST_UPDATING = "This server is being updated. Try again in a few minutes."


async def _read_capped(response: httpx.Response, limit: int) -> bytes | None:
    """Return the body, or ``None`` as soon as it passes ``limit`` bytes.

    A host chooses how much it sends, into the process every tenant shares, so the body
    is abandoned at the ceiling; ``Content-Length`` is no control, as the far side writes
    it. Compressed bodies are refused before a decoder can expand them.
    """
    body = bytearray()
    async for chunk in iter_response_bytes(response):
        if len(body) + len(chunk) > limit:
            return None
        body.extend(chunk)
    return bytes(body)


def _stream_client() -> httpx.AsyncClient:
    """A client of one stream's own: no read deadline, and the stream closes it."""
    return httpx.AsyncClient(
        timeout=httpx.Timeout(connect=10.0, read=None, write=10.0, pool=10.0),
        transport=manager_transport(),
    )


def _json_object(body: bytes) -> dict[str, Any] | None:
    """Decode a JSON object, or return ``None`` for anything else."""
    try:
        value = json.loads(body)
    except ValueError:
        return None
    return value if isinstance(value, dict) else None


def identity_from_row(row: Mapping[str, Any], *, members: list[dict[str, Any]]) -> dict[str, Any]:
    """The wire identity of the group a durable sandbox row describes.

    A request that may start the container names the start fence it took: its row must be read
    after that. A registration starts nothing, and the host ignores the fence there.
    """
    return {
        "sandbox_id": row["sandbox_id"],
        "generation": row["generation"],
        "origin_thread_id": row["origin_thread_id"],
        "runtime_id": row["runtime_id"],
        "runtime_version": row.get("runtime_version"),
        "sandbox_image_digest": row.get("sandbox_image_digest"),
        "expected_container_id": row.get("container_id"),
        "resident_slot_capacity": row["resident_slot_capacity"],
        "memory_limit": row["memory_limit"],
        "cpu_limit": row["cpu_limit"],
        "disk_limit_mib": row["disk_limit_mib"],
        "stop_timeout_s": row["stop_timeout_seconds"],
        "members": members,
        "start_seq": row.get("start_seq"),
    }


#: What a host says for a refusal that the control plane acts on, in a build from before
#: 2026-12-30, which sends no code. Hosts are updated after the control plane, once their turns
#: have ended, so it has to understand both. This can go when every enrolled host has a newer
#: build: the pool view names each one's (``runner_version``).
_SAID_WITHOUT_CODE = {
    WORKSPACE_MISSING: "shared chat workspace is not materialized",
    RUNS_NOT_ENDED: "this waits for the workspace's runs to end",
}


@dataclass
class SandboxManagerError(RuntimeError):
    """A bounded, owner-safe failure returned by the internal sandbox manager."""

    status_code: int
    message: str
    #: Which manager did not answer and why. A log has it in place of the traceback, and an
    #: owner never sees it.
    log_reason: str | None = field(default=None, compare=False, repr=False)
    #: False when no whole answer arrived: the manager may still work on the request.
    answered: bool = field(default=True, compare=False, repr=False)
    #: The manager itself refused the control plane's credential, and so did nothing. Its host
    #: still has the one of before its update.
    credential_refused: bool = field(default=False, compare=False, repr=False)
    #: False when the request never left, so the manager cannot be working on it.
    sent: bool = field(default=True, compare=False, repr=False)
    #: False for an error reply without the manager's own reason: something between may have
    #: answered in its place.
    explained: bool = field(default=True, compare=False, repr=False)
    #: The code of the refusal that the manager named (:data:`REFUSAL_HEADER`), if it did.
    code: str | None = field(default=None, compare=False, repr=False)
    #: The manager did what it was asked and said so, in an answer of which a field that the caller
    #: uses is missing or of another type. It is up, and would answer the same again.
    unreadable: bool = field(default=False, compare=False, repr=False)

    def __str__(self) -> str:
        return self.message

    def refused_with(self, refusal: Refusal) -> bool:
        """Whether the manager declined the request with ``refusal``."""
        if self.status_code != refusal.status:
            return False
        if self.code is None:
            return self.message == _SAID_WITHOUT_CODE.get(refusal)
        return self.code == refusal.code

    @property
    def workspace_gone(self) -> bool:
        """The manager answered that it no longer holds the workspace."""
        return self.answered and self.status_code in (404, 410)


@dataclass
class SandboxManagerStream:
    """An already-authorized sandbox manager response that the control plane must close."""

    _client: httpx.AsyncClient
    _response: httpx.Response
    #: The measurement answer of a terminal stream; ``None`` when the manager collects none.
    profiling_answer: dict[str, Any] | None = None
    #: The body's size when the sandbox manager stated it, for a download's progress.
    content_length: int | None = None

    def __aiter__(self) -> AsyncIterator[bytes]:
        """Stream the sandbox manager's raw body."""
        return self._response.aiter_raw()

    async def aclose(self) -> None:
        """Release both the streaming response and its dedicated client."""
        try:
            await self._response.aclose()
        finally:
            await self._client.aclose()


class _Reply(NamedTuple):
    """What a sandbox manager answered; ``body`` is ``None`` for one over its limit."""

    status_code: int
    body: bytes | None
    #: The refusal that it names.
    code: str | None


class SandboxManagerClient:
    """Talk to the sandbox manager without exposing its credential to the browser."""

    def __init__(
        self,
        base_url: str,
        token: str,
        *,
        client: httpx.AsyncClient | None = None,
        borrow: Callable[[str | None, float], AbstractAsyncContextManager[httpx.AsyncClient]]
        | None = None,
    ) -> None:
        """Address one sandbox manager with its host's own credential.

        ``client`` is a pool the caller keeps and closes, as these objects are built per
        request; without one, each call opens its own connection. ``borrow`` leases that
        pool, so it drains safely when its host is removed or changes address.
        """
        self._base_url = base_url.rstrip("/")
        self._headers = {"X-Agent-Workspace-Token": token, **IDENTITY_ENCODING_HEADERS}
        self._client = client
        self._borrow = borrow
        self._count_start: Callable[[], Awaitable[int | None]] | None = None
        #: Names the start fence taken; a stream goes without it.
        self._fence: dict[str, str] = {}

    @property
    def _address(self) -> str:
        """Which manager this is, as a log names it."""
        return urlsplit(self._base_url).netloc.rpartition("@")[2]

    def with_start_seq(self, start_seq: int | None) -> SandboxManagerClient:
        """This client, naming the start fence its caller's request took.

        The manager labels the run the request joins with this fence alone.
        """
        if start_seq is None:
            return self
        fenced = copy.copy(self)
        fenced._fence = {START_FENCE_HEADER: str(start_seq)}
        return fenced

    def with_start_fence(
        self, count_start: Callable[[], Awaitable[int | None]]
    ) -> SandboxManagerClient:
        """This client, whose first request that may start the container takes its start fence.

        ``count_start`` takes it when only the sending is left: a request that gave up waiting for
        its chat's earlier ones must count no start, as the manager never hears of it. Nor does one
        that cannot start the container, such as a list of the terminals. A request after the first
        names the same fence.
        """
        fenced = copy.copy(self)
        fenced._count_start = count_start
        return fenced

    async def _take_start_fence(self) -> None:
        """Count the start of a client from :meth:`with_start_fence`, once."""
        if self._count_start is None:
            return
        count_start, self._count_start = self._count_start, None
        start_seq = await count_start()
        if start_seq is not None:
            self._fence = {START_FENCE_HEADER: str(start_seq)}

    @asynccontextmanager
    async def _http(
        self, timeout: float, places: str | None = None
    ) -> AsyncIterator[httpx.AsyncClient]:
        """Yield a client for one request-shaped call; a borrowed one is left open.

        ``places`` names whose places an owner's request takes in the borrowed pool.
        """
        if self._borrow is not None:
            async with self._borrow(places, timeout) as client:
                yield client
            return
        if self._client is not None:
            yield self._client
            return
        async with httpx.AsyncClient(timeout=timeout, verify=shared_tls_context()) as client:
            yield client

    @staticmethod
    def _response_error(
        status_code: int, body: bytes | None, code: str | None = None
    ) -> SandboxManagerError:
        """Read a bounded, owner-safe error from a sandbox manager's error reply.

        ``body`` is ``None`` when the reply passed its ceiling; the generic
        message stands in for whatever detail it held. ``code`` is the refusal it
        names. A refused credential is explained in the log only, because an owner
        can do nothing about it.
        """
        message = "The live workspace request failed."
        decoded = _json_object(body) if body is not None else None
        detail = decoded.get("detail") if decoded is not None else None
        explained = isinstance(detail, str) and bool(detail)
        if explained:
            message = str(detail)
        if status_code == 401 and message == SANDBOX_MANAGER_REFUSAL:
            return SandboxManagerError(
                status_code,
                HOST_UPDATING,
                log_reason=f"HTTP {status_code}: {message}",
                credential_refused=True,
            )
        return SandboxManagerError(status_code, message, explained=explained, code=code)

    def _unanswered(self, message: str, exc: httpx.HTTPError) -> SandboxManagerError:
        """The owner-safe failure of a request the manager gave no whole answer to."""
        reason = None
        if isinstance(exc, httpx.TransportError):
            reason = f"{self._address} {type(exc).__name__}: {exc}"
        never_left = (httpx.ConnectError, httpx.ConnectTimeout, httpx.PoolTimeout)
        return SandboxManagerError(
            503,
            message,
            log_reason=reason,
            answered=False,
            sent=not isinstance(exc, never_left),
        )

    async def _exchange(
        self,
        method: str,
        path: str,
        *,
        timeout: float,
        headers: Mapping[str, str] | None = None,
        limit: int | None = None,
        read_success: bool = True,
        places: str | None = None,
        may_start: bool = False,
        **request: Any,
    ) -> _Reply:
        """Send one request and read its body under ``limit``.

        ``limit`` defaults to the control cap. ``read_success=False`` leaves a success
        body unread; an error's is always read. ``may_start`` is a request that can start the
        chat's container, which takes the client's start fence.
        """
        async with self._http(timeout, places) as client:
            if may_start:
                await self._take_start_fence()
            async with client.stream(
                method,
                f"{self._base_url}{path}",
                headers={
                    **self._headers,
                    **self._fence,
                    **(headers or {}),
                    **log_context.request_headers(),
                },
                timeout=timeout,
                **request,
            ) as response:
                unread = response.status_code < 400 and not read_success
                return _Reply(
                    response.status_code,
                    b""
                    if unread
                    else await _read_capped(response, limit or MAX_SANDBOX_MANAGER_CONTROL_BYTES),
                    response.headers.get(REFUSAL_HEADER),
                )

    @overload
    async def send[Request: BaseModel, Answer: BaseModel](
        self,
        call: Call[Request, Answer],
        request: Request,
        *,
        reading: None = None,
        in_query: BaseModel | None = None,
        profiling: Mapping[str, Any] | None = None,
        timeout: float | None = None,
        **path_values: str,
    ) -> Answer: ...

    @overload
    async def send[Request: BaseModel, Part: BaseModel](
        self,
        call: Call[Request, Any],
        request: Request,
        *,
        reading: type[Part],
        in_query: BaseModel | None = None,
        profiling: Mapping[str, Any] | None = None,
        timeout: float | None = None,
        **path_values: str,
    ) -> Part: ...

    async def send(
        self,
        call: Call[Any, Any],
        request: BaseModel,
        *,
        reading: type[BaseModel] | None = None,
        in_query: BaseModel | None = None,
        profiling: Mapping[str, Any] | None = None,
        timeout: float | None = None,
        **path_values: str,
    ) -> Any:
        """Send ``request`` as ``call`` says and read the answer as its type.

        A caller that uses a part of the answer gives the type of that part as ``reading``
        (:class:`~cloud_agent_shared.contract.call.Unread` for none of it). The rest is then not
        looked at, so that a fault in it does not stop the caller. ``profiling`` is the measurement that the request belongs to. ``timeout`` is the caller's
        own, for one that has less time than the call allows.

        Raises:
            SandboxManagerError: A failure in words that the chat's owner may read.
        """
        path = call.url_path(**path_values)
        words = _CHAT_SANDBOX if path.startswith("/shared-sandboxes/") else _WORKSPACE
        body = await self._answer(
            call.method,
            path,
            words=words,
            params=call.query(request, in_query),
            # Without a body where the call has nothing to say in one.
            json=call.body(request) or None,
            timeout=call.timeout_s if timeout is None else timeout,
            limit=call.largest_answer,
            headers=self._profiling_headers(profiling),
            places=call.places and call.places.format(**path_values),
            may_start=call.may_start,
        )
        try:
            return (reading or call.answer).model_validate_json(body)
        except ValidationError as exc:
            self._log_invalid_answer(call, exc)
            # What is no object may be the answer of something between. Such an error has no place.
            unreadable = any(error["loc"] for error in exc.errors(include_input=False))
            # Its text quotes the answer, which can hold a credential or a file of the owner's.
            raise SandboxManagerError(502, words.invalid, unreadable=unreadable) from None

    def _log_invalid_answer(self, call: Call[Any, Any], exc: ValidationError) -> None:
        """Say which fields of an answer broke its type, and never what they held."""
        logger.error(
            "agent_sandbox_manager_answer_invalid",
            extra={
                "event": "agent_sandbox_manager_answer_invalid",
                "call": f"{call.method} {call.path}",
                "address": self._address,
                "wrong": wrong_fields(exc),
            },
        )

    async def open_stream[Request: BaseModel](
        self,
        call: Call[Request, Bytes],
        request: Request,
        *,
        profiling: Mapping[str, Any] | None = None,
        **path_values: str,
    ) -> SandboxManagerStream:
        """Send ``request`` as ``call`` says. The caller passes the answer on and closes it.

        A refusal is raised here, before anything of the answer is passed on.
        """
        headers = self._profiling_headers(profiling)
        if call.may_start:
            await self._take_start_fence()
            headers = {**headers, **self._fence}
        client, response = await self._open_stream(
            call.url_path(**path_values), headers=headers, params=call.query(request)
        )
        stated = response.headers.get("content-length", "")
        return SandboxManagerStream(
            client,
            response,
            profiling_answer=answer_from_headers(response.headers),
            content_length=int(stated) if stated.isdigit() else None,
        )

    async def _call(
        self, method: str, path: str, *, words: _Words, **request: Any
    ) -> dict[str, Any]:
        """Exchange one request for its JSON object, or raise an owner-safe failure."""
        decoded = _json_object(await self._answer(method, path, words=words, **request))
        if decoded is None:
            raise SandboxManagerError(502, words.invalid)
        return decoded

    async def _answer(self, method: str, path: str, *, words: _Words, **request: Any) -> bytes:
        """Exchange one request for its whole answer, or raise an owner-safe failure."""
        try:
            reply = await self._exchange(method, path, **request)
        except httpx.HTTPError as exc:
            raise self._unanswered(words.unavailable, exc) from exc
        if reply.status_code >= 400:
            raise self._response_error(*reply)
        if reply.body is None:
            raise SandboxManagerError(502, words.oversized)
        return reply.body

    async def _shared_sandbox_request(
        self,
        method: str,
        thread_id: str,
        suffix: str = "",
        *,
        params: dict[str, Any] | None = None,
        json: dict[str, Any] | None = None,
        timeout: float = SHARED_SANDBOX_TIMEOUT_S,
        places: str | None = None,
    ) -> dict[str, Any]:
        """Call the private shared-live supervisor for one membership."""
        path = f"/shared-sandboxes/{quote(thread_id, safe='')}"
        return await self._call(
            method,
            f"{path}/{suffix}" if suffix else path,
            words=_CHAT_SANDBOX,
            params=params,
            json=json,
            timeout=timeout,
            places=places,
        )

    async def require_reachable(self) -> None:
        """Require the authenticated manager to answer its health check, within five seconds.

        So a step that would hand it Secrets or wait far longer fails fast.
        """
        try:
            status_code, body, _ = await self._exchange("GET", "/health", timeout=5)
        except httpx.HTTPError as exc:
            raise self._unanswered("Sandbox manager is unavailable", exc) from exc
        if body is None or status_code >= 400 or _json_object(body) is None:
            raise SandboxManagerError(503, "Sandbox manager is unavailable")

    async def health(self) -> None:
        """Reach the sandbox manager and be recognised by it, or raise.

        ``/health`` is authenticated, so it answers reachability and credential at once.
        Deliberately short: a hanging sandbox manager must not hold up a heartbeat.
        """
        try:
            reply = await self._exchange("GET", "/health", timeout=3, read_success=False)
        except httpx.HTTPError as exc:
            raise self._unanswered(f"unreachable: {exc}", exc) from exc
        if reply.status_code >= 400:
            raise self._response_error(*reply)

    async def list_sandboxes(
        self, *, timeout: float = 10, thread_id: str | None = None
    ) -> list[dict[str, Any]]:
        """Read retained-container inventory, optionally scoped to one shared group.

        Raises while the host holds a container Docker cannot read: the rows are then not all of
        what it holds, and releasing a server asks for them to learn that it holds nothing.
        A container whose files a move could only set aside counts as a stopped one: deleting it
        deletes those files.
        """
        try:
            status_code, raw, _ = await self._exchange(
                "GET",
                "/sandboxes",
                timeout=timeout,
                params={"thread_id": thread_id} if thread_id is not None else None,
            )
        except httpx.HTTPError as exc:
            raise self._unanswered("The sandbox manager inventory is unavailable.", exc) from None
        if status_code >= 400:
            raise SandboxManagerError(503, "The sandbox manager refused the inventory request.")
        if raw is None:
            raise SandboxManagerError(502, "The sandbox manager inventory exceeds the size limit.")
        try:
            body = json.loads(raw)
        except ValueError:
            raise SandboxManagerError(502, "The sandbox manager inventory is invalid.") from None
        if not isinstance(body, dict) or not isinstance(body.get("sandboxes"), list):
            raise SandboxManagerError(502, "The sandbox manager inventory is incomplete.")
        if body.get("unreadable"):
            raise SandboxManagerError(
                503, "The server holds a sandbox container that Docker cannot read."
            )
        rows = body["sandboxes"] + (body.get("aside") or [])
        if not all(isinstance(row, dict) and row.get("sandbox_id") for row in rows):
            raise SandboxManagerError(502, "The sandbox manager inventory is invalid.")
        return rows

    def _profiling_headers(self, context: Mapping[str, Any] | None) -> dict[str, str]:
        """This request's headers, carrying the inherited measurement selection.

        Never an authorization token. A header rather than a query parameter, so it cannot
        end up in an access log or a cache key.
        """
        if not context:
            return self._headers
        try:
            encoded = json.dumps(dict(context), separators=(",", ":"), default=str)
        except (TypeError, ValueError):  # pragma: no cover - context is plain data
            return self._headers
        if len(encoded) > MAX_CONTEXT_CHARS:
            return self._headers
        return {**self._headers, PROFILING_CONTEXT_HEADER: encoded}

    async def _open_stream(
        self, path: str, *, headers: dict[str, str], params: dict[str, Any] | None = None
    ) -> tuple[httpx.AsyncClient, httpx.Response]:
        client = _stream_client()
        response: httpx.Response | None = None
        opened = False
        try:
            request = client.build_request(
                "GET",
                f"{self._base_url}{path}",
                headers={**headers, **log_context.request_headers()},
                params=params,
            )
            response = await client.send(request, stream=True)
            if response.is_error:
                raise self._response_error(
                    response.status_code,
                    await _read_capped(response, MAX_SANDBOX_MANAGER_CONTROL_BYTES),
                    response.headers.get(REFUSAL_HEADER),
                )
            opened = True
            return client, response
        except httpx.HTTPError as exc:
            raise self._unanswered(_WORKSPACE.unavailable, exc) from exc
        finally:
            # A cancelled request (``CancelledError`` is a BaseException) must not leak
            # this dedicated client while it is still connecting.
            if not opened:
                try:
                    if response is not None:
                        await response.aclose()
                finally:
                    await client.aclose()

    async def shared_chat_sandbox_status(
        self, thread_id: str, *, timeout: float = 60
    ) -> dict[str, Any]:
        """Inspect one membership in its shared retained container."""
        return await self._shared_sandbox_request("GET", thread_id, timeout=timeout)

    async def prepare_sandbox_deletion(
        self, thread_id: str, payload: dict[str, Any]
    ) -> dict[str, Any]:
        """Export the exact stopped container behind a durable host barrier.

        The host allows the export an hour, then reads it again for its checksums.
        """
        return await self._shared_sandbox_request(
            "POST", thread_id, "admin-delete/prepare", json=payload, timeout=7200
        )

    async def upload_sandbox_deletion_archive(
        self, thread_id: str, payload: dict[str, Any]
    ) -> dict[str, Any]:
        """Send some parts of a prepared archive using only their checksum-bound S3 URLs."""
        return await self._shared_sandbox_request(
            "POST", thread_id, "admin-delete/upload", json=payload, timeout=1800
        )

    async def commit_sandbox_deletion(
        self, thread_id: str, payload: dict[str, Any]
    ) -> dict[str, Any]:
        """Remove a stopped container after its verified receipt is durable."""
        return await self._shared_sandbox_request(
            "POST", thread_id, "admin-delete/commit", json=payload, timeout=120
        )

    async def abort_sandbox_deletion(
        self, thread_id: str, payload: dict[str, Any]
    ) -> dict[str, Any]:
        """Release an uncommitted host archive barrier after a failed upload."""
        return await self._shared_sandbox_request(
            "POST", thread_id, "admin-delete/abort", json=payload, timeout=120
        )

    async def discard_sandbox_deletion(
        self, thread_id: str, payload: dict[str, Any]
    ) -> dict[str, Any]:
        """Remove a stopped container without exporting or uploading an archive."""
        return await self._shared_sandbox_request(
            "POST", thread_id, "admin-delete/discard", json=payload, timeout=120
        )

    async def discard_absent_sandbox(
        self, thread_id: str, payload: dict[str, Any]
    ) -> dict[str, Any]:
        """Have the host prove it holds no container of a sandbox and never create one.

        A host too old for this answers 404: it could not refuse a late creation.
        """
        return await self._shared_sandbox_request(
            "POST", thread_id, "admin-delete/discard-absent", json=payload, timeout=120
        )

    async def register_shared_sandbox(self, sandbox: dict[str, Any]) -> dict[str, Any]:
        """Rehydrate durable member aliases after a sandbox manager process restart.

        Docker labels identify the group and its origin chat, but forked chat aliases live
        in the control plane's ledger.
        """
        origin_thread_id = str(sandbox.get("origin_thread_id") or "")
        members = member_manifest(
            raw for raw in sandbox.get("group_members") or [] if isinstance(raw, dict)
        )
        if not origin_thread_id or not members:
            raise SandboxManagerError(502, "The shared sandbox manifest is incomplete.")
        return await self._shared_sandbox_request(
            "POST",
            origin_thread_id,
            "register",
            json={
                **identity_from_row(sandbox, members=members),
                "origin_thread_id": origin_thread_id,
            },
        )

    async def inject_shared_input(
        self, thread_id: str, *, owner: str, message_id: str, text: str
    ) -> dict[str, Any]:
        """Give one member's turn the owner's message for the model's next step.

        Answers ``{"accepted": bool, "reason": str | None}``: a turn that cannot have it is
        an answer, not an error. ``owner`` names the activation the caller saw
        (``attempt:<id>``), so a later one never receives it.
        """
        return await self._shared_sandbox_request(
            "POST",
            thread_id,
            "input",
            json={"owner": owner, "message_id": message_id, "text": text},
            timeout=30,
        )

    async def stop_shared_turn(self, thread_id: str, *, owner: str) -> dict[str, Any]:
        """Interrupt the running turn of ``owner`` (``attempt:<id>``) on the owner's Stop.

        A later attempt's turn is never interrupted.
        """
        return await self._shared_sandbox_request(
            "POST", thread_id, "stop-turn", json={"owner": owner}, timeout=5
        )

    async def pending_shared_questions(self, thread_id: str, *, owner: str) -> dict[str, Any]:
        """Read native requests waiting on one exact activation owner."""
        return await self._shared_sandbox_request(
            "GET", thread_id, "questions", params={"owner": owner}, timeout=30
        )

    async def answer_shared_question(
        self,
        thread_id: str,
        *,
        owner: str,
        request_id: str,
        answers: dict[str, list[str]],
        reject: bool = False,
    ) -> dict[str, Any]:
        """Answer a native request without retaining a reply for later turns."""
        return await self._shared_sandbox_request(
            "POST",
            thread_id,
            "questions",
            json={
                "owner": owner,
                "request_id": request_id,
                "answers": answers,
                "reject": reject,
            },
            timeout=30,
        )

    async def shared_residency_lost(self, thread_id: str, *, generation: int) -> dict[str, Any]:
        """Close one exact shared member process generation."""
        return await self._shared_sandbox_request(
            "POST",
            thread_id,
            "residency-lost",
            json={"generation": generation},
        )

    async def fork_shared_session(
        self,
        source_thread_id: str,
        *,
        identity: dict[str, Any],
        operation_id: str,
        source_native_session_id: str,
        source_native_turn_no: int,
        numbered: NumberedTurns | None,
        prompt: ForkPrompt | None,
        target_thread_id: str,
        target_slot_id: int,
        source_launch: dict[str, Any],
        target_launch: dict[str, Any],
        copy_to: dict[str, Any] | None = None,
    ) -> dict[str, Any]:
        """Materialize a prompt-free native child, in the same sandbox or in one of its own.

        ``identity`` carries the start fence the Fork took, as it may start the source. ``copy_to``
        names the new sandbox, which gets a copy of the files (the host's ``SharedForkCopy``).
        """
        return await self._shared_sandbox_request(
            "POST",
            source_thread_id,
            "fork",
            json={
                **identity,
                "operation_id": operation_id,
                "source_native_session_id": source_native_session_id,
                "source_native_turn_no": source_native_turn_no,
                "latest_native_turn_no": numbered and numbered.latest,
                "interrupted_to": numbered.interrupted_to if numbered else 0,
                "interrupted_after": numbered.interrupted_after if numbered else 0,
                "prompt": prompt and prompt._asdict(),
                "target_thread_id": target_thread_id,
                "target_slot_id": target_slot_id,
                "source_launch": source_launch,
                "target_launch": target_launch,
                **({} if copy_to is None else {"copy_to": copy_to}),
            },
            timeout=shared_fork_timeout_s(
                plugins=bool(source_launch.get("plugins") or target_launch.get("plugins")),
                own_files=copy_to is not None,
            ),
        )

    async def end_shared_fork(
        self, source_thread_id: str, *, operation_id: str, target_thread_id: str
    ) -> bool:
        """Have the host end a Fork that failed; False while a request of it still runs there.

        Once it is ended, the host refuses every request of it, one that arrives late too, and
        keeps no process of its child.
        """
        answer = await self._shared_sandbox_request(
            "POST",
            source_thread_id,
            "fork/end",
            json={"operation_id": operation_id, "target_thread_id": target_thread_id},
            timeout=SHARED_FORK_END_TIMEOUT_S,
        )
        return answer.get("ended") is True

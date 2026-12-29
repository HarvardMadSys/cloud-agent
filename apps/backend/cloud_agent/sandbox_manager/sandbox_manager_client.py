"""The control plane's client for the private agent sandbox manager."""

from __future__ import annotations

import copy
import json
from contextlib import asynccontextmanager
from dataclasses import dataclass, field
from typing import TYPE_CHECKING, Any, NamedTuple
from urllib.parse import quote, urlsplit

import httpx

from cloud_agent.outbound.http_body import (
    IDENTITY_ENCODING_HEADERS,
    iter_response_bytes,
)
from cloud_agent.outbound.tls import shared_tls_context
from cloud_agent.sandbox_manager.manager_address import manager_transport
from cloud_agent_shared import log_context
from cloud_agent_shared.contract.call import REFUSAL_HEADER
from cloud_agent_shared.contract.manager_members import WORKSPACE_MISSING
from cloud_agent_shared.contract.manager_workspaces import RUNS_NOT_ENDED
from cloud_agent_shared.environment import environment_payload
from cloud_agent_shared.host_settings import HOST_SETTINGS_BY_KEY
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
from cloud_agent_shared.storable_text import storable_json

if TYPE_CHECKING:
    from collections.abc import AsyncIterator, Awaitable, Callable, Mapping, Sequence
    from contextlib import AbstractAsyncContextManager

    from cloud_agent_shared.contract.call import Refusal
    from cloud_agent_shared.fork_prompt import ForkPrompt
    from cloud_agent_shared.interrupted_runs import NumberedTurns


SHARED_SESSION_FORK_TIMEOUT_S = 180.0
# A new member can install its selected plugins before opening the native CLI.
SHARED_PLUGIN_SESSION_FORK_TIMEOUT_S = 960.0
#: How long a shared-sandbox request that names no timeout waits, such as a registration.
SHARED_SANDBOX_TIMEOUT_S = 60.0
#: How long a host has to end a Fork that failed.
SHARED_FORK_END_TIMEOUT_S = 20.0
#: How long a request waits for a host to run an environment's scripts.
ENVIRONMENT_PREPARATION_TIMEOUT_S = 1050.0
#: How long a Git read waits: the longest an administrator may let one run on the host, and a
#: little more for its answer to arrive.
GIT_READ_TIMEOUT_S = HOST_SETTINGS_BY_KEY["workspace_command_timeout_s"].maximum + 10.0

#: The most this process buffers from a reply carrying workspace content. The manager's
#: own bounds, which a misbehaving host need not keep, stop an honest one at 24 MiB.
MAX_SANDBOX_MANAGER_CONTENT_BYTES = 32 * 1024 * 1024
#: The same for every other reply; native questions are the largest, at most 8 MiB.
MAX_SANDBOX_MANAGER_CONTROL_BYTES = 16 * 1024 * 1024
#: A comparison waits for one that runs already, up to 50 s, and may itself take 45.
COMPARE_FILES_TIMEOUT_S = 110.0
#: A restore waits for requests and a capture to end, and then replaces files however large.
RESTORE_FILES_TIMEOUT_S = 1200.0
#: The route suffixes whose replies are workspace content.
_CONTENT_ROUTES = frozenset({"files", "files/image", "files/bytes", "git", "git/file"})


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


def _closed_folders(closed: Sequence[str]) -> dict[str, str]:
    """The query parameter that names the chat's repositories, if any is closed."""
    return {"closed": json.dumps(list(closed), separators=(",", ":"))} if closed else {}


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
            address = urlsplit(self._base_url).netloc.rpartition("@")[2]
            reason = f"{address} {type(exc).__name__}: {exc}"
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

    async def _call(
        self, method: str, path: str, *, route: str, words: _Words, **request: Any
    ) -> dict[str, Any]:
        """Exchange one request for its JSON object, or raise an owner-safe failure."""
        limit = (
            MAX_SANDBOX_MANAGER_CONTENT_BYTES
            if route in _CONTENT_ROUTES
            else MAX_SANDBOX_MANAGER_CONTROL_BYTES
        )
        try:
            reply = await self._exchange(method, path, limit=limit, **request)
        except httpx.HTTPError as exc:
            raise self._unanswered(words.unavailable, exc) from exc
        if reply.status_code >= 400:
            raise self._response_error(*reply)
        if reply.body is None:
            raise SandboxManagerError(502, words.oversized)
        decoded = _json_object(reply.body)
        if decoded is None:
            raise SandboxManagerError(502, words.invalid)
        return decoded

    async def _request(
        self,
        method: str,
        workspace_id: str,
        suffix: str,
        *,
        may_start: bool,
        params: dict[str, str] | None = None,
        json: dict[str, Any] | None = None,
        timeout: float = 30,
        headers: Mapping[str, str] | None = None,
        places: str | None = None,
    ) -> dict[str, Any]:
        """Send one request about a chat's workspace.

        ``may_start`` is true for exactly the routes that take the start fence on the host: each
        makes sure first that the chat's container runs.
        """
        return await self._call(
            method,
            f"/workspaces/{workspace_id}/{suffix}",
            route=suffix,
            words=_WORKSPACE,
            params=params,
            json=json,
            timeout=timeout,
            headers=headers,
            places=places,
            may_start=may_start,
        )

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
            route=suffix,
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

    async def prepare_environment(self, workspace_id: str, environment: Any) -> dict[str, Any]:
        """Require a reachable broker before sending value-bearing configuration.

        The steps' output is stored, so what Postgres cannot store is replaced.
        """
        await self.require_reachable()
        return storable_json(
            await self._request(
                "POST",
                workspace_id,
                "environment/prepare",
                json={"environment": environment_payload(environment)},
                timeout=ENVIRONMENT_PREPARATION_TIMEOUT_S,
                may_start=True,
            )
        )

    async def sync_ssh_access(self, workspace_id: str, access: Any) -> dict[str, Any]:
        """Push a running group's whole SSH state.

        A push only ever takes access away from a running member: keys reach a member with
        its next turn, whose runner masks them.
        """
        return await self._request(
            "PUT",
            quote(workspace_id, safe=""),
            "ssh-access",
            json={"access": access.model_dump(mode="json")},
            timeout=120,
            may_start=False,
        )

    async def environment_status(self, workspace_id: str, binding_id: str) -> dict[str, Any]:
        """Read only masked steps from an already materialized workspace."""
        return await self._request(
            "GET",
            workspace_id,
            "environment/status",
            params={"binding_id": binding_id},
            timeout=5,
            may_start=False,
        )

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

    async def files(
        self,
        workspace_id: str,
        path: str,
        *,
        editing: bool = False,
        profiling: Mapping[str, Any] | None = None,
        closed: Sequence[str] = (),
    ) -> dict[str, Any]:
        """Read one file or directory from a live workspace.

        ``editing`` reads any file that a save would accept. ``closed`` here and below names the
        folders of repositories closed to the owner now. The host refuses a path that leads into
        one.
        """
        return await self._request(
            "GET",
            workspace_id,
            "files",
            params={
                "path": path,
                **({"editing": "true"} if editing else {}),
                **_closed_folders(closed),
            },
            headers=self._profiling_headers(profiling),
            places=workspace_id,
            may_start=True,
        )

    async def file_image(
        self, workspace_id: str, path: str, *, closed: Sequence[str] = ()
    ) -> dict[str, Any]:
        """Read one image file from a live workspace, under the image bound."""
        return await self._request(
            "GET",
            workspace_id,
            "files/image",
            params={"path": path, **_closed_folders(closed)},
            places=workspace_id,
            may_start=True,
        )

    async def file_bytes(
        self, workspace_id: str, path: str, *, closed: Sequence[str] = ()
    ) -> dict[str, Any]:
        """Read one file of any kind from a live workspace, under the image bound."""
        return await self._request(
            "GET",
            workspace_id,
            "files/bytes",
            params={"path": path, **_closed_folders(closed)},
            places=workspace_id,
            may_start=True,
        )

    async def artifact_images(
        self, workspace_id: str, since: float, *, closed: Sequence[str] = ()
    ) -> dict[str, Any]:
        """List the images saved under the workspace's artifacts directory since ``since``."""
        return await self._request(
            "GET",
            workspace_id,
            "artifacts/images",
            params={"since": repr(float(since)), **_closed_folders(closed)},
            places=workspace_id,
            may_start=True,
        )

    async def write_file(
        self, workspace_id: str, path: str, content: str, *, closed: Sequence[str] = ()
    ) -> dict[str, Any]:
        """Replace one UTF-8 file in a live workspace."""
        return await self._request(
            "PUT",
            workspace_id,
            "files",
            params={"path": path, **_closed_folders(closed)},
            json={"content": content},
            places=workspace_id,
            may_start=True,
        )

    async def compare_files(self, workspace_id: str, point: str) -> dict[str, Any]:
        """What a restore of one saved state would change, or the ``error`` that prevents it."""
        return await self._request(
            "GET",
            workspace_id,
            f"history/{point}",
            timeout=COMPARE_FILES_TIMEOUT_S,
            places=workspace_id,
            may_start=True,
        )

    async def restore_files(
        self, workspace_id: str, point: str, *, request_id: str, asked_at: int
    ) -> dict[str, Any]:
        """Put a workspace's files back to one saved state; ``before`` names the reversing one.

        ``asked_at`` is when the request was first recorded, in microseconds: the host refuses it
        once a later run or restore came first.
        """
        return await self._request(
            "POST",
            workspace_id,
            f"history/{point}/restore",
            json={"request_id": request_id, "asked_at": asked_at},
            timeout=RESTORE_FILES_TIMEOUT_S,
            places=workspace_id,
            may_start=True,
        )

    async def create_terminal(
        self,
        workspace_id: str,
        *,
        rows: int,
        cols: int,
        profiling: Mapping[str, Any] | None = None,
        environment: Any = None,
        action_id: str | None = None,
        run_id: str | None = None,
        sign_in: Mapping[str, Any] | None = None,
    ) -> dict[str, Any]:
        """Open one interactive terminal in a durable workspace.

        ``sign_in`` names a member whose own agent CLI runs its login there, not a shell.
        """
        if environment is not None and environment.required:
            try:
                await self.require_reachable()
            except SandboxManagerError as exc:
                # That check failed. The request that opens the terminal was not sent.
                exc.sent = False
                raise
        else:
            environment = None
        return await self._request(
            "POST",
            workspace_id,
            "terminals",
            json={
                "rows": rows,
                "cols": cols,
                **(
                    {"environment": environment_payload(environment)}
                    if environment is not None
                    else {}
                ),
                **({"action_id": action_id, "run_id": run_id} if action_id else {}),
                **({"sign_in": dict(sign_in)} if sign_in is not None else {}),
            },
            headers=self._profiling_headers(profiling),
            # The host first runs what is left of the environment's scripts.
            timeout=ENVIRONMENT_PREPARATION_TIMEOUT_S if environment is not None else 30,
            places=workspace_id,
            may_start=True,
        )

    async def new_sign_in(self, thread_id: str, *, runtime_id: str, slot_id: int) -> dict[str, Any]:
        """Take the sign-in the owner just made in a chat's Terminal.

        The answer is the owner's credential: never log it.
        """
        return await self._shared_sandbox_request(
            "POST",
            thread_id,
            "new-sign-in",
            json={"runtime_id": runtime_id, "slot_id": slot_id},
            timeout=60,
            places=thread_id,
        )

    async def list_terminals(
        self, workspace_id: str, *, profiling: Mapping[str, Any] | None = None
    ) -> dict[str, Any]:
        """List the interactive terminals retained by a workspace."""
        return await self._request(
            "GET",
            workspace_id,
            "terminals",
            headers=self._profiling_headers(profiling),
            may_start=False,
        )

    async def suspend_terminals(self, workspace_id: str, *, job_id: str) -> dict[str, Any]:
        """Freeze every interactive terminal process tree in a workspace."""
        return await self._request(
            "POST",
            workspace_id,
            "terminals/suspend",
            json={"job_id": job_id},
            timeout=60,
            may_start=False,
        )

    async def resume_terminals(self, workspace_id: str, *, job_id: str) -> dict[str, Any]:
        """Resume retained interactive terminals after a protected phase."""
        return await self._request(
            "POST",
            workspace_id,
            "terminals/resume",
            json={"job_id": job_id},
            timeout=60,
            may_start=False,
        )

    async def resume_settled_terminals(self, workspace_id: str, *, job_id: str) -> dict[str, Any]:
        """Authoritatively resume terminals after the job can no longer retry."""
        return await self._request(
            "POST",
            workspace_id,
            "terminals/resume",
            json={"job_id": job_id},
            timeout=60,
            may_start=False,
        )

    async def stream_terminal(
        self,
        workspace_id: str,
        terminal_id: str,
        *,
        after: int,
        profiling: Mapping[str, Any] | None = None,
    ) -> SandboxManagerStream:
        """Open and validate a terminal SSE stream before public headers are sent."""
        client, response = await self._open_stream(
            f"/workspaces/{workspace_id}/terminals/{quote(terminal_id, safe='')}/stream",
            headers=self._profiling_headers(profiling),
            params={"after": str(after)},
        )
        return SandboxManagerStream(
            client, response, profiling_answer=answer_from_headers(response.headers)
        )

    async def create_ephemeral_sign_in(
        self,
        *,
        runtime_id: str,
        runtime_version: str | None = None,
        rows: int = 24,
        cols: int = 80,
    ) -> dict[str, Any]:
        """Start one disposable pre-task CLI sign-in container on this host."""
        return await self._call(
            "POST",
            "/subscription-sign-ins",
            route="ephemeral_sign_in_create",
            words=_WORKSPACE,
            json={
                "runtime_id": runtime_id,
                "runtime_version": runtime_version,
                "rows": rows,
                "cols": cols,
            },
            timeout=60,
        )

    async def stream_ephemeral_sign_in(
        self, session_id: str, *, after: int = 0
    ) -> SandboxManagerStream:
        """Open the SSE stream of one disposable pre-task CLI sign-in container."""
        client, response = await self._open_stream(
            f"/subscription-sign-ins/{quote(session_id, safe='')}/stream",
            headers=self._headers,
            params={"after": str(after)},
        )
        return SandboxManagerStream(client, response)

    async def send_ephemeral_sign_in_input(
        self, session_id: str, *, data_b64: str
    ) -> dict[str, Any]:
        """Write one base64-encoded keystroke chunk to a disposable sign-in PTY."""
        return await self._call(
            "POST",
            f"/subscription-sign-ins/{quote(session_id, safe='')}/input",
            route="ephemeral_sign_in_input",
            words=_WORKSPACE,
            json={"data": data_b64},
            timeout=15,
        )

    async def harvest_ephemeral_sign_in(self, session_id: str) -> dict[str, Any]:
        """Read the completed login file from a disposable sign-in container, which keeps it."""
        return await self._call(
            "POST",
            f"/subscription-sign-ins/{quote(session_id, safe='')}/harvest",
            route="ephemeral_sign_in_harvest",
            words=_WORKSPACE,
            timeout=60,
        )

    async def delete_ephemeral_sign_in(self, session_id: str) -> dict[str, Any]:
        """Cancel and remove a disposable pre-task CLI sign-in container."""
        return await self._call(
            "DELETE",
            f"/subscription-sign-ins/{quote(session_id, safe='')}",
            route="ephemeral_sign_in_delete",
            words=_WORKSPACE,
            timeout=60,
        )

    async def _open_stream(
        self, path: str, *, headers: dict[str, str], params: dict[str, str] | None = None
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

    async def workspace_archive(self, workspace_id: str) -> SandboxManagerStream:
        """Open the whole workspace as a gzipped tar, validated before headers are sent.

        The manager answers only once the archive is complete, under its own deadline.
        """
        await self._take_start_fence()
        client, response = await self._open_stream(
            f"/workspaces/{workspace_id}/archive", headers={**self._headers, **self._fence}
        )
        stated = response.headers.get("content-length", "")
        return SandboxManagerStream(
            client, response, content_length=int(stated) if stated.isdigit() else None
        )

    async def terminal_input(
        self, workspace_id: str, terminal_id: str, *, data: str
    ) -> dict[str, Any]:
        """Write base64-encoded bytes to an interactive terminal."""
        suffix = f"terminals/{quote(terminal_id, safe='')}/input"
        # A program may take a minute to read a large paste, and the manager then says how it ended.
        return await self._request(
            "POST",
            workspace_id,
            suffix,
            json={"data": data},
            timeout=75,
            places=workspace_id,
            may_start=False,
        )

    async def resize_terminal(
        self, workspace_id: str, terminal_id: str, *, rows: int, cols: int
    ) -> dict[str, Any]:
        """Resize an interactive terminal."""
        suffix = f"terminals/{quote(terminal_id, safe='')}/resize"
        return await self._request(
            "POST",
            workspace_id,
            suffix,
            json={"rows": rows, "cols": cols},
            places=workspace_id,
            may_start=False,
        )

    async def terminal_output(self, workspace_id: str, terminal_id: str) -> dict[str, Any]:
        """Read bounded private terminal output for a stored, redacted operation summary."""
        return storable_json(
            await self._request(
                "GET",
                workspace_id,
                f"terminals/{quote(terminal_id, safe='')}/output",
                places=workspace_id,
                may_start=False,
            )
        )

    async def delete_terminal(self, workspace_id: str, terminal_id: str) -> dict[str, Any]:
        """Kill an interactive terminal; the private operation is idempotent."""
        suffix = f"terminals/{quote(terminal_id, safe='')}"
        # Places of its own, as on the Sandbox Manager: a terminal closes while other requests wait.
        return await self._request(
            "DELETE", workspace_id, suffix, places=f"close {workspace_id}", may_start=False
        )

    @staticmethod
    def _encode_mounts(mounts: Sequence[Mapping[str, Any]] | None) -> str | None:
        if not mounts:
            return None
        return json.dumps(
            [
                {
                    "repo": m["repo"],
                    "mount_path": m["mount_path"],
                    "base_sha": m.get("base_sha"),
                    **({"closed": m["closed"]} if m.get("closed") else {}),
                }
                for m in mounts
            ],
            separators=(",", ":"),
        )

    async def git_metadata(
        self,
        workspace_id: str,
        base_sha: str | None = None,
        changes_limit: int | None = None,
        *,
        mounts: Sequence[Mapping[str, Any]] | None = None,
    ) -> dict[str, Any]:
        """Read a cheap revision and changed-path summary for the live workspace.

        More than ``changes_limit`` changes are counted instead of listed.
        """
        encoded_mounts = self._encode_mounts(mounts)
        params = {
            "metadata": "true",
            **({"base_sha": base_sha} if base_sha else {}),
            **({"mounts": encoded_mounts} if encoded_mounts else {}),
        }
        if changes_limit is not None:
            params["changes_limit"] = str(changes_limit)
        return await self._request(
            "GET", workspace_id, "git", params=params, timeout=GIT_READ_TIMEOUT_S, may_start=True
        )

    async def git(
        self,
        workspace_id: str,
        base_sha: str | None = None,
        *,
        mounts: Sequence[Mapping[str, Any]] | None = None,
    ) -> dict[str, Any]:
        """Read live status, base-relative diff, and recent commits."""
        encoded_mounts = self._encode_mounts(mounts)
        params: dict[str, str] = {}
        if base_sha:
            params["base_sha"] = base_sha
        if encoded_mounts:
            params["mounts"] = encoded_mounts
        return await self._request(
            "GET",
            workspace_id,
            "git",
            params=params or None,
            timeout=GIT_READ_TIMEOUT_S,
            may_start=True,
        )

    async def git_file(
        self,
        workspace_id: str,
        path: str,
        base_sha: str | None = None,
        *,
        mounts: Sequence[Mapping[str, Any]] | None = None,
    ) -> dict[str, Any]:
        """Read one file as the base commit has it, under the image bound."""
        encoded_mounts = self._encode_mounts(mounts)
        params = {
            "path": path,
            **({"base_sha": base_sha} if base_sha else {}),
            **({"mounts": encoded_mounts} if encoded_mounts else {}),
        }
        return await self._request(
            "GET",
            workspace_id,
            "git/file",
            params=params,
            timeout=GIT_READ_TIMEOUT_S,
            may_start=True,
        )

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

"""The protocol host: what the relay drives to reach one remote server.

It connects, discovers, calls, and normalizes a result into the bounded shape
the runtimes render. A stdio server runs in the task's sandbox instead.
"""

from __future__ import annotations

import asyncio
import contextlib
import hashlib
import json
from collections.abc import AsyncIterator, Awaitable, Callable, Mapping, Sequence
from dataclasses import dataclass, field, replace
from typing import Any
from weakref import WeakValueDictionary

from cloud_agent.logging_utils import get_logger
from cloud_agent.mcp import protocol
from cloud_agent.mcp.jsonrpc import MAX_MESSAGE_BYTES, JsonRpcError, MessageTooLarge
from cloud_agent.mcp.models import (
    CapabilitySnapshot,
    McpConnection,
    Transport,
)
from cloud_agent.mcp.pictures import Picture, picture_lane, smaller_pictures
from cloud_agent.mcp.transports import (
    SESSION_CLOSE_TIMEOUT_S,
    Allowance,
    RemoteTransportConfig,
    TransportError,
    connect_streamable,
    reading_at_most,
)
from cloud_agent.outbound.addresses import (
    EgressPolicy,
    normalize_url,
    protected_policy,
)
from cloud_agent_shared.log_context import bind
from cloud_agent_shared.storable_text import encodable_json, storable_text

logger = get_logger(__name__)

#: A larger text block is truncated, and larger binary or structured content left out: a tool result
#: goes into a model's context. A picture is made smaller first (``mcp.pictures``).
MAX_CONTENT_BYTES = 512 * 1024
#: All parts of one tool result together: a message of the usual largest size, less its envelope and
#: the texts that say what is left out.
MAX_RESULT_BYTES = MAX_MESSAGE_BYTES - 64 * 1024
MAX_CONTENT_BLOCKS = 64
SESSION_CHECK_TIMEOUT_S = 5.0
SESSION_REAP_DEADLINE_S = 5.0
#: The longest one discovery may take, connecting included. It is many requests, each bounded by the
#: connection's own timeout.
DISCOVERY_TIMEOUT_S = 240.0
_CLEANUP_CONCURRENCY = 8
#: How many times one call answers a server that asks for input.
_MAX_CONTINUATIONS = 3


class HostError(RuntimeError):
    """Raised when a host operation cannot proceed, with a diagnosis kind.

    The message may quote the server. It is stored with the connection, so what Postgres
    cannot store is replaced.
    """

    def __init__(self, message: str, *, kind: str = "unreachable") -> None:
        super().__init__(storable_text(message))
        self.kind = kind


def _unreadable(exc: Exception, *, connection_id: str) -> HostError:
    """The host error for a failure no handler anticipated.

    Its cause goes to the log alone: a server's reply produced it, and the message
    reaches a model's context.
    """
    logger.warning(
        "agent_mcp_unreadable_reply",
        extra={"event": "agent_mcp_unreadable_reply", "connection_id": connection_id},
        exc_info=exc,
    )
    return HostError("the server's reply could not be processed", kind="protocol_incompatible")


class ConnectionChanged(HostError):
    """Raised for a caller whose connection or credential is older than the open session's."""


class SandboxProgram(HostError):
    """Raised for a stdio connection: it runs in the task's sandbox, not here."""

    def __init__(self, connection_id: str) -> None:
        super().__init__(
            f"connection {connection_id} is a program that runs in the chat's sandbox, "
            "not through the MCP relay",
            kind="launch_failed",
        )


@dataclass(frozen=True)
class ContentBlock:
    """One normalized content block from a tool result."""

    type: str
    text: str = ""
    data: str = ""
    mime_type: str = ""
    uri: str = ""
    #: Told to the model rather than hidden from it.
    truncated: bool = False
    resource: dict[str, Any] | None = None
    metadata: dict[str, Any] = field(default_factory=dict)

    def as_dict(self) -> dict[str, Any]:
        """Render for the runtime."""
        payload: dict[str, Any] = {**self.metadata, "type": self.type}
        if self.type == "text":
            payload["text"] = self.text
        if self.type in {"image", "audio"}:
            payload["data"] = self.data
            payload["mimeType"] = self.mime_type
        if self.type == "resource":
            payload["resource"] = dict(self.resource or {})
        if self.type == "resource_link":
            payload["uri"] = self.uri
            payload.setdefault("name", self.uri)
            if self.mime_type:
                payload["mimeType"] = self.mime_type
        if self.truncated:
            payload["truncated"] = True
        return payload


def _left_out(items: Sequence[Any], what: str) -> tuple[ContentBlock, ...]:
    """The block that tells a reader how much of a long answer is missing, if any is."""
    count = len(items) - MAX_CONTENT_BLOCKS
    if count <= 0:
        return ()
    text = f"{count} of {len(items)} {what} left out: at most {MAX_CONTENT_BLOCKS} are passed on."
    return (ContentBlock(type="text", text=text),)


def _part_left_out(reason: HostError) -> ContentBlock:
    """The text that stands where one part of an answer cannot be passed on."""
    return ContentBlock(type="text", text=f"A part of this answer is left out: {reason}.")


class _Room:
    """How much of one tool result may still be passed on."""

    def __init__(self) -> None:
        self._left = MAX_RESULT_BYTES

    def take(self, part: Any) -> None:
        """Count ``part``, or refuse it because the result is full."""
        size = len(json.dumps(part, ensure_ascii=False).encode())
        if size > self._left:
            raise HostError("the whole result is larger than the platform limit")
        self._left -= size


def _require_one(parts: Sequence[Any], refused: Sequence[HostError]) -> None:
    """Raise the first refusal of an answer that has nothing else in it."""
    if refused and len(refused) == len(parts):
        raise refused[0]


@dataclass(frozen=True)
class ToolResult:
    """A normalized ``tools/call`` result; ``unsupported`` names the block types that were left out."""

    content: tuple[ContentBlock, ...] = ()
    structured: dict[str, Any] | None = None
    is_error: bool = False
    unsupported: tuple[str, ...] = ()

    def as_dict(self) -> dict[str, Any]:
        """Render for the relay's reply and for event payloads."""
        payload: dict[str, Any] = {
            "content": [block.as_dict() for block in self.content],
            "isError": self.is_error,
        }
        if self.structured is not None:
            payload["structuredContent"] = self.structured
        if self.unsupported:
            payload["unsupportedContent"] = list(self.unsupported)
        return payload


@dataclass(frozen=True)
class SessionKey:
    """Which member (``job:attempt``) and lease own one live session; it is never shared between them."""

    connection_id: str
    member: str
    owner_lease_generation: int = 0

    def handle(self) -> str:
        """A stable opaque handle for this member's session."""
        digest = hashlib.sha256(
            f"{self.connection_id}\x00{self.member}\x00{self.owner_lease_generation}".encode()
        ).hexdigest()
        return f"mcp1.{digest[:32]}"

    @property
    def job_attempt(self) -> tuple[str, str]:
        """Split the member back into its job and attempt parts."""
        job, _, attempt = self.member.partition(":")
        return job, attempt

    def supersedes(self, other: SessionKey) -> bool:
        """Whether this key replaces an older attempt or lease of the same job."""
        if self.connection_id != other.connection_id:
            return False
        if self.member == other.member:
            return self.owner_lease_generation > other.owner_lease_generation
        job, attempt = self.job_attempt
        other_job, other_attempt = other.job_attempt
        return (
            job == other_job
            and attempt.isdecimal()
            and other_attempt.isdecimal()
            and int(attempt) > int(other_attempt)
        )


@dataclass(eq=False)
class Session:
    """One open protocol session, with the transport that carries it."""

    key: SessionKey
    transport: Any
    handshake: protocol.Handshake
    #: Held while a result's pictures are made smaller, so that no session has two of the turns.
    picture_turn: asyncio.Lock = field(default_factory=asyncio.Lock, init=False, repr=False)
    _active_operations: int = field(default=0, init=False, repr=False)
    _retired: bool = field(default=False, init=False, repr=False)
    #: Whether the last request to end was answered with an HTTP error that may be the session's.
    _failed: bool = field(default=False, init=False, repr=False)
    _closed: bool = field(default=False, init=False, repr=False)
    _close_task: asyncio.Task[None] | None = field(default=None, init=False, repr=False)

    @property
    def ended(self) -> bool:
        """Whether its transport is closed, or closing."""
        return self._closed

    @property
    def busy(self) -> bool:
        """Whether a call still runs in it."""
        return self._active_operations > 0

    @property
    def reusable(self) -> bool:
        """Whether a later call can still use this transport."""
        return not self._closed and not self._retired

    async def aclose(self) -> None:
        """Finish bounded cleanup even when the disconnecting caller is cancelled."""
        if self._close_task is None:
            self._closed = True
            self._close_task = asyncio.create_task(self._cleanup())
        try:
            await asyncio.shield(self._close_task)
        except asyncio.CancelledError:
            await asyncio.shield(self._close_task)
            raise

    async def _cleanup(self) -> None:
        for operation in (self.transport.terminate, self.transport.aclose):
            with contextlib.suppress(Exception, asyncio.CancelledError):
                async with asyncio.timeout(SESSION_CLOSE_TIMEOUT_S):
                    await operation()

    async def retire(self) -> None:
        """Stop reuse after rotation while letting already dispatched calls finish."""
        self._retired = True
        if not self._active_operations:
            await self.aclose()

    @contextlib.asynccontextmanager
    async def using(self) -> AsyncIterator[None]:
        """Keep the transport alive, and raise every failure as a :class:`HostError`.

        The relay handles no other error. One that leaves the connection in an unknown
        state also retires the session. An HTTP error that is a whole answer does not: a
        browser's page or a login may be kept in the session. When the next request fails so
        too the session is retired, for a server that has lost it and says so in no known way.
        """
        if not self.reusable:
            raise HostError("the upstream session was replaced; start a new request")
        self._active_operations += 1
        failed_before = self._failed
        try:
            yield
            self._failed = False
        except HostError:
            raise
        except TransportError as exc:
            if exc.ends_session or (failed_before and self._failed and not exc.leaves_session):
                self._retired = True
            self._failed = self._failed or not exc.leaves_session
            raise HostError(str(exc), kind=exc.kind) from exc
        except protocol.ProtocolError as exc:
            self._retired = True
            raise HostError(str(exc), kind="protocol_incompatible") from exc
        except JsonRpcError as exc:
            self._failed = False
            raise HostError(str(exc), kind="protocol_incompatible") from exc
        except Exception as exc:
            self._retired = True
            raise _unreadable(exc, connection_id=self.key.connection_id) from exc
        finally:
            self._active_operations -= 1
            if self._retired and not self._active_operations:
                await self.aclose()


@dataclass(frozen=True)
class HostLimits:
    """Bounds applied to everything a server can send back."""

    max_content_bytes: int = MAX_CONTENT_BYTES


@dataclass(frozen=True)
class SessionFingerprint:
    """What a live session was opened with, compared because its key carries none of it."""

    secret: str | None
    credential_version: int
    config_revision: int
    authorization_epoch: int
    oauth_generation: int

    @classmethod
    def of(cls, connection: McpConnection, *, secret: str | None) -> SessionFingerprint:
        """Read the fingerprint of one connection as a caller offers it."""
        return cls(
            secret=secret,
            credential_version=connection.credential_version,
            config_revision=connection.config_revision,
            authorization_epoch=connection.authorization_epoch,
            oauth_generation=connection.oauth_generation,
        )

    def describes(self, connection: McpConnection, *, secret: str | None) -> bool:
        """Whether nothing has changed; a sign-in that was only begun has changed nothing yet."""
        now = SessionFingerprint.of(connection, secret=secret)
        return self == replace(now, oauth_generation=self.oauth_generation)

    def newer_than(self, connection: McpConnection) -> bool:
        """Whether ``connection`` was read before what this session was opened with."""
        return (
            self.config_revision > connection.config_revision
            or self.authorization_epoch > connection.authorization_epoch
            or self.credential_version > connection.credential_version
        )

    def same_right(self, connection: McpConnection) -> bool:
        """Whether only the token can have changed, not the address or the authorization."""
        return (
            self.config_revision == connection.config_revision
            and self.authorization_epoch == connection.authorization_epoch
        )

    def same_grant(self, connection: McpConnection) -> bool:
        """Whether a new token was issued for the same sign-in, and so for the same account.

        A sign-in moves the generation when it begins and when it is completed, so a refresh after
        one that was given up opens a new session once.
        """
        return self.same_right(connection) and self.oauth_generation == connection.oauth_generation


class McpHost:
    """Opens sessions and drives the protocol for one connection at a time."""

    def __init__(
        self,
        *,
        policy: Callable[[], EgressPolicy] | None = None,
        limits: HostLimits | None = None,
    ) -> None:
        self._policy = policy or protected_policy
        self._limits = limits or HostLimits()
        self._pictures = picture_lane()
        #: Held while a picture from a chat's sandbox is made smaller, so that no chat has two turns.
        self._chat_turns: WeakValueDictionary[str, asyncio.Lock] = WeakValueDictionary()
        self._sessions: dict[str, Session] = {}
        #: Replaced while calls ran in them, which they may finish, and what each was opened with.
        self._draining: dict[Session, SessionFingerprint | None] = {}
        self._closed = False
        self._opened_with: dict[str, SessionFingerprint] = {}
        self._session_locks: WeakValueDictionary[tuple[str, str], asyncio.Lock] = (
            WeakValueDictionary()
        )

    def _session_lock(self, key: SessionKey) -> asyncio.Lock:
        """Serialize lifecycle changes for one member, without blocking other members."""
        job, attempt = key.job_attempt
        identity = (key.connection_id, job if attempt.isdecimal() else key.member)
        return self._session_locks.setdefault(identity, asyncio.Lock())

    def session(self, key: SessionKey) -> Session | None:
        """The live session for one member, if any."""
        return self._sessions.get(key.handle())

    def session_keys(self) -> list[SessionKey]:
        """The key of every session open now."""
        return [session.key for session in (*self._sessions.values(), *self._draining)]

    async def open(
        self,
        connection: McpConnection,
        *,
        secret: str | None,
        key: SessionKey,
        still_in_force: Callable[[], Awaitable[None]] | None = None,
    ) -> Session:
        """Open one cached session, sharing a concurrent first connection attempt.

        ``still_in_force`` raises when ``connection`` and ``secret`` have been replaced or withdrawn.
        It is asked just before they are used, because the caller may have waited for its turn.
        """
        async with self._session_lock(key):
            return await self._open(
                connection, secret=secret, key=key, still_in_force=still_in_force
            )

    async def _open(
        self,
        connection: McpConnection,
        *,
        secret: str | None,
        key: SessionKey,
        still_in_force: Callable[[], Awaitable[None]] | None,
    ) -> Session:
        """Return the key's session while it still fits what the caller passed, or replace it.

        A refreshed token is given to the session that is open.

        A caller that read the connection before it changed never replaces a session opened after.
        """
        if self._closed:
            raise HostError("the MCP host is shutting down")
        if any(other.supersedes(key) for other in self.session_keys()):
            raise HostError("this MCP attempt has already been superseded")
        existing = self._sessions.get(key.handle())
        if existing is not None and self._still_describes(existing, connection, secret):
            return existing
        opened_with = self._opened_with.get(key.handle())
        if existing is not None and opened_with is not None and opened_with.newer_than(connection):
            raise ConnectionChanged("this MCP connection was changed; try the call again")
        if still_in_force is not None:
            await still_in_force()
        if (
            existing is not None
            and existing.reusable
            and opened_with is not None
            and opened_with.same_grant(connection)
        ):
            # The token goes with each request, and the server may keep a page or a login in the
            # session.
            existing.transport.renew_secret(secret)
            self._opened_with[key.handle()] = SessionFingerprint.of(connection, secret=secret)
            return existing
        if existing is not None:
            # Another sign-in and a repointed connection arrive under the same key.
            del self._sessions[key.handle()]
            self._draining[existing] = self._opened_with.pop(key.handle(), None)
            await existing.retire()
        await self._end_draining(key, unless=connection)
        await self._reap_superseded(key)
        transport, handshake = await self._connect(connection, secret=secret)
        session = Session(key=key, transport=transport, handshake=handshake)
        if self._closed:
            await session.aclose()
            raise HostError("the MCP host is shutting down")
        self._sessions[key.handle()] = session
        self._opened_with[key.handle()] = SessionFingerprint.of(connection, secret=secret)
        return session

    def _still_describes(
        self, session: Session, connection: McpConnection, secret: str | None
    ) -> bool:
        opened_with = self._opened_with.get(session.key.handle())
        return (
            session.reusable
            and opened_with is not None
            and opened_with.describes(connection, secret=secret)
        )

    async def _reap_superseded(self, key: SessionKey) -> None:
        """Close what this member's older attempts and leases held."""
        for session in (*self._sessions.values(), *self._draining):
            if key.supersedes(session.key):
                await self._close(session.key)

    async def close(self, key: SessionKey) -> None:
        """Close one session and forget it."""
        async with self._session_lock(key):
            await self._close(key)

    async def reap_inactive(self, is_live: Callable[[SessionKey], Awaitable[bool]]) -> int:
        """Release ended members, and sessions with a server the policy has come to refuse.

        Either ends the calls that still run in the session. One replaced meanwhile is left alone.
        """

        async def reap(session: Session) -> int:
            job_id, attempt = session.key.job_attempt
            with bind(job_id=job_id, attempt_id=int(attempt) if attempt.isdecimal() else None):
                try:
                    async with asyncio.timeout(SESSION_CHECK_TIMEOUT_S):
                        live = (
                            await is_live(session.key)
                            and not await session.transport.refused_by_policy()
                        )
                    if live and (session.reusable or session.busy):
                        return 0
                    async with asyncio.timeout(SESSION_CHECK_TIMEOUT_S):
                        async with self._session_lock(session.key):
                            if session in self._draining:
                                del self._draining[session]
                            elif self.session(session.key) is session:
                                del self._sessions[session.key.handle()]
                                self._opened_with.pop(session.key.handle(), None)
                            else:
                                return 0
                            await session.aclose()
                    return 1
                except Exception:
                    # A failed authority lookup is not evidence of revocation, nor is a slow name lookup
                    # evidence of a refusal.
                    logger.warning("agent_mcp_session_reap_failed", exc_info=True)
                    return 0

        self._draining = {item: opened for item, opened in self._draining.items() if not item.ended}
        sessions = [*self._draining, *self._sessions.values()]
        closed = 0
        checked = 0
        started = asyncio.get_running_loop().time()
        try:
            async with asyncio.timeout(SESSION_REAP_DEADLINE_S):
                for offset in range(0, len(sessions), _CLEANUP_CONCURRENCY):
                    batch = sessions[offset : offset + _CLEANUP_CONCURRENCY]
                    # Rotate before awaiting, so a cancelled batch cannot monopolize the next pass.
                    for session in batch:
                        handle = session.key.handle()
                        if self._sessions.get(handle) is session:
                            self._sessions[handle] = self._sessions.pop(handle)
                    checked += len(batch)
                    closed += sum(await asyncio.gather(*(reap(session) for session in batch)))
        except TimeoutError:
            logger.warning("agent_mcp_session_reap_timed_out")
        finally:
            logger.debug(
                "agent_mcp_session_reap_pass",
                extra={
                    "duration_seconds": asyncio.get_running_loop().time() - started,
                    "candidates": len(sessions),
                    "checked": checked,
                    "deferred": len(sessions) - checked,
                },
            )
        return closed

    async def aclose(self) -> None:
        """Finish bounded cleanup even when the disconnecting caller is cancelled."""
        self._closed = True
        sessions = [*self._sessions.values(), *self._draining]
        self._sessions.clear()
        self._draining.clear()
        self._opened_with.clear()
        self._pictures.close()
        for offset in range(0, len(sessions), _CLEANUP_CONCURRENCY):
            await asyncio.gather(
                *(session.aclose() for session in sessions[offset : offset + _CLEANUP_CONCURRENCY])
            )

    async def _close(self, key: SessionKey) -> None:
        session = self._sessions.pop(key.handle(), None)
        self._opened_with.pop(key.handle(), None)
        if session is not None:
            await session.aclose()
        await self._end_draining(key)

    async def _end_draining(self, key: SessionKey, *, unless: McpConnection | None = None) -> None:
        """Close the replaced sessions of this key, with the calls that still run in them.

        Only a routine credential refresh lets them finish: one opened with the address and the
        authorization of ``unless`` stays until its calls have ended.
        """
        ending = [
            session
            for session, opened in self._draining.items()
            if session.key == key
            and (session.ended or not (unless and opened and opened.same_right(unless)))
        ]
        for session in ending:
            del self._draining[session]
        for session in ending:
            await session.aclose()

    async def _connect(
        self, connection: McpConnection, *, secret: str | None
    ) -> tuple[Any, protocol.Handshake]:
        config = connection.config
        if config.transport is Transport.STDIO:
            raise SandboxProgram(connection.connection_id)
        if not config.url:
            raise HostError("this connection has no address", kind="unreachable")

        remote = RemoteTransportConfig(
            endpoint=normalize_url(config.url),
            auth=connection.auth,
            policy=self._policy,
            secret=secret,
        )
        try:
            return await connect_streamable(remote)
        except TransportError as exc:
            raise HostError(str(exc), kind=exc.kind) from exc
        except (JsonRpcError, protocol.ProtocolError) as exc:
            raise HostError(str(exc), kind="protocol_incompatible") from exc
        except Exception as exc:
            raise _unreadable(exc, connection_id=connection.connection_id) from exc

    async def discover(
        self,
        connection: McpConnection,
        *,
        secret: str | None,
        key: SessionKey,
        capability_revision: int,
    ) -> CapabilitySnapshot:
        """Open a session if needed and read everything the server offers, under one deadline.

        A session the deadline cut off is closed: a request was abandoned mid-flight.
        """
        deadline = asyncio.timeout(DISCOVERY_TIMEOUT_S)
        try:
            async with deadline:
                with reading_at_most(protocol.MAX_DISCOVERY_READ_BYTES):
                    session = await self.open(connection, secret=secret, key=key)
                    async with session.using():
                        return await protocol.discover(
                            session.transport,
                            session.handshake,
                            connection_id=connection.connection_id,
                            config_revision=connection.config_revision,
                            capability_revision=capability_revision,
                        )
        except TimeoutError as exc:
            if not deadline.expired():
                raise
            await self.close(key)
            raise HostError(
                f"the server did not finish listing what it offers within "
                f"{DISCOVERY_TIMEOUT_S:g} seconds",
                kind="unreachable",
            ) from exc

    async def call_tool(
        self,
        session: Session,
        *,
        name: str,
        arguments: Mapping[str, Any] | None = None,
        input_schema: Mapping[str, Any] | None = None,
        secret_in_force: Callable[[], Awaitable[str | None]] | None = None,
    ) -> ToolResult:
        """Call one tool, answering a bounded number of requests for input within one allowance.

        ``secret_in_force`` is what :class:`Allowance` asks before the call goes on after a wait.
        """
        allowance = Allowance(secret_in_force)
        base = {"name": name, "arguments": dict(arguments or {})}
        params: dict[str, Any] = base
        async with session.using():
            for _ in range(_MAX_CONTINUATIONS + 1):
                try:
                    result = await session.transport.request(
                        protocol.TOOLS_CALL,
                        params,
                        input_schema=input_schema,
                        allowance=allowance,
                    )
                except MessageTooLarge as exc:
                    return _ran_without_result(str(exc), exc)
                if not protocol.input_required(result):
                    return self._finished(result, await self._smaller_pictures(session, result))
                params = {**base, "inputResponses": _input_responses(result.get("inputRequests"))}
                # Echoed verbatim, never invented: an opaque value of the server's.
                if state := result.get("requestState"):
                    params["requestState"] = state
        raise HostError(
            f"the server kept asking for input after {_MAX_CONTINUATIONS} rounds",
            kind="protocol_incompatible",
        )

    async def read_resource(self, session: Session, *, uri: str) -> dict[str, Any]:
        """Read one resource, bounded and honestly rendered."""
        async with session.using():
            result = _writable(
                await session.transport.request(protocol.RESOURCES_READ, {"uri": uri})
            )
        if protocol.input_required(result):
            raise HostError(
                "this resource needs input from the user before it can be read",
                kind="protocol_incompatible",
            )
        contents = result.get("contents") if isinstance(result, Mapping) else None
        if not isinstance(contents, list):
            raise HostError("the server returned no content for that resource")
        refused: list[HostError] = []
        rendered: list[dict[str, Any]] = []
        for item in contents[:MAX_CONTENT_BLOCKS]:
            try:
                rendered.append(self._render_resource(item, fallback_uri=uri))
            except HostError as exc:
                refused.append(exc)
                rendered.append({"uri": uri, "text": _part_left_out(exc).text})
        _require_one(rendered, refused)
        return {
            "contents": rendered
            + [
                {"uri": uri, "text": block.text}
                for block in _left_out(contents, "resource contents")
            ],
        }

    async def get_prompt(
        self, session: Session, *, name: str, arguments: Mapping[str, Any] | None = None
    ) -> dict[str, Any]:
        """Fetch one prompt template's messages."""
        params: dict[str, Any] = {"name": name}
        if arguments:
            params["arguments"] = dict(arguments)
        async with session.using():
            result = _writable(await session.transport.request(protocol.PROMPTS_GET, params))
        if not isinstance(result, Mapping):
            raise HostError("the server's prompt reply is not an object")
        messages = result.get("messages")
        if not isinstance(messages, list):
            raise HostError("the server's prompt reply does not contain messages")
        refused: list[HostError] = []
        rendered: list[dict[str, Any]] = []
        for message in messages[:MAX_CONTENT_BLOCKS]:
            if not isinstance(message, Mapping) or message.get("role") not in {"user", "assistant"}:
                raise HostError("the server returned an invalid prompt message")
            content = self._render_part(message.get("content"), refused)
            if content is None:
                raise HostError("the server returned unsupported prompt content")
            rendered.append({"role": message["role"], "content": content.as_dict()})
        _require_one(rendered, refused)
        rendered.extend(
            {"role": "user", "content": block.as_dict()}
            for block in _left_out(messages, "prompt messages")
        )
        return {
            "description": str(result.get("description") or ""),
            "messages": rendered,
        }

    async def _smaller_pictures(self, session: Session, result: Any) -> dict[int, Picture]:
        """The large pictures in a result, made smaller, one answer of a session at a time."""
        content = result.get("content") if isinstance(result, Mapping) else None
        if not isinstance(content, list):
            return {}
        return await smaller_pictures(
            self._pictures, content[:MAX_CONTENT_BLOCKS], turn=session.picture_turn
        )

    async def smaller_picture(self, data: str, *, chat: str) -> Picture | None:
        """One large picture made smaller, for a server in the chat's own sandbox."""
        block = {"type": "image", "data": data}
        turn = self._chat_turns.setdefault(chat, asyncio.Lock())
        return (await smaller_pictures(self._pictures, [block], turn=turn)).get(0)

    def _finished(self, result: Any, pictures: Mapping[int, Picture]) -> ToolResult:
        """Render the result of a call that ran; one that cannot be passed on still says it ran.

        An error would read as a call that did not happen, and an agent that repeats a write
        makes it twice.
        """
        try:
            return self.render_result(result, pictures)
        except Exception as exc:
            reason = (
                str(exc) if isinstance(exc, HostError) else "the server's result could not be read"
            )
            is_error = isinstance(result, Mapping) and bool(result.get("isError"))
            return _ran_without_result(reason, exc, is_error=is_error)

    def render_result(
        self, result: Any, pictures: Mapping[int, Picture] | None = None
    ) -> ToolResult:
        """Normalize a ``tools/call`` result into the bounded shape runtimes see.

        ``pictures`` stand for the blocks at their places. A part that cannot be passed on is
        replaced by a text that says why. A result with nothing else in it raises.
        """
        result = _writable(result)
        if not isinstance(result, Mapping):
            return ToolResult(content=(ContentBlock(type="text", text=str(result or "")),))
        raw_content = result.get("content")
        items = raw_content if isinstance(raw_content, list) else []
        blocks: list[ContentBlock] = []
        unsupported: list[str] = []
        refused: list[HostError] = []
        room = _Room()
        for place, item in enumerate(items[:MAX_CONTENT_BLOCKS]):
            picture = (pictures or {}).get(place)
            if picture is not None:
                item = {**item, "data": picture.data, "mimeType": picture.mime_type}
            block = self._render_part(item, refused, room)
            if block is None:
                if isinstance(item, Mapping):
                    unsupported.append(str(item.get("type") or "unknown"))
                continue
            blocks.append(block)
            if picture is not None and picture.reduced and block.type == "image":
                blocks.append(ContentBlock(type="text", text=picture.reduced))
        structured = None
        if "structuredContent" in result:
            value = result["structuredContent"]
            # The 2026 revision permits any JSON value, but clients of the 2025 ones reject anything
            # but an object.
            structured = dict(value) if isinstance(value, Mapping) else {"result": value}
            serialized = json.dumps(structured, ensure_ascii=False)
            try:
                if self._oversized(serialized):
                    raise HostError(
                        "the server returned structured content larger than the platform limit"
                    )
                room.take(structured)
                # Some CLIs render only content.
                if len(blocks) == len(refused):
                    blocks.append(ContentBlock(type="text", text=serialized))
            except HostError as exc:
                structured = None
                refused.append(exc)
                blocks.append(_part_left_out(exc))
        _require_one(blocks, refused)
        blocks.extend(_left_out(items, "content blocks"))
        return ToolResult(
            content=tuple(blocks),
            structured=structured,
            is_error=bool(result.get("isError")),
            unsupported=tuple(unsupported),
        )

    def _render_part(
        self, item: Any, refused: list[HostError], room: _Room | None = None
    ) -> ContentBlock | None:
        """One content block, or the text that says why it is missing, noted in ``refused``."""
        try:
            block = self._render_content(item)
            if room is not None and block is not None:
                room.take(block.as_dict())
            return block
        except HostError as exc:
            refused.append(exc)
            return _part_left_out(exc)

    def _render_content(self, item: Any) -> ContentBlock | None:
        if isinstance(item, str):
            return self._bounded_text(item)
        if not isinstance(item, Mapping):
            return None
        block_type = str(item.get("type") or "")
        if block_type == "text":
            block = self._bounded_text(str(item.get("text") or ""))
            return replace(block, metadata=_only(item, "annotations", "_meta"))
        if block_type in ("image", "audio"):
            data = str(item.get("data") or "")
            if self._oversized(data):
                reason = "the server returned binary content larger than the platform limit"
                if block_type == "image":
                    reason += "; ask for a smaller picture, or for a part of the page"
                raise HostError(reason)
            return ContentBlock(
                type=block_type,
                data=data,
                mime_type=str(item.get("mimeType") or ""),
                metadata=_only(item, "annotations", "_meta"),
            )
        if block_type == "resource_link":
            return ContentBlock(
                type=block_type,
                uri=str(item.get("uri") or ""),
                mime_type=str(item.get("mimeType") or ""),
                metadata=_only(
                    item, "name", "title", "description", "size", "icons", "annotations", "_meta"
                ),
            )
        if block_type == "resource" and isinstance(item.get("resource"), Mapping):
            return ContentBlock(
                type="resource",
                resource=self._render_resource(item["resource"]),
                metadata=_only(item, "annotations", "_meta"),
            )
        return None

    def _render_resource(self, item: Any, *, fallback_uri: str = "") -> dict[str, Any]:
        if not isinstance(item, Mapping):
            raise HostError("the server returned invalid resource content")
        resource = dict(item)
        resource["uri"] = str(item.get("uri") or fallback_uri)
        if isinstance(item.get("text"), str):
            bounded = self._bounded_text(item["text"])
            resource["text"] = bounded.text
            if bounded.truncated:
                resource["truncated"] = True
        elif isinstance(item.get("blob"), str):
            if self._oversized(item["blob"]):
                raise HostError("the server returned binary content larger than the platform limit")
        else:
            raise HostError("the server returned resource content without text or a blob")
        return resource

    def _bounded_text(self, text: str) -> ContentBlock:
        if not self._oversized(text):
            return ContentBlock(type="text", text=text)
        kept = text.encode()[: self._limits.max_content_bytes].decode("utf-8", errors="ignore")
        return ContentBlock(type="text", text=kept, truncated=True)

    def _oversized(self, value: str) -> bool:
        return len(value.encode()) > self._limits.max_content_bytes


def ran_without_result(reason: str, *, is_error: bool = False) -> ToolResult:
    """What a reader is told of a call that ran and whose result cannot be passed on."""
    text = f"The tool ran, but its result is left out: {reason}."
    return ToolResult(content=(ContentBlock(type="text", text=text),), is_error=is_error)


def _ran_without_result(reason: str, cause: Exception, *, is_error: bool = False) -> ToolResult:
    logger.warning(
        "agent_mcp_result_left_out",
        extra={"event": "agent_mcp_result_left_out", "reason": reason},
        exc_info=cause,
    )
    return ran_without_result(reason, is_error=is_error)


def _writable(result: Any) -> Any:
    """A server's result as JSON in UTF-8 can carry it: half a surrogate pair or a NaN cannot be."""
    try:
        json.dumps(result, ensure_ascii=False, allow_nan=False).encode()
    except ValueError:
        # Repaired as one text: a walk over every value would hold up the event loop.
        text = encodable_json(json.dumps(result, ensure_ascii=False))
        return json.loads(text, parse_constant=lambda _number: None)
    return result


def _only(item: Mapping[str, Any], *keys: str) -> dict[str, Any]:
    return {key: item[key] for key in keys if key in item}


def _input_responses(requests: Any) -> dict[str, Any]:
    """Answer a server's requests for roots with none; refuse any other request."""
    asked = requests if isinstance(requests, Mapping) else {}
    if any(
        not isinstance(request, Mapping) or request.get("method") != protocol.ROOTS_LIST
        for request in asked.values()
    ):
        raise HostError(
            "the server asked for input this platform cannot supply", kind="protocol_incompatible"
        )
    return {str(key): {"roots": []} for key in asked}

"""The GitHub relay: git and ``gh`` in a sandbox speak as the owner, without the owner's token.

A sandbox resolves ``github.com`` and ``api.github.com`` to this relay and trusts a certificate
for those two names that only this deployment can sign. git and ``gh`` hold a residency's
``agh.`` placeholder, which this relay exchanges, on every request, for the owner's own GitHub
App user token, and only while that residency is serving a running, leased turn on an enrolled
host.

The owner's token is used only for the conversation's own repository and the reads of ``/user``
and ``/rate_limit``: GitHub cannot narrow a user token to one repository, so
:mod:`cloud_agent.source_control.github_relay_policy` does, and any other page goes to GitHub
with no credential. A write whose JSON body the relay checks goes to GitHub as the document the
checks read, written out again. Credentials the sandbox brought itself pass through untouched.
In GitHub's answer about the conversation's repository, the addresses of a list's other pages
name it by its name, so that they are asked for with the credential too.
"""

from __future__ import annotations

import asyncio
import base64
import binascii
import contextlib
import hashlib
import json
import re
import time
import zlib
from functools import partial
from http.cookiejar import CookieJar, DefaultCookiePolicy
from typing import TYPE_CHECKING, Any, Protocol

import httpx
from fastapi import APIRouter, Depends, Request
from fastapi.responses import JSONResponse, Response
from starlette.datastructures import Headers
from starlette.requests import ClientDisconnect

from cloud_agent.api._database_unavailable import RETRY_AFTER_SECONDS
from cloud_agent.api._github_relay_limits import (
    CALLER_MAX_REFUSED_PUSHES,
    MAX_IN_FLIGHT,
    MAX_REFUSED_PUSHES,
    RETRY_AFTER_S,
    RelayBusy,
    RelayLimits,
    RelaySlot,
)
from cloud_agent.api._github_relay_records import CreatedPullRequest, PullRequestRecords
from cloud_agent.api._relay_pool import limit_idle_connections
from cloud_agent.api._relay_response import RelayedAnswer
from cloud_agent.api.deps import get_agent_app_credentials, get_storage
from cloud_agent.logging_utils import get_logger
from cloud_agent.settings import application_name
from cloud_agent.source_control.github_app import GitHubAppError
from cloud_agent.source_control.github_relay_policy import (
    API_HOST,
    LFS_MEDIA_TYPE,
    MAX_PUSH_COMMAND_BYTES,
    RELAY_HOSTS,
    WEB_HOST,
    AnswerWithheld,
    Decision,
    Outcome,
    PushRefused,
    RefsRefused,
    check_lfs_request,
    check_pull_request_head,
    check_push_commands,
    check_ref_creation,
    decide,
    is_lfs_request,
    lfs_download_answer,
    links_by_name,
    push_refusal_answer,
    split_push_commands,
)
from cloud_agent.source_control.github_user_token import (
    UserTokenUnavailable,
    forget_revoked_token,
    user_access_token,
)
from cloud_agent.source_control.source_control import SourceControlError
from cloud_agent.tokens import InvalidAgentToken, SigningKeyMissing, parse_residency_github_token
from cloud_agent.workers.process_services import GitHubRelayServices, services_of
from cloud_agent.workers.stop_notice import STOP_NOTICE, ProcessStopping
from cloud_agent_shared import log_context
from cloud_agent_shared.json_values import count_values
from cloud_agent_shared.shared_protocol import is_residency_github_credential

if TYPE_CHECKING:
    from collections.abc import AsyncGenerator, AsyncIterator, Awaitable, Callable, Hashable

    from starlette.types import Receive, Scope, Send

    from cloud_agent.ports import GitHubRelayRepository, SourceControlRepository
    from cloud_agent.source_control.github_user_token import LiveUserToken

logger = get_logger("cloud_agent.github_relay")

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

#: Never forwarded to GitHub: each asks a server to treat the request as another method than the
#: policy decided on. Compared with ``_`` read as ``-``, since Rack files both under one key.
_METHOD_OVERRIDE_HEADERS = frozenset(
    {"x-http-method-override", "x-http-method", "x-method-override"}
)
#: What a request says of its body; dropped when the relay wrote the body out again.
_BODY_HEADERS = frozenset(
    {"content-type", "content-encoding", "content-length", "transfer-encoding"}
)

#: A push of a large repository can take minutes either way.
_UPSTREAM_TIMEOUT = httpx.Timeout(connect=15.0, read=600.0, write=600.0, pool=15.0)
#: Connections to GitHub, as many as requests admitted (``api._github_relay_limits``), so none
#: waits for one. Few idle ones are kept (``_relay_pool``): httpcore 1.0's pool walks every
#: connection per idle one, and keeping 150 made the next 150 requests take four seconds to
#: dispatch.
_UPSTREAM_LIMITS = httpx.Limits(
    max_connections=MAX_IN_FLIGHT, max_keepalive_connections=20, keepalive_expiry=5.0
)
_MAX_JSON_BODY = 1 << 20
#: Counted before it is decoded, which costs time for each value. The largest, a request for 100
#: Git LFS objects, holds about 300.
_MAX_JSON_VALUES = 25_000
#: How long such a body may take to arrive: carries the largest at 17 KB/s.
_JSON_BODY_DEADLINE_S = 60.0
#: The most of an answer about Git LFS objects held: ``git lfs`` asks for 100 at a time, at about
#: 1 KB each.
_MAX_LFS_ANSWER = 2 << 20
_PULL_REQUEST_URL = re.compile(
    r"https://github\.com/([A-Za-z0-9_.-]+/[A-Za-z0-9_.-]+)/pull/([0-9]+)"
)
#: The most of a push, as it arrives, held before its ref updates are whole; it also stops gzip
#: that inflates to nothing from growing what is held without end.
_MAX_PUSH_HEAD_BYTES = 2 * MAX_PUSH_COMMAND_BYTES
#: How long a push's ref updates may take to arrive; git writes them first, before the pack.
_PUSH_HEAD_DEADLINE_S = 60.0
#: The most of a refused push read and discarded: what GitHub takes in one push, and as long as
#: one may take to be sent there.
_MAX_REFUSED_PUSH_BYTES = 2 << 30
_REFUSED_PUSH_DEADLINE_S = 600.0
#: How long it may send nothing meanwhile, as while git packs.
_REFUSED_PUSH_IDLE_S = 60.0
#: A checked body that took longer than this to arrive goes on only if its turn is still running.
_TURN_FRESH_S = 1.0
#: The refused pushes being read, which no longer count toward the requests at GitHub.
_REFUSED_PUSHES = RelayLimits(per_caller=CALLER_MAX_REFUSED_PUSHES, total=MAX_REFUSED_PUSHES)
#: How long GitHub's acceptance of a token stands, so an endpoint that answers 401 does not
#: spend the owner's rate limit twice per request.
_TOKEN_ACCEPTED_S = 60.0
_TOKEN_ACCEPTED_MAX = 1024
#: What a renewal of the owner's token raises when GitHub's token endpoint fails for a moment.
_RENEWAL_FAILURES = (GitHubAppError, httpx.RequestError)
#: When each token was last accepted, by its digest and the monotonic clock.
_token_accepted: dict[str, float] = {}


class _RelayStorage(Protocol):
    github_relay: GitHubRelayRepository
    source_control: SourceControlRepository


def get_relay_client(request: Request) -> httpx.AsyncClient:
    """Dependency: the listener's upstream client."""
    return services_of(request.app, GitHubRelayServices).upstream


#: A test replaces it through :func:`get_limits`.
_LIMITS = RelayLimits()


def get_limits() -> RelayLimits:
    """Dependency: the process's requests at GitHub (``api._github_relay_limits``)."""
    return _LIMITS


#: A test replaces it through :func:`get_records`.
_RECORDS = PullRequestRecords()


def get_records() -> PullRequestRecords:
    """Dependency: the process's pull requests not recorded yet (``api._github_relay_records``)."""
    return _RECORDS


async def close_records() -> None:
    """Before the process stops: try each pull request not recorded yet once more."""
    await _RECORDS.close()


def relay_client(transport: httpx.AsyncBaseTransport | None = None) -> httpx.AsyncClient:
    """The client the relay forwards with: a pool of its own, and no cookies.

    It forwards every owner's requests with their tokens: a kept cookie would be sent with
    another owner's next request. ``transport`` replaces the network in a test.
    """
    client = httpx.AsyncClient(
        transport=transport,
        limits=_UPSTREAM_LIMITS,
        timeout=_UPSTREAM_TIMEOUT,
        cookies=CookieJar(policy=DefaultCookiePolicy(allowed_domains=[])),
    )
    return client if transport is not None else limit_idle_connections(client)


def _refusal(host: str, status: int, message: str) -> Response:
    """A refusal git or ``gh`` will show the agent as it is."""
    if host == API_HOST:
        return JSONResponse({"message": message}, status_code=status)
    return Response(message + "\n", status_code=status, media_type="text/plain")


def database_unavailable_response(scope: Scope) -> Response:
    """The relay's answer while its database is out of reach: a refusal to retry."""
    return _briefly_unavailable((Headers(scope=scope).get("host") or "").split(":", 1)[0].lower())


def _briefly_unavailable(host: str) -> Response:
    """A refusal that is this deployment's doing and not the credential's: try again."""
    return _try_again(host, "GitHub is briefly unavailable here. Try again shortly.")


def _try_again(host: str, message: str) -> Response:
    """A refusal that passes by itself, with when to try again."""
    response = _refusal(host, 503, message)
    response.headers["Retry-After"] = str(RETRY_AFTER_SECONDS)
    return response


class _PushRefusal(Response):
    """Refuse a push in the form its client asked for in ``head``, what arrived of the push.

    git may still be packing what it pushes. Answered at once, its connection would be idle and
    closed before the pack came, and git would report that instead of the refusal. So ``rest``,
    the body still to come, is read and discarded first. It is answered at once when too many
    pushes of ``chat`` or in all are being read, and when the process is told to stop. The
    request's place at GitHub has been given back by then.
    """

    def __init__(
        self,
        head: bytes,
        reason: str,
        *,
        chat: Hashable = None,
        rest: AsyncGenerator[bytes] | None = None,
    ) -> None:
        super().__init__(
            push_refusal_answer(head, reason),
            status_code=200,
            media_type="application/x-git-receive-pack-result",
        )
        self._chat = chat
        self._rest = rest

    async def __call__(self, scope: Scope, receive: Receive, send: Send) -> None:
        """Read what is left of the push, then send the refusal."""
        if self._rest is not None:
            with contextlib.suppress(RelayBusy):
                place = _REFUSED_PUSHES.admit(self._chat)
                try:
                    await _discard(self._rest)
                finally:
                    place.release()
        await super().__call__(scope, receive, send)


async def _discard(rest: AsyncGenerator[bytes]) -> None:
    """Read what is left of a refused push, until it ends or a bound is reached."""
    size = 0
    with contextlib.suppress(TimeoutError, ClientDisconnect, ProcessStopping):
        async with STOP_NOTICE.ends_wait(), asyncio.timeout(_REFUSED_PUSH_DEADLINE_S):
            while size <= _MAX_REFUSED_PUSH_BYTES:
                async with asyncio.timeout(_REFUSED_PUSH_IDLE_S):
                    chunk = await anext(rest, b"")
                if not chunk:
                    break
                size += len(chunk)


def _lfs_refusal(status: int, message: str) -> Response:
    """Refuse a Git LFS request the way ``git lfs`` shows: it prints only a JSON ``message``."""
    return JSONResponse({"message": message}, status_code=status, media_type=LFS_MEDIA_TYPE)


def _refused(host: str, decision: Decision) -> Response:
    """The policy's refusal, as the client that sent the request shows one."""
    if decision.lfs:
        return _lfs_refusal(403, decision.reason)
    return _refusal(host, 403, decision.reason)


async def _lfs_moved(response: Response, repo: str) -> Response:
    """GitHub's redirect of the conversation's repository, as a 403 that says what it means.

    ``git lfs`` would follow it to the new name, where the session has no credential.
    """
    if isinstance(response, RelayedAnswer):
        await response.close()
    return _lfs_refusal(
        403,
        f"{repo!r} was renamed or moved on GitHub, and this session has access under the old name "
        "only. Start a new chat with the repository's present name.",
    )


async def _lfs_without_401(response: Response) -> Response:
    """The 401 that a credential met, as a 403.

    ``git lfs`` answers a 401 with the credential it holds, again and without end.
    """
    said = (
        "GitHub asks for a credential it accepts for this Git LFS request. A session has one only "
        "for its own repository, at the address that ends in .git/info/lfs. If this is that "
        f"address, the chat's owner must reconnect GitHub in {application_name()}. If the "
        "repository was renamed or moved, start a new chat with its present name."
    )
    if isinstance(response, RelayedAnswer):
        await response.close()
    elif response.media_type == "text/plain":
        said = bytes(response.body).decode().strip()  # the relay's own refusal
    return _lfs_refusal(403, said)


def _presented_credential(header: str | None) -> str | None:
    """The credential a request carries, from ``gh`` (token) or git (Basic)."""
    if not header:
        return None
    scheme, _, value = header.partition(" ")
    scheme = scheme.lower()
    value = value.strip()
    if scheme in {"bearer", "token"}:
        return value or None
    if scheme == "basic":
        try:
            decoded = base64.b64decode(value, validate=True).decode()
        except (binascii.Error, UnicodeDecodeError):
            return None
        user, _, password = decoded.partition(":")
        return password or user or None
    return None


def _sent_path(request: Request) -> bytes:
    """The request's path as it was sent, with its escapes."""
    return (request.scope.get("raw_path") or b"").split(b"?", 1)[0]


def _unsafe_path(request: Request, host: str) -> bool:
    """Refuse a path that could name one repository, or one page, here and another at GitHub.

    The decision reads the decoded path and GitHub the encoded one, so the segments that name
    the repository may carry no escapes and no segment may be a dot segment. A ``#`` anywhere in
    the target is refused: GitHub would read the path without what follows it.
    """
    decoded = request.scope.get("path") or ""
    if any(segment in {".", ".."} for segment in decoded.split("/")):
        return True
    raw = _sent_path(request)
    if b"#" in raw or b"#" in (request.scope.get("query_string") or b""):
        return True
    naming = 4 if host == API_HOST else 3
    return any(b"%" in segment for segment in raw.split(b"/")[:naming])


def _upstream_url(request: Request, host: str) -> httpx.URL:
    """GitHub's URL for ``request``.

    Built from parts, so nothing in a path or query moves it to another host.
    """
    raw_path = _sent_path(request) or b"/"
    query = request.scope.get("query_string") or b""
    target = raw_path + (b"?" + query if query else b"")
    return httpx.URL(scheme="https", host=host).copy_with(raw_path=target)


def _busy(host: str, busy: RelayBusy) -> Response:
    """A request past the relay's bounds: refused at once, with when to try again."""
    response = _refusal(host, 429, str(busy))
    response.headers["Retry-After"] = str(RETRY_AFTER_S)
    return response


def _upstream_headers(
    request: Request, *, authorization: str | None, content_type: str | None, answer_read: bool
) -> dict[str, str]:
    """The request's headers as GitHub is sent them.

    Never this hop's, a method override or the caller's credential. With ``content_type``, the
    body is the relay's own. With ``answer_read``, the relay reads the answer, so GitHub may
    encode it only as the relay can decode it.
    """
    dropped = _METHOD_OVERRIDE_HEADERS | (
        _BODY_HEADERS if content_type is not None else frozenset()
    )
    headers = {
        name: value
        for name, value in request.headers.items()
        if name.lower() not in _HOP_HEADERS
        and name.lower().replace("_", "-") not in dropped
        and name.lower() != "authorization"
    }
    # The answer goes back encoded as GitHub sent it. httpx offers gzip for a request that names
    # no encoding, and plain curl, which names none, could not read the answer.
    headers.setdefault("accept-encoding", "identity")
    if answer_read:
        headers["accept-encoding"] = "gzip"
    if authorization is not None:
        headers["authorization"] = authorization
    if content_type is not None:
        headers["content-type"] = content_type
    return headers


def _downstream_headers(response: httpx.Response) -> dict[str, str]:
    return {
        name: value
        for name, value in response.headers.items()
        if name.lower() not in _HOP_HEADERS or name.lower() == "content-length"
    }


def _decoded_headers(response: httpx.Response) -> dict[str, str]:
    """Without the encoding and length GitHub sent, which a body that was read no longer has."""
    return {
        name: value
        for name, value in _downstream_headers(response).items()
        if name.lower() not in {"content-encoding", "content-length"}
    }


def _authorization_for(host: str, token: str) -> str:
    """Git authenticates with Basic, the REST API with a bearer token."""
    if host == WEB_HOST:
        basic = base64.b64encode(f"x-access-token:{token}".encode()).decode()
        return f"Basic {basic}"
    return f"Bearer {token}"


async def _checked_push_body(request: Request, chat: Hashable) -> AsyncIterator[bytes] | Response:
    """Read a push's ref updates, check them, then forward the body as it came.

    Only a decompressed copy of its head is read. Returns the body to forward, or the refusal of
    the push.
    """
    stream = request.stream()
    gzip = request.headers.get("content-encoding", "").lower() == "gzip"
    head = bytearray()
    try:
        async with asyncio.timeout(_PUSH_HEAD_DEADLINE_S):
            received = await _push_head(stream, head, gzip=gzip)
    except TimeoutError:
        return _PushRefusal(bytes(head), "the push's ref updates took too long to arrive")
    except RefsRefused as exc:
        return _PushRefusal(bytes(head), str(exc), chat=chat, rest=stream)
    except PushRefused as exc:
        return _PushRefusal(bytes(head), str(exc))

    async def body() -> AsyncIterator[bytes]:
        for chunk in received:
            yield chunk
        async for chunk in stream:
            yield chunk

    return body()


async def _push_head(stream: AsyncIterator[bytes], plain: bytearray, *, gzip: bool) -> list[bytes]:
    """The chunks of a push as received, through the end of its ref updates.

    ``plain`` gets what arrived, decompressed, also of a push that is refused.
    """
    inflater = zlib.decompressobj(16 + zlib.MAX_WBITS) if gzip else None
    received: list[bytes] = []
    size = 0
    # The size at which the head is next worth reading again. It doubles, because each read
    # starts from the first byte, on the loop every chat shares.
    read_at = 0
    read_size = -1

    def ref_updates_checked() -> bool:
        """Whether the whole command section has arrived, and is allowed."""
        nonlocal read_at, read_size
        read_size = len(plain)
        read_at = 2 * read_size
        split = split_push_commands(bytes(plain))
        if split is None:
            return False
        check_push_commands(split[0])
        return True

    async for chunk in stream:
        received.append(chunk)
        size += len(chunk)
        try:
            if inflater is not None:
                # A small body must not inflate to whatever it claims to hold.
                plain += inflater.decompress(chunk, MAX_PUSH_COMMAND_BYTES + 1 - len(plain))
            else:
                plain += chunk
        except zlib.error as exc:
            raise PushRefused("the push body is not valid gzip") from exc
        # Past either bound the ref updates are whole now, or they never will be.
        over = len(plain) > MAX_PUSH_COMMAND_BYTES or size > _MAX_PUSH_HEAD_BYTES
        if len(plain) < read_at and not over:
            continue
        if ref_updates_checked():
            return received
        if over:
            raise PushRefused("the push names more ref updates than this session may send")
    if read_size == len(plain) or not ref_updates_checked():
        raise PushRefused("the push ended before its ref updates did")
    return received


def _names_json(content_type: str) -> bool:
    """Whether a ``Content-Type`` is JSON: ``application/json`` or an ``application/*+json``."""
    media = content_type.split(";", 1)[0].strip().lower()
    return media == "application/json" or (
        media.startswith("application/") and media.endswith("+json")
    )


def _named_once(pairs: list[tuple[str, Any]]) -> dict[str, Any]:
    """A JSON object, refused if it names a key twice in any letter case.

    A check could read one of two such values where GitHub would read the other.
    """
    if len({key.casefold() for key, _ in pairs}) != len(pairs):
        raise PushRefused("the request body names a key twice")
    return dict(pairs)


class _BodyLate(Exception):
    """A body the relay holds to check did not all arrive by its deadline."""


async def _bounded_json(request: Request) -> tuple[Any, bytes]:
    """The request's JSON document, read up to the bound, and the bytes GitHub is sent.

    GitHub is sent the document written out again, so it reads what the relay's checks read.
    Raises :class:`PushRefused` for a body refused, and :class:`_BodyLate` for one not all
    arrived by :data:`_JSON_BODY_DEADLINE_S`.
    """
    content_type = request.headers.get("content-type")
    if content_type is not None and not _names_json(content_type):
        raise PushRefused("the request body must be sent as JSON (Content-Type: application/json)")
    declared = request.headers.get("content-length", "")
    if declared.isdigit() and int(declared) > _MAX_JSON_BODY:
        raise PushRefused("the request body is too large")
    body = bytearray()
    try:
        async with asyncio.timeout(_JSON_BODY_DEADLINE_S):
            async for chunk in request.stream():
                body += chunk
                if len(body) > _MAX_JSON_BODY:
                    raise PushRefused("the request body is too large")
    except TimeoutError:
        raise _BodyLate from None
    try:
        text = body.decode("utf-8-sig")
        if count_values(text) > _MAX_JSON_VALUES:
            raise PushRefused(f"the request body holds more than {_MAX_JSON_VALUES:,} JSON values")
        document = json.loads(text or "{}", object_pairs_hook=_named_once)
        return document, json.dumps(document, allow_nan=False).encode()
    except (ValueError, RecursionError) as exc:
        raise PushRefused("the request body is not JSON") from exc


async def _token_refused(http: httpx.AsyncClient | None, token: str) -> bool:
    """Whether GitHub refuses the token itself, asked where any live token is accepted.

    Some endpoints answer 401 to every user token, so a 401 alone does not say so.
    """
    digest = hashlib.sha256(token.encode()).hexdigest()
    accepted = _token_accepted.get(digest)
    if accepted is not None and time.monotonic() - accepted < _TOKEN_ACCEPTED_S:
        return False
    client = http if http is not None else relay_client()
    try:
        answer = await client.get(
            f"https://{API_HOST}/user",
            headers={"authorization": f"Bearer {token}", "accept": "application/vnd.github+json"},
            timeout=_UPSTREAM_TIMEOUT,
            follow_redirects=False,
        )
    except httpx.HTTPError:
        return False
    finally:
        if http is None:
            await client.aclose()
    if answer.status_code == 401:
        _token_accepted.pop(digest, None)
        return True
    if answer.status_code == 200:
        if len(_token_accepted) >= _TOKEN_ACCEPTED_MAX:
            _token_accepted.clear()
        _token_accepted[digest] = time.monotonic()
    return False


@router.api_route(
    "/{path:path}",
    methods=["GET", "HEAD", "POST", "PUT", "PATCH", "DELETE"],
    include_in_schema=False,
)
async def relay(
    path: str,
    request: Request,
    store: _RelayStorage | None = Depends(get_storage),
    app_credentials: Any = Depends(get_agent_app_credentials),
    http: httpx.AsyncClient | None = Depends(get_relay_client),
    limits: RelayLimits = Depends(get_limits),
    records: PullRequestRecords = Depends(get_records),
) -> Response:
    """Forward one request to GitHub as the conversation's owner, as nobody, or not at all."""
    del path  # The decision reads the decoded path from the request itself.
    response = await _relayed(request, store, app_credentials, http, limits, records)
    if (
        response.status_code == 401
        # Without a credential, a 401 makes ``git lfs`` ask its helper for one.
        and "authorization" in request.headers
        and is_lfs_request(
            path=request.scope.get("path") or "", accept=request.headers.get("accept", "")
        )
    ):
        return await _lfs_without_401(response)
    return response


async def _relayed(
    request: Request,
    store: _RelayStorage | None,
    app_credentials: Any,
    http: httpx.AsyncClient | None,
    limits: RelayLimits,
    records: PullRequestRecords,
) -> Response:
    """GitHub's answer to the request, or the relay's refusal of it."""
    host = (request.headers.get("host") or "").split(":", 1)[0].lower()
    if host not in RELAY_HOSTS:
        return _refusal(host, 421, "This relay serves github.com and api.github.com only.")
    if _unsafe_path(request, host):
        return _refusal(host, 400, "Encoded or dot path segments, and fragments, are not relayed.")

    presented = _presented_credential(request.headers.get("authorization"))
    if presented is not None and not is_residency_github_credential(presented):
        # The owner's own credential, injected on purpose: as sent.
        return await _forward_as_sent(
            request,
            http,
            limits,
            None,
            host=host,
            authorization=request.headers.get("authorization"),
        )
    if presented is None:
        # git asks its credential helper only after GitHub says it must.
        return await _forward_as_sent(request, http, limits, None, host=host, authorization=None)

    try:
        residency = parse_residency_github_token(presented)
    except InvalidAgentToken:
        return _refusal(host, 401, "This GitHub credential is not one this relay issued.")
    except SigningKeyMissing:
        # Not a 401, for which git drops the credential and asks for another.
        return _briefly_unavailable(host)
    key = (residency["thread_id"], residency["residency_generation"])
    if store is None:
        return _refusal(host, 503, "GitHub is unavailable without a configured database.")
    caller = await store.github_relay.resolve_github_caller(
        thread_id=residency["thread_id"],
        residency_generation=residency["residency_generation"],
    )
    if caller is None:
        return _refusal(
            host, 401, "This chat has no running turn, so it cannot reach GitHub as its owner."
        )
    log_context.add(
        job_id=caller.get("job_id"),
        attempt_id=caller.get("attempt_id"),
        thread_id=caller.get("thread_id"),
    )

    decision = decide(
        host=host,
        method=request.method,
        path=request.scope.get("path") or "",
        # Read as bytes: a query that is not UTF-8 is refused at the forward.
        query=(request.scope.get("query_string") or b"").decode("latin-1"),
        session_repo=caller.get("repo"),
        session_repos=caller.get("repos") or (),
    )
    if decision.outcome is Outcome.REFUSE:
        _log_refusal(caller, request.method, host)
        return _refused(host, decision)
    if decision.outcome is Outcome.ANONYMOUS:
        return await _forward_as_sent(request, http, limits, key, host=host, authorization=None)

    token = await _owner_token(host, caller, store, app_credentials)
    if isinstance(token, Response):
        return token
    return await _forward_as_owner(
        request, http, store, caller, decision, host, token, limits=limits, key=key, records=records
    )


async def _owner_token(
    host: str, caller: dict[str, Any], store: _RelayStorage, app_credentials: Any
) -> LiveUserToken | Response:
    """The owner's GitHub token, or the refusal of a request that cannot have it."""
    if app_credentials is None:
        return _refusal(host, 503, "GitHub is not configured on this deployment.")
    try:
        token = await _token_or_the_stored_one(
            str(caller["user_id"]), store=store.source_control, app_credentials=app_credentials
        )
    except (UserTokenUnavailable, *_RENEWAL_FAILURES):
        return _try_again(host, "The owner's GitHub token is being renewed. Try again.")
    except SourceControlError:
        # It does not pass by itself. Connecting again stores a token under the present key.
        logger.error(
            "agent_github_relay_token_unreadable",
            extra={
                "event": "agent_github_relay_token_unreadable",
                "thread_id": caller["thread_id"],
                "job_id": caller["job_id"],
            },
            exc_info=True,
        )
        return _refusal(
            host,
            403,
            "This deployment cannot read the stored GitHub connection of this chat's owner. The "
            f"owner must disconnect GitHub in {application_name()} and connect it again. If that "
            "does not help, an administrator must check the deployment's encryption key.",
        )
    if token is None:
        return _refusal(
            host,
            403,
            "The owner of this chat has not connected GitHub, or must reconnect it, "
            f"in {application_name()} before this chat can act on GitHub as them.",
        )
    return token


async def _token_or_the_stored_one(
    user_id: str, *, store: SourceControlRepository, app_credentials: Any
) -> LiveUserToken | None:
    """The owner's token: renewed when due, or the stored one while it works if that fails.

    Only the caller that started a failed renewal is told of it. It asks once more: the failed
    attempt holds its lease a while longer, so that answer sends GitHub nothing and is the stored
    token until it lapses, as for every other caller.
    """
    try:
        return await user_access_token(user_id, store=store, app_credentials=app_credentials)
    except _RENEWAL_FAILURES:
        logger.warning(
            "agent_github_relay_token_renewal_failed",
            extra={"event": "agent_github_relay_token_renewal_failed"},
            exc_info=True,
        )
    return await user_access_token(user_id, store=store, app_credentials=app_credentials)


def _log_refusal(caller: dict[str, Any], method: str, host: str) -> None:
    """Record, for the operator, that the policy or a body check refused a request."""
    logger.info(
        "agent_github_relay_refused",
        extra={
            "event": "agent_github_relay_refused",
            "thread_id": caller["thread_id"],
            "job_id": caller["job_id"],
            "method": method,
            "host": host,
        },
    )


async def _forward_as_owner(
    request: Request,
    http: httpx.AsyncClient | None,
    store: _RelayStorage,
    caller: dict[str, Any],
    decision: Decision,
    host: str,
    token: LiveUserToken,
    *,
    limits: RelayLimits,
    key: tuple[str, int],
    records: PullRequestRecords,
) -> Response:
    # Taken before any of the body is read, so a body held while it arrives counts toward the
    # caller's share.
    try:
        slot = limits.admit(key)
    except RelayBusy as busy:
        return _busy(host, busy)
    started = time.monotonic()
    try:
        content, refusal = await _checked_body(request, caller, decision, host)
        if refusal is None and time.monotonic() - started > _TURN_FRESH_S:
            refusal = await _turn_ended(store, caller, key, host)
    except BaseException:
        slot.release()
        raise
    if refusal is not None:
        slot.release()
        return refusal

    response = await _forward(
        request,
        http,
        slot,
        host=host,
        authorization=_authorization_for(host, token.value),
        content=content,
        content_type=_checked_body_type(decision),
        buffer=decision.records_pull_request,
        read=partial(_lfs_answer, caller, token.value) if decision.inspect_lfs else None,
    )
    try:
        if response.status_code == 401 and await _token_refused(http, token.value):
            # Forgotten, so the owner reconnects.
            await forget_revoked_token(str(caller["user_id"]), token, store=store.source_control)
        if host == API_HOST and decision.repo is not None and "link" in response.headers:
            # The one there is: ``_downstream_headers`` joins several of GitHub's.
            response.headers["link"] = links_by_name(
                response.headers["link"], _sent_path(request).decode("latin-1")
            )
    except BaseException:
        if isinstance(response, RelayedAnswer):
            await response.close()
        raise
    target_repo = str(decision.repo or caller.get("repo") or "")
    if decision.lfs and 300 <= response.status_code < 400:
        return await _lfs_moved(response, target_repo)
    if decision.records_pull_request and response.status_code == 201:
        created = _created_pull_request(caller, response, repo=target_repo)
        if created is not None:
            await records.record(store, created)
    return response


async def _turn_ended(
    store: _RelayStorage, caller: dict[str, Any], key: tuple[str, int], host: str
) -> Response | None:
    """The refusal of a request whose turn is no longer ``caller``'s, or ``None``."""
    thread_id, residency_generation = key
    now = await store.github_relay.resolve_github_caller(
        thread_id=thread_id, residency_generation=residency_generation
    )
    if now == caller:
        return None
    return _refusal(
        host,
        401,
        "This chat's turn ended or changed while the request arrived, so it was not sent to GitHub.",
    )


def _checked_body_type(decision: Decision) -> str | None:
    """What a body the relay wrote out again is sent as; ``None`` for the request's own."""
    if decision.inspect_lfs:
        return LFS_MEDIA_TYPE
    return "application/json" if decision.inspect_json else None


async def _lfs_answer(caller: dict[str, Any], token: str, answer: httpx.Response) -> Response:
    """GitHub's answer to a Git LFS download, written out again from what may be relayed."""
    try:
        body = bytearray()
        async for chunk in answer.aiter_bytes():
            body += chunk
            if len(body) > _MAX_LFS_ANSWER:
                raise AnswerWithheld(
                    "GitHub's answer about these Git LFS objects is too large to be passed on. Ask "
                    "for fewer at a time (git config lfs.transfer.batchSize)."
                )
        if answer.is_success:
            return Response(
                lfs_download_answer(bytes(body), token=token),
                status_code=answer.status_code,
                media_type=LFS_MEDIA_TYPE,
            )
    except httpx.HTTPError:
        return _lfs_refusal(
            502, "GitHub's answer about these Git LFS objects broke off. Try again."
        )
    except AnswerWithheld as exc:
        logger.warning(
            "agent_github_relay_lfs_answer_withheld",
            extra={
                "event": "agent_github_relay_lfs_answer_withheld",
                "thread_id": caller["thread_id"],
                "job_id": caller["job_id"],
            },
        )
        return _lfs_refusal(502, str(exc))
    # ``git lfs`` reads a body below 400 as an answer.
    return Response(
        bytes(body) if answer.is_error else b"",
        status_code=answer.status_code,
        headers=_decoded_headers(answer),
    )


async def _checked_body(
    request: Request, caller: dict[str, Any], decision: Decision, host: str
) -> tuple[AsyncIterator[bytes] | bytes | None, Response | None]:
    """The checked body GitHub is sent, ``None`` for the request's own; or the refusal."""
    if decision.inspect_push:
        checked = await _checked_push_body(request, caller["thread_id"])
        if not isinstance(checked, Response):
            return checked, None
        logger.info(
            "agent_github_relay_push_refused",
            extra={
                "event": "agent_github_relay_push_refused",
                "thread_id": caller["thread_id"],
                "job_id": caller["job_id"],
            },
        )
        return None, checked
    if not decision.inspect_json:
        return None, None
    status = 403 if decision.inspect_ref_creation else 400
    try:
        document, written = await _bounded_json(request)
        status = 403
        if decision.inspect_ref_creation:
            check_ref_creation(document.get("ref") if isinstance(document, dict) else None)
        if decision.records_pull_request:
            check_pull_request_head(document, str(decision.repo or caller.get("repo") or ""))
        if decision.inspect_lfs:
            check_lfs_request(document)
    except _BodyLate:
        return None, _refusal(host, 408, "The request body did not arrive in time.")
    except PushRefused as exc:
        _log_refusal(caller, request.method, host)
        if decision.lfs:
            return None, _lfs_refusal(status, str(exc))
        return None, _refusal(host, status, str(exc))
    return written, None


def _pull_request_page(url: object, repo: str, number: int) -> str:
    """``url``, which the chat shows as a link, if it is GitHub's page for that pull request."""
    page = _PULL_REQUEST_URL.fullmatch(url) if isinstance(url, str) else None
    if page is None or page[1].casefold() != repo.casefold() or page[2] != str(number):
        raise ValueError("not the page of this pull request in the conversation's repository")
    return page[0]


def _created_pull_request(
    caller: dict[str, Any], response: Response, *, repo: str | None = None
) -> CreatedPullRequest | None:
    """The pull request GitHub's answer describes, or ``None`` for an answer that names none."""
    target_repo = str(repo or caller.get("repo") or "")
    try:
        created = json.loads(bytes(response.body))
        number = int(created["number"])
        return CreatedPullRequest(
            thread_id=str(caller["thread_id"]),
            job_id=str(caller["job_id"]),
            user_id=str(caller["user_id"]),
            repo=target_repo,
            number=number,
            url=_pull_request_page(created["html_url"], target_repo, number),
            head_ref=str((created.get("head") or {}).get("ref") or ""),
            base_ref=str((created.get("base") or {}).get("ref") or ""),
            draft=bool(created.get("draft")),
        )
    except (ValueError, KeyError, TypeError, AttributeError):
        logger.warning(
            "agent_github_relay_pull_request_unreadable",
            extra={"event": "agent_github_relay_pull_request_unreadable"},
        )
        return None


async def _forward_as_sent(
    request: Request,
    http: httpx.AsyncClient | None,
    limits: RelayLimits,
    caller: Hashable | None,
    *,
    host: str,
    authorization: str | None,
) -> Response:
    """Take one of ``caller``'s places at GitHub, then forward the request, body as it comes."""
    try:
        slot = limits.admit(caller)
    except RelayBusy as busy:
        return _busy(host, busy)
    return await _forward(request, http, slot, host=host, authorization=authorization)


async def _forward(
    request: Request,
    http: httpx.AsyncClient | None,
    slot: RelaySlot,
    *,
    host: str,
    authorization: str | None,
    content: AsyncIterator[bytes] | bytes | None = None,
    content_type: str | None = None,
    buffer: bool = False,
    read: Callable[[httpx.Response], Awaitable[Response]] | None = None,
) -> Response:
    """Send the request to GitHub and stream GitHub's answer back unchanged.

    ``slot`` is given back once the answer has been relayed, or the request refused or failed.
    ``content`` replaces the body, and ``content_type`` all the request said of it.
    ``read`` makes the response from GitHub's answer, in place of the answer itself.
    """
    try:
        url = _upstream_url(request, host)
    except (httpx.InvalidURL, UnicodeDecodeError):
        slot.release()
        return _refusal(host, 400, "This request's path is not one the relay forwards.")
    client = http if http is not None else relay_client()
    owned = http is None
    if content is None and request.method not in {"GET", "HEAD"}:
        content = request.stream()
    try:
        upstream = client.build_request(
            request.method,
            url,
            headers=_upstream_headers(
                request,
                authorization=authorization,
                content_type=content_type,
                answer_read=buffer or read is not None,
            ),
            content=content,
            timeout=_UPSTREAM_TIMEOUT,
        )
        answer = await client.send(upstream, stream=True, follow_redirects=False)
    except BaseException as exc:
        slot.release()
        if owned:
            await client.aclose()
        if isinstance(exc, httpx.HTTPError):
            return _refusal(host, 502, "GitHub could not be reached from the relay.")
        raise

    async def close() -> None:
        try:
            await answer.aclose()
            if owned:
                await client.aclose()
        finally:
            slot.release()

    if read is not None:
        try:
            return await read(answer)
        finally:
            await close()
    if buffer:
        try:
            body = await answer.aread()
        except httpx.HTTPError:
            # The request arrived, so what it asked for may have been done.
            return _refusal(
                host,
                502,
                "GitHub's answer broke off, so the request may have been carried out. Before "
                "creating a pull request again, list the open ones.",
            )
        finally:
            await close()
        return Response(body, status_code=answer.status_code, headers=_decoded_headers(answer))
    return RelayedAnswer(
        answer.aiter_raw(),
        status_code=answer.status_code,
        headers=_downstream_headers(answer),
        on_end=close,
    )

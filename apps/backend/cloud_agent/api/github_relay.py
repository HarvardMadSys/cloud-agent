"""The GitHub relay: git and ``gh`` in a sandbox speak as the owner, without the owner's token.

A sandbox resolves ``github.com`` and ``api.github.com`` to this relay and
trusts a certificate for those two names that only this deployment can sign
(the relay's listener terminates TLS). git and ``gh`` there hold a
residency's ``agh.`` placeholder (:func:`cloud_agent.tokens.mint_residency_github_token`),
which GitHub itself refuses. This relay exchanges it, on every request, for
the conversation owner's own GitHub App user token, and forwards the request
to GitHub.

**The placeholder is fenced like the MCP relay's credential.** It names a
residency, and buys something only while that residency is the chat's hot one
and is serving a running, leased, unstopped turn on an enrolled host
(``GitHubRelayRepository.resolve_github_caller``). Stop, a superseded attempt,
a rotated residency or a removed host take effect on the next request, with
nothing to revoke.

**The owner's token is used only for the conversation's own repository**, and
for the reads of ``/user`` and ``/rate_limit`` that ``gh`` makes first. GitHub
cannot narrow a user token to one repository, so
:mod:`cloud_agent.source_control.github_relay_policy` does: a request about any
other repository, or any other page, goes to GitHub with no credential at all.
The policy refuses GraphQL, which can name any repository, and in the
conversation's repository what a session may not do there: deleting a branch
or a tag, pushing or creating any ref but a branch, an API write it does not
list, reading the repository's administration and secrets or its security
alerts and advisories, comparing with another repository, an API path with an
empty or a dot segment, also as a lenient router would read it, or a
backslash, and anything but git's smart HTTP protocol at its Git address.
Before any credential is looked at, a path with a dot segment, a request with
a fragment, or a path with an escape in the segments that name a repository,
is refused here (:func:`_unsafe_path`).

**GitHub is sent the body that was checked.** A write whose JSON body the
relay checks (creating a ref or a pull request) goes to GitHub as the document
the checks read, written out again, never as the bytes it came as
(:func:`_bounded_json`). Such a write is refused with a query string, as
another type than JSON, or naming a key twice: GitHub could read any of them
as saying what the checked document does not.

**Each caller has a share of the connections to GitHub.** A request holds one
from before any of its body is read until its answer has been relayed, so a
residency may have ``CALLER_MAX_IN_FLIGHT`` at once, the requests that present
no placeholder share half the pool, and a request past either, or past the
pool, is answered 429 at once (``api._github_relay_limits``). A body the relay
holds to check must arrive by a deadline: a JSON body that has not is answered
408, a push whose ref updates have not is refused.

**Name resolution is a convenience, not the boundary.** A sandbox may reach
GitHub's real addresses over the public egress, but it holds no GitHub
credential to reach them with: the only one is the placeholder, and only this
relay accepts it.

**Credentials the sandbox brought itself pass through untouched.** An owner
may deliberately inject a token of their own through an environment; that
request is forwarded as sent, exactly as it would have gone directly.
"""

from __future__ import annotations

import asyncio
import base64
import binascii
import hashlib
import json
import re
import time
import zlib
from http.cookiejar import CookieJar, DefaultCookiePolicy
from typing import TYPE_CHECKING, Any, Protocol

import httpx
from fastapi import APIRouter, Depends, Request
from fastapi.responses import JSONResponse, Response
from starlette.datastructures import Headers

from cloud_agent.api._database_unavailable import RETRY_AFTER_SECONDS
from cloud_agent.api._github_relay_limits import (
    MAX_IN_FLIGHT,
    RETRY_AFTER_S,
    RelayBusy,
    RelayLimits,
    RelaySlot,
)
from cloud_agent.api._relay_response import RelayedAnswer
from cloud_agent.api.deps import get_agent_app_credentials, get_storage
from cloud_agent.logging_utils import get_logger
from cloud_agent.settings import application_name
from cloud_agent.source_control.github_relay_policy import (
    API_HOST,
    MAX_PUSH_COMMAND_BYTES,
    RELAY_HOSTS,
    WEB_HOST,
    Decision,
    Outcome,
    PushRefused,
    check_push_commands,
    check_ref_creation,
    decide,
    split_push_commands,
)
from cloud_agent.source_control.github_user_token import (
    UserTokenUnavailable,
    forget_revoked_token,
    user_access_token,
)
from cloud_agent.tokens import InvalidAgentToken, SigningKeyMissing, parse_residency_github_token
from cloud_agent_shared.shared_protocol import is_residency_github_credential

if TYPE_CHECKING:
    from collections.abc import AsyncIterator, Hashable

    from starlette.types import Scope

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

#: Never forwarded to GitHub: each asks a server to treat the request as
#: another method than the one the policy decided on. A name is compared with
#: each ``_`` read as ``-``, since Rack and other CGI-style servers file
#: ``X_HTTP_Method_Override`` and ``X-HTTP-Method-Override`` under one key.
_METHOD_OVERRIDE_HEADERS = frozenset(
    {"x-http-method-override", "x-http-method", "x-method-override"}
)
#: What a request says of its body. A body the relay wrote out again goes with
#: none of the request's: the relay names its type, and httpx counts its length.
_BODY_HEADERS = frozenset(
    {"content-type", "content-encoding", "content-length", "transfer-encoding"}
)

#: A push of a large repository can take minutes either way; a stalled
#: connection still ends.
_UPSTREAM_TIMEOUT = httpx.Timeout(connect=15.0, read=600.0, write=600.0, pool=15.0)
#: Connections to GitHub. A clone, fetch or push holds one for as long as it
#: runs, and this process forwards every running turn's git and gh: at httpx's
#: default of 100, the next request waited up to the pool timeout for one to
#: come free, then was answered 502. Each is a file descriptor, beside the
#: caller's own (the ``github-relay`` service's ``ulimits``). No request waits
#: for one now: past as many requests as there are connections, or past its
#: caller's share of them, a request is answered 429 at once
#: (``api._github_relay_limits``).
#:
#: Of those whose requests ended it keeps httpx's default of twenty, for
#: httpx's five seconds. Not more: httpcore 1.0's pool walks every connection
#: it holds, once for each idle one, whenever a request starts or ends, and
#: keeping all of 150 made the next 150 requests take four seconds to dispatch
#: on this process's one event loop (``model_relay._UPSTREAM_LIMITS``).
_UPSTREAM_LIMITS = httpx.Limits(
    max_connections=MAX_IN_FLIGHT, max_keepalive_connections=20, keepalive_expiry=5.0
)
#: The body of ``POST /pulls`` and ``POST /git/refs`` is a small JSON document.
_MAX_JSON_BODY = 1 << 20
#: How long such a body may take to arrive. ``gh`` writes it at once; a minute
#: carries the largest at 17 KB/s, as for a push's ref updates. What came of it
#: is held, and the request holds its caller's place at GitHub, until it has.
_JSON_BODY_DEADLINE_S = 60.0
#: A pull request's page on GitHub, as the API's ``html_url`` names it.
_PULL_REQUEST_URL = re.compile(
    r"https://github\.com/([A-Za-z0-9_.-]+/[A-Za-z0-9_.-]+)/pull/([0-9]+)"
)
#: The most of a push, as it arrives, held before its ref updates are whole.
#: Inflated, they may take :data:`MAX_PUSH_COMMAND_BYTES`. Their gzip encoding
#: is barely longer: deflate adds a few hundred bytes to a megabyte, and a gzip
#: header is ten bytes unless it carries a name, a comment or extra fields,
#: which a push has no use for. Twice the inflated bound leaves room to spare,
#: and still stops gzip that inflates to nothing (a header comment that never
#: ends, one empty block after another) from growing what is held without end.
_MAX_PUSH_HEAD_BYTES = 2 * MAX_PUSH_COMMAND_BYTES
#: How long a push's ref updates may take to arrive. git writes them first,
#: before the pack, and they are at most a megabyte: a minute is time to send
#: them at 17 KB/s. Nothing else ends a body that stops arriving while what
#: came of it is held.
_PUSH_HEAD_DEADLINE_S = 60.0
#: How long GitHub's acceptance of a token is taken as still standing, so a
#: sandbox that keeps asking an endpoint that answers 401 does not spend the
#: owner's rate limit a second time on every such request.
_TOKEN_ACCEPTED_S = 60.0
_TOKEN_ACCEPTED_MAX = 1024
#: When each token was last accepted, by its digest and the monotonic clock.
_token_accepted: dict[str, float] = {}


class _RelayStorage(Protocol):
    github_relay: GitHubRelayRepository
    source_control: SourceControlRepository


def get_relay_client(request: Request) -> httpx.AsyncClient | None:
    """Dependency: the listener's upstream client; ``None`` opens one for the request."""
    return getattr(request.app.state, "github_relay_http", None)


#: The requests this process has at GitHub, per caller and in all. A test
#: replaces it through :func:`get_limits`.
_LIMITS = RelayLimits()


def get_limits() -> RelayLimits:
    """Dependency: the process's requests at GitHub (``api._github_relay_limits``)."""
    return _LIMITS


def relay_client(transport: httpx.AsyncBaseTransport | None = None) -> httpx.AsyncClient:
    """The client the relay forwards with: a pool of its own, and no cookies.

    Not the process's shared pool, which is lent to calls made at a bounded
    rate: this one carries every running turn's git and gh. It forwards every
    owner's requests with their tokens, so it keeps nothing between them. Left
    to itself it would store a cookie an answer set and send it with the next
    request to that host, another owner's included. ``transport`` replaces the
    network in a test.
    """
    return httpx.AsyncClient(
        transport=transport,
        limits=_UPSTREAM_LIMITS,
        timeout=_UPSTREAM_TIMEOUT,
        cookies=CookieJar(policy=DefaultCookiePolicy(allowed_domains=[])),
    )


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
    response = _refusal(host, 503, "GitHub is briefly unavailable here. Try again shortly.")
    response.headers["Retry-After"] = str(RETRY_AFTER_SECONDS)
    return response


def _pkt(text: str) -> bytes:
    data = text.encode()
    return f"{len(data) + 4:04x}".encode() + data


def _push_refusal(message: str) -> Response:
    """Refuse a push the way git reports a remote's refusal: ``remote error: ...``."""
    return Response(
        _pkt(f"ERR {message}"),
        status_code=200,
        media_type="application/x-git-receive-pack-result",
    )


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


def _unsafe_path(request: Request, host: str) -> bool:
    """Refuse a path that could name one repository, or one page, here and another at GitHub.

    The decision reads the decoded path, and GitHub reads the encoded one. They
    agree on which repository a request is about as long as the segments that
    name it (``owner/repo`` on github.com, ``repos/owner/repo`` on the API)
    carry no escapes, and no segment is a dot segment. Later segments may be
    escaped: a branch named ``feature/x`` is sent as ``feature%2Fx``.

    A client never sends a fragment, and a server that keeps one in the path
    (as h11 does) would have the decision read ``hooks#x`` where GitHub reads
    ``hooks``: a ``#`` anywhere in the request target is refused.
    """
    decoded = request.scope.get("path") or ""
    if any(segment in {".", ".."} for segment in decoded.split("/")):
        return True
    raw = (request.scope.get("raw_path") or b"").split(b"?", 1)[0]
    if b"#" in raw or b"#" in (request.scope.get("query_string") or b""):
        return True
    naming = 4 if host == API_HOST else 3
    return any(b"%" in segment for segment in raw.split(b"/")[:naming])


def _upstream_url(request: Request, host: str) -> httpx.URL:
    """GitHub's URL for ``request``: its host one of the two, its path and query as sent.

    Built from those parts rather than joined as text, so nothing a path or a
    query holds can move it into another part of the URL, or to another host.

    Raises:
        httpx.InvalidURL: the path is not one a URL can hold as it is.
    """
    raw_path = (request.scope.get("raw_path") or b"/").split(b"?", 1)[0]
    query = request.scope.get("query_string") or b""
    target = raw_path + (b"?" + query if query else b"")
    return httpx.URL(scheme="https", host=host).copy_with(raw_path=target)


def _busy(host: str, busy: RelayBusy) -> Response:
    """A request past the relay's bounds: refused at once, with when to try again."""
    response = _refusal(host, 429, str(busy))
    response.headers["Retry-After"] = str(RETRY_AFTER_S)
    return response


def _upstream_headers(
    request: Request, *, authorization: str | None, content_type: str | None = None
) -> dict[str, str]:
    """The request's headers as GitHub is sent them.

    Never this hop's, a method override or the caller's credential. With
    ``content_type``, the body is the relay's own, and so is all it says of it.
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


def _authorization_for(host: str, token: str) -> str:
    """Git authenticates with Basic, the REST API with a bearer token."""
    if host == WEB_HOST:
        basic = base64.b64encode(f"x-access-token:{token}".encode()).decode()
        return f"Basic {basic}"
    return f"Bearer {token}"


async def _checked_push_body(request: Request) -> tuple[AsyncIterator[bytes] | None, str | None]:
    """Read a push's ref updates, check them, then forward the body as it came.

    The body is forwarded byte for byte; only a decompressed copy of its head
    is read, so a gzip-encoded push is checked without being re-encoded.
    What arrives is held until the ref updates are whole, so they must be
    whole within :data:`_MAX_PUSH_HEAD_BYTES` as received and
    :data:`_PUSH_HEAD_DEADLINE_S`. Returns the body to forward, or the reason
    the push is refused.
    """
    stream = request.stream()
    gzip = request.headers.get("content-encoding", "").lower() == "gzip"
    try:
        async with asyncio.timeout(_PUSH_HEAD_DEADLINE_S):
            received = await _push_head(stream, gzip=gzip)
    except TimeoutError:
        return None, "the push's ref updates took too long to arrive"
    except PushRefused as exc:
        return None, str(exc)

    async def body() -> AsyncIterator[bytes]:
        for chunk in received:
            yield chunk
        async for chunk in stream:
            yield chunk

    return body(), None


async def _push_head(stream: AsyncIterator[bytes], *, gzip: bool) -> list[bytes]:
    """The chunks of a push as received, through the end of its ref updates.

    Raises :class:`PushRefused` when the ref updates are refused or are not
    whole within :data:`MAX_PUSH_COMMAND_BYTES` inflated or
    :data:`_MAX_PUSH_HEAD_BYTES` as received, and when the body is not what it
    says it is.
    """
    inflater = zlib.decompressobj(16 + zlib.MAX_WBITS) if gzip else None
    received: list[bytes] = []
    size = 0
    plain = bytearray()
    # The size at which the head is next worth reading again. It doubles, so a
    # body that arrives in many small pieces is read a few times, not once per
    # piece: each read starts from the first byte, on the loop every chat shares.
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
                # No more than could still be ref updates: a small body
                # must not inflate to whatever it claims to hold.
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

    Readers differ on which of two such values they keep, so a check could read
    one where GitHub would read the other.
    """
    if len({key.casefold() for key, _ in pairs}) != len(pairs):
        raise PushRefused("the request body names a key twice")
    return dict(pairs)


class _BodyLate(Exception):
    """A body the relay holds to check did not all arrive by its deadline."""


async def _bounded_json(request: Request) -> tuple[Any, bytes]:
    """The request's JSON document, read up to the bound, and the bytes GitHub is sent.

    GitHub is sent the document written out again, never the bytes it came as,
    so whatever reads it there reads what the relay's checks read. The bound is
    applied while reading: a body is never held whole only to be found too
    large. A body sent as another type than JSON, or naming a key twice, is
    refused, and so is one nested deeper than the parser follows, or holding a
    number JSON cannot write (``NaN``, ``Infinity``, ``1e999``), as one it
    cannot read at all is.

    Raises:
        PushRefused: the body is refused.
        _BodyLate: it had not all arrived by :data:`_JSON_BODY_DEADLINE_S`.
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
        document = json.loads(bytes(body) or b"{}", object_pairs_hook=_named_once)
        return document, json.dumps(document, allow_nan=False).encode()
    except (ValueError, RecursionError) as exc:
        raise PushRefused("the request body is not JSON") from exc


async def _token_refused(http: httpx.AsyncClient | None, token: str) -> bool:
    """Whether GitHub refuses the token itself, asked where any live token is accepted.

    A 401 to one request does not say so: some endpoints take only another
    kind of credential and answer 401 to every user token. An acceptance is
    remembered for a minute; a token revoked within it is forgotten at the
    first 401 after.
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
async def relay(  # noqa: PLR0912 — one decision per branch, read top to bottom.
    path: str,
    request: Request,
    store: _RelayStorage | None = Depends(get_storage),
    app_credentials: Any = Depends(get_agent_app_credentials),
    http: httpx.AsyncClient | None = Depends(get_relay_client),
    limits: RelayLimits = Depends(get_limits),
) -> Response:
    """Forward one request to GitHub as the conversation's owner, as nobody, or not at all."""
    del path  # The decision reads the decoded path from the request itself.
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
    # Whatever is decided below, every request with this placeholder is its residency's.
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

    decision = decide(
        host=host,
        method=request.method,
        path=request.scope.get("path") or "",
        # Read as bytes: a query that is not UTF-8 is refused at the forward,
        # rather than failing here.
        query=(request.scope.get("query_string") or b"").decode("latin-1"),
        session_repo=caller.get("repo"),
    )
    if decision.outcome is Outcome.REFUSE:
        _log_refusal(caller, request.method, host)
        if decision.inspect_push:
            return _push_refusal(decision.reason)
        return _refusal(host, 403, decision.reason)
    if decision.outcome is Outcome.ANONYMOUS:
        return await _forward_as_sent(request, http, limits, key, host=host, authorization=None)

    if app_credentials is None:
        return _refusal(host, 503, "GitHub is not configured on this deployment.")
    try:
        token = await user_access_token(
            str(caller["user_id"]), store=store.source_control, app_credentials=app_credentials
        )
    except UserTokenUnavailable:
        return _refusal(host, 503, "The owner's GitHub token is being renewed. Try again.")
    if token is None:
        return _refusal(
            host,
            403,
            "The owner of this chat has not connected GitHub, or must reconnect it, "
            f"in {application_name()} before this chat can act on GitHub as them.",
        )
    return await _forward_as_owner(
        request, http, store, caller, decision, host, token, limits=limits, key=key
    )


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
    key: Hashable,
) -> Response:
    # The caller's place at GitHub is taken before any of the body is read, so
    # a body held while it arrives counts toward the caller's share.
    try:
        slot = limits.admit(key)
    except RelayBusy as busy:
        return _busy(host, busy)
    try:
        content, refusal = await _checked_body(request, caller, decision, host)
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
        content_type="application/json" if decision.inspect_json else None,
        buffer=decision.records_pull_request,
    )
    if response.status_code == 401 and await _token_refused(http, token.value):
        # GitHub refuses the owner's token outright: forget it so they reconnect.
        await forget_revoked_token(str(caller["user_id"]), token, store=store.source_control)
    if decision.records_pull_request and response.status_code == 201:
        await _record_pull_request(store, caller, response)
    return response


async def _checked_body(
    request: Request, caller: dict[str, Any], decision: Decision, host: str
) -> tuple[AsyncIterator[bytes] | bytes | None, Response | None]:
    """The body GitHub is sent in place of the request's, once checked; or the refusal.

    ``None`` for a body the relay does not check, which goes on as it comes.
    """
    if decision.inspect_push:
        content, refusal = await _checked_push_body(request)
        if refusal is None:
            return content, None
        logger.info(
            "agent_github_relay_push_refused",
            extra={
                "event": "agent_github_relay_push_refused",
                "thread_id": caller["thread_id"],
                "job_id": caller["job_id"],
            },
        )
        return None, _push_refusal(refusal)
    if not decision.inspect_json:
        return None, None
    try:
        # The checked document, written out again.
        document, written = await _bounded_json(request)
        if decision.inspect_ref_creation:
            check_ref_creation(document.get("ref") if isinstance(document, dict) else None)
    except _BodyLate:
        return None, _refusal(host, 408, "The request body did not arrive in time.")
    except PushRefused as exc:
        _log_refusal(caller, request.method, host)
        return None, _refusal(host, 403 if decision.inspect_ref_creation else 400, str(exc))
    return written, None


def _pull_request_page(url: object, repo: str, number: int) -> str:
    """``url``, if it is GitHub's page for pull request ``number`` of ``repo``.

    The conversation shows it as a link, so nothing else is recorded.
    """
    page = _PULL_REQUEST_URL.fullmatch(url) if isinstance(url, str) else None
    if page is None or page[1].casefold() != repo.casefold() or page[2] != str(number):
        raise ValueError("not the page of this pull request in the conversation's repository")
    return page[0]


async def _record_pull_request(
    store: _RelayStorage, caller: dict[str, Any], response: Response
) -> None:
    try:
        created = json.loads(bytes(response.body))
        number = int(created["number"])
        url = _pull_request_page(created["html_url"], str(caller["repo"]), number)
        head_ref = str((created.get("head") or {}).get("ref") or "")
        base_ref = str((created.get("base") or {}).get("ref") or "")
    except (ValueError, KeyError, TypeError):
        logger.warning(
            "agent_github_relay_pull_request_unreadable",
            extra={"event": "agent_github_relay_pull_request_unreadable"},
        )
        return
    await store.github_relay.record_pull_request(
        thread_id=str(caller["thread_id"]),
        job_id=str(caller["job_id"]),
        user_id=str(caller["user_id"]),
        repo=str(caller["repo"]),
        number=number,
        url=url,
        head_ref=head_ref,
        base_ref=base_ref,
        draft=bool(created.get("draft")),
    )
    logger.info(
        "agent_github_relay_pull_request_recorded",
        extra={
            "event": "agent_github_relay_pull_request_recorded",
            "thread_id": caller["thread_id"],
            "job_id": caller["job_id"],
            "pr_number": number,
        },
    )


async def _forward_as_sent(
    request: Request,
    http: httpx.AsyncClient | None,
    limits: RelayLimits,
    caller: Hashable | None,
    *,
    host: str,
    authorization: str | None,
) -> Response:
    """Take one of ``caller``'s places at GitHub, then forward the request, body as it comes.

    ``caller`` is the residency the request's placeholder named, or ``None``.
    """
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
) -> Response:
    """Send the request to GitHub and stream GitHub's answer back unchanged.

    ``slot`` is the request's place at GitHub (``api._github_relay_limits``),
    taken before any of its body was read. It is given back here, once the
    answer has been relayed to its end, or the request refused or failed.
    ``content`` replaces the body, and ``content_type`` all the request said of it.
    """
    try:
        # The path exactly as the client encoded it, so GitHub reads what was sent.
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
                request, authorization=authorization, content_type=content_type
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

    if buffer:
        try:
            body = await answer.aread()
        finally:
            await close()
        # Decoded by the read, so it no longer has the encoding or length GitHub sent.
        headers = {
            name: value
            for name, value in _downstream_headers(answer).items()
            if name.lower() not in {"content-encoding", "content-length"}
        }
        return Response(body, status_code=answer.status_code, headers=headers)
    # Given back however the answer ends, a stream GitHub breaks off included.
    return RelayedAnswer(
        answer.aiter_raw(),
        status_code=answer.status_code,
        headers=_downstream_headers(answer),
        on_end=close,
    )

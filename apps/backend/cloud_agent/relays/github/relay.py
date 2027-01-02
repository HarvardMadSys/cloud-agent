"""The GitHub relay: git and ``gh`` in a sandbox speak as the owner, without the owner's token.

A sandbox resolves ``github.com`` and ``api.github.com`` to this relay and trusts a certificate
for those two names that only this deployment can sign. git and ``gh`` hold a residency's
``agh.`` placeholder, which this relay exchanges, on every request, for the owner's own GitHub
App user token, and only while that residency is serving a running, leased turn on an enrolled
host.

The owner's token is used only for the conversation's own repositories (one, or each of a named
project's chat) and the reads of ``/user`` and ``/rate_limit``: GitHub cannot narrow a user token
to chosen repositories, so
:mod:`cloud_agent.source_control.github_relay_policy` does, and any other page goes to GitHub
with no credential. A write whose JSON body the relay checks goes to GitHub as the document the
checks read, written out again. Credentials the sandbox brought itself pass through untouched.
In GitHub's answer about such a repository, the addresses of a list's other pages
name it by its name, so that they are asked for with the credential too.
"""

from __future__ import annotations

import base64
import binascii
import hashlib
import json
import re
import time
from functools import partial
from typing import TYPE_CHECKING, Any

import httpx
from fastapi import APIRouter, Depends, Request
from fastapi.responses import Response

from cloud_agent.api._held_answers import RelayedAnswer
from cloud_agent.api.deps import get_agent_app_credentials, get_storage
from cloud_agent.logging_utils import get_logger
from cloud_agent.outbound.clients import AddressPolicy
from cloud_agent.outbound.http_body import iter_response_bytes, require_identity_encoding
from cloud_agent.relays.bodies import BodyLate, BodyTooLarge, arriving, whole_body
from cloud_agent.relays.forwarding import (
    UPSTREAM_TIMEOUT,
    upstream_answer,
    upstream_client,
    upstream_request,
)
from cloud_agent.relays.github.limits import GitHubLimits
from cloud_agent.relays.github.pushes import checked_push_body
from cloud_agent.relays.github.records import CreatedPullRequest, PullRequestRecords
from cloud_agent.relays.github.refusals import (
    briefly_unavailable,
    busy,
    lfs_moved,
    lfs_refusal,
    lfs_without_401,
    refusal,
    refused_by_policy,
    try_again,
)
from cloud_agent.relays.limits import RelayBusy
from cloud_agent.relays.live_turn import NoRunningTurn, log_for, running_turn, turn_after_wait
from cloud_agent.relays.placeholder import NotAPlaceholder, Placeholder
from cloud_agent.settings import application_name
from cloud_agent.source_control.github_app import GitHubAppError
from cloud_agent.source_control.github_relay_policy import (
    API_HOST,
    LFS_MEDIA_TYPE,
    RELAY_HOSTS,
    WEB_HOST,
    AnswerWithheld,
    Decision,
    Outcome,
    PushRefused,
    check_lfs_request,
    check_pull_request_head,
    check_ref_creation,
    decide,
    is_lfs_request,
    lfs_download_answer,
    links_by_name,
)
from cloud_agent.source_control.github_user_token import (
    ADDRESS_CHANGED,
    UserTokenUnavailable,
    address_changed,
    forget_revoked_token,
    user_access_token,
)
from cloud_agent.source_control.source_control import SourceControlError
from cloud_agent.tokens import InvalidAgentToken, SigningKeyMissing, parse_residency_github_token
from cloud_agent.workers.process_services import GitHubRelayServices, services_of
from cloud_agent_shared.json_values import count_values
from cloud_agent_shared.shared_protocol import is_residency_github_credential

if TYPE_CHECKING:
    from collections.abc import AsyncIterator, Awaitable, Callable, Hashable

    from cloud_agent.relays.limits import RelaySlot
    from cloud_agent.relays.placeholder import Residency
    from cloud_agent.source_control.github_user_token import LiveUserToken
    from cloud_agent.storage.assembly import Storage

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

_MAX_JSON_BODY = 1 << 20
#: Counted before it is decoded, which costs time for each value. The largest, a request for 100
#: Git LFS objects, holds about 300.
_MAX_JSON_VALUES = 25_000
#: How long such a body may take to arrive: carries the largest at 17 KB/s.
_JSON_BODY_DEADLINE_S = 60.0
#: How long a sandbox may read nothing of its answer before the answer is cut, so that it does not
#: keep its place. Only here: this relay speaks TLS, whose close is bounded, while the server of a
#: plain one waits for ever to send what is left. The kernel holds up to a few MiB for a reader and
#: takes more only once a good part of that is read, so a shorter time would cut readers of a few
#: KB/s.
UNREAD_ANSWER_S = 300.0
_BODY_LATE = "The request body did not arrive in time."
#: The most of an answer the relay reads itself. ``git lfs`` asks for 100 objects at a time, at about
#: 1 KB each, and a new pull request comes back with its description, of up to 65,536 characters.
_MAX_READ_ANSWER = 2 << 20
_PULL_REQUEST_URL = re.compile(
    r"https://github\.com/([A-Za-z0-9_.-]+/[A-Za-z0-9_.-]+)/pull/([0-9]+)"
)
#: The credential git and ``gh`` hold in a sandbox.
_PLACEHOLDER = Placeholder(is_residency_github_credential, parse_residency_github_token)
#: How long GitHub's acceptance of a token stands, so an endpoint that answers 401 does not
#: spend the owner's rate limit twice per request.
_TOKEN_ACCEPTED_S = 60.0
_TOKEN_ACCEPTED_MAX = 1024
#: What a renewal of the owner's token raises when GitHub's token endpoint fails for a moment.
_RENEWAL_FAILURES = (GitHubAppError, httpx.RequestError)
#: When each token was last accepted, by its digest and the monotonic clock.
_token_accepted: dict[str, float] = {}


def get_relay_client(request: Request) -> httpx.AsyncClient:
    """Dependency: the listener's upstream client."""
    return services_of(request.app, GitHubRelayServices).upstream


#: A test replaces it through :func:`get_limits`.
_LIMITS = GitHubLimits()


def get_limits() -> GitHubLimits:
    """Dependency: the process's requests at GitHub (``relays.github.limits``)."""
    return _LIMITS


#: A test replaces it through :func:`get_records`.
_RECORDS = PullRequestRecords()


def get_records() -> PullRequestRecords:
    """Dependency: the process's pull requests not recorded yet (``relays.github.records``)."""
    return _RECORDS


async def close_records() -> None:
    """Before the process stops: try each pull request not recorded yet once more."""
    await _RECORDS.close()


def relay_client(transport: httpx.AsyncBaseTransport | None = None) -> httpx.AsyncClient:
    """The client the relay forwards with, to GitHub's two names and no other address."""
    return upstream_client(AddressPolicy.CODE_NAMED, transport)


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


def _upstream_headers(
    request: Request,
    *,
    authorization: str | None,
    content_type: str | None,
    accept_encoding: str | None,
) -> dict[str, str]:
    """The request's headers as GitHub is sent them.

    Never this hop's, a method override or the caller's credential. With ``content_type``, the
    body is the relay's own. ``accept_encoding`` replaces the encodings the caller offers, for an
    answer that the relay reads.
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
    if accept_encoding is not None:
        headers["accept-encoding"] = accept_encoding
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


async def _bounded_json(request: Request) -> tuple[Any, bytes]:
    """The request's JSON document, read up to the bound, and the bytes GitHub is sent.

    GitHub is sent the document written out again, so it reads what the relay's checks read.
    Raises :class:`PushRefused` for a body refused, and ``BodyLate`` for one not all arrived by
    :data:`_JSON_BODY_DEADLINE_S`.
    """
    content_type = request.headers.get("content-type")
    if content_type is not None and not _names_json(content_type):
        raise PushRefused("the request body must be sent as JSON (Content-Type: application/json)")
    try:
        body = await whole_body(
            request, None, max_bytes=_MAX_JSON_BODY, deadline_s=_JSON_BODY_DEADLINE_S
        )
    except BodyTooLarge:
        raise PushRefused("the request body is too large") from None
    try:
        text = body.decode("utf-8-sig")
        if count_values(text) > _MAX_JSON_VALUES:
            raise PushRefused(f"the request body holds more than {_MAX_JSON_VALUES:,} JSON values")
        document = json.loads(text or "{}", object_pairs_hook=_named_once)
        return document, json.dumps(document, allow_nan=False).encode()
    except (ValueError, RecursionError) as exc:
        raise PushRefused("the request body is not JSON") from exc


async def _token_refused(http: httpx.AsyncClient, token: str) -> bool:
    """Whether GitHub refuses the token itself, asked where any live token is accepted.

    Some endpoints answer 401 to every user token, so a 401 alone does not say so.
    """
    digest = hashlib.sha256(token.encode()).hexdigest()
    accepted = _token_accepted.get(digest)
    if accepted is not None and time.monotonic() - accepted < _TOKEN_ACCEPTED_S:
        return False
    try:
        answer = await http.get(
            f"https://{API_HOST}/user",
            headers={"authorization": f"Bearer {token}", "accept": "application/vnd.github+json"},
            timeout=UPSTREAM_TIMEOUT,
            follow_redirects=False,
        )
    except httpx.HTTPError:
        return False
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
    store: Storage | None = Depends(get_storage),
    app_credentials: Any = Depends(get_agent_app_credentials),
    http: httpx.AsyncClient = Depends(get_relay_client),
    limits: GitHubLimits = Depends(get_limits),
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
        return await lfs_without_401(response)
    return response


async def _relayed(
    request: Request,
    store: Storage | None,
    app_credentials: Any,
    http: httpx.AsyncClient,
    limits: GitHubLimits,
    records: PullRequestRecords,
) -> Response:
    """GitHub's answer to the request, or the relay's refusal of it."""
    host = (request.headers.get("host") or "").split(":", 1)[0].lower()
    if host not in RELAY_HOSTS:
        return refusal(host, 421, "This relay serves github.com and api.github.com only.")
    if _unsafe_path(request, host):
        return refusal(host, 400, "Encoded or dot path segments, and fragments, are not relayed.")

    authorization = request.headers.get("authorization")
    presented = _presented_credential(authorization)
    try:
        residency = _PLACEHOLDER.residency(presented)
    except NotAPlaceholder:
        residency = None
    except InvalidAgentToken:
        return refusal(host, 401, "This GitHub credential is not one this relay issued.")
    except SigningKeyMissing:
        # Not a 401, for which git drops the credential and asks for another.
        return briefly_unavailable(host)
    if residency is None:
        # The owner's own credential, injected on purpose, goes on as sent. A request goes on
        # without any too: git asks its credential helper only after GitHub says it must.
        own = authorization if presented is not None else None
        return await _forward_as_sent(request, http, limits, None, host=host, authorization=own)
    if store is None:
        return refusal(host, 503, "GitHub is unavailable without a configured database.")
    resolved_at = time.monotonic()
    try:
        caller = await running_turn(store.github_relay.resolve_github_caller, residency)
    except NoRunningTurn:
        return refusal(
            host, 401, "This chat has no running turn, so it cannot reach GitHub as its owner."
        )
    log_for(caller)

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
        return refused_by_policy(host, decision)
    if decision.outcome is Outcome.ANONYMOUS:
        return await _forward_as_sent(
            request, http, limits, residency, host=host, authorization=None
        )

    token = await _owner_token(host, caller, store, app_credentials)
    if isinstance(token, Response):
        return token
    return await _forward_as_owner(
        request,
        http,
        store,
        caller,
        decision,
        host,
        token,
        since=resolved_at,
        limits=limits,
        residency=residency,
        records=records,
    )


async def _owner_token(
    host: str, caller: dict[str, Any], store: Storage, app_credentials: Any
) -> LiveUserToken | Response:
    """The owner's GitHub token, or the refusal of a request that cannot have it."""
    if app_credentials is None:
        return refusal(host, 503, "GitHub is not configured on this deployment.")
    try:
        token = await _token_or_the_stored_one(
            str(caller["user_id"]), store=store, app_credentials=app_credentials
        )
    except (UserTokenUnavailable, *_RENEWAL_FAILURES):
        return try_again(host, "The owner's GitHub token is being renewed. Try again.")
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
        return refusal(
            host,
            403,
            "This deployment cannot read the stored GitHub connection of this chat's owner. The "
            f"owner must disconnect GitHub in {application_name()} and connect it again. If that "
            "does not help, an administrator must check the deployment's encryption key.",
        )
    if token is None:
        if await address_changed(
            str(caller["user_id"]), store=store.source_control, app_credentials=app_credentials
        ):
            return refusal(host, 403, ADDRESS_CHANGED)
        return refusal(
            host,
            403,
            "The owner of this chat has not connected GitHub, or must reconnect it, "
            f"in {application_name()} before this chat can act on GitHub as them.",
        )
    return token


async def _token_or_the_stored_one(
    user_id: str, *, store: Storage, app_credentials: Any
) -> LiveUserToken | None:
    """The owner's token: renewed when due, or the stored one while it works if that fails.

    Only the caller that started a failed renewal is told of it. It asks once more: the failed
    attempt holds its lease a while longer, so that answer sends GitHub nothing and is the stored
    token until it lapses, as for every other caller.
    """
    try:
        return await user_access_token(
            user_id, store=store.source_control, app_credentials=app_credentials
        )
    except _RENEWAL_FAILURES:
        logger.warning(
            "agent_github_relay_token_renewal_failed",
            extra={"event": "agent_github_relay_token_renewal_failed"},
            exc_info=True,
        )
    return await user_access_token(
        user_id, store=store.source_control, app_credentials=app_credentials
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
    http: httpx.AsyncClient,
    store: Storage,
    caller: dict[str, Any],
    decision: Decision,
    host: str,
    token: LiveUserToken,
    *,
    since: float,
    limits: GitHubLimits,
    residency: Residency,
    records: PullRequestRecords,
) -> Response:
    """Forward the request with the owner's token, if ``caller``'s turn still runs.

    ``caller`` was read at ``since``: renewing the token and reading a body can both take a while.
    """
    # Taken before any of the body is read, so a body held while it arrives counts toward the
    # caller's share.
    try:
        slot = limits.admit(residency)
    except RelayBusy as past:
        return busy(host, past)
    try:
        content, refused = await _checked_body(request, caller, decision, host)
        if refused is None:
            refused = await _turn_ended(store, caller, residency, host, since=since)
    except BaseException:
        slot.release()
        raise
    if refused is not None:
        slot.release()
        return refused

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
        return await lfs_moved(response, target_repo)
    if decision.records_pull_request and response.status_code == 201:
        created = _created_pull_request(caller, response, repo=target_repo)
        if created is not None:
            await records.record(store, created)
    return response


async def _turn_ended(
    store: Storage, caller: dict[str, Any], residency: Residency, host: str, *, since: float
) -> Response | None:
    """The refusal of a request whose turn is no longer ``caller``'s, or ``None``."""
    try:
        now = await turn_after_wait(
            store.github_relay.resolve_github_caller, residency, since=since
        )
        if now is None or now == caller:
            return None
    except NoRunningTurn:
        pass
    return refusal(
        host,
        401,
        "This chat's turn ended or changed while the request arrived, so it was not sent to GitHub.",
    )


def _checked_body_type(decision: Decision) -> str | None:
    """What a body the relay wrote out again is sent as; ``None`` for the request's own."""
    if decision.inspect_lfs:
        return LFS_MEDIA_TYPE
    return "application/json" if decision.inspect_json else None


async def _unencoded(answer: httpx.Response) -> AsyncIterator[bytes]:
    """The body of an answer asked for unencoded, never decompressed if it is encoded all the same.

    A success is then an error to read. Anything else counts as empty: what its status and headers
    say holds without its body.
    """
    if not answer.is_success:
        try:
            require_identity_encoding(answer)
        except httpx.DecodingError:
            return
    async for chunk in iter_response_bytes(answer):
        yield chunk


async def _lfs_answer(caller: dict[str, Any], token: str, answer: httpx.Response) -> Response:
    """GitHub's answer to a Git LFS download, written out again from what may be relayed."""
    try:
        body = bytearray()
        async for chunk in _unencoded(answer):
            body += chunk
            if len(body) > _MAX_READ_ANSWER:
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
        logger.warning(
            "agent_github_relay_lfs_answer_unread",
            extra={
                "event": "agent_github_relay_lfs_answer_unread",
                "thread_id": caller["thread_id"],
                "job_id": caller["job_id"],
                "reason": "broke off",
            },
        )
        return lfs_refusal(502, "GitHub's answer about these Git LFS objects broke off. Try again.")
    except AnswerWithheld as exc:
        logger.warning(
            "agent_github_relay_lfs_answer_withheld",
            extra={
                "event": "agent_github_relay_lfs_answer_withheld",
                "thread_id": caller["thread_id"],
                "job_id": caller["job_id"],
            },
        )
        return lfs_refusal(502, str(exc))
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
        checked = await checked_push_body(request, caller["thread_id"])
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
    except BodyLate:
        return None, refusal(host, 408, _BODY_LATE)
    except PushRefused as exc:
        _log_refusal(caller, request.method, host)
        if decision.lfs:
            return None, lfs_refusal(status, str(exc))
        return None, refusal(host, status, str(exc))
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
    http: httpx.AsyncClient,
    limits: GitHubLimits,
    caller: Hashable | None,
    *,
    host: str,
    authorization: str | None,
) -> Response:
    """Take one of ``caller``'s places at GitHub, then forward the request, body as it comes."""
    try:
        slot = limits.admit(caller)
    except RelayBusy as past:
        return busy(host, past)
    return await _forward(request, http, slot, host=host, authorization=authorization)


async def _whole_answer(answer: httpx.Response) -> tuple[bytes, str | None]:
    """The body of an answer asked for unencoded, and what is wrong if that is not all of it."""
    body = bytearray()
    try:
        async for chunk in _unencoded(answer):
            body += chunk
            if len(body) > _MAX_READ_ANSWER:
                return b"", "is too large to be passed on"
    except httpx.HTTPError:
        return b"", "broke off"
    return bytes(body), None


async def _forward(
    request: Request,
    http: httpx.AsyncClient,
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
    ``read`` makes the response from GitHub's answer, in place of the answer itself. ``buffer``
    reads the answer whole. Either is asked for unencoded: what is counted is what is held.
    """
    accept_encoding = "identity" if buffer or read is not None else None
    try:
        url = _upstream_url(request, host)
    except (httpx.InvalidURL, UnicodeDecodeError):
        slot.release()
        return refusal(host, 400, "This request's path is not one the relay forwards.")
    if content is None and request.method not in {"GET", "HEAD"}:
        content = arriving(request.stream())
    try:
        upstream = upstream_request(
            http,
            request.method,
            url,
            headers=_upstream_headers(
                request,
                authorization=authorization,
                content_type=content_type,
                accept_encoding=accept_encoding,
            ),
            content=content,
        )
        answer = await upstream_answer(http, upstream)
    except BaseException as exc:
        slot.release()
        if isinstance(exc, BodyLate):
            return refusal(host, 408, _BODY_LATE)
        if isinstance(exc, httpx.HTTPError):
            return refusal(host, 502, "GitHub could not be reached from the relay.")
        raise

    async def close() -> None:
        try:
            await answer.aclose()
        finally:
            slot.release()

    if read is not None:
        try:
            return await read(answer)
        finally:
            await close()
    if buffer:
        try:
            body, problem = await _whole_answer(answer)
        finally:
            await close()
        if problem is not None:
            # The request arrived, so what it asked for may have been done.
            logger.warning(
                "agent_github_relay_pull_request_unread",
                extra={"event": "agent_github_relay_pull_request_unread", "reason": problem},
            )
            return refusal(
                host,
                502,
                f"GitHub's answer {problem}, so the request may have been carried out. Before "
                "creating a pull request again, list the open ones.",
            )
        return Response(body, status_code=answer.status_code, headers=_decoded_headers(answer))
    return RelayedAnswer(
        answer.aiter_raw(),
        status_code=answer.status_code,
        headers=_downstream_headers(answer),
        on_end=close,
        unread_s=UNREAD_ANSWER_S,
    )

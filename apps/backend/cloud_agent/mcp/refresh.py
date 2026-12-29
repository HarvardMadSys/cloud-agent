"""Keeping a stored credential usable without asking the user again.

One refresher runs at a time, holding a fenced lease that expires if it dies.
The lease is given back early only when the refresh token was certainly not
spent: a rotating issuer reads a replayed one as a stolen grant. The write needs
the credential the refresh claimed, so a disconnect and a finished sign-in win.

A refresh runs in a task of its own, shared by this process's callers: one that
goes away must not cancel an exchange whose replacement token only the write
that follows it can save.
"""

from __future__ import annotations

import asyncio
import functools
import time
from collections.abc import Mapping
from dataclasses import dataclass
from typing import TYPE_CHECKING, Any, Protocol, override

import httpx

from cloud_agent.crypto.credential_cipher import CredentialCipher, CredentialCipherError
from cloud_agent.logging_utils import get_logger
from cloud_agent.mcp import github_oauth, oauth
from cloud_agent.mcp.models import ConnectionErrorKind, ConnectionStatus
from cloud_agent.mcp.registry import can_refresh, expiry_is_near, mcp_cipher, oauth_cipher
from cloud_agent.mcp.transports import TransportError, exchange
from cloud_agent.outbound.addresses import (
    EndpointRejected,
    protected_policy,
    resolve_checked,
    validate_endpoint,
)
from cloud_agent.outbound.network_failure import network_failure
from cloud_agent.source_control.token_renewal import SharedRotations

if TYPE_CHECKING:
    from cloud_agent.mcp.transports import Reply
    from cloud_agent.outbound.addresses import EgressPolicy

logger = get_logger(__name__)

#: Refresh this long before expiry: a tool call can take minutes.
REFRESH_MARGIN_SECONDS = 120

#: How long one worker may hold the claim on a refresh: longer than the whole exchange, with room
#: for the fenced write that follows it.
REFRESH_LEASE_SECONDS = 60.0

#: The token exchange as a whole; ``httpx``'s timeout bounds each operation.
REFRESH_EXCHANGE_SECONDS = REFRESH_LEASE_SECONDS - 10.0

#: The least time between two renewals of one connection in this process because its server refused
#: the token. One that refuses every token would otherwise have one renewed for every call.
REFUSED_RENEWAL_SECONDS = 300.0

#: The first and the longest pause before a write that failed is tried again.
_WRITE_PAUSE_SECONDS = (0.5, 8.0)


class RefreshRefused(RuntimeError):
    """Raised when a credential cannot be refreshed, with a reason to show.

    ``uncertain`` is true when the authorization server may have acted on the
    request: anything sent that it did not refuse by a named OAuth error.
    """

    def __init__(self, message: str, *, kind: str = "needs_authorization", uncertain: bool = False):
        super().__init__(message)
        self.kind = kind
        self.uncertain = uncertain

    @property
    def may_pass(self) -> bool:
        """Whether a later attempt may succeed without its owner signing in again."""
        return self.uncertain or self.kind == ConnectionErrorKind.UNREACHABLE.value

    @property
    def needs_owner(self) -> bool:
        """Whether only the owner can mend the connection, so that trying again is no use."""
        return not self.may_pass


class GrantRefused(RefreshRefused):
    """Raised when the token endpoint says that the grant or its client has ended.

    Its owner has to sign in again.
    """


class RequestRefused(RefreshRefused):
    """Raised when the token endpoint refused the request, which says nothing about the grant."""

    @property
    @override
    def needs_owner(self) -> bool:
        return False


@dataclass(frozen=True)
class RefreshOutcome:
    """What a refresh attempt did, whether or not it was the one that ran."""

    refreshed: bool
    #: True when another worker held the claim.
    contended: bool = False


#: This process's refreshes in flight, one per connection.
_refreshes: SharedRotations[RefreshOutcome] = SharedRotations(
    "mcp_token_refresh",
    unavailable=functools.partial(
        RefreshRefused, kind=ConnectionErrorKind.UNREACHABLE.value, uncertain=True
    ),
    interrupted="this connection's refresh was interrupted; try again",
    settled=(RefreshRefused,),
)


#: When each connection's token was last renewed here because its server refused the one before.
_refused_renewals: dict[int, float] = {}

#: The claim of each connection's last refresh here that ended without a clear answer. Its lease
#: runs on, and nothing will come of waiting for it.
_unanswered: dict[int, int] = {}


async def drain_refreshes() -> None:
    """Wait, for at most a lease, for the refreshes in flight here.

    Shutdown calls this before it closes the database pool: an issuer may already
    have replaced a refresh token, and only the refresh's write keeps the new one.
    No write succeeds after its lease. ``stop_grace_period`` in
    deploy/control-plane/docker-compose.yml covers this wait.
    """
    started = time.monotonic()
    drained, abandoned = await _refreshes.drain(timeout_s=REFRESH_LEASE_SECONDS)
    if not (drained or abandoned):
        return
    log = logger.warning if abandoned else logger.info
    log(
        "agent_mcp_refreshes_drained",
        extra={
            "event": "agent_mcp_refreshes_drained",
            "drained": drained,
            "abandoned": abandoned,
            "waited_s": round(time.monotonic() - started, 3),
        },
    )


def should_refresh(row: Mapping[str, Any]) -> bool:
    """Whether this connection's credential should be renewed before use."""
    return can_refresh(row) and expiry_is_near(
        row.get("expires_at"), margin_seconds=REFRESH_MARGIN_SECONDS
    )


class _RefreshStore(Protocol):
    """What a refresh asks of ``Storage.mcp``."""

    async def get_mcp_connection(self, *, connection_id: int) -> dict[str, Any] | None: ...

    async def claim_mcp_refresh(
        self, *, connection_id: int, expected_credential_version: int, lease_seconds: float
    ) -> dict[str, Any] | None: ...

    async def release_mcp_refresh_claim(
        self, *, connection_id: int, refresh_generation: int
    ) -> bool: ...

    async def set_mcp_credential(
        self,
        *,
        connection_id: int,
        expected_authorization_epoch: int,
        access_token_ciphertext: str | None,
        refresh_token_ciphertext: str | None,
        expires_at: Any,
        scopes: list[str] | None,
        issuer: str | None,
        resource: str | None,
        refresh_rotates: bool,
        expected_oauth_generation: int | None,
        expected_config_revision: int | None,
        expected_refresh_generation: int | None,
        expected_credential_version: int | None,
    ) -> bool: ...

    async def set_mcp_connection_status(
        self,
        *,
        connection_id: int,
        status: str,
        error_kind: str,
        error_detail: str | None,
        expected_config_revision: int | None,
        expected_authorization_epoch: int | None,
        expected_capability_revision: int | None,
        expected_credential_version: int | None,
    ) -> bool: ...


async def refresh_credential(
    store: _RefreshStore,
    *,
    row: Mapping[str, Any],
    policy: EgressPolicy | None = None,
    refused: bool = False,
) -> RefreshOutcome:
    """Refresh one connection's credential if it is close to expiring, or its server ``refused`` it.

    Raises :class:`RefreshRefused` only when a refresh was required and did not happen.
    """
    if not (refused or should_refresh(row)):
        if not can_refresh(row) and expiry_is_near(row.get("expires_at")):
            raise RefreshRefused("this connection has expired; connect it again")
        return RefreshOutcome(refreshed=False)

    try:
        credential_cipher = mcp_cipher()
    except CredentialCipherError as exc:
        raise RefreshRefused(
            "this deployment has no MCP encryption key, so a credential cannot be read"
        ) from exc

    # Measured before the claim, so that it is never later than the lease's end.
    deadline = asyncio.get_running_loop().time() + REFRESH_LEASE_SECONDS
    claimed = await store.claim_mcp_refresh(
        connection_id=int(row["id"]),
        expected_credential_version=int(row.get("credential_version") or 1),
        lease_seconds=REFRESH_LEASE_SECONDS,
    )
    if claimed is None:
        # A second call with a rotating refresh token would invalidate the holder's.
        return RefreshOutcome(refreshed=False, contended=True)

    _unanswered.pop(int(claimed["id"]), None)
    try:
        token_request = _build_request(claimed, cipher=credential_cipher)
        payload = await _post(token_request, policy=policy or protected_policy())
        tokens = oauth.parse_token_response(payload)
        refresh_token, rotates = oauth.apply_refresh(
            token_request.data["refresh_token"],
            tokens,
            rotates=bool(claimed.get("refresh_rotates")),
        )
    except RefreshRefused as exc:
        if isinstance(exc, GrantRefused):
            await _require_sign_in(store, claimed, str(exc))
        if not exc.uncertain:
            await _release(store, claimed)
        else:
            _unanswered[int(claimed["id"])] = int(claimed["refresh_generation"])
            logger.warning(
                "agent_mcp_refresh_outcome_unknown",
                extra={
                    "event": "agent_mcp_refresh_outcome_unknown",
                    "connection_id": claimed["id"],
                },
            )
        raise
    except oauth.OAuthError as exc:
        logger.warning(
            "agent_mcp_refresh_failed",
            extra={"event": "agent_mcp_refresh_failed", "connection_id": claimed["id"]},
        )
        # An unusable answer is the shape of an exchange that did happen, so the lease stays.
        _unanswered[int(claimed["id"])] = int(claimed["refresh_generation"])
        raise RefreshRefused(
            f"this connection could not be refreshed: {exc}", uncertain=True
        ) from exc

    credential = {
        "access_token_ciphertext": credential_cipher.encrypt(tokens.access_token),
        "refresh_token_ciphertext": credential_cipher.encrypt(refresh_token),
        "expires_at": tokens.expires_at,
        "scopes": list(tokens.scopes) or None,
        "issuer": claimed.get("issuer"),
        "resource": claimed.get("resource"),
        "refresh_rotates": rotates,
    }
    if not await _store_credential(store, claimed, credential, deadline=deadline):
        # The release is fenced too, so it cannot clear a successor's lease.
        await _release(store, claimed)
        logger.warning(
            "agent_mcp_refresh_superseded",
            extra={"event": "agent_mcp_refresh_superseded", "connection_id": claimed["id"]},
        )
        raise RefreshRefused(
            "this connection moved while its credential was refreshing -- "
            "disconnected, re-authorized, or refreshed by another worker -- "
            "so the credential this attempt obtained was not written",
            uncertain=True,
        )
    logger.info(
        "agent_mcp_refreshed",
        extra={"event": "agent_mcp_refreshed", "connection_id": claimed["id"]},
    )
    return RefreshOutcome(refreshed=True)


async def _store_credential(
    store: _RefreshStore,
    claimed: Mapping[str, Any],
    credential: Mapping[str, Any],
    *,
    deadline: float,
) -> bool:
    """Store what the issuer answered, or return False when another credential has taken its place.

    The refresh token it was asked with is spent, so this write is all that keeps the connection
    signed in. One that fails is tried again until the lease ends. One refused because the owner
    started a sign-in, turned the connection off or saved the same address is made again on the
    revisions they left. A disconnect, a new address and a finished sign-in replace the
    credential itself, and win.
    """
    loop = asyncio.get_running_loop()
    pause, longest = _WRITE_PAUSE_SECONDS
    row = claimed
    while True:
        try:
            async with asyncio.timeout_at(deadline):
                if await store.set_mcp_credential(
                    connection_id=int(claimed["id"]), **credential, **_write_fences(row)
                ):
                    return True
                current = await store.get_mcp_connection(connection_id=int(claimed["id"]))
        except Exception as exc:
            gives_up = loop.time() + pause >= deadline
            logger.warning(
                "agent_mcp_refresh_write_failed",
                extra={
                    "event": "agent_mcp_refresh_write_failed",
                    "connection_id": claimed["id"],
                    "error_type": type(exc).__name__,
                    "gives_up": gives_up,
                },
            )
            if gives_up:
                raise RefreshRefused(
                    "this connection's new credential could not be stored", uncertain=True
                ) from exc
            await asyncio.sleep(pause)
            pause = min(pause * 2, longest)
            continue
        if current is None:
            return False
        if current.get("access_token_ciphertext") == credential["access_token_ciphertext"]:
            # An earlier try was committed, and only its answer was lost.
            return True
        if not _same_grant(current, claimed) or _write_fences(current) == _write_fences(row):
            return False
        row = current


def _write_fences(row: Mapping[str, Any]) -> dict[str, Any]:
    """The revisions a refresh's write needs unchanged since ``row`` was read."""
    return {
        "expected_authorization_epoch": int(row["authorization_epoch"]),
        # A superseding claim has its own refresh token; a slow holder must not overwrite its
        # result.
        "expected_refresh_generation": int(row["refresh_generation"]),
        "expected_oauth_generation": int(row.get("oauth_generation") or 0),
        "expected_config_revision": int(row.get("config_revision") or 1),
        # A callback of an earlier flow moves only the credential version.
        "expected_credential_version": int(row.get("credential_version") or 1),
    }


def _same_grant(row: Mapping[str, Any], claimed: Mapping[str, Any]) -> bool:
    """Whether the row still holds the refresh token this refresh spent, under its own claim."""
    return row.get("deleted_at") is None and all(
        row.get(column) == claimed.get(column)
        for column in ("credential_version", "refresh_generation", "refresh_token_ciphertext")
    )


async def _require_sign_in(store: _RefreshStore, claimed: Mapping[str, Any], reason: str) -> None:
    """Show a connection whose grant the issuer refused as needing a sign-in, best effort.

    Fenced on the revisions the refresh claimed: a credential stored since is not the one refused.
    """
    event = "agent_mcp_grant_refused"
    try:
        marked = await store.set_mcp_connection_status(
            connection_id=int(claimed["id"]),
            status=ConnectionStatus.ERROR.value,
            error_kind=ConnectionErrorKind.NEEDS_AUTHORIZATION.value,
            error_detail=reason,
            expected_config_revision=int(claimed.get("config_revision") or 1),
            expected_authorization_epoch=int(claimed["authorization_epoch"]),
            expected_capability_revision=int(claimed.get("capability_revision") or 0),
            expected_credential_version=int(claimed.get("credential_version") or 1),
        )
    except Exception as exc:
        # The next refresh is refused as well, and tries this again.
        logger.warning(
            "agent_mcp_grant_refused_not_stored",
            extra={
                "event": "agent_mcp_grant_refused_not_stored",
                "connection_id": claimed["id"],
                "error_type": type(exc).__name__,
            },
        )
        return
    logger.warning(event, extra={"event": event, "connection_id": claimed["id"], "marked": marked})


async def _release(store: _RefreshStore, claimed: Mapping[str, Any]) -> None:
    """Drop a lease this call still holds, best effort: it expires anyway."""
    try:
        await store.release_mcp_refresh_claim(
            connection_id=int(claimed["id"]),
            refresh_generation=int(claimed["refresh_generation"]),
        )
    except Exception:  # pragma: no cover - defensive, the lease expires anyway
        logger.warning(
            "agent_mcp_refresh_release_failed",
            extra={"event": "agent_mcp_refresh_release_failed", "connection_id": claimed["id"]},
            exc_info=True,
        )


async def ensure_fresh(
    store: _RefreshStore,
    *,
    row: Mapping[str, Any],
    policy: EgressPolicy | None = None,
    put_off: bool = True,
) -> Mapping[str, Any]:
    """Return the row to use, refreshing its credential first if it is due.

    A refresh starts ahead of the stored token's end. When it fails in a way that may pass, it is
    ``put_off`` and the stored token returned while that still serves. A Test does not put it off:
    it is asked whether the connection works, not for one more call.

    ``store`` must be the pool-backed repository: the refresh may outlive this call.
    """
    if not should_refresh(row):
        return row
    return await _renewed(store, row=row, policy=policy, put_off=put_off)


def token_refused(exc: Exception) -> bool:
    """Whether an MCP server answered a request with 401, for a :class:`HostError` ``exc``.

    Only that status says that the server refused the credential, and it says so before it runs
    the request, so the request may be sent again with another credential.
    """
    cause = exc.__cause__
    return isinstance(cause, TransportError) and cause.status == 401


async def renew_refused(
    store: _RefreshStore,
    *,
    connection_id: int,
    credential_version: int,
    policy: EgressPolicy | None = None,
) -> Mapping[str, Any] | None:
    """The row to use after the server refused the token of ``credential_version``, or None.

    A token whose issuer named no end is renewed, because only the refusal shows that it has
    ended. One with a known end is renewed ahead of it by :func:`ensure_fresh`, so a refusal is
    not about its age. Nor, most likely, is one that follows such a renewal within a short while.
    Whose credential was refused then makes no difference: another process may have renewed it for
    the same server, and would undo a limit that looked at the version.

    Raises :class:`RefreshRefused` when the renewal fails.
    """
    row = await store.get_mcp_connection(connection_id=connection_id)
    if row is None or _unusable(row) or not can_refresh(row):
        return None
    if int(row.get("credential_version") or 1) != credential_version:
        # Another call has renewed it meanwhile.
        return row
    if row.get("expires_at") is not None:
        return None
    now = time.monotonic()
    for renewed_id, renewed_at in list(_refused_renewals.items()):
        if now - renewed_at >= REFUSED_RENEWAL_SECONDS:
            del _refused_renewals[renewed_id]
    if connection_id in _refused_renewals:
        return None
    renewed = await _renewed(store, row=row, policy=policy, put_off=False, refused=True)
    _refused_renewals[connection_id] = now
    return renewed


async def _renewed(
    store: _RefreshStore,
    *,
    row: Mapping[str, Any],
    policy: EgressPolicy | None,
    put_off: bool,
    refused: bool = False,
) -> Mapping[str, Any]:
    """The row once this process's refresh of it has ended, or another worker's.

    Without ``put_off``, the credential in ``row`` is never the one returned.
    """
    connection_id = int(row["id"])
    try:
        outcome = await _refreshes.token(
            str(connection_id),
            lambda: refresh_credential(store, row=row, policy=policy, refused=refused),
        )
    except RefreshRefused as exc:
        # The stored token may still serve. That covers a failure that may pass, and a credential
        # stored since. A refused grant is reported at once: its owner has to sign in again.
        current = await store.get_mcp_connection(connection_id=connection_id)
        if current is None or _unusable(current) or expiry_is_near(current.get("expires_at")):
            raise
        same = current.get("credential_version") == row.get("credential_version")
        if same and not (put_off and exc.may_pass):
            raise
        logger.warning(
            "agent_mcp_refresh_put_off",
            extra={
                "event": "agent_mcp_refresh_put_off",
                "connection_id": connection_id,
                "kind": exc.kind,
            },
        )
        return current
    if outcome.contended:
        return await _after_contended_refresh(
            store,
            connection_id=connection_id,
            unwanted_version=None if put_off else int(row.get("credential_version") or 1),
        )
    if not outcome.refreshed:
        return row
    refreshed = await store.get_mcp_connection(connection_id=connection_id)
    return refreshed or row


def _unusable(row: Mapping[str, Any]) -> bool:
    """Whether its owner disconnected or disabled this connection."""
    return row.get("deleted_at") is not None or row.get("status") == "disabled"


async def _after_contended_refresh(
    store: _RefreshStore, *, connection_id: int, unwanted_version: int | None = None
) -> Mapping[str, Any]:
    """Return the row as soon as its credential is live, waiting for the lease holder if it is not.

    One that has expired is not live, nor is the ``unwanted_version``.
    """
    loop = asyncio.get_running_loop()
    deadline = loop.time() + REFRESH_LEASE_SECONDS
    while True:
        current = await store.get_mcp_connection(connection_id=connection_id)
        if current is None or _unusable(current):
            raise RefreshRefused("this connection was disconnected or disabled")
        unwanted = int(current.get("credential_version") or 1) == unwanted_version
        if not unwanted and not expiry_is_near(current.get("expires_at")):
            return current
        lease = current.get("refresh_lease_expires_at")
        remaining = deadline - loop.time()
        unanswered = _unanswered.get(connection_id) == int(current.get("refresh_generation") or 0)
        if not lease or expiry_is_near(lease) or remaining <= 0 or unanswered:
            raise RefreshRefused(
                "this connection's credential was not renewed in time; try again in a minute",
                uncertain=True,
            )
        await asyncio.sleep(min(1.0, remaining))


def _build_request(row: Mapping[str, Any], *, cipher: CredentialCipher) -> oauth.TokenRequest:
    token_endpoint = str(row.get("token_endpoint") or "")
    if not token_endpoint:
        # Never guessed: one built from the issuer's origin is right often enough to be dangerous.
        raise RefreshRefused(
            "this connection has no recorded token endpoint; reconnect it",
            kind="protocol_incompatible",
        )
    config = row.get("auth_config")
    settings = config if isinstance(config, Mapping) else {}
    if settings.get("managed_github_oauth"):
        credentials = github_oauth.client_credentials()
        if (
            credentials is None
            or credentials[0] != settings.get("client_id")
            or not github_oauth.is_endpoint(str(row.get("url") or ""))
            or not github_oauth.is_managed(
                issuer=str(row["issuer"]),
                token_endpoint=token_endpoint,
                resource=str(row["resource"]),
            )
        ):
            raise RefreshRefused("GitHub sign-in settings changed. Sign in with GitHub again.")
        client_secret: str | None = credentials[1]
    else:
        # A client secret is sealed under its own domain, never the tokens' cipher.
        client_secret = _decrypt(None, row.get("client_secret_ciphertext"))
    identity = oauth.ClientIdentity(
        client_id=str(settings.get("client_id") or ""),
        registration=row.get("registration") or "dcr",
        client_secret=client_secret,
        auth_method=str(row.get("client_auth_method") or "none"),
    )
    data = {
        "grant_type": "refresh_token",
        "refresh_token": _decrypt(cipher, row.get("refresh_token_ciphertext")) or "",
        "client_id": identity.client_id,
        "resource": str(row["resource"]),
    }
    if scopes := row.get("scopes"):
        data["scope"] = " ".join(scopes)
    return oauth.TokenRequest(url=token_endpoint, data=data, client=identity)


def _decrypt(cipher: CredentialCipher | None, value: Any) -> str | None:
    """Decrypt one stored secret, under the OAuth cipher without a ``cipher``."""
    if not value:
        return None
    try:
        return (cipher or oauth_cipher()).decrypt(str(value))
    except CredentialCipherError as exc:
        raise RefreshRefused(
            "this connection's stored credential could not be read; reconnect it"
        ) from exc


#: Transport failures that prove the request never left this process.
_NOT_SENT_ERRORS = (httpx.ConnectError, httpx.ConnectTimeout, httpx.PoolTimeout)

#: RFC 6749 section 5.2's token-endpoint errors, plus RFC 8707's ``invalid_target`` and what GitHub
#: calls a refresh token that has ended. GitHub's ``incorrect_client_credentials`` is left out: that
#: client is the deployment's, so no owner can mend it by signing in.
_NAMED_REFUSALS = frozenset(
    {
        "bad_refresh_token",
        "invalid_client",
        "invalid_grant",
        "invalid_request",
        "invalid_scope",
        "invalid_target",
        "unauthorized_client",
        "unsupported_grant_type",
    }
)


#: The refusals that say the grant or its client has ended. The others are about this request.
_GRANT_ENDED = frozenset(
    {"bad_refresh_token", "invalid_client", "invalid_grant", "unauthorized_client"}
)


def _named_refusal(reply: Reply) -> str:
    """The OAuth error a response names, or an empty string.

    GitHub names it in a 200. A 5xx names none: a gateway in front of the issuer
    produces it, and the issuer may have rotated the refresh token by then. Nor do
    a 408 and a 429, which are about the moment and not the request.
    """
    if reply.status >= 500 or reply.status in (408, 429):
        return ""
    try:
        error = reply.document().get("error")
    except ValueError:
        return ""
    return error if isinstance(error, str) and error in _NAMED_REFUSALS else ""


async def _post(
    request: oauth.TokenRequest,
    *,
    policy: EgressPolicy,
) -> Mapping[str, Any]:
    """Perform the token request, within the lease; every failure is a :class:`RefreshRefused`."""
    loop = asyncio.get_running_loop()
    deadline = loop.time() + REFRESH_EXCHANGE_SECONDS
    try:
        async with asyncio.timeout_at(deadline):
            endpoint = validate_endpoint(request.url, policy)
            await resolve_checked(endpoint, policy)
    except EndpointRejected as exc:
        raise RefreshRefused(str(exc), kind=str(exc.kind)) from exc
    except TimeoutError as exc:
        raise RefreshRefused(
            "the token endpoint could not be resolved in time",
            kind=ConnectionErrorKind.UNREACHABLE.value,
        ) from exc
    except OSError as exc:
        raise RefreshRefused(
            f"the token endpoint could not be resolved: {network_failure(exc)}",
            kind=ConnectionErrorKind.UNREACHABLE.value,
        ) from exc

    try:
        async with asyncio.timeout_at(deadline):
            reply = await exchange(
                endpoint,
                "POST",
                timeout=httpx.Timeout(20.0),
                headers=request.headers(),
                form=request.form(),
            )
    except TransportError as exc:
        # The issuer may have finished an answer the platform refused to read.
        raise RefreshRefused(
            str(exc), kind=ConnectionErrorKind.PROTOCOL_INCOMPATIBLE.value, uncertain=True
        ) from exc
    except TimeoutError as exc:
        raise RefreshRefused(
            "the token endpoint did not answer in time",
            kind=ConnectionErrorKind.UNREACHABLE.value,
            uncertain=True,
        ) from exc
    except _NOT_SENT_ERRORS as exc:
        raise RefreshRefused(
            f"the token endpoint could not be reached: {network_failure(exc)}",
            kind=ConnectionErrorKind.UNREACHABLE.value,
        ) from exc
    except httpx.HTTPError as exc:
        raise RefreshRefused(
            f"the token endpoint did not answer: {network_failure(exc)}",
            kind=ConnectionErrorKind.UNREACHABLE.value,
            uncertain=True,
        ) from exc

    status = reply.status
    if refusal := _named_refusal(reply):
        refused = GrantRefused if refusal in _GRANT_ENDED else RequestRefused
        raise refused(f"the token endpoint answered {status} ({refusal})")
    if status >= 400:
        raise RefreshRefused(f"the token endpoint answered {status}", uncertain=True)
    try:
        return reply.document()
    except ValueError as exc:
        # A 2xx without a token response is not the issuer declining, so uncertain.
        raise RefreshRefused(
            "the token endpoint's answer could not be read",
            kind=ConnectionErrorKind.PROTOCOL_INCOMPATIBLE.value,
            uncertain=True,
        ) from exc

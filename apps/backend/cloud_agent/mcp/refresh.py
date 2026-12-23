"""Keeping a stored credential usable without asking the user again.

One refresher runs at a time, holding a fenced lease that expires if it dies.
The lease is given back early only when the refresh token was certainly not
spent: a rotating issuer reads a replayed one as a stolen grant. The write is
conditional on the authorization epoch, so a disconnect wins.

A refresh runs in a task of its own, shared by this process's callers: one that
goes away must not cancel an exchange whose replacement token only the write
that follows it can save.
"""

from __future__ import annotations

import asyncio
import functools
import json
import time
from collections.abc import Mapping
from dataclasses import dataclass
from typing import TYPE_CHECKING, Any

import httpx

from cloud_agent.crypto.credential_cipher import CredentialCipher, CredentialCipherError
from cloud_agent.logging_utils import get_logger
from cloud_agent.mcp import github_oauth, oauth
from cloud_agent.mcp.models import ConnectionErrorKind
from cloud_agent.mcp.net_policy import (
    EndpointRejected,
    protected_policy,
    resolve_checked,
    validate_endpoint,
)
from cloud_agent.mcp.network_failure import network_failure
from cloud_agent.mcp.registry import can_refresh, expiry_is_near, mcp_cipher, oauth_cipher
from cloud_agent.mcp.transports import TransportError, exchange
from cloud_agent.source_control.token_renewal import SharedRotations

if TYPE_CHECKING:
    from cloud_agent.mcp.net_policy import EgressPolicy
    from cloud_agent.ports.mcp import McpConnectionRepository

logger = get_logger(__name__)

#: Refresh this long before expiry: a tool call can take minutes.
REFRESH_MARGIN_SECONDS = 120

#: How long one worker may hold the claim on a refresh: longer than the whole exchange, with room
#: for the fenced write that follows it.
REFRESH_LEASE_SECONDS = 60.0

#: The token exchange as a whole; ``httpx``'s timeout bounds each operation.
REFRESH_EXCHANGE_SECONDS = REFRESH_LEASE_SECONDS - 10.0

#: Each operation of the token request, and how long shutdown waits for the refreshes in flight.
REFRESH_REQUEST_SECONDS = 20.0


class RefreshRefused(RuntimeError):
    """Raised when a credential cannot be refreshed, with a reason to show.

    ``uncertain`` is true when the authorization server may have acted on the
    request: anything sent that it did not refuse by a named OAuth error.
    """

    def __init__(self, message: str, *, kind: str = "needs_authorization", uncertain: bool = False):
        super().__init__(message)
        self.kind = kind
        self.uncertain = uncertain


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


async def drain_refreshes() -> None:
    """Wait, for at most a request timeout, for the refreshes in flight here.

    Shutdown calls this before it closes the database pool: an issuer may already
    have replaced a refresh token, and only the refresh's write keeps the new one.
    """
    started = time.monotonic()
    drained, abandoned = await _refreshes.drain(timeout_s=REFRESH_REQUEST_SECONDS)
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


async def refresh_credential(
    store: McpConnectionRepository,
    *,
    row: Mapping[str, Any],
    policy: EgressPolicy | None = None,
    cipher: CredentialCipher | None = None,
) -> RefreshOutcome:
    """Refresh one connection's credential if it is close to expiring.

    Raises :class:`RefreshRefused` only when a refresh was required and did not happen.
    """
    if not should_refresh(row):
        if not can_refresh(row) and expiry_is_near(row.get("expires_at")):
            raise RefreshRefused("this connection has expired; connect it again")
        return RefreshOutcome(refreshed=False)

    try:
        credential_cipher = cipher or mcp_cipher()
    except CredentialCipherError as exc:
        raise RefreshRefused(
            "this deployment has no MCP encryption key, so a credential cannot be read"
        ) from exc

    claimed = await store.claim_mcp_refresh(
        connection_id=int(row["id"]),
        expected_credential_version=int(row.get("credential_version") or 1),
        lease_seconds=REFRESH_LEASE_SECONDS,
    )
    if claimed is None:
        # A second call with a rotating refresh token would invalidate the holder's.
        return RefreshOutcome(refreshed=False, contended=True)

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
        if not exc.uncertain:
            await _release(store, claimed)
        else:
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
        raise RefreshRefused(
            f"this connection could not be refreshed: {exc}", uncertain=True
        ) from exc

    written = await store.set_mcp_credential(
        connection_id=int(claimed["id"]),
        expected_authorization_epoch=int(claimed["authorization_epoch"]),
        access_token_ciphertext=credential_cipher.encrypt(tokens.access_token),
        refresh_token_ciphertext=credential_cipher.encrypt(refresh_token),
        expires_at=tokens.expires_at,
        scopes=list(tokens.scopes) or None,
        issuer=claimed.get("issuer"),
        resource=claimed.get("resource"),
        refresh_rotates=rotates,
        clear_refresh=False,
        # A superseding claim has its own refresh token; a slow holder must not overwrite its
        # result.
        expected_refresh_generation=int(claimed["refresh_generation"]),
        # An authorization started meanwhile keeps the epoch and moves this generation.
        expected_oauth_generation=int(claimed.get("oauth_generation") or 0),
        expected_config_revision=int(claimed.get("config_revision") or 1),
        # A callback of an earlier flow moves only the credential version.
        expected_credential_version=int(claimed.get("credential_version") or 1),
    )
    if not written:
        # The release is fenced too, so it cannot clear a successor's lease.
        await _release(store, claimed)
        raise RefreshRefused(
            "this connection moved while its credential was refreshing -- "
            "disconnected, re-authorized, or refreshed by another worker -- "
            "so the credential this attempt obtained was not written"
        )
    logger.info(
        "agent_mcp_refreshed",
        extra={"event": "agent_mcp_refreshed", "connection_id": claimed["id"]},
    )
    return RefreshOutcome(refreshed=True)


async def _release(store: McpConnectionRepository, claimed: Mapping[str, Any]) -> None:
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
    store: McpConnectionRepository,
    *,
    row: Mapping[str, Any],
    policy: EgressPolicy | None = None,
) -> Mapping[str, Any]:
    """Return the row to use, refreshing its credential first if it is due.

    ``store`` must be the pool-backed repository: the refresh may outlive this call.
    """
    if not should_refresh(row):
        return row
    connection_id = int(row["id"])
    try:
        outcome = await _refreshes.token(
            str(connection_id), lambda: refresh_credential(store, row=row, policy=policy)
        )
    except RefreshRefused as exc:
        # A refresh starts ahead of the stored token's end, and until then the token still serves.
        current = await store.get_mcp_connection(connection_id=connection_id)
        if current is None or _unusable(current) or expiry_is_near(current.get("expires_at")):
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
        return await _after_contended_refresh(store, connection_id=connection_id)
    if not outcome.refreshed:
        return row
    refreshed = await store.get_mcp_connection(connection_id=connection_id)
    return refreshed or row


def _unusable(row: Mapping[str, Any]) -> bool:
    """Whether its owner disconnected or disabled this connection."""
    return row.get("deleted_at") is not None or row.get("status") == "disabled"


async def _after_contended_refresh(
    store: McpConnectionRepository, *, connection_id: int
) -> Mapping[str, Any]:
    """Return the row as soon as its credential is live, waiting for the lease holder if it expired."""
    loop = asyncio.get_running_loop()
    deadline = loop.time() + REFRESH_LEASE_SECONDS
    while True:
        current = await store.get_mcp_connection(connection_id=connection_id)
        if current is None or _unusable(current):
            raise RefreshRefused("this connection was disconnected or disabled")
        if not expiry_is_near(current.get("expires_at")):
            return current
        lease = current.get("refresh_lease_expires_at")
        remaining = deadline - loop.time()
        if not lease or expiry_is_near(lease) or remaining <= 0:
            raise RefreshRefused("the connection's credential expired before refresh completed")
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

#: RFC 6749 section 5.2's token-endpoint errors, plus RFC 8707's ``invalid_target``.
_NAMED_REFUSALS = frozenset(
    {
        "invalid_client",
        "invalid_grant",
        "invalid_request",
        "invalid_scope",
        "invalid_target",
        "unauthorized_client",
        "unsupported_grant_type",
    }
)


def _named_refusal(status: int, payload: bytes) -> str:
    """The OAuth error an error response names, or an empty string.

    A 5xx names none: a gateway in front of the issuer produces it, and the issuer
    may have rotated the refresh token by then.
    """
    if status >= 500:
        return ""
    try:
        document = json.loads(payload or b"{}")
    except ValueError:
        return ""
    if not isinstance(document, Mapping):
        return ""
    error = document.get("error")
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
                timeout=httpx.Timeout(REFRESH_REQUEST_SECONDS),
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
    if status >= 400:
        refusal = _named_refusal(status, reply.payload)
        raise RefreshRefused(
            f"the token endpoint answered {status}" + (f" ({refusal})" if refusal else ""),
            kind=ConnectionErrorKind.NEEDS_AUTHORIZATION.value,
            uncertain=not refusal,
        )
    try:
        return reply.document()
    except ValueError as exc:
        # A 2xx without a token response is not the issuer declining, so uncertain.
        raise RefreshRefused(
            "the token endpoint's answer could not be read",
            kind=ConnectionErrorKind.PROTOCOL_INCOMPATIBLE.value,
            uncertain=True,
        ) from exc

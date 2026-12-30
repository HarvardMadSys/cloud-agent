"""Browser sign-in for an OAuth MCP connection: starting it and completing its callback."""

from __future__ import annotations

from typing import TYPE_CHECKING, Any, NamedTuple
from urllib.parse import urlencode, urlsplit

from fastapi import APIRouter, Depends, HTTPException, Query, Request, Response
from fastapi.responses import RedirectResponse
from pydantic import BaseModel, ConfigDict, Field

from cloud_agent.api._owner_auth import require_agent_owner
from cloud_agent.api._sensitive_routes import never_cached
from cloud_agent.api._stream_slots import MCP_SIGN_IN_SLOTS
from cloud_agent.api.deps import get_current_user, get_storage, require_local_admission
from cloud_agent.api.errors import as_http_exception
from cloud_agent.api.mcp_connections_shared import (
    _github_browser_client,
    _policy,
    _public_base_url,
    _require_store,
)
from cloud_agent.api.mcp_oauth_callback_checks import _callback_request_refusal, _stale_flow_refusal
from cloud_agent.crypto.credential_cipher import CredentialCipherError
from cloud_agent.domain.errors import Refused, Unavailable
from cloud_agent.logging_utils import get_logger
from cloud_agent.mcp import github_oauth, oauth, oauth_authorization
from cloud_agent.mcp.registry import mcp_cipher, oauth_cipher
from cloud_agent.outbound.http_body import IDENTITY_ENCODING_HEADERS
from cloud_agent.settings import setting_env

if TYPE_CHECKING:
    from collections.abc import Mapping

    from cloud_agent.outbound.addresses import EgressPolicy
    from cloud_agent.storage.assembly import Storage

#: One logger for every MCP owner route.
logger = get_logger("cloud_agent.api.mcp_connections")

router = APIRouter(prefix="/v1/agent/mcp", tags=["agent-mcp"], dependencies=[Depends(never_cached)])


class AuthorizeRequest(BaseModel):
    """The client to authorize as, when the server cannot register one for us."""

    model_config = ConfigDict(extra="forbid")

    client_id: str | None = Field(default=None, max_length=512)
    client_secret: str | None = Field(default=None, max_length=512)


class AuthorizeResponse(BaseModel):
    """Where to send the browser, and what the flow is waiting for."""

    authorization_url: str | None = None
    needs_client_id: bool = False
    message: str = ""
    redirect_uri: str | None = None


@router.post("/connections/{connection_id}/authorize", response_model=AuthorizeResponse)
async def authorize_connection(
    connection_id: int,
    body: AuthorizeRequest | None = None,
    user: dict[str, Any] = Depends(require_agent_owner),
    store: Storage | None = Depends(get_storage),
) -> AuthorizeResponse:
    """Start a browser authorization for an OAuth connection.

    429 while the account is starting two others, or the service as many as it starts at a time.
    """
    job_store = _require_store(store)
    slot = MCP_SIGN_IN_SLOTS.acquire(str(user["user_id"]))
    try:
        outcome = await oauth_authorization.start_authorization(
            job_store.mcp,
            connection_id=connection_id,
            user_id=user["user_id"],
            client_id=body.client_id if body is not None else None,
            client_secret=body.client_secret if body is not None else None,
            base_url=_public_base_url(),
            policy=_policy(),
            github_client=_github_browser_client(),
        )
    except (Refused, Unavailable) as exc:
        raise as_http_exception(exc) from exc
    except oauth_authorization.SignInUnavailable as exc:
        raise HTTPException(status_code=503, detail={"error": {"message": str(exc)}}) from exc
    finally:
        slot.release()
    if isinstance(outcome, oauth_authorization.ClientIdNeeded):
        return AuthorizeResponse(
            needs_client_id=True, message=outcome.message, redirect_uri=outcome.redirect_uri
        )
    return AuthorizeResponse(authorization_url=outcome.authorization_url)


async def _callback_session_user(
    request: Request, storage: Any = Depends(get_storage)
) -> str | None:
    """The Agent account the returning browser is signed in as, or ``None``.

    Answered rather than raised: the callback is a browser navigation, and a 401 body is a dead
    end.
    """
    try:
        user = await get_current_user(request, authorization=None, storage=storage)
        await require_local_admission(request, str(user["user_id"]))
    except HTTPException:
        return None
    return str(user["user_id"])


#: Fixed text: nothing about the flow, or about who started it, is disclosed.
_CALLBACK_NEEDS_SESSION = (
    "sign in to the account that started this authorization, then sign in to the server again"
)


class _StartedFlow(NamedTuple):
    """The flow a returning browser completes, and the connection it is for."""

    provider: str
    flow: dict[str, Any]
    row: dict[str, Any]
    uses_github_client: bool


async def _started_flow(
    job_store: Storage, provider: str, *, state: str, session_user: str
) -> _StartedFlow | Response:
    """Consume the flow that ``state`` names for this account, or the redirect that refuses it."""
    flow = await job_store.mcp.consume_mcp_oauth_flow(
        state_hash=oauth.state_hash(state), user_id=session_user
    )
    if flow is None:
        # One answer for expired, used and another account's, so a state value cannot be probed.
        return _callback_redirect(
            provider,
            ok=False,
            message=(
                "this authorization expired, was already used, or was started by another account"
            ),
        )
    uses_github_client = github_oauth.is_managed(
        issuer=flow["issuer"],
        token_endpoint=flow["token_endpoint"],
        resource=str(flow["resource"]),
    ) and urlsplit(str(flow["redirect_uri"])).path.endswith("/v1/agent/mcp/oauth/callback/github")
    managed_github = provider == "github" and uses_github_client
    if str(flow["connection_id"]) != str(provider) and not managed_github:
        # A state minted for one connection cannot complete another's flow.
        return _callback_redirect(
            provider, ok=False, message="this authorization is not for that connection"
        )
    if managed_github:
        provider = str(flow["connection_id"])

    row = await job_store.mcp.get_mcp_connection(connection_id=int(flow["connection_id"]))
    if row is None or row.get("deleted_at") is not None:
        return _callback_redirect(provider, ok=False, message="that connection was removed")
    stale = _stale_flow_refusal(row, flow)
    if stale is not None:
        return _callback_redirect(provider, ok=False, message=stale)
    return _StartedFlow(provider, flow, row, uses_github_client)


def _parties(
    flow: Mapping[str, Any],
) -> tuple[oauth.AuthorizationServerMetadata, oauth.ClientIdentity]:
    """The issuer and the client that a stored flow was started with."""
    metadata = oauth.AuthorizationServerMetadata(
        issuer=str(flow["issuer"]),
        authorization_endpoint=str(flow["authorization_endpoint"]),
        token_endpoint=str(flow["token_endpoint"]),
        registration_endpoint=flow.get("registration_endpoint"),
    )
    identity = oauth.ClientIdentity(
        client_id=str(flow["client_id"]),
        registration=flow.get("registration") or "dcr",
        client_secret=(
            oauth_cipher().decrypt(str(flow["client_secret_ciphertext"]))
            if flow.get("client_secret_ciphertext")
            else None
        ),
        auth_method=str(flow["client_auth_method"]),
    )
    return metadata, identity


async def _asked_again(
    job_store: Storage, provider: str, *, error: str, state: str, session_user: str
) -> Response | None:
    """The browser sent back to the issuer to ask for less, or ``None`` to show its error."""
    started = await _started_flow(job_store, provider, state=state, session_user=session_user)
    if isinstance(started, Response) or started.uses_github_client:
        return None
    event = "agent_mcp_scopes_retry_failed"
    failure = {"event": event, "connection_id": started.flow["connection_id"]}
    try:
        slot = MCP_SIGN_IN_SLOTS.acquire(session_user)
    except HTTPException:
        logger.warning(event, extra={**failure, "reason": "too many sign-ins at once"})
        return None
    try:
        _, identity = _parties(started.flow)
        url = await oauth_authorization.ask_again_for_less(
            job_store.mcp,
            started.flow,
            started.row,
            identity=identity,
            error=error,
            policy=_policy(),
        )
    except (CredentialCipherError, oauth.OAuthError, Refused, Unavailable) as exc:
        logger.warning(event, extra={**failure, "reason": str(exc)})
        return None
    finally:
        slot.release()
    if url is None:
        return None
    return RedirectResponse(url=url, status_code=302)


@router.get("/oauth/callback/{provider}", response_model=None)
async def oauth_callback(
    provider: str,
    request: Request,
    state: str = Query(""),
    code: str = Query(""),
    error: str = Query(""),
    store: Storage | None = Depends(get_storage),
    session_user: str | None = Depends(_callback_session_user),
) -> Response:
    """Complete a browser authorization, fenced to the flow that started it.

    A flow is consumed only for the account that started it, before any code is exchanged.
    Otherwise a consent URL started by one user and approved in another person's browser would
    store that person's grant on the first user's connection (RFC 9700's code injection, which
    PKCE does not stop because the platform holds the verifier).
    """
    job_store = _require_store(store)
    if error in ("invalid_scope", "invalid_request") and state and session_user is not None:
        again = await _asked_again(
            job_store, provider, error=error, state=state, session_user=session_user
        )
        if again is not None:
            return again
    refusal = _callback_request_refusal(provider, error=error, state=state, code=code)
    if refusal is not None:
        return _callback_redirect(provider, ok=False, message=refusal)
    if session_user is None:
        return _callback_redirect(provider, ok=False, message=_CALLBACK_NEEDS_SESSION)

    started = await _started_flow(job_store, provider, state=state, session_user=session_user)
    if isinstance(started, Response):
        return started
    provider, flow, row, uses_github_client = started

    cipher = oauth_cipher()
    try:
        verifier = cipher.decrypt(str(flow["code_verifier_ciphertext"]))
    except CredentialCipherError:
        return _callback_redirect(provider, ok=False, message="this flow could not be read")

    from cloud_agent.mcp.transports import TransportError

    metadata, identity = _parties(flow)
    token_request = oauth.TokenRequest(
        url=metadata.token_endpoint,
        data={
            "grant_type": "authorization_code",
            "code": code,
            "redirect_uri": str(flow["redirect_uri"]),
            "client_id": identity.client_id,
            "code_verifier": verifier,
            "resource": str(flow["resource"]),
        },
        client=identity,
    )
    try:
        payload = await _post_form(token_request, policy=_policy())
        tokens = oauth.parse_token_response(payload)
    except (TransportError, oauth.OAuthError) as exc:
        logger.warning("agent_mcp_oauth_exchange_failed", exc_info=True)
        return _callback_redirect(provider, ok=False, message=str(exc))

    credential_cipher = mcp_cipher()
    auth_config_patch: dict[str, Any] = {"client_id": identity.client_id}
    if uses_github_client or (row.get("auth_config") or {}).get("managed_github_oauth"):
        auth_config_patch["managed_github_oauth"] = uses_github_client
    written = await job_store.mcp.set_mcp_credential(
        connection_id=int(flow["connection_id"]),
        expected_authorization_epoch=int(flow["authorization_epoch"]),
        access_token_ciphertext=credential_cipher.encrypt(tokens.access_token),
        refresh_token_ciphertext=(
            credential_cipher.encrypt(tokens.refresh_token) if tokens.refresh_token else None
        ),
        expires_at=tokens.expires_at,
        scopes=list(tokens.scopes) or list(flow.get("scopes") or []),
        issuer=metadata.issuer,
        resource=str(flow["resource"]),
        # Not knowable here (RFC 6749 §6); ``oauth.apply_refresh`` records it once observed.
        refresh_rotates=False,
        client_auth_method=identity.auth_method,
        registration=identity.registration,
        # The client this authorization used, which every refresh needs. Merged inside the
        # fenced write, because ``set_mcp_client_registration`` would bump the OAuth generation
        # and refuse this very write.
        auth_config_patch=auth_config_patch,
        # The managed app secret remains in encrypted settings, not the user's connection.
        # Otherwise keep the flow's ciphertext under its OAuth key domain.
        client_secret_ciphertext=(
            None if uses_github_client else flow.get("client_secret_ciphertext")
        ),
        token_endpoint=metadata.token_endpoint,
        registration_endpoint=metadata.registration_endpoint,
        # The previous refresh token belonged to a different grant.
        clear_refresh=True,
        reset_status=True,
        # Re-checked here because a newer flow may have completed during the token request,
        # which the epoch would not catch.
        expected_oauth_generation=int(flow["oauth_generation"])
        if flow.get("oauth_generation") is not None
        else None,
        expected_config_revision=int(flow["config_revision"])
        if flow.get("config_revision") is not None
        else None,
    )
    if not written:
        return _callback_redirect(
            provider, ok=False, message="the connection changed during authorization"
        )
    logger.info(
        "agent_mcp_authorized",
        extra={"event": "agent_mcp_authorized", "connection_id": flow["connection_id"]},
    )
    return _callback_redirect(str(flow["connection_id"]), ok=True, message="")


async def _post_form(request: oauth.TokenRequest, *, policy: EgressPolicy) -> Mapping[str, Any]:
    """POST a token request under the egress policy.

    Every failure ends as the caller's own refusal type, because the callback must redirect the
    browser rather than raise a 500.
    """
    import httpx

    from cloud_agent.mcp.transports import TransportError, exchange
    from cloud_agent.outbound.addresses import (
        EndpointRejected,
        resolve_checked,
        validate_endpoint,
    )
    from cloud_agent.outbound.network_failure import network_failure

    try:
        endpoint = validate_endpoint(request.url, policy)
        await resolve_checked(endpoint, policy)
    except EndpointRejected as exc:
        raise TransportError(str(exc), kind=exc.kind) from exc
    except OSError as exc:
        raise TransportError(
            f"the token endpoint could not be resolved: {network_failure(exc)}"
        ) from exc

    try:
        reply = await exchange(
            endpoint,
            "POST",
            timeout=httpx.Timeout(20.0),
            headers={
                "Accept": "application/json",
                **request.headers(),
                **IDENTITY_ENCODING_HEADERS,
            },
            form=request.form(),
        )
    except (httpx.HTTPError, TransportError) as exc:
        reason = str(exc) if isinstance(exc, TransportError) else network_failure(exc)
        raise TransportError(f"the token endpoint could not be reached: {reason}") from exc
    if reply.status >= 400:
        raise TransportError(
            f"the token endpoint answered {reply.status}", kind="needs_authorization"
        )
    try:
        return reply.document()
    except ValueError as exc:
        raise TransportError(f"the token response {exc}") from exc


def _callback_redirect(provider: str, *, ok: bool, message: str) -> Response:
    """Send the browser back to the app with a result it can display."""
    # The web app's origin and mount path may differ from the API's.
    base = (setting_env("AGENT_WEB_BASE_URL") or "").strip().rstrip("/")
    result = {"mcp_authorized": "1" if ok else "0", "mcp_connection": provider}
    if message:
        result["mcp_message"] = message
    target = f"{base}/settings/plugins?{urlencode(result)}"
    return RedirectResponse(url=target, status_code=302)

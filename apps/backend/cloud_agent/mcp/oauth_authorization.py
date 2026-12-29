"""Starting a browser authorization for an OAuth MCP connection."""

from __future__ import annotations

from collections.abc import Mapping
from contextlib import suppress
from dataclasses import dataclass, replace
from datetime import UTC, datetime
from typing import TYPE_CHECKING, Any, Protocol

import httpx

from cloud_agent.crypto.credential_cipher import CredentialCipherError
from cloud_agent.domain.errors import Refused, Unavailable
from cloud_agent.logging_utils import get_logger
from cloud_agent.mcp import github_oauth, oauth
from cloud_agent.mcp.models import AuthKind
from cloud_agent.mcp.registry import connection_from_row, oauth_cipher
from cloud_agent.mcp.transports import (
    TransportError,
    exchange,
    fetch_metadata,
    guard_target,
    named_resource_metadata,
)
from cloud_agent.outbound.addresses import EndpointRejected
from cloud_agent.outbound.network_failure import network_failure
from cloud_agent.settings import application_name

if TYPE_CHECKING:
    from cloud_agent.mcp.models import McpConnection
    from cloud_agent.outbound.addresses import EgressPolicy

logger = get_logger(__name__)


@dataclass(frozen=True)
class AuthorizationStarted:
    """The browser goes to ``authorization_url``."""

    authorization_url: str


@dataclass(frozen=True)
class ClientIdNeeded:
    """The server needs a client the owner registers at ``redirect_uri``."""

    message: str
    redirect_uri: str


class RegistrationRefused(Refused):
    """The authorization server registers no client for whoever asks."""


class RegistrationInvalid(RegistrationRefused):
    """It refuses something this registration asks for (RFC 7591 section 3.2.2)."""


class SignInUnavailable(Exception):
    """GitHub's browser sign-in has no client yet; an outage with no error type."""


@dataclass(frozen=True)
class _ChosenClient:
    identity: oauth.ClientIdentity
    metadata: oauth.AuthorizationServerMetadata
    managed: bool


def _invalid(message: str) -> Refused:
    return Refused("invalid", "invalid_request_error", message)


def _changed() -> Refused:
    return Refused("conflict", "conflict", "this connection changed while you were authorizing it")


def _no_encryption_key() -> Unavailable:
    """The deployment cannot hold a credential at all."""
    return Unavailable("server_error", "this deployment has no MCP encryption key configured")


def callback_url(base_url: str, connection_id: int) -> str:
    """The one redirect URI for a connection, used to register, authorize and redeem."""
    return oauth.redirect_uri(base_url, str(connection_id))


class _SignInStore(Protocol):
    """What a sign-in asks of ``Storage.mcp``."""

    async def get_mcp_connection(
        self, *, connection_id: int, user_id: str
    ) -> dict[str, Any] | None: ...

    async def set_mcp_client_registration(
        self,
        *,
        connection_id: int,
        user_id: str,
        issuer: str | None,
        client_id: str,
        client_secret_ciphertext: str | None,
    ) -> bool: ...

    async def create_mcp_oauth_flow(
        self,
        *,
        state_hash: str,
        user_id: str,
        connection_id: int,
        config_revision: int,
        authorization_epoch: int,
        expected_oauth_generation: int,
        code_verifier_ciphertext: str,
        client_id: str,
        client_secret_ciphertext: str | None,
        client_auth_method: str,
        registration: str,
        issuer: str,
        resource: str,
        redirect_uri: str,
        scopes: list[str],
        authorization_endpoint: str,
        token_endpoint: str,
        registration_endpoint: str | None,
        expires_at: datetime,
    ) -> int | None: ...


async def _with_supplied_client(
    store: _SignInStore,
    row: Mapping[str, Any],
    *,
    issuer: str | None,
    client_id: str,
    client_secret: str | None,
) -> Mapping[str, Any]:
    """The row with the client its owner supplied for ``issuer``, stored where that is the row's.

    For another issuer only the flow carries it. Until that sign-in ends, a refresh still pairs
    the row's client with the former issuer's token endpoint.
    """
    client_id = client_id.strip()
    secret_ciphertext = None
    if client_secret:
        try:
            secret_ciphertext = oauth_cipher().encrypt(client_secret)
        except CredentialCipherError as exc:
            raise _no_encryption_key() from exc
    if issuer and _moved(row, issuer):
        return {
            **row,
            "auth_config": {**_configured(row), "client_id": client_id},
            "client_secret_ciphertext": secret_ciphertext,
            "registration": "preregistered",
        }
    connection_id, user_id = int(row["id"]), str(row["user_id"])
    stored = await store.set_mcp_client_registration(
        connection_id=connection_id,
        user_id=user_id,
        issuer=issuer,
        client_id=client_id,
        client_secret_ciphertext=secret_ciphertext,
    )
    if not stored:
        raise _changed()
    refreshed = await store.get_mcp_connection(connection_id=connection_id, user_id=user_id)
    if refreshed is None or refreshed["config_revision"] != row["config_revision"]:
        # ``issuer`` was found from the address the connection had before an edit.
        raise _changed()
    return refreshed


def _configured(row: Mapping[str, Any]) -> Mapping[str, Any]:
    settings = row.get("auth_config")
    return settings if isinstance(settings, Mapping) else {}


def _without_client(row: Mapping[str, Any]) -> Mapping[str, Any]:
    settings = {key: value for key, value in _configured(row).items() if key != "client_id"}
    return {**row, "auth_config": settings, "client_secret_ciphertext": None}


def _unplaced_client(row: Mapping[str, Any]) -> str | None:
    """The client an owner supplied while no issuer could be found; the first one found keeps it."""
    configured = _configured(row)
    if row.get("issuer") or row.get("registration") != "preregistered":
        return None
    return None if configured.get("managed_github_oauth") else configured.get("client_id")


def _moved(row: Mapping[str, Any], issuer: str) -> bool:
    """Whether the row's client was made at another issuer than the one to sign in at now."""
    return bool(row.get("issuer")) and not oauth.same_issuer(issuer, str(row["issuer"]))


def _without_former_client(row: Mapping[str, Any]) -> Mapping[str, Any]:
    """The row, less the client registered at an issuer that its server no longer uses.

    A client and its secret are never sent to another issuer. One that its owner supplied has to
    be supplied again; GitHub's managed app is held to its own endpoints by ``_managed_client``.
    """
    configured = _configured(row)
    if not configured.get("client_id") or configured.get("managed_github_oauth"):
        return row
    if row.get("registration") != "dcr":
        raise oauth.OAuthError(
            "this server now signs in at another authorization server, where the saved client "
            "is not used. Provide a client id, and its secret if it has one, for the new one.",
            kind="client_registration_required",
        )
    return _without_client(row)


def _oauth_target(row: Mapping[str, Any], *, base_url: str) -> McpConnection:
    """An OAuth connection with an address, on a deployment with a callback."""
    connection = connection_from_row(row)
    if connection.auth.kind is not AuthKind.OAUTH:
        raise _invalid("this connection does not use OAuth")
    if not connection.config.url:
        raise _invalid("this connection has no address to authorize against")
    if not base_url:
        raise Unavailable(
            "server_error",
            "Server sign-in is unavailable because this deployment's public "
            "callback address is not configured. Please contact the administrator.",
        )
    return connection


async def _discover(
    connection: McpConnection, *, policy: EgressPolicy
) -> tuple[oauth.ProtectedResourceMetadata | None, oauth.AuthorizationServerMetadata]:
    """The authorization server, found from the connection's address."""
    try:
        return await oauth.discover_authorization_server(
            fetch_metadata,
            resource_url=str(connection.config.url),
            policy=policy,
            issuer=connection.auth.oauth.issuer if connection.auth.oauth else None,
            challenge=named_resource_metadata,
        )
    except (oauth.OAuthError, TransportError, EndpointRejected) as exc:
        raise _invalid(str(exc)) from exc


def _managed_client(
    connection: McpConnection,
    metadata: oauth.AuthorizationServerMetadata,
    managed: tuple[str, str],
) -> tuple[str, str]:
    """GitHub's shared app, only while discovery returned GitHub's own endpoints."""
    if (
        not github_oauth.is_managed(
            issuer=metadata.issuer,
            token_endpoint=metadata.token_endpoint,
            resource=connection.config.url,
        )
        or metadata.authorization_endpoint != github_oauth.AUTHORIZATION_ENDPOINT
    ):
        raise oauth.OAuthError("GitHub returned unexpected sign-in endpoints.")
    return managed


async def _without_replaced_client(
    row: Mapping[str, Any],
    metadata: oauth.AuthorizationServerMetadata,
    *,
    policy: EgressPolicy,
    redirect_uri: str,
) -> Mapping[str, Any]:
    """The row, less a stored client that this sign-in should replace by registering a new one.

    An issuer may drop a client that was registered automatically, so one is registered for
    each sign-in. A ``preregistered`` one is its owner's, or an automatic one that a second
    sign-in once stored as that. Nothing tells the two apart, so a public one is replaced only
    when the issuer says it does not know it, and is then of no use whoever it belongs to. A
    client with a secret is always kept: the issuer may be refusing the secret.
    """
    configured = _configured(row)
    client_id = str(configured.get("client_id") or "")
    if (
        not client_id
        or not metadata.registration_endpoint
        or configured.get("managed_github_oauth")
    ):
        return row
    client = oauth.ClientIdentity(client_id=client_id, registration="preregistered")
    if row.get("registration") != "dcr" and (
        row.get("client_secret_ciphertext")
        or not metadata.allows_public_clients()
        or not await _forgotten(metadata, client, policy=policy, redirect_uri=redirect_uri)
    ):
        return row
    return _without_client(row)


async def _forgotten(
    metadata: oauth.AuthorizationServerMetadata,
    client: oauth.ClientIdentity,
    *,
    policy: EgressPolicy,
    redirect_uri: str,
) -> bool:
    """Whether the issuer says that it does not know this client, or no longer takes its secret.

    Its token endpoint is asked to redeem a code it never issued: it refuses an unknown client
    as ``invalid_client`` and the code of a known one as ``invalid_grant`` (RFC 6749 section
    5.2). Any other answer, or none, says nothing about the client.
    """
    request = oauth.TokenRequest(
        url=metadata.token_endpoint,
        data={
            "grant_type": "authorization_code",
            "code": oauth.new_state(),
            "redirect_uri": redirect_uri,
            "client_id": client.client_id,
            "code_verifier": oauth.PkcePair.generate().verifier,
        },
        client=client,
    )
    try:
        reply = await exchange(
            await guard_target(request.url, policy),
            "POST",
            timeout=httpx.Timeout(5.0),
            headers=request.headers(),
            form=request.form(),
        )
        refusal = reply.document().get("error")
    except (httpx.HTTPError, TransportError, ValueError):
        return False
    return 400 <= reply.status < 500 and refusal == "invalid_client"


def _choose_client(
    row: Mapping[str, Any],
    connection: McpConnection,
    metadata: oauth.AuthorizationServerMetadata,
    *,
    requested_client_id: str | None,
    github_client: tuple[str, str] | None,
) -> _ChosenClient:
    """Which client this flow signs in as, and the metadata it uses.

    Raises ``oauth.OAuthError`` when the owner must register one.
    """
    configured = _configured(row)
    client_id = str(configured.get("client_id") or "") or None
    github_endpoint = github_oauth.is_endpoint(connection.config.url)
    managed_client = (
        github_client
        if github_endpoint
        and (not client_id or configured.get("managed_github_oauth"))
        and not requested_client_id
        else None
    )
    secret = None
    if managed_client:
        client_id, secret = _managed_client(connection, metadata, managed_client)
    elif configured.get("managed_github_oauth") and not requested_client_id:
        raise _invalid(
            "GitHub browser sign-in is unavailable. Ask the service administrator to enable it."
        )
    elif row.get("client_secret_ciphertext"):
        secret = oauth_cipher().decrypt(str(row["client_secret_ciphertext"]))
    if github_endpoint and not client_id:
        raise SignInUnavailable(
            "GitHub browser sign-in is not available yet. "
            "Use a personal access token or ask the service administrator to enable it."
        )
    if github_endpoint and metadata.token_endpoint == github_oauth.TOKEN_ENDPOINT:
        # GitHub's metadata omits this field, but its docs take client_secret in the form body.
        metadata = replace(metadata, token_endpoint_auth_methods_supported=("client_secret_post",))
    identity = oauth.choose_registration(
        metadata, preregistered_client_id=client_id, preregistered_client_secret=secret
    )
    return _ChosenClient(identity=identity, metadata=metadata, managed=bool(managed_client))


async def _register_client(
    metadata: oauth.AuthorizationServerMetadata,
    *,
    policy: EgressPolicy,
    base_url: str,
    connection_id: int,
    scopes: tuple[str, ...],
    granted: tuple[str, ...],
) -> tuple[oauth.ClientIdentity, tuple[str, ...]]:
    """Register dynamically, for the scopes this sign-in asks for: an issuer may allow no other.

    With the client, the scopes to ask for with it.
    """
    if not metadata.registration_endpoint:
        raise _invalid("this authorization server has no registration endpoint")
    auth_method = oauth.choose_registration(metadata).auth_method
    tries = oauth.registrable_scopes(metadata, scopes, granted)
    for registered in tries:
        body = oauth.registration_request_body(
            client_name=application_name(),
            redirect_uris=[callback_url(base_url, connection_id)],
            scopes=registered,
            auth_method=auth_method,
        )
        try:
            payload = await post_json(metadata.registration_endpoint, body, policy=policy)
            break
        except RegistrationRefused as exc:
            if isinstance(exc, RegistrationInvalid) and registered != tries[-1]:
                continue
            if metadata.allows_public_clients():
                raise
            raise oauth.OAuthError(
                "this server requires a registered client secret and does not allow "
                "automatic registration. Provide a client id and secret for it.",
                kind="client_registration_required",
            ) from exc
    identity = oauth.parse_registration_response(payload, asked_for=auth_method)
    return identity, registered or scopes


def _automatic_client(row: Mapping[str, Any]) -> oauth.ClientIdentity | None:
    """The client an earlier sign-in registered, as its issuer answered it."""
    client_id = str(_configured(row).get("client_id") or "")
    if row.get("registration") != "dcr" or not client_id:
        return None
    secret = None
    if sealed := row.get("client_secret_ciphertext"):
        try:
            secret = oauth_cipher().decrypt(str(sealed))
        except CredentialCipherError:
            return None
    return oauth.ClientIdentity(
        client_id=client_id,
        registration="dcr",
        client_secret=secret,
        auth_method=str(row.get("client_auth_method") or "none"),
    )


async def _registered_client(
    row: Mapping[str, Any],
    metadata: oauth.AuthorizationServerMetadata,
    *,
    policy: EgressPolicy,
    base_url: str,
    connection_id: int,
    scopes: tuple[str, ...],
) -> tuple[oauth.ClientIdentity, tuple[str, ...]]:
    """A client registered for this sign-in, or the one registered before while that fails.

    An issuer may limit registrations, or be unable to make one now, and still know the client it
    made before. With each, the scopes to ask for: the former client may be allowed no more than
    it was granted.
    """
    granted = tuple(row.get("scopes") or ())
    try:
        return await _register_client(
            metadata,
            policy=policy,
            base_url=base_url,
            connection_id=connection_id,
            scopes=scopes,
            granted=granted,
        )
    except (Refused, oauth.OAuthError) as exc:
        client = _automatic_client(row)
        redirect_uri = callback_url(base_url, connection_id)
        if client is None or await _forgotten(
            metadata, client, policy=policy, redirect_uri=redirect_uri
        ):
            raise
        event = "agent_mcp_client_registration_failed"
        logger.warning(
            event, extra={"event": event, "connection_id": connection_id, "reason": str(exc)}
        )
        return client, oauth.scopes_granted_before(granted, scopes) or scopes


def _resource(
    connection: McpConnection, resource_metadata: oauth.ProtectedResourceMetadata | None
) -> str:
    """The OAuth resource identifier, which can differ from the MCP transport URL.

    A saved one is kept only while it still describes the current URL, which an edit may have moved.
    """
    url = str(connection.config.url)
    resource = url
    if resource_metadata:
        resource = resource_metadata.resource
    elif connection.auth.oauth and connection.auth.oauth.resource:
        with suppress(oauth.OAuthError):
            resource = oauth.parse_protected_resource_metadata(
                {"resource": connection.auth.oauth.resource}, expect=url
            ).resource
    return resource


def _flow(
    connection: McpConnection,
    connection_id: int,
    chosen: _ChosenClient,
    resource_metadata: oauth.ProtectedResourceMetadata | None,
    *,
    base_url: str,
    scopes: tuple[str, ...],
) -> oauth.OAuthFlow:
    """The flow this start offers the browser."""
    if chosen.managed:
        # Not every optional toolset scope in GitHub's metadata.
        scopes = ("repo", "read:org")
    return oauth.OAuthFlow(
        state=oauth.new_state(),
        pkce=oauth.PkcePair.generate(),
        client=chosen.identity,
        metadata=chosen.metadata,
        resource=_resource(connection, resource_metadata),
        redirect_uri=(
            oauth.redirect_uri(base_url, "github")
            if chosen.managed
            else callback_url(base_url, connection_id)
        ),
        scopes=scopes,
    )


async def _persist_flow(
    store: _SignInStore,
    flow: oauth.OAuthFlow,
    connection: McpConnection,
    *,
    connection_id: int,
    user_id: str,
) -> None:
    """Store the flow, its verifier and client secret encrypted."""
    cipher = oauth_cipher()
    identity = flow.client
    metadata = flow.metadata
    # The store allocates the generation from the value just read, so two starts cannot both claim
    # the next one.
    allocated = await store.create_mcp_oauth_flow(
        state_hash=oauth.state_hash(flow.state),
        user_id=user_id,
        connection_id=connection_id,
        config_revision=connection.config_revision,
        authorization_epoch=connection.authorization_epoch,
        expected_oauth_generation=connection.oauth_generation,
        code_verifier_ciphertext=cipher.encrypt(flow.pkce.verifier),
        client_id=identity.client_id,
        client_secret_ciphertext=(
            cipher.encrypt(identity.client_secret) if identity.client_secret else None
        ),
        client_auth_method=identity.auth_method,
        registration=identity.registration,
        issuer=metadata.issuer,
        resource=flow.resource,
        redirect_uri=flow.redirect_uri,
        scopes=list(flow.scopes),
        authorization_endpoint=metadata.authorization_endpoint,
        token_endpoint=metadata.token_endpoint,
        registration_endpoint=metadata.registration_endpoint,
        expires_at=datetime.now(UTC) + oauth.FLOW_LIFETIME,
    )
    if allocated is None:
        raise _changed()


async def start_authorization(
    store: _SignInStore,
    *,
    connection_id: int,
    user_id: str,
    client_id: str | None,
    client_secret: str | None,
    base_url: str,
    policy: EgressPolicy,
    github_client: tuple[str, str] | None,
) -> AuthorizationStarted | ClientIdNeeded:
    """Start the owner's browser authorization of one OAuth connection.

    ``client_id`` and ``client_secret`` are what the owner supplied with this request,
    if anything; ``github_client`` is the service's GitHub app.
    """
    saved = await store.get_mcp_connection(connection_id=connection_id, user_id=user_id)
    if saved is None:
        raise Refused("not_found", "not_found", "no such MCP connection")
    row: Mapping[str, Any] = saved
    try:
        connection = _oauth_target(row, base_url=base_url)
        resource_metadata, metadata = await _discover(connection, policy=policy)
    except (Refused, Unavailable):
        if client_id and not row.get("issuer"):
            # Kept for the next try, and for whichever issuer that one finds first.
            await _with_supplied_client(
                store, row, issuer=None, client_id=client_id, client_secret=client_secret
            )
        raise
    moved = _moved(row, metadata.issuer)
    if supplied := client_id or _unplaced_client(row):
        row = await _with_supplied_client(
            store,
            row,
            issuer=metadata.issuer,
            client_id=supplied,
            client_secret=client_secret if client_id else None,
        )
    if moved:
        # What the former issuer granted is not what to ask of this one.
        row = {**row, "scopes": None}
    connection = connection_from_row(row)
    try:
        if moved and not client_id:
            row = _without_former_client(row)
        stored = row
        if not client_id:
            row = await _without_replaced_client(
                row,
                metadata,
                policy=policy,
                redirect_uri=callback_url(base_url, connection_id),
            )
        chosen = _choose_client(
            row,
            connection,
            metadata,
            requested_client_id=client_id,
            github_client=github_client,
        )
        scopes = oauth.scopes_to_ask_for(
            resource_metadata, chosen.metadata, tuple(row.get("scopes") or ())
        )
        if chosen.identity.registration == "dcr":
            identity, scopes = await _registered_client(
                stored,
                chosen.metadata,
                policy=policy,
                base_url=base_url,
                connection_id=connection_id,
                scopes=scopes,
            )
            chosen = replace(chosen, identity=identity)
    except oauth.OAuthError as exc:
        if exc.kind == "client_registration_required":
            return ClientIdNeeded(
                message=str(exc), redirect_uri=callback_url(base_url, connection_id)
            )
        raise _invalid(str(exc)) from exc
    flow = _flow(
        connection, connection_id, chosen, resource_metadata, base_url=base_url, scopes=scopes
    )
    try:
        authorization_url = flow.authorization_url()
    except oauth.OAuthError as exc:
        raise _invalid(str(exc)) from exc
    await _persist_flow(store, flow, connection, connection_id=connection_id, user_id=user_id)
    return AuthorizationStarted(authorization_url=authorization_url)


async def ask_again_for_less(
    store: _SignInStore,
    flow: Mapping[str, Any],
    row: Mapping[str, Any],
    *,
    identity: oauth.ClientIdentity,
    error: str,
    policy: EgressPolicy,
) -> str | None:
    """Where to send the browser after the issuer refused ``flow`` for what it asked for.

    ``None`` when there is nothing less to ask for, or the refusal was about something else. The
    metadata is read again: a stored flow does not hold what the server and the issuer name.
    """
    connection = connection_from_row(row)
    resource_metadata, metadata = await _discover(connection, policy=policy)
    if not oauth.same_issuer(metadata.issuer, str(flow["issuer"])):
        return None
    granted = () if _moved(row, metadata.issuer) else tuple(row.get("scopes") or ())
    asked = tuple(flow.get("scopes") or ())
    scopes = oauth.fewer_scopes(
        asked,
        error=error,
        named=oauth.scopes_to_ask_for(resource_metadata, metadata, granted),
        granted=granted,
        # A token with no scope would not pass at a server that names the ones it needs.
        may_name_none=not (resource_metadata and resource_metadata.scopes_supported),
    )
    if scopes is None:
        return None
    again = oauth.OAuthFlow(
        state=oauth.new_state(),
        pkce=oauth.PkcePair.generate(),
        client=identity,
        metadata=metadata,
        resource=str(flow["resource"]),
        redirect_uri=str(flow["redirect_uri"]),
        scopes=scopes,
    )
    authorization_url = again.authorization_url()
    await _persist_flow(
        store,
        again,
        connection,
        connection_id=int(flow["connection_id"]),
        user_id=str(flow["user_id"]),
    )
    event = "agent_mcp_scopes_refused"
    logger.info(
        event,
        extra={
            "event": event,
            "connection_id": flow["connection_id"],
            "error": error,
            "left_out": " ".join(scope for scope in asked if scope not in scopes)[:500],
        },
    )
    return authorization_url


async def post_json(
    url: str, body: Mapping[str, Any], *, policy: EgressPolicy
) -> Mapping[str, Any]:
    """POST a JSON body to a URL the authorization server chose, refusing on any failure."""
    try:
        endpoint = await guard_target(url, policy)
    except TransportError as exc:
        raise _invalid(str(exc)) from exc
    try:
        reply = await exchange(
            endpoint,
            "POST",
            timeout=httpx.Timeout(15.0),
            headers={"accept": "application/json"},
            json_body=body,
        )
    except (httpx.HTTPError, TransportError) as exc:
        reason = str(exc) if isinstance(exc, TransportError) else network_failure(exc)
        raise _invalid(f"the authorization server could not be reached: {reason}") from exc
    if reply.status >= 400:
        kind: type[Refused] = RegistrationRefused
        if reply.status == 400:
            kind = RegistrationInvalid
        elif reply.status >= 500 or reply.status == 429:
            kind = Refused
        raise kind(
            "invalid",
            "invalid_request_error",
            f"the authorization server answered {reply.status} to registration",
        )
    try:
        return reply.document()
    except ValueError as exc:
        raise _invalid(f"the registration response {exc}") from exc

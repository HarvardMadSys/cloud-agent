"""Starting a browser authorization for an OAuth MCP connection."""

from __future__ import annotations

import json
from collections.abc import Mapping
from contextlib import suppress
from dataclasses import dataclass, replace
from datetime import UTC, datetime
from typing import TYPE_CHECKING, Any

import httpx

from cloud_agent.crypto.credential_cipher import CredentialCipherError
from cloud_agent.domain.errors import Refused, Unavailable
from cloud_agent.mcp import github_oauth, oauth
from cloud_agent.mcp.models import AuthKind
from cloud_agent.mcp.net_policy import EndpointRejected
from cloud_agent.mcp.network_failure import network_failure
from cloud_agent.mcp.registry import connection_from_row, oauth_cipher
from cloud_agent.mcp.transports import (
    TransportError,
    fetch_metadata,
    guard_target,
    pinned_client,
    read_bounded,
)
from cloud_agent.settings import application_name

if TYPE_CHECKING:
    from cloud_agent.mcp.models import McpConnection
    from cloud_agent.mcp.net_policy import EgressPolicy
    from cloud_agent.ports import McpConnectionRepository


@dataclass(frozen=True)
class AuthorizationStarted:
    """The browser goes to ``authorization_url``."""

    authorization_url: str


@dataclass(frozen=True)
class ClientIdNeeded:
    """The server needs a client the owner registers at ``redirect_uri``."""

    message: str
    redirect_uri: str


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


async def _connection_row(
    store: McpConnectionRepository,
    *,
    connection_id: int,
    user_id: str,
    client_id: str | None,
    client_secret: str | None,
) -> Mapping[str, Any]:
    """The owner's row, with a client id they supplied stored first."""
    row = await store.get_mcp_connection(connection_id=connection_id, user_id=user_id)
    if row is None:
        raise Refused("not_found", "not_found", "no such MCP connection")
    if not client_id:
        return row
    secret_ciphertext = None
    if client_secret:
        try:
            secret_ciphertext = oauth_cipher().encrypt(client_secret)
        except CredentialCipherError as exc:
            raise _no_encryption_key() from exc
    stored = await store.set_mcp_client_registration(
        connection_id=connection_id,
        user_id=user_id,
        client_id=client_id.strip(),
        client_secret_ciphertext=secret_ciphertext,
    )
    if not stored:
        raise _changed()
    refreshed = await store.get_mcp_connection(connection_id=connection_id, user_id=user_id)
    return refreshed or row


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
    settings = row.get("auth_config")
    configured = settings if isinstance(settings, Mapping) else {}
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
) -> oauth.ClientIdentity:
    """Register dynamically."""
    if not metadata.registration_endpoint:
        raise _invalid("this authorization server has no registration endpoint")
    body = oauth.registration_request_body(
        client_name=application_name(),
        redirect_uris=[callback_url(base_url, connection_id)],
        scopes=metadata.scopes_supported,
    )
    payload = await post_json(metadata.registration_endpoint, body, policy=policy)
    return oauth.parse_registration_response(payload)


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
) -> oauth.OAuthFlow:
    """The flow this start offers the browser."""
    scopes = oauth.default_scopes(
        resource_metadata,
        chosen.metadata,
        connection.auth.oauth.scopes if connection.auth.oauth else (),
    )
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
    store: McpConnectionRepository,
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
    store: McpConnectionRepository,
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
    row = await _connection_row(
        store,
        connection_id=connection_id,
        user_id=user_id,
        client_id=client_id,
        client_secret=client_secret,
    )
    connection = _oauth_target(row, base_url=base_url)
    resource_metadata, metadata = await _discover(connection, policy=policy)
    try:
        chosen = _choose_client(
            row,
            connection,
            metadata,
            requested_client_id=client_id,
            github_client=github_client,
        )
    except oauth.OAuthError as exc:
        if exc.kind == "client_registration_required":
            return ClientIdNeeded(
                message=str(exc), redirect_uri=callback_url(base_url, connection_id)
            )
        raise _invalid(str(exc)) from exc
    if chosen.identity.registration == "dcr":
        identity = await _register_client(
            chosen.metadata, policy=policy, base_url=base_url, connection_id=connection_id
        )
        chosen = replace(chosen, identity=identity)
    flow = _flow(connection, connection_id, chosen, resource_metadata, base_url=base_url)
    try:
        authorization_url = flow.authorization_url()
    except oauth.OAuthError as exc:
        raise _invalid(str(exc)) from exc
    await _persist_flow(store, flow, connection, connection_id=connection_id, user_id=user_id)
    return AuthorizationStarted(authorization_url=authorization_url)


async def post_json(
    url: str, body: Mapping[str, Any], *, policy: EgressPolicy
) -> Mapping[str, Any]:
    """POST a JSON body to a URL the authorization server chose, refusing on any failure."""
    try:
        endpoint = await guard_target(url, policy)
    except TransportError as exc:
        raise _invalid(str(exc)) from exc
    try:
        async with pinned_client(httpx.Timeout(15.0)) as client:
            request = client.build_request(
                "POST", endpoint.url, json=dict(body), headers={"accept": "application/json"}
            )
            response = await client.send(request, stream=True)
            payload = await read_bounded(response)
    except (httpx.HTTPError, TransportError) as exc:
        reason = str(exc) if isinstance(exc, TransportError) else network_failure(exc)
        raise _invalid(f"the authorization server could not be reached: {reason}") from exc
    if response.status_code >= 400:
        raise _invalid(f"the authorization server answered {response.status_code} to registration")
    try:
        document = json.loads(payload or b"{}")
    except ValueError as exc:
        raise _invalid("the registration response is not JSON") from exc
    if not isinstance(document, Mapping):
        raise _invalid("the registration response is not an object")
    return document

"""Resolving a session's bindings into the connections a job may actually reach.

A connection that cannot be used is reported with its reason rather than raised,
so one dead connection does not take out the ones beside it.
"""

from __future__ import annotations

import asyncio
from collections.abc import Mapping
from dataclasses import dataclass, field, replace
from datetime import UTC, datetime, timedelta
from typing import Any, Protocol
from weakref import WeakValueDictionary

from cloud_agent.crypto.credential_cipher import (
    USER_CREDENTIAL_ENCRYPTION_KEY,
    CredentialCipher,
    CredentialCipherError,
)
from cloud_agent.logging_utils import get_logger
from cloud_agent.mcp.models import (
    AuthKind,
    AuthProfile,
    Capability,
    CapabilityKind,
    CapabilitySnapshot,
    ConnectionConfig,
    ConnectionErrorKind,
    ConnectionStatus,
    ExecutionLocation,
    HeaderAuth,
    LaunchSpec,
    McpConnection,
    OAuthProfile,
    ThreadBinding,
    ToolPolicy,
    ToolRule,
    Transport,
)
from cloud_agent.mcp.net_policy import resource_covers
from cloud_agent.outbound.addresses import EndpointRejected
from cloud_agent.settings import setting_env

logger = get_logger(__name__)

#: Domain separators: one deployed key, but a ciphertext of one kind cannot be read, or planted, as
#: another.
MCP_CREDENTIAL_DOMAIN = b"hybridinference/mcp-connection/v1"

MCP_OAUTH_DOMAIN = b"hybridinference/mcp-oauth/v1"


def _credential_cipher(secret: str | None, *, domain: bytes) -> CredentialCipher:
    material = secret if secret is not None else setting_env(USER_CREDENTIAL_ENCRYPTION_KEY) or ""
    return CredentialCipher(material, domain=domain)


def mcp_cipher(secret: str | None = None) -> CredentialCipher:
    """The cipher MCP connection credentials are stored under; it raises without a deployed key."""
    return _credential_cipher(secret, domain=MCP_CREDENTIAL_DOMAIN)


def oauth_cipher(secret: str | None = None) -> CredentialCipher:
    """The cipher a flow's verifier and client secret are protected with."""
    return _credential_cipher(secret, domain=MCP_OAUTH_DOMAIN)


@dataclass(frozen=True)
class ResolvedConnection:
    """One connection, with the state that makes it usable or not."""

    connection: McpConnection
    credential: Mapping[str, Any] = field(default_factory=dict)
    snapshot: CapabilitySnapshot | None = None
    #: Why this connection cannot be used, in the owner's terms.
    error: str | None = None
    error_kind: ConnectionErrorKind = ConnectionErrorKind.NONE

    @property
    def usable(self) -> bool:
        """Whether anything may be called through this connection."""
        return self.error is None


def _parse_auth(row: Mapping[str, Any]) -> AuthProfile:
    kind = AuthKind(str(row.get("auth_kind") or AuthKind.NONE))
    config = row.get("auth_config")
    settings = config if isinstance(config, Mapping) else {}
    if kind is AuthKind.STATIC:
        return AuthProfile(
            kind=kind,
            header=HeaderAuth(
                header_name=str(settings.get("header_name") or "Authorization"),
                scheme=str(settings.get("scheme") or ""),
            ),
        )
    if kind is AuthKind.OAUTH:
        return AuthProfile(
            kind=kind,
            oauth=OAuthProfile(
                issuer=_optional(row.get("issuer")),
                resource=_optional(row.get("resource")),
                scopes=tuple(row.get("scopes") or ()),
            ),
        )
    return AuthProfile(kind=AuthKind.NONE)


def _optional(value: Any) -> str | None:
    if isinstance(value, str) and value.strip():
        return value.strip()
    return None


def _parse_launch(row: Mapping[str, Any]) -> LaunchSpec | None:
    raw = row.get("launch_spec")
    if not isinstance(raw, Mapping) or not raw.get("command"):
        return None
    return LaunchSpec(
        command=str(raw["command"]),
        args=tuple(str(arg) for arg in raw.get("args") or ()),
        env={str(key): str(value) for key, value in (raw.get("env") or {}).items()},
        cwd=_optional(raw.get("cwd")),
        sealed_env={
            str(name): str(value) for name, value in (raw.get("env_secrets") or {}).items()
        },
    )


def connection_from_row(row: Mapping[str, Any]) -> McpConnection:
    """Build the domain model for one stored connection row."""
    transport = Transport(str(row.get("transport") or Transport.STREAMABLE_HTTP))
    location = ExecutionLocation(str(row.get("location") or ExecutionLocation.REMOTE))
    return McpConnection(
        connection_id=str(row["id"]),
        user_id=str(row["user_id"]),
        label=str(row.get("label") or row.get("template") or "MCP server"),
        config=ConnectionConfig(
            transport=transport,
            location=location,
            url=_optional(row.get("url")),
            launch=_parse_launch(row) if transport is Transport.STDIO else None,
        ),
        auth=_parse_auth(row),
        template=_optional(row.get("template")),
        status=ConnectionStatus(str(row.get("status") or ConnectionStatus.DRAFT)),
        enabled=bool(row.get("enabled", True)),
        error_kind=ConnectionErrorKind(str(row.get("error_kind") or "none")),
        error_detail=_optional(row.get("error_detail")),
        config_revision=int(row.get("config_revision") or 1),
        authorization_epoch=int(row.get("authorization_epoch") or 1),
        oauth_generation=int(row.get("oauth_generation") or 0),
        credential_version=int(row.get("credential_version") or 1),
        capability_revision=int(row.get("capability_revision") or 1),
    )


def binding_from_row(row: Mapping[str, Any]) -> ThreadBinding:
    """Build the domain model for one stored thread binding."""
    rules: dict[str, ToolRule] = {}
    raw_rules = row.get("rules")
    if isinstance(raw_rules, Mapping):
        for name, value in raw_rules.items():
            if isinstance(value, Mapping):
                rules[str(name)] = ToolRule(
                    name=str(name),
                    policy=ToolPolicy(str(value.get("policy") or ToolPolicy.DENY)),
                )
    return ThreadBinding(
        thread_id=str(row["thread_id"]),
        connection_id=str(row["connection_id"]),
        alias=str(row.get("alias") or f"mcp{row['connection_id']}"),
        config_revision=int(row.get("config_revision") or 0),
        authorization_epoch=int(row.get("authorization_epoch") or 0),
        capability_revision=int(row.get("capability_revision") or 0),
        policy_revision=int(row.get("policy_revision") or 1),
        enabled=bool(row.get("enabled", True)),
        selection_pending=bool(row.get("selection_pending", False)),
        rules=rules,
        resource_rules=_policy_map(row.get("resource_rules")),
        prompt_rules=_policy_map(row.get("prompt_rules")),
    )


def _policy_map(raw: Any) -> dict[str, ToolPolicy]:
    if not isinstance(raw, Mapping):
        return {}
    return {str(name): ToolPolicy(str(value)) for name, value in raw.items()}


def _capability(entry: Mapping[str, Any], kind: CapabilityKind) -> Capability:
    schema = entry.get("input_schema")
    annotations = entry.get("annotations")
    return Capability(
        kind=kind,
        name=str(entry.get("name") or ""),
        description=str(entry.get("description") or ""),
        input_schema=schema if isinstance(schema, Mapping) else None,
        annotations=annotations if isinstance(annotations, Mapping) else {},
    )


def snapshot_from_row(row: Mapping[str, Any]) -> CapabilitySnapshot:
    """Rebuild a capability snapshot from its stored row."""

    def surface(column: str, kind: CapabilityKind) -> tuple[Capability, ...]:
        return tuple(_capability(item, kind) for item in row.get(column) or ())

    return CapabilitySnapshot(
        connection_id=str(row["connection_id"]),
        capability_revision=int(row["capability_revision"]),
        config_revision=int(row["config_revision"]),
        protocol_version=str(row["protocol_version"]),
        server_name=str(row.get("server_name") or ""),
        server_version=str(row.get("server_version") or ""),
        tools=surface("tools", CapabilityKind.TOOL),
        resources=surface("resources", CapabilityKind.RESOURCE),
        resource_templates=surface("resource_templates", CapabilityKind.RESOURCE_TEMPLATE),
        prompts=surface("prompts", CapabilityKind.PROMPT),
    )


def expiry_is_near(expires_at: datetime | None, *, margin_seconds: int = 0) -> bool:
    """Whether a time falls within ``margin_seconds`` of now; one never named does not."""
    if expires_at is None:
        return False
    if expires_at.tzinfo is None:
        expires_at = expires_at.replace(tzinfo=UTC)
    return expires_at - timedelta(seconds=margin_seconds) <= datetime.now(UTC)


def can_refresh(row: Mapping[str, Any]) -> bool:
    """Whether this connection has everything a refresh needs."""
    return str(row.get("auth_kind")) == AuthKind.OAUTH and all(
        row.get(column) for column in ("refresh_token_ciphertext", "issuer", "resource")
    )


def _credential_refusal(row: Mapping[str, Any], connection: McpConnection) -> str | None:
    # Only the access token or static secret: a client secret is never what the MCP server is sent.
    if not row.get("access_token_ciphertext"):
        return "This connection needs to be authorized."
    if expiry_is_near(row.get("expires_at")) and not can_refresh(row):
        return "This connection has expired. Connect it again."
    resource = _optional(row.get("resource"))
    if (
        connection.auth.kind is AuthKind.OAUTH
        and connection.config.url
        # A server may name ``.../mcp/`` for a connection at ``.../mcp``.
        and not resource_covers(resource.rstrip("/") if resource else None, connection.config.url)
    ):
        return "This connection's sign-in was for another address. Sign in again."
    return None


#: The decoded snapshots in use, by store, connection and revisions, and the lock one is read
#: under. Only the requests that use one keep it.
_SNAPSHOTS: WeakValueDictionary[tuple[object, int, int, int], CapabilitySnapshot] = (
    WeakValueDictionary()
)
_READING: WeakValueDictionary[tuple[object, int], asyncio.Lock] = WeakValueDictionary()


class _BoundConnections(Protocol):
    """What resolving a connection, or a chat's, asks of ``Storage.mcp``."""

    async def get_mcp_connection(self, *, connection_id: int) -> dict[str, Any] | None: ...

    async def get_mcp_capabilities(self, *, connection_id: int) -> dict[str, Any] | None: ...

    async def list_mcp_bindings(self, *, thread_id: str) -> list[dict[str, Any]]: ...


async def _load_snapshot(
    store: _BoundConnections, connection: McpConnection
) -> CapabilitySnapshot | None:
    """What the connection's server offers, shared by the requests that use it at the same time.

    Decoded, it can take many times the size it is stored in.
    """
    connection_id = int(connection.connection_id)
    key = (store, connection_id, connection.config_revision, connection.capability_revision)
    async with _READING.setdefault((store, connection_id), asyncio.Lock()):
        snapshot = _SNAPSHOTS.get(key)
        if snapshot is None:
            row = await store.get_mcp_capabilities(connection_id=connection_id)
            if row is None:
                return None
            snapshot = _SNAPSHOTS[key] = snapshot_from_row(row)
        return snapshot


#: Why a connection that its owner turned off is not usable.
TURNED_OFF_MESSAGE = "This connection is turned off."


async def resolve_connection(
    store: _BoundConnections,
    *,
    row: Mapping[str, Any],
    cipher: CredentialCipher | None = None,
    load_snapshot: bool = True,
) -> ResolvedConnection:
    """Turn one stored connection row into a usable one, or one with the reason it is not."""
    resolved = ResolvedConnection(connection=connection_from_row(row))
    connection = resolved.connection
    if not connection.enabled or connection.status is ConnectionStatus.DISABLED:
        return replace(resolved, error=TURNED_OFF_MESSAGE)
    if row.get("deleted_at") is not None:
        return replace(resolved, error="This connection was disconnected.")

    if load_snapshot:
        resolved = replace(resolved, snapshot=await _load_snapshot(store, connection))

    if connection.auth.kind is AuthKind.NONE:
        return resolved

    unauthorized = replace(resolved, error_kind=ConnectionErrorKind.NEEDS_AUTHORIZATION)
    if refusal := _credential_refusal(row, connection):
        return replace(unauthorized, error=refusal)

    try:
        resolved_cipher = cipher or mcp_cipher()
    except CredentialCipherError:
        logger.error(
            "agent_mcp_encryption_key_missing",
            extra={
                "event": "agent_mcp_encryption_key_missing",
                "connection_id": connection.connection_id,
            },
        )
        return replace(resolved, error="MCP is not configured on this deployment.")

    try:
        secret = resolved_cipher.decrypt(str(row["access_token_ciphertext"]))
    except CredentialCipherError:
        logger.warning(
            "agent_mcp_credential_unreadable",
            extra={
                "event": "agent_mcp_credential_unreadable",
                "connection_id": connection.connection_id,
            },
        )
        return replace(unauthorized, error="This connection could not be read. Connect it again.")
    if connection.auth.kind is AuthKind.STATIC:
        try:
            connection.auth.header.render(secret)
        except EndpointRejected:
            return replace(
                resolved,
                error="This connection's credential uses an invalid HTTP header.",
                error_kind=ConnectionErrorKind.PROTOCOL_INCOMPATIBLE,
            )
    return replace(resolved, credential={"secret": secret})


async def resolve_for_thread(
    store: _BoundConnections,
    *,
    thread_id: str,
    load_snapshot: bool = True,
) -> list[tuple[ResolvedConnection, ThreadBinding]]:
    """Every connection one conversation is bound to, with its state, in the bindings' order.

    ``load_snapshot`` reads what each server offers; without it ``snapshot`` is ``None``.
    """
    binding_rows = await store.list_mcp_bindings(thread_id=thread_id)
    resolved: list[tuple[ResolvedConnection, ThreadBinding]] = []
    for binding_row in binding_rows:
        connection_row = await store.get_mcp_connection(
            connection_id=int(binding_row["connection_id"])
        )
        if connection_row is None:
            continue
        resolved.append(
            (
                await resolve_connection(store, row=connection_row, load_snapshot=load_snapshot),
                binding_from_row(binding_row),
            )
        )
    return resolved

"""The control plane's generic MCP surface: connections, discovery and selections.

Mounted on the control plane only: a sandbox must not be able to add a connection or allow
itself a tool, so the relay's listener does not contain it. Secrets are write-only: no response model has
a field for one. Every state change takes the revision it was made against and fails with a
conflict when it has moved.
"""

from __future__ import annotations

import asyncio
from collections.abc import Mapping
from datetime import datetime  # noqa: TC003 — Pydantic resolves annotations at runtime.
from typing import TYPE_CHECKING, Any, Literal

from fastapi import APIRouter, Depends, Query, Request, Response
from pydantic import BaseModel, ConfigDict, Field
from pydantic.json_schema import SkipJsonSchema  # noqa: TC002 — Pydantic resolves it at runtime.

from cloud_agent.api._owner_auth import require_agent_owner
from cloud_agent.api._stream_slots import CONNECTION_TEST_SLOTS
from cloud_agent.api.deps import get_storage
from cloud_agent.api.mcp_authorization import router as authorization_router
from cloud_agent.api.mcp_connections_shared import (
    _SNAPSHOT_SURFACES,
    CapabilityView,
    _bad_request,
    _capability_payload,
    _capability_view,
    _conflict,
    _github_browser_client,
    _McpConnectionsStorage,
    _not_found,
    _policy,
    _require_store,
)
from cloud_agent.api.mcp_thread_bindings import (
    router as thread_bindings_router,
)
from cloud_agent.application import mcp_connection_inputs as inputs
from cloud_agent.crypto.credential_cipher import CredentialCipherError
from cloud_agent.logging_utils import get_logger
from cloud_agent.mcp import config_import, sandbox_servers as sandbox
from cloud_agent.mcp.errors import McpCredentialWriteRejected
from cloud_agent.mcp.host import HostError, McpHost, SessionKey
from cloud_agent.mcp.models import (
    MAX_LABEL_CHARS,
    AuthKind,
    CapabilitySnapshot,
    ConnectionErrorKind,
    ConnectionStatus,
    ExecutionLocation,
    Transport,
)
from cloud_agent.mcp.package_pins import pin_import
from cloud_agent.mcp.refresh import (
    RefreshRefused,
    ensure_fresh,
    renew_refused,
    token_refused,
)
from cloud_agent.mcp.registry import McpRegistryError, connection_from_row, resolve_connection
from cloud_agent_shared.storable_fields import DbBigint

if TYPE_CHECKING:
    from collections.abc import Sequence

logger = get_logger(__name__)

router = APIRouter(prefix="/v1/agent/mcp", tags=["agent-mcp"])

#: A directory search keeps a CPU busy, so one runs at a time.
_CATALOG_SEARCH = asyncio.Semaphore(1)


def _templates() -> list[dict[str, Any]]:
    """Offer browser sign-in only when the service can complete it."""
    templates = [dict(template) for template in _TEMPLATES]
    github = templates[0]
    available = _github_browser_client() is not None
    github["browser_sign_in_available"] = available
    if available:
        github["auth_kind"] = AuthKind.OAUTH.value
        github["notes"] = ["Choose the GitHub account and repositories your agents can access."]
    return [*templates, *(dict(template) for template in sandbox.TEMPLATES)]


#: Templates are a convenience, never a gate: a server with no template is added the same way.
_TEMPLATES: tuple[dict[str, Any], ...] = (
    {
        "name": "github",
        "label": "GitHub",
        "description": (
            "Read repositories, push file changes and create pull requests with your "
            "GitHub account."
        ),
        "url": "https://api.githubcopilot.com/mcp/",
        "transport": Transport.STREAMABLE_HTTP.value,
        "auth_kind": AuthKind.STATIC.value,
        "documentation_url": "https://github.com/github/github-mcp-server",
        "notes": [
            "Use a personal access token with access to the repositories your agents need.",
            "To push file changes and create pull requests, give a fine-grained token "
            "Contents and Pull requests read and write permissions for those repositories.",
        ],
    },
    {
        "name": "slack",
        "label": "Slack",
        "description": "Search conversations and work with messages in your Slack workspace.",
        "url": "https://mcp.slack.com/mcp",
        "transport": Transport.STREAMABLE_HTTP.value,
        "auth_kind": AuthKind.OAUTH.value,
        "documentation_url": "https://docs.slack.dev/ai/slack-mcp-server/",
        "notes": [
            "Slack requires a registered internal or Marketplace app. Have its OAuth client "
            "id and client secret ready, and register the callback URL shown during sign-in.",
        ],
    },
    {
        "name": "google-drive",
        "label": "Google Drive",
        "description": "Find files and work with documents in your Google Drive.",
        "url": "https://drivemcp.googleapis.com/mcp/v1",
        "transport": Transport.STREAMABLE_HTTP.value,
        "auth_kind": AuthKind.OAUTH.value,
        "documentation_url": (
            "https://developers.google.com/workspace/drive/api/guides/configure-mcp-server"
        ),
        "notes": [
            "Google Drive MCP requires Workspace Developer Preview membership. Enable the "
            "Drive API and Google Drive MCP API in your Google Cloud project before connecting.",
            "Have your OAuth client id and client secret ready, and register the callback URL "
            "shown during sign-in.",
        ],
    },
    {
        "name": "linear",
        "label": "Linear",
        "description": "Find issues, plan projects and keep your team's work up to date.",
        "url": "https://mcp.linear.app/mcp",
        "transport": Transport.STREAMABLE_HTTP.value,
        "auth_kind": AuthKind.OAUTH.value,
        "notes": [],
    },
    {
        "name": "notion",
        "label": "Notion",
        "description": "Search your workspace and work with pages, docs and project notes.",
        "url": "https://mcp.notion.com/mcp",
        "transport": Transport.STREAMABLE_HTTP.value,
        "auth_kind": AuthKind.OAUTH.value,
        "notes": [],
    },
    {
        "name": "context7",
        "label": "Context7",
        "description": "Look up current library documentation and code examples.",
        "url": "https://mcp.context7.com/mcp/oauth",
        "transport": Transport.STREAMABLE_HTTP.value,
        "auth_kind": AuthKind.OAUTH.value,
        "notes": [],
    },
)


class TemplateLaunch(BaseModel):
    """The program a sandbox template runs."""

    command: str
    args: list[str]


def _absent(value: object) -> bool:
    """A template field that the template does not set."""
    return value is None


class TemplateView(BaseModel):
    """A well-known server the add dialog can fill in; never a gate on adding one.

    A field a template does not set is left out, not sent as ``null``.
    """

    name: str
    label: str
    description: str
    url: str
    transport: Transport
    auth_kind: AuthKind
    location: ExecutionLocation | SkipJsonSchema[None] = Field(default=None, exclude_if=_absent)
    launch: TemplateLaunch | SkipJsonSchema[None] = Field(default=None, exclude_if=_absent)
    documentation_url: str | SkipJsonSchema[None] = Field(default=None, exclude_if=_absent)
    notes: list[str]
    #: Set on the GitHub template only.
    browser_sign_in_available: bool | SkipJsonSchema[None] = Field(default=None, exclude_if=_absent)


class CatalogResponse(BaseModel):
    """One page of the public MCP Registry directory.

    Each entry is the object the last directory sync stored, as it was stored: rows an earlier
    release saved are served unchanged, so their shape is not pinned here.
    """

    entries: list[dict[str, Any]]
    total: int
    next_offset: int | None
    synced_at: str | None
    stale: bool


class ConnectionView(BaseModel):
    """One connection, as its owner sees it; no field here can hold a secret."""

    model_config = ConfigDict(extra="forbid")

    id: int
    label: str
    template: str | None = None
    transport: Transport
    location: ExecutionLocation
    url: str | None = None
    argv: list[str] = Field(default_factory=list)
    auth_kind: AuthKind
    status: ConnectionStatus
    enabled: bool = True
    error_kind: ConnectionErrorKind = ConnectionErrorKind.NONE
    error_detail: str | None = None
    account_label: str | None = None
    has_credential: bool = False
    secret_hint: str | None = None
    expires_at: datetime | None = None
    config_revision: int = 1
    authorization_epoch: int = 1
    capability_revision: int = 1
    request_timeout_s: float | None = None
    server_name: str | None = None
    server_version: str | None = None
    protocol_version: str | None = None
    tool_count: int = 0
    resource_count: int = 0
    prompt_count: int = 0
    support: dict[str, Any] = Field(default_factory=dict)
    created_at: datetime | None = None
    updated_at: datetime | None = None


class ConnectionsResponse(BaseModel):
    """Every connection this user owns."""

    connections: list[ConnectionView] = Field(default_factory=list)
    templates: list[TemplateView] = Field(default_factory=list)


class CreateConnectionRequest(BaseModel):
    """Add one connection by hand."""

    model_config = ConfigDict(extra="forbid")

    label: str = Field(min_length=1, max_length=MAX_LABEL_CHARS)
    transport: str = Transport.STREAMABLE_HTTP.value
    location: str = ExecutionLocation.REMOTE.value
    url: str | None = None
    launch: dict[str, Any] | None = None
    auth_kind: str = AuthKind.NONE.value
    template: str | None = None
    #: Seconds one call to this server may take; omitted means the relay's default.
    request_timeout_s: float | None = Field(default=None, ge=5, le=900)
    #: The static credential. Write-only.
    secret: str | None = None
    header_name: str | None = None
    header_scheme: str | None = None
    #: Secrets a stdio launch spec references by name. Write-only.
    env_secrets: dict[str, str] = Field(default_factory=dict)
    account_label: str | None = None


class ImportRequest(BaseModel):
    """Parse a pasted configuration, and optionally save what it produced."""

    model_config = ConfigDict(extra="forbid")

    text: str = Field(min_length=1)
    format_hint: str | None = None
    save: bool = False
    #: Per-draft locations, keyed by the draft's label.
    locations: dict[str, str] = Field(default_factory=dict)
    env_secrets: dict[str, str] = Field(default_factory=dict)
    #: Keyed by server, even when several use the same name.
    server_secrets: dict[str, dict[str, str]] = Field(default_factory=dict)


class ImportSecretView(BaseModel):
    """A value a pasted server carries or expects, masked."""

    name: str
    target: Literal["env", "header"]
    value: str


class ImportPackageView(BaseModel):
    """The package a pasted command runs, and the registry it comes from."""

    runner: str
    ecosystem: str


class ImportDraftView(BaseModel):
    """One pasted server, as the user confirms it; the command is an argument vector."""

    label: str
    transport: Transport
    location: ExecutionLocation
    url: str | None
    argv: list[str]
    env_names: list[str]
    headers: list[str]
    secrets: list[ImportSecretView]
    paths: list[str]
    package: ImportPackageView | None
    warnings: list[str]


class ImportRejection(BaseModel):
    """A pasted entry that could not become a draft."""

    name: str
    reason: str


class ImportPreview(BaseModel):
    """What a paste turned into, and the connections an explicit save created."""

    drafts: list[ImportDraftView] = Field(default_factory=list)
    saved: list[ConnectionView] = Field(default_factory=list)
    rejected: list[ImportRejection] = Field(default_factory=list)
    dialect: str = "unknown"


class UpdateConnectionRequest(BaseModel):
    """Edit a connection, conditional on the revision that was read."""

    model_config = ConfigDict(extra="forbid")

    expected_config_revision: DbBigint = Field(ge=1)
    label: str | None = Field(default=None, max_length=MAX_LABEL_CHARS)
    url: str | None = None
    launch: dict[str, Any] | None = None
    auth_kind: str | None = None
    account_label: str | None = None
    request_timeout_s: float | None = Field(default=None, ge=5, le=900)
    #: New values for a stdio launch's ``secret://NAME`` keys. Write-only; one left out or blank
    #: keeps its stored value.
    env_secrets: dict[str, str] = Field(default_factory=dict)


class EnableConnectionRequest(BaseModel):
    """Account-wide availability, independent of connection health."""

    model_config = ConfigDict(extra="forbid")
    enabled: bool


class SecretRequest(BaseModel):
    """Set or replace a connection's static credential."""

    model_config = ConfigDict(extra="forbid")

    expected_authorization_epoch: DbBigint = Field(ge=1)
    secret: str = Field(min_length=1)
    header_name: str | None = None
    header_scheme: str | None = None
    #: A replacement ends every call authorized under the old identity.
    replaces_identity: bool = True


class TestResult(BaseModel):
    """What a staged diagnostic found."""

    ok: bool
    error_kind: ConnectionErrorKind = ConnectionErrorKind.NONE
    message: str = ""
    protocol_version: str | None = None
    server_name: str | None = None
    server_version: str | None = None
    tool_count: int = 0
    resource_count: int = 0
    prompt_count: int = 0
    support: dict[str, Any] = Field(default_factory=dict)
    capabilities: list[CapabilityView] = Field(default_factory=list)


async def _views(
    store: _McpConnectionsStorage, rows: Sequence[Mapping[str, Any]]
) -> list[ConnectionView]:
    """The owner-facing views of connection rows, in one more query however many there are."""
    summaries = await store.mcp.get_mcp_capability_summaries(
        connection_ids=[int(row["id"]) for row in rows]
    )
    return [_rendered(row, summaries.get(int(row["id"]), {})) for row in rows]


async def _view(store: _McpConnectionsStorage, row: Mapping[str, Any]) -> ConnectionView:
    """The owner-facing view of one connection row."""
    [view] = await _views(store, [row])
    return view


def _rendered(row: Mapping[str, Any], summary: Mapping[str, Any]) -> ConnectionView:
    connection = connection_from_row(row)
    config = row.get("auth_config")
    settings = config if isinstance(config, Mapping) else {}
    return ConnectionView(
        id=int(row["id"]),
        label=connection.label,
        template=connection.template,
        transport=connection.config.transport,
        location=connection.config.location,
        url=connection.config.url,
        argv=list(connection.config.launch.argv()) if connection.config.launch else [],
        auth_kind=connection.auth.kind,
        status=connection.status,
        enabled=connection.enabled,
        error_kind=connection.error_kind,
        error_detail=connection.error_detail,
        account_label=row.get("account_label"),
        # A stored OAuth client secret is not one: until a sign-in completes there is nothing to
        # send.
        has_credential=bool(row.get("access_token_ciphertext")),
        secret_hint=inputs.render_secret_hint(settings.get("hint")),
        expires_at=row.get("expires_at"),
        config_revision=connection.config_revision,
        authorization_epoch=connection.authorization_epoch,
        capability_revision=connection.capability_revision,
        request_timeout_s=connection.request_timeout_s,
        server_name=summary.get("server_name") or None,
        server_version=summary.get("server_version") or None,
        protocol_version=summary.get("protocol_version") or None,
        tool_count=summary.get("tool_count", 0),
        resource_count=summary.get("resource_count", 0),
        prompt_count=summary.get("prompt_count", 0),
        support=summary.get("support", {}),
        created_at=row.get("created_at"),
        updated_at=row.get("updated_at"),
    )


@router.get("/catalog", response_model=CatalogResponse)
async def list_catalog(
    request: Request,
    search: str = Query(
        default="",
        max_length=200,
        description="Words a server must match; only the first eight different ones are used.",
    ),
    offset: int = Query(default=0, ge=0, le=100000),
    limit: int = Query(default=24, ge=1, le=100),
    recommended: bool = Query(default=False),
    _owner: str = Depends(require_agent_owner),
) -> dict[str, Any]:
    """Browse the last complete official Registry sync without calling it live."""
    catalog = getattr(request.app.state, "mcp_catalog", None)
    if catalog is None:
        return {"entries": [], "total": 0, "next_offset": None, "synced_at": None, "stale": True}
    # In a thread: a search reads every entry, and this loop also answers the hosts' heartbeats.
    async with _CATALOG_SEARCH:
        return await asyncio.to_thread(
            catalog.search, search, offset, limit, recommended=recommended
        )


async def _owned_connection(
    store: _McpConnectionsStorage, connection_id: int, user: Mapping[str, Any]
) -> dict[str, Any]:
    """This user's connection, or 404."""
    row = await store.mcp.get_mcp_connection(connection_id=connection_id, user_id=user["user_id"])
    if row is None:
        raise _not_found("no such MCP connection")
    return row


@router.get("/connections", response_model=ConnectionsResponse)
async def list_connections(
    user: dict[str, Any] = Depends(require_agent_owner),
    store: _McpConnectionsStorage | None = Depends(get_storage),
) -> ConnectionsResponse:
    """Every MCP connection this user has added."""
    job_store = _require_store(store)
    rows = await job_store.mcp.list_mcp_connections(user_id=user["user_id"])
    return ConnectionsResponse(
        connections=await _views(job_store, rows),
        templates=[TemplateView.model_validate(template) for template in _templates()],
    )


@router.post("/connections", response_model=ConnectionView, status_code=201)
async def create_connection(
    body: CreateConnectionRequest,
    user: dict[str, Any] = Depends(require_agent_owner),
    store: _McpConnectionsStorage | None = Depends(get_storage),
) -> ConnectionView:
    """Add a connection, validating its address and credentials before saving."""
    job_store = _require_store(store)
    transport = inputs.parse_transport(body.transport)
    location = inputs.parse_location(body.location)
    url, launch_spec = inputs.validate_target(
        transport=transport, location=location, url=body.url, launch=body.launch
    )
    auth_kind, auth_config = inputs.build_auth(body.auth_kind, body.header_name, body.header_scheme)
    if refusal := sandbox.refusal(location, auth_kind):
        raise _bad_request(refusal)
    template = body.template if body.template else None
    if template is not None and template not in {
        t["name"] for t in (*_TEMPLATES, *sandbox.TEMPLATES)
    }:
        raise _bad_request(f"unknown template: {template!r}")

    # Encrypt before the insert, so a missing key leaves no credential-less row.
    access_token_ciphertext, auth_config_patch = inputs.optional_static_credential(
        secret=body.secret,
        header_name=body.header_name,
        header_scheme=body.header_scheme,
        fallback_header=str(auth_config.get("header_name") or "Authorization"),
    )
    sealed_launch_spec = (
        inputs.sealed_launch_spec(launch_spec, body.env_secrets, location=location)
        if body.env_secrets
        else None
    )

    try:
        row = await job_store.mcp.create_mcp_connection(
            user_id=user["user_id"],
            label=body.label.strip(),
            transport=transport.value,
            location=location.value,
            url=url,
            launch_spec=launch_spec,
            auth_kind=auth_kind.value,
            auth_config=auth_config,
            template=template,
            account_label=body.account_label,
            request_timeout_s=body.request_timeout_s,
            reuse_pending=not body.secret and not body.env_secrets,
            access_token_ciphertext=access_token_ciphertext,
            auth_config_patch=auth_config_patch,
            sealed_launch_spec=sealed_launch_spec,
        )
    except McpCredentialWriteRejected as exc:
        raise _conflict("the credential could not be stored with this connection") from exc
    logger.info(
        "agent_mcp_connection_created",
        extra={"event": "agent_mcp_connection_created", "connection_id": row["id"]},
    )
    refreshed = await job_store.mcp.get_mcp_connection(
        connection_id=int(row["id"]), user_id=user["user_id"]
    )
    return await _view(job_store, refreshed or row)


@router.post("/connections/import", response_model=ImportPreview)
async def import_connections(
    body: ImportRequest,
    user: dict[str, Any] = Depends(require_agent_owner),
    store: _McpConnectionsStorage | None = Depends(get_storage),
) -> ImportPreview:
    """Parse a pasted MCP configuration, and save it only when asked."""
    job_store = _require_store(store)
    try:
        result = config_import.parse_import(body.text, format_hint=body.format_hint)
    except config_import.ImportError_ as exc:
        raise _bad_request(str(exc)) from exc
    result = await pin_import(result)  # a bare package name, at its current release
    result = inputs.without_short_keys(result, body.locations)

    preview = [ImportDraftView.model_validate(draft.summary()) for draft in result.drafts]
    rejected = [ImportRejection(name=name, reason=reason) for name, reason in result.rejected]
    if not body.save:
        return ImportPreview(
            drafts=preview,
            rejected=rejected,
            dialect=result.dialect,
        )

    # Prepare every draft, encryption included, before any insert, so a failure saves none.
    prepared = [
        inputs.prepare_import_draft(
            draft,
            user_id=user["user_id"],
            locations=body.locations,
            env_secrets=body.env_secrets,
            server_secrets=body.server_secrets,
        )
        for draft in result.drafts
    ]
    try:
        rows = await job_store.mcp.create_mcp_connections(connections=prepared)
    except McpCredentialWriteRejected as exc:
        raise _conflict("the credential could not be stored with this connection") from exc
    saved: list[ConnectionView] = []
    for row in rows:
        refreshed = await job_store.mcp.get_mcp_connection(
            connection_id=int(row["id"]), user_id=user["user_id"]
        )
        saved.append(await _view(job_store, refreshed or row))
    return ImportPreview(
        drafts=preview,
        saved=saved,
        rejected=rejected,
        dialect=result.dialect,
    )


@router.get("/connections/{connection_id}", response_model=ConnectionView)
async def get_connection(
    connection_id: int,
    user: dict[str, Any] = Depends(require_agent_owner),
    store: _McpConnectionsStorage | None = Depends(get_storage),
) -> ConnectionView:
    """One connection, with what discovery last found."""
    job_store = _require_store(store)
    row = await _owned_connection(job_store, connection_id, user)
    return await _view(job_store, row)


@router.patch("/connections/{connection_id}", response_model=ConnectionView)
async def update_connection(
    connection_id: int,
    body: UpdateConnectionRequest,
    user: dict[str, Any] = Depends(require_agent_owner),
    store: _McpConnectionsStorage | None = Depends(get_storage),
) -> ConnectionView:
    """Edit a connection.

    A target change refuses calls being prepared for the old one and drops the stored credential.
    """
    job_store = _require_store(store)
    existing = await _owned_connection(job_store, connection_id, user)

    transport = Transport(str(existing["transport"]))
    location = ExecutionLocation(str(existing["location"]))
    url = body.url
    if url is not None:
        url, _unused = inputs.validate_target(
            transport=transport,
            location=location,
            url=url,
            launch=None,
        )
    launch_spec = None
    if body.launch is not None or body.env_secrets:
        if location is ExecutionLocation.REMOTE:
            raise _bad_request("a remote connection has no process to launch")
        launch_spec = inputs.edited_launch_spec(
            existing, body.launch, body.env_secrets, transport=transport, location=location
        )
    auth_kind = body.auth_kind
    if auth_kind is not None:
        auth_kind = inputs.parse_auth_kind(auth_kind).value
        if refusal := sandbox.refusal(location, auth_kind):
            raise _bad_request(refusal)

    updated = await job_store.mcp.update_mcp_connection(
        connection_id=connection_id,
        user_id=user["user_id"],
        expected_config_revision=body.expected_config_revision,
        label=body.label.strip() if body.label else None,
        url=url,
        launch_spec=launch_spec,
        auth_kind=auth_kind,
        account_label=body.account_label,
        request_timeout_s=body.request_timeout_s,
    )
    if updated is None:
        raise _conflict("this connection changed since you loaded it; reload and try again")
    logger.info(
        "agent_mcp_connection_updated",
        extra={"event": "agent_mcp_connection_updated", "connection_id": connection_id},
    )
    return await _view(job_store, updated)


@router.put("/connections/{connection_id}/enabled", response_model=ConnectionView)
async def set_connection_enabled(
    connection_id: int,
    body: EnableConnectionRequest,
    user: dict[str, Any] = Depends(require_agent_owner),
    store: _McpConnectionsStorage | None = Depends(get_storage),
) -> ConnectionView:
    """Enable or pause a server across the owner's conversations."""
    job_store = _require_store(store)
    row = await job_store.mcp.set_mcp_connection_enabled(
        connection_id=connection_id, user_id=user["user_id"], enabled=body.enabled
    )
    if row is None:
        raise _not_found("no such MCP connection")
    return await _view(job_store, row)


@router.delete("/connections/{connection_id}", status_code=204)
async def delete_connection(
    connection_id: int,
    user: dict[str, Any] = Depends(require_agent_owner),
    store: _McpConnectionsStorage | None = Depends(get_storage),
) -> Response:
    """Disconnect a connection, keeping a tombstone and clearing its secret."""
    job_store = _require_store(store)
    removed = await job_store.mcp.disconnect_mcp_connection(
        connection_id=connection_id, user_id=user["user_id"]
    )
    if not removed:
        raise _not_found("no such MCP connection")
    logger.info(
        "agent_mcp_disconnected",
        extra={"event": "agent_mcp_disconnected", "connection_id": connection_id},
    )
    return Response(status_code=204)


@router.post("/connections/{connection_id}/secret", response_model=ConnectionView)
async def set_connection_secret(
    connection_id: int,
    body: SecretRequest,
    user: dict[str, Any] = Depends(require_agent_owner),
    store: _McpConnectionsStorage | None = Depends(get_storage),
) -> ConnectionView:
    """Set or replace a static credential."""
    job_store = _require_store(store)
    row = await _owned_connection(job_store, connection_id, user)
    if str(row["auth_kind"]) != AuthKind.STATIC.value:
        raise _bad_request("this connection does not use a static credential")
    written = await inputs.store_static_secret(
        job_store.mcp,
        row=row,
        secret=body.secret,
        header_name=body.header_name,
        header_scheme=body.header_scheme,
        replaces_identity=body.replaces_identity,
        expected_epoch=body.expected_authorization_epoch,
    )
    if not written:
        raise _conflict("this connection changed since you loaded it; reload and try again")
    refreshed = await job_store.mcp.get_mcp_connection(
        connection_id=connection_id, user_id=user["user_id"]
    )
    return await _view(job_store, refreshed or row)


@router.post("/connections/{connection_id}/test", response_model=TestResult)
async def test_connection(
    connection_id: int,
    user: dict[str, Any] = Depends(require_agent_owner),
    store: _McpConnectionsStorage | None = Depends(get_storage),
) -> TestResult:
    """Handshake, authenticate and read what the server offers, without calling any tool.

    429 while the account has another test running, or the service as many as it runs at a time.
    """
    job_store = _require_store(store)
    row = await _owned_connection(job_store, connection_id, user)
    if row.get("location") == ExecutionLocation.SANDBOX.value:
        ok, message = await sandbox.checked_in_place(job_store.mcp, row)
        return TestResult(
            ok=ok,
            error_kind=ConnectionErrorKind.NONE if ok else ConnectionErrorKind.LAUNCH_FAILED,
            message=message,
        )
    slot = CONNECTION_TEST_SLOTS.acquire(str(user["user_id"]))
    try:
        return await _test_remote(job_store, row)
    finally:
        slot.release()


async def _test_remote(job_store: _McpConnectionsStorage, row: dict[str, Any]) -> TestResult:
    """Read what a remote server offers, and store that, or why it could not be read."""
    connection_id = int(row["id"])

    async def record_status(
        status: str,
        error_kind: str,
        error_detail: str | None = None,
        *,
        capability_revision: int | None = None,
    ) -> None:
        """Publish a diagnosis only while its connection and catalogue still match."""
        if not await job_store.mcp.set_mcp_connection_status(
            connection_id=connection_id,
            status=status,
            error_kind=error_kind,
            error_detail=error_detail,
            expected_config_revision=int(row["config_revision"]),
            expected_authorization_epoch=int(row["authorization_epoch"]),
            expected_credential_version=int(row["credential_version"]),
            expected_capability_revision=(
                int(row["capability_revision"])
                if capability_revision is None
                else capability_revision
            ),
        ):
            raise _conflict("this connection changed during testing; reload and test again")

    async def not_renewed(exc: RefreshRefused) -> TestResult:
        """Report a failed renewal, and store it when only the owner can mend the connection.

        The relay does not use a connection stored as failed, so it would never try a renewal that
        may succeed later, nor use a token that still serves.
        """
        if exc.needs_owner:
            await record_status(ConnectionStatus.ERROR.value, exc.kind, str(exc))
        return TestResult(ok=False, error_kind=ConnectionErrorKind(exc.kind), message=str(exc))

    try:
        row = dict(await ensure_fresh(job_store.mcp, row=row, policy=_policy(), put_off=False))
    except RefreshRefused as exc:
        return await not_renewed(exc)
    resolved = await resolve_connection(job_store.mcp, row=row, load_snapshot=False)
    if not resolved.usable:
        await record_status(ConnectionStatus.ERROR.value, resolved.error_kind.value, resolved.error)
        return TestResult(
            ok=False,
            error_kind=resolved.error_kind,
            message=resolved.error or "this connection is not usable",
        )

    mcp_host = McpHost(policy=_policy())

    async def discover() -> CapabilitySnapshot:
        return await mcp_host.discover(
            resolved.connection,
            secret=resolved.credential.get("secret"),
            key=SessionKey(connection_id=str(connection_id), member="diagnostic"),
            capability_revision=resolved.connection.capability_revision + 1,
        )

    try:
        try:
            snapshot = await discover()
        except HostError as exc:
            if not token_refused(exc):
                raise
            renewed = await renew_refused(
                job_store.mcp,
                connection_id=connection_id,
                credential_version=resolved.connection.credential_version,
                policy=_policy(),
            )
            if renewed is None:
                raise
            row = dict(renewed)
            resolved = await resolve_connection(job_store.mcp, row=row, load_snapshot=False)
            snapshot = await discover()
    except RefreshRefused as exc:
        return await not_renewed(exc)
    except (HostError, McpRegistryError, CredentialCipherError) as exc:
        kind = getattr(exc, "kind", ConnectionErrorKind.UNREACHABLE.value)
        await record_status(ConnectionStatus.ERROR.value, kind, str(exc))
        return TestResult(ok=False, error_kind=ConnectionErrorKind(kind), message=str(exc))
    finally:
        await mcp_host.aclose()

    revision = await job_store.mcp.save_mcp_capabilities(
        connection_id=connection_id,
        config_revision=resolved.connection.config_revision,
        expected_authorization_epoch=resolved.connection.authorization_epoch,
        expected_capability_revision=resolved.connection.capability_revision,
        expected_credential_version=resolved.connection.credential_version,
        protocol_version=snapshot.protocol_version,
        server_name=snapshot.server_name,
        server_version=snapshot.server_version,
        tools=[_capability_payload(item) for item in snapshot.tools],
        resources=[_capability_payload(item) for item in snapshot.resources],
        resource_templates=[_capability_payload(item) for item in snapshot.resource_templates],
        prompts=[_capability_payload(item) for item in snapshot.prompts],
        support=dict(snapshot.support),
    )
    if not revision:
        raise _conflict("this connection changed during testing; reload and test again")
    await record_status(
        ConnectionStatus.ACTIVE.value, ConnectionErrorKind.NONE.value, capability_revision=revision
    )
    return TestResult(
        ok=True,
        protocol_version=snapshot.protocol_version,
        server_name=snapshot.server_name,
        server_version=snapshot.server_version,
        tool_count=len(snapshot.tools),
        resource_count=len(snapshot.resources),
        prompt_count=len(snapshot.prompts),
        support=dict(snapshot.support),
        capabilities=[
            _capability_view(_capability_payload(item), item.kind)
            for item in snapshot.all_capabilities()
        ],
    )


@router.get("/connections/{connection_id}/capabilities", response_model=list[CapabilityView])
async def get_capabilities(
    connection_id: int,
    user: dict[str, Any] = Depends(require_agent_owner),
    store: _McpConnectionsStorage | None = Depends(get_storage),
) -> list[CapabilityView]:
    """The stored snapshot: tools, resources, templates and prompts."""
    job_store = _require_store(store)
    await _owned_connection(job_store, connection_id, user)
    snapshot = await job_store.mcp.get_mcp_capabilities(connection_id=connection_id)
    if snapshot is None:
        return []
    rendered: list[CapabilityView] = []
    for key, kind in _SNAPSHOT_SURFACES:
        rendered.extend(_capability_view(item, kind) for item in snapshot.get(key) or [])
    return rendered


# Copied in rather than included, so the public router stays flat.
router.routes.extend(authorization_router.routes)
router.routes.extend(thread_bindings_router.routes)

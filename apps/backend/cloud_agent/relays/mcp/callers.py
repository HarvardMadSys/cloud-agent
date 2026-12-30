"""Who is calling the MCP relay, and which connections that caller may reach.

A sandbox's MCP credential is resolved to the attempt it speaks for on every
call (the fence), and a binding alias to the connection, snapshot and upstream
credential that attempt's owner enabled.
"""

from __future__ import annotations

from dataclasses import dataclass
from typing import TYPE_CHECKING, Any

from fastapi import HTTPException

from cloud_agent.api._database_unavailable import RETRY_AFTER_SECONDS
from cloud_agent.api.deps import bearer_token
from cloud_agent.api.errors import typed_error
from cloud_agent.logging_utils import get_logger
from cloud_agent.mcp import protocol
from cloud_agent.mcp.authorization import visible_capabilities
from cloud_agent.mcp.host import ConnectionChanged
from cloud_agent.mcp.models import CapabilityKind
from cloud_agent.mcp.net_policy import policy_from_environment
from cloud_agent.mcp.protocol import MAX_CATALOGUE_BYTES
from cloud_agent.mcp.refresh import RefreshRefused, ensure_fresh, renew_refused, token_refused
from cloud_agent.mcp.registry import binding_from_row, resolve_connection
from cloud_agent.mcp.resources import resource_uri
from cloud_agent.mcp.transports import TransportError
from cloud_agent.outbound.addresses import look_up_for
from cloud_agent.relays.live_turn import NoRunningTurn, log_for, running_turn
from cloud_agent.relays.placeholder import NotAPlaceholder, Placeholder
from cloud_agent.tokens import InvalidAgentToken, SigningKeyMissing, parse_residency_mcp_token
from cloud_agent_shared.shared_protocol import is_residency_mcp_credential

if TYPE_CHECKING:
    from cloud_agent.mcp.host import HostError
    from cloud_agent.storage.assembly import Storage

#: The most that the lists of one kind may hold together, as :func:`protocol.catalogue_size` counts
#: them: four servers' largest.
MAX_MERGED_CATALOGUE_BYTES = 4 * MAX_CATALOGUE_BYTES

#: The states of a connection that no call may use.
_UNUSABLE = frozenset({"disabled", "error"})

# The relay's own logger, so its events share one name.
logger = get_logger("cloud_agent.api.mcp_relay")


@dataclass
class Authorized:
    """The current fenced connection of one request."""

    job_id: str
    user_id: str
    thread_id: str
    connection_id: int
    alias: str
    binding: Any
    connection: Any
    snapshot: Any
    #: The decrypted upstream credential, or ``None`` for a connection without one.
    secret: str | None = None
    #: The attempt and lease the call belongs to.
    attempt_id: int | None = None
    lease_generation: int = 0
    residency_generation: int | None = None


class BindingDisabled(HTTPException):
    """A session selection stops all connection work before credentials are read."""

    def __init__(self) -> None:
        """Refuse transport access for an explicitly disabled selection."""
        super().__init__(403, "this MCP connection is not enabled for this session")


#: The credential a chat's process holds for its tools.
_PLACEHOLDER = Placeholder(is_residency_mcp_credential, parse_residency_mcp_token)
_CREDENTIAL_REQUIRED = "This endpoint takes a chat's MCP credential."


def require_relay_store(store: Storage | None) -> Storage:
    """The relay's store, or the refusal a deployment without a database gets."""
    if store is None:
        raise typed_error(
            503, "invalid_request_error", "MCP is unavailable without a configured database."
        )
    return store


async def authorize_fence(
    authorization: str | None,
    store: Storage | None,
) -> dict[str, Any]:
    """Resolve the credential to the turn its residency is serving, or refuse."""
    try:
        # A worker token, whatever its scope, is the runner's and buys no tools.
        residency = _PLACEHOLDER.residency(bearer_token(authorization, any_case=True))
    except NotAPlaceholder:
        raise typed_error(401, "invalid_request_error", _CREDENTIAL_REQUIRED) from None
    except InvalidAgentToken as exc:
        raise typed_error(401, "invalid_request_error", str(exc)) from exc
    except SigningKeyMissing as exc:
        # Not a 401, which an MCP client answers by trying to sign in.
        raise typed_error(
            503,
            "server_error",
            "Tools are unavailable at the moment. Try again shortly.",
            **{"Retry-After": str(RETRY_AFTER_SECONDS)},
        ) from exc
    store = require_relay_store(store)

    try:
        claims = await running_turn(store.credential_queries.resolve_residency_attempt, residency)
    except NoRunningTurn:
        raise typed_error(
            401, "invalid_request_error", "This chat has no running turn for tool calls."
        ) from None

    # Read fresh on every call, so a superseded or cancelled attempt's credential
    # stops buying tools at once.
    identity = await recheck_fence(
        {**claims, "residency_generation": residency.residency_generation}, store
    )
    log_for(identity)
    look_up_for(str(identity["user_id"]))
    return identity


def residency_fence(identity: dict[str, Any]) -> dict[str, int]:
    """Pass the additional fence only for a residency credential."""
    generation = identity.get("residency_generation")
    return {} if generation is None else {"residency_generation": int(generation)}


async def recheck_fence(captured: dict[str, Any], store: Storage) -> dict[str, Any]:
    """Revalidate the original attempt and residency, never resolve another turn."""
    identity = await store.credential_queries.resolve_model_credential(
        job_id=captured["job_id"],
        attempt_id=captured["attempt_id"],
        lease_generation=captured["lease_generation"],
        **residency_fence(captured),
    )
    if identity is None:
        raise typed_error(
            401, "invalid_request_error", "This credential is no longer valid for tool calls."
        )
    return {
        **identity,
        "attempt_id": int(captured["attempt_id"]),
        "lease_generation": int(captured["lease_generation"]),
        **residency_fence(captured),
    }


async def recheck_authorized(authorized: Authorized, store: Storage) -> None:
    """Check a caller and its connection after an asynchronous wait.

    Raises :class:`ConnectionChanged` when the owner has replaced, disabled or deleted what
    ``authorized`` was read from, so its address and secret are not used again.
    """
    identity = await recheck_fence(
        {
            "job_id": authorized.job_id,
            "attempt_id": authorized.attempt_id,
            "lease_generation": authorized.lease_generation,
            "residency_generation": authorized.residency_generation,
        },
        store,
    )
    connection = authorized.connection
    if not any(
        int(row["connection_id"]) == authorized.connection_id
        and row["deleted_at"] is None
        and row["connection_enabled"]
        and row["connection_status"] not in _UNUSABLE
        and row["connection_config_revision"] == connection.config_revision
        and row["connection_authorization_epoch"] == connection.authorization_epoch
        and row["connection_credential_version"] == connection.credential_version
        for row in identity["mcp_bindings"]
    ):
        raise ConnectionChanged("this MCP connection was changed; try the call again")


async def resolve_binding(
    identity: dict[str, Any],
    alias: str,
    store: Storage,
    *,
    refresh_credentials: bool = True,
    load_snapshot: bool = True,
) -> Authorized:
    """Resolve one binding alias into the server this job may reach.

    ``load_snapshot`` reads what the server offers; without it ``snapshot`` is ``None``.
    """
    job_id = identity["job_id"]
    matching = [item for item in identity.get("mcp_bindings") or [] if item.get("alias") == alias]
    if len(matching) > 1:
        raise typed_error(
            403,
            "permission_error",
            f"More than one MCP connection uses alias {alias!r}. Save a unique selection in Tools.",
        )
    binding_row = matching[0] if matching else None
    if binding_row is None:
        logger.warning(
            "agent_mcp_binding_not_granted",
            extra={
                "event": "agent_mcp_binding_not_granted",
                "job_id": job_id,
                "alias": alias,
            },
        )
        raise typed_error(
            403,
            "permission_error",
            f"This session is not bound to an MCP connection named {alias!r}.",
        )

    if (
        binding_row.get("deleted_at") is not None
        or binding_row.get("owner_id") != identity["user_id"]
    ):
        raise typed_error(404, "not_found", f"No MCP connection named {alias!r} is bound here.")

    if not binding_row.get("enabled", True):
        raise BindingDisabled()

    connection_row = await store.mcp.get_mcp_connection(
        connection_id=int(binding_row["connection_id"])
    )
    if connection_row is None:
        raise typed_error(503, "server_error", f"The {alias!r} MCP connection no longer exists.")
    if (
        not connection_row.get("enabled", True)
        or connection_row.get("status") in _UNUSABLE
        or connection_row.get("deleted_at") is not None
    ):
        raise typed_error(503, "server_error", f"The {alias!r} MCP connection is not usable.")
    if str(connection_row.get("transport")) == "stdio":
        # A program runs in the task's sandbox, behind the sandbox's own MCP gateway.
        logger.warning(
            "agent_mcp_stdio_not_runnable",
            extra={"event": "agent_mcp_stdio_not_runnable", "job_id": job_id, "alias": alias},
        )
        raise typed_error(
            503,
            "server_error",
            f"The {alias!r} MCP connection is a program that runs in the chat's sandbox, "
            "not through this relay.",
        )

    try:
        # Before the credential is read, so a token that aged out during a long job
        # is renewed instead of being sent and refused.
        if refresh_credentials:
            connection_row = dict(
                await ensure_fresh(store.mcp, row=connection_row, policy=policy_from_environment())
            )
    except RefreshRefused as exc:
        logger.warning(
            "agent_mcp_refresh_refused",
            extra={
                "event": "agent_mcp_refresh_refused",
                "job_id": job_id,
                "alias": alias,
                "kind": exc.kind,
            },
        )
        reason = (
            "needs to be reconnected"
            if exc.needs_owner
            else "could not renew its sign-in; try again in a minute"
        )
        raise typed_error(503, "server_error", f"The {alias!r} MCP connection {reason}.") from exc

    resolved = await resolve_connection(store.mcp, row=connection_row, load_snapshot=load_snapshot)
    if not resolved.usable:
        # Every method, not just ``tools/call``: ``initialize`` and ``tools/list``
        # must not be forwarded to a server its owner disconnected either.
        logger.warning(
            "agent_mcp_connection_unusable",
            extra={
                "event": "agent_mcp_connection_unusable",
                "job_id": job_id,
                "alias": alias,
                "kind": resolved.error_kind.value,
            },
        )
        raise typed_error(503, "server_error", f"The {alias!r} MCP connection is not usable.")
    binding = binding_from_row(binding_row)
    return Authorized(
        job_id=job_id,
        user_id=identity["user_id"],
        thread_id=identity["thread_id"],
        connection_id=int(binding_row["connection_id"]),
        alias=alias,
        binding=binding,
        connection=resolved.connection,
        snapshot=resolved.snapshot,
        secret=resolved.credential.get("secret"),
        attempt_id=identity.get("attempt_id"),
        lease_generation=int(identity.get("lease_generation") or 0),
        residency_generation=identity.get("residency_generation"),
    )


async def resolve_live_binding(
    identity: dict[str, Any],
    alias: str,
    store: Storage,
    *,
    attempt_id: int | None,
    lease_generation: int,
) -> Authorized:
    """Refresh only the selected connection, then recheck its live authority."""
    if attempt_id is None:
        raise typed_error(401, "permission_error", "This MCP session is no longer authorized.")
    captured = {
        **identity,
        "attempt_id": attempt_id,
        "lease_generation": lease_generation,
    }
    # Compared with the connection returned, which needs no list of what the server offers.
    previous = await resolve_binding(
        await recheck_fence(captured, store), alias, store, load_snapshot=False
    )
    current_identity = await recheck_fence(captured, store)
    current = await resolve_binding(
        current_identity,
        alias,
        store,
        refresh_credentials=False,
    )
    _require_same_authority(previous, current)
    return current


async def secret_in_force(
    authorized: Authorized, identity: dict[str, Any], store: Storage
) -> str | None:
    """The credential for the rest of a running call, refused once the right to its server ended.

    It is always one of the sign-in that the call began with.
    """
    try:
        current = await resolve_live_binding(
            identity,
            authorized.alias,
            store,
            attempt_id=authorized.attempt_id,
            lease_generation=authorized.lease_generation,
        )
    except HTTPException as exc:
        raise TransportError("the right to use this connection ended during the call") from exc
    except Exception as exc:
        logger.warning(
            "agent_mcp_right_not_read_during_call",
            extra={"event": "agent_mcp_right_not_read_during_call", "alias": authorized.alias},
            exc_info=True,
        )
        raise TransportError("the right to use this connection could not be read again") from exc
    before, now = authorized.connection, current.connection
    if (
        current.connection_id != authorized.connection_id
        or now.config_revision != before.config_revision
        or now.authorization_epoch != before.authorization_epoch
    ):
        raise TransportError("this connection was changed during the call")
    if now.oauth_generation != before.oauth_generation:
        # Another sign-in, perhaps to another account, while the call runs in the former's session.
        return authorized.secret
    return current.secret


def _require_same_authority(previous: Authorized, current: Authorized) -> None:
    """Refuse a connection that a renewed credential was not the only change to."""
    if (
        current.connection_id != previous.connection_id
        or current.binding != previous.binding
        or current.connection.config_revision != previous.connection.config_revision
        or current.connection.authorization_epoch != previous.connection.authorization_epoch
        or current.connection.capability_revision != previous.connection.capability_revision
    ):
        raise typed_error(
            403,
            "permission_error",
            "This MCP connection or its settings changed during the request. Try it again.",
        )


async def with_renewed_token(
    authorized: Authorized, refusal: HostError, identity: dict[str, Any], store: Storage
) -> Authorized | None:
    """The same caller with a new token, or None when ``refusal`` is not about an aged one."""
    if not token_refused(refusal):
        return None
    try:
        renewed = await renew_refused(
            store.mcp,
            connection_id=authorized.connection_id,
            credential_version=authorized.connection.credential_version,
            policy=policy_from_environment(),
        )
    except RefreshRefused as exc:
        logger.warning(
            "agent_mcp_refused_token_not_renewed",
            extra={
                "event": "agent_mcp_refused_token_not_renewed",
                "job_id": authorized.job_id,
                "alias": authorized.alias,
                "kind": exc.kind,
            },
        )
        return None
    if renewed is None:
        return None
    return await read_again(authorized, identity, store)


async def read_again(
    authorized: Authorized, identity: dict[str, Any], store: Storage
) -> Authorized:
    """``authorized`` with the token in force now, refused if anything else about it changed."""
    current = await resolve_live_binding(
        identity,
        authorized.alias,
        store,
        attempt_id=authorized.attempt_id,
        lease_generation=authorized.lease_generation,
    )
    _require_same_authority(authorized, current)
    return current


async def refresh_catalogue_entry(
    entry: tuple[Authorized, Any], identity: dict[str, Any], store: Storage
) -> tuple[Authorized, Any]:
    """Refresh the chosen tool or prompt and use its current capability record."""
    previous, capability = entry
    current = await resolve_live_binding(
        identity,
        previous.alias,
        store,
        attempt_id=identity["attempt_id"],
        lease_generation=identity["lease_generation"],
    )
    if current.connection_id != previous.connection_id:
        raise typed_error(403, "permission_error", "The selected MCP connection changed.")
    latest = (
        next(
            (
                item
                for item in current.snapshot.of_kind(capability.kind)
                if item.name == capability.name
            ),
            None,
        )
        if current.snapshot is not None
        else None
    )
    if latest is None:
        raise typed_error(403, "permission_error", "This MCP capability is no longer available.")
    return current, latest


async def host_catalogue(
    identity: dict[str, Any],
    store: Storage,
    kind: CapabilityKind = CapabilityKind.TOOL,
) -> dict[str, tuple[Authorized, Any]]:
    """Every capability of one kind this job may use, keyed by what it is called.

    A binding that cannot be resolved is skipped: one disconnected server must not
    take the others out of the catalogue. Calls are routed by looking up this map,
    never by splitting a name, because an alias may itself contain the separator.

    The first connection whose list would take the catalogue past
    :data:`MAX_MERGED_CATALOGUE_BYTES` is left out whole, and so is every one after it, unread.
    A call still reaches them: it looks up the bindings that could present its name only.
    """
    catalogue: dict[str, tuple[Authorized, Any]] = {}
    aliases = [str(row.get("alias") or "") for row in identity.get("mcp_bindings") or []]
    aliases = [alias for alias in aliases if alias]
    # So few cannot pass the bound, and are not measured.
    measured = len(aliases) * MAX_CATALOGUE_BYTES > MAX_MERGED_CATALOGUE_BYTES
    left = MAX_MERGED_CATALOGUE_BYTES
    for place, alias in enumerate(aliases):
        try:
            # Listing one connection must never contact another's OAuth endpoint.
            authorized = await resolve_binding(identity, alias, store, refresh_credentials=False)
        except HTTPException as exc:
            logger.warning(
                "agent_mcp_host_binding_unavailable",
                extra={
                    "event": "agent_mcp_host_binding_unavailable",
                    "job_id": identity["job_id"],
                    "alias": alias,
                    "detail": str(exc.detail),
                },
            )
            continue
        available = authorized.snapshot.of_kind(kind) if authorized.snapshot else ()
        visible = visible_capabilities(authorized.binding, available, kind)
        if measured:
            left -= protocol.catalogue_size(visible)
            if left < 0:
                logger.warning(
                    "agent_mcp_host_catalogue_full",
                    extra={
                        "event": "agent_mcp_host_catalogue_full",
                        "job_id": identity["job_id"],
                        "kind": kind.value,
                        "left_out": aliases[place:],
                    },
                )
                break
        for capability in visible:
            # Connection-qualified URIs keep resource identity stable when
            # other connections advertise the same upstream URI or template.
            key = (
                resource_uri(authorized.connection_id, capability.name)
                if kind in (CapabilityKind.RESOURCE, CapabilityKind.RESOURCE_TEMPLATE)
                else protocol.presented_name(alias, capability.name)
            )
            catalogue.setdefault(key, (authorized, capability))
    return catalogue

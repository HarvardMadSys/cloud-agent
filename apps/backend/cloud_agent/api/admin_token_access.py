"""The admin API's two kinds of token, at the door.

:func:`cloud_agent.api.deps.verify_admin_access` hands this module two callers
that are not a browser session:

- **A named admin token** (``caat1.``). It is admitted while it is unexpired
  and unrevoked, its scope allows the route
  (:func:`cloud_agent.domain.admin_tokens.allows`), and its owner is still an
  administrator. The request then acts as ``token:<id>``, which the audit
  trail records, and the token's last use is noted.
- **The deployment's ``ADMIN_TOKEN``**, the operator's recovery access. Each
  write it makes records its own audit row, as before. Every request it makes
  is also recorded as one ``agent.admin_token.shared_use`` row, at most one
  per client per hour, so a script that polls cannot flood the trail. A
  client is the address :func:`~cloud_agent.api.deps.get_client_ip` trusts;
  where that address is no one client's own (a proxy's, a tunnel's or none,
  as :mod:`cloud_agent.api.client_address` says), it is that address and a
  hash of the request's User-Agent, so a second holder of the token behind
  the same proxy, with another client, still gets a row. Each such row, and
  each write, is logged as ``admin_token_shared_use`` and sent to the
  operator's alert webhook where one is set.

A named token's refusals fail closed, like every other decision at the door.
Recording a use of the shared token never fails its request, a use that could
not be recorded is asked about again on the next request, and the request
never waits for the webhook, which is called in the background.
"""

from __future__ import annotations

import asyncio
import hashlib
import time
from datetime import timedelta
from typing import TYPE_CHECKING, Any

from fastapi import HTTPException, Request

from cloud_agent.api._database_unavailable import RETRY_AFTER_SECONDS
from cloud_agent.api.client_address import forwarded_address, is_local
from cloud_agent.api.errors import AgentConfigurationError, typed_error
from cloud_agent.domain.admin_tokens import (
    READS,
    SHARED_USE_WINDOW_S,
    allows,
    token_actor,
)
from cloud_agent.logging_utils import get_logger

if TYPE_CHECKING:
    from cloud_agent.ports.admin_tokens import AdminTokenRepository

logger = get_logger(__name__)

#: A named token's last use is written again only after this long, or from
#: another address, so a polling script does not write on every request.
USE_NOTE_INTERVAL = timedelta(minutes=1)

#: The most clients one process remembers recording a shared-token use for.
#: Past it the memory starts again; the database still coalesces.
_REMEMBERED_CLIENTS = 4096

#: Hex digits of the User-Agent hash that tells clients behind one proxy apart.
_USER_AGENT_HASH_CHARS = 16

#: Webhook deliveries in flight, held so none is collected before it finishes.
_DELIVERIES: set[asyncio.Task[None]] = set()


def matched_route(request: Request) -> str:
    """The path template of the route that matched, such as ``/admin/agent/servers``."""
    route = request.scope.get("route")
    return getattr(route, "path", None) or request.url.path


def _refused(status: int, error_type: str, message: str, token_id: str | None) -> HTTPException:
    logger.warning(
        "admin_token_refused",
        extra={"event": "admin_token_refused", "reason": error_type, "token_id": token_id},
    )
    return typed_error(status, error_type, message)


def _token_store(storage: Any) -> AdminTokenRepository:
    store = getattr(storage, "admin_tokens", None) if storage is not None else None
    if store is None:
        raise typed_error(503, "unavailable", "Admin tokens require a configured database.")
    return store


async def _read_token(store: AdminTokenRepository, presented: str) -> dict[str, Any] | None:
    from cloud_agent.accounts.config import LocalAuthNotConfigured
    from cloud_agent.accounts.tokens import admin_token_hash

    try:
        token_hash = admin_token_hash(presented)
    except LocalAuthNotConfigured:
        raise AgentConfigurationError() from None
    if token_hash is None:
        return None
    try:
        return await store.token_by_hash(token_hash)
    except Exception:
        logger.warning(
            "admin_token_unavailable", exc_info=True, extra={"event": "admin_token_unavailable"}
        )
        raise HTTPException(
            status_code=503,
            detail="Cannot confirm the admin token; try again shortly.",
            headers={"Retry-After": str(RETRY_AFTER_SECONDS)},
        ) from None


async def admit_named_token(request: Request, presented: str, owners: Any, storage: Any) -> str:
    """Admit a named admin token on this route, or refuse it.

    Returns:
        The actor the request acts as: ``token:<id>``.

    Raises:
        HTTPException: 401 for a token that is unknown, malformed, revoked or
            expired; 403 for a route its scope does not allow or an owner who
            is no longer an administrator; 503 when it cannot be checked.
    """
    from cloud_agent.api.deps import get_client_ip, resolve_agent_access

    store = _token_store(storage)
    row = await _read_token(store, presented)
    if row is None:
        raise HTTPException(status_code=401, detail="Invalid authentication token.")
    token_id = row["id"]
    if row["revoked_at"] is not None:
        raise _refused(401, "admin_token_revoked", "This admin token was revoked.", token_id)
    if row["expires_at"] <= row["now"]:
        raise _refused(401, "admin_token_expired", "This admin token has expired.", token_id)
    route = matched_route(request)
    if not allows(row["scope"], request.method, route):
        raise _refused(
            403,
            "admin_token_scope",
            f"An admin token with the {row['scope']} scope cannot call {request.method} "
            f"{route}. This needs an administrator's session.",
            token_id,
        )
    decision = await resolve_agent_access(owners, row["owner_account_id"])
    if not decision.permits("agent.admin"):
        raise _refused(
            403,
            "admin_token_owner_not_admin",
            "This admin token's owner is no longer an administrator.",
            token_id,
        )
    await _note_use(store, row, get_client_ip(request))
    return token_actor(token_id)


async def _note_use(store: AdminTokenRepository, row: dict[str, Any], address: str) -> None:
    """Note the token's last use when the one recorded is stale; never raises."""
    since = row["now"] - USE_NOTE_INTERVAL
    last = row.get("last_used_at")
    if last is not None and last >= since and row.get("last_used_ip") == address:
        return
    try:
        await store.note_token_use(token_id=row["id"], address=address, since=since)
    except Exception:
        logger.warning(
            "admin_token_use_unrecorded",
            exc_info=True,
            extra={"event": "admin_token_use_unrecorded", "token_id": row["id"]},
        )


def user_agent_hash(request: Request, address: str) -> str | None:
    """What tells clients at ``address`` apart: a hash of the User-Agent, or ``None``.

    ``None`` for a public address, which is one client's own. A loopback,
    private or link-local address is a proxy's, a tunnel's or a whole local
    network's (:func:`~cloud_agent.api.client_address.is_local`), and a request
    with no address has none: every client there would share one window, so
    the window is kept per User-Agent as well.
    """
    if forwarded_address(address) is not None and not is_local(address):
        return None
    agent = request.headers.get("user-agent", "")
    return hashlib.sha256(agent.encode()).hexdigest()[:_USER_AGENT_HASH_CHARS]


def _due(request: Request, client: str) -> bool:
    """Whether this process should ask the database to record a use by ``client``.

    The database decides; this only spares it a question on every request of
    a script that polls.
    """
    state = request.app.state
    remembered: dict[str, float] | None = getattr(state, "shared_token_uses", None)
    if remembered is None or len(remembered) >= _REMEMBERED_CLIENTS:
        remembered = {}
        state.shared_token_uses = remembered
    now = time.monotonic()
    last = remembered.get(client)
    if last is not None and now - last < SHARED_USE_WINDOW_S:
        return False
    remembered[client] = now
    return True


async def _record_shared_use(
    request: Request,
    store: AdminTokenRepository,
    address: str,
    agent_hash: str | None,
    details: dict[str, Any],
) -> bool:
    """Record one use; whether it wrote a new row. A failure is asked about again next time."""
    failure: Exception | None = None
    try:
        outcome = await store.record_shared_token_use(
            admin_ip=address,
            user_agent_hash=agent_hash,
            details=details,
            window_s=SHARED_USE_WINDOW_S,
        )
    except Exception as exc:
        outcome, failure = None, exc
    if outcome is None:
        # No row was written: ask again on the next request, not an hour later.
        request.app.state.shared_token_uses.pop(_client(address, agent_hash), None)
        logger.warning(
            "admin_token_shared_use_unrecorded",
            exc_info=failure,
            extra={
                "event": "admin_token_shared_use_unrecorded",
                "address": address,
                "method": details["method"],
                "route": details["route"],
            },
        )
    return outcome == "recorded"


def _client(address: str, agent_hash: str | None) -> str:
    return address if agent_hash is None else f"{address} {agent_hash}"


async def note_shared_token_use(request: Request, storage: Any) -> None:
    """Record a request made with the deployment's ``ADMIN_TOKEN``; never raises.

    One ``agent.admin_token.shared_use`` row per client per hour, and an alert
    for that row and for every write.
    """
    from cloud_agent.api.deps import get_client_ip

    address = get_client_ip(request)
    agent_hash = user_agent_hash(request, address)
    details = {
        "method": request.method,
        "route": matched_route(request),
        "window_s": SHARED_USE_WINDOW_S,
    }
    recorded = False
    store = getattr(storage, "admin_tokens", None) if storage is not None else None
    if store is not None and _due(request, _client(address, agent_hash)):
        recorded = await _record_shared_use(request, store, address, agent_hash, details)
    if recorded or request.method not in READS:
        _alert(address, details)


def _alert(address: str, details: dict[str, Any]) -> None:
    """Log a use of the shared token, and send it to the alert webhook if one is set."""
    from cloud_agent.deployment.operational_health import ENV_ALERT_WEBHOOK
    from cloud_agent.settings import setting_env

    event = {"address": address, "method": details["method"], "route": details["route"]}
    logger.warning("admin_token_shared_use", extra={"event": "admin_token_shared_use", **event})
    if not (setting_env(ENV_ALERT_WEBHOOK) or "").strip():
        return
    task = asyncio.get_running_loop().create_task(_deliver(event))
    _DELIVERIES.add(task)
    task.add_done_callback(_DELIVERIES.discard)


async def _deliver(event: dict[str, str]) -> None:
    from cloud_agent.deployment.operational_health import deliver_event

    try:
        await deliver_event("admin_token_shared_use", event)
    except Exception as exc:
        # A webhook URL often holds a credential: never log the client's message.
        logger.warning(
            "admin_token_alert_delivery_failed",
            extra={
                "event": "admin_token_alert_delivery_failed",
                "error_type": type(exc).__name__,
            },
        )


__all__ = [
    "USE_NOTE_INTERVAL",
    "admit_named_token",
    "matched_route",
    "note_shared_token_use",
    "user_agent_hash",
]

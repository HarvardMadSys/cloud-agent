"""Named admin tokens: what one may reach, how it is named, and how long it lives.

A token works only while it is unexpired and unrevoked, its owner is still an administrator, and its
scope allows the route (:func:`allows`). The audit trail records it as ``token:<id>``.
"""

from __future__ import annotations

from typing import Literal

from cloud_agent.domain.audit import NAMED_TOKEN_ACTOR, ActorType, actor_account_id

AdminTokenScope = Literal["read", "deploy", "servers"]

#: ``key_rotated``: made before ``AGENT_LOCAL_SESSION_SECRET`` was rotated.
AdminTokenState = Literal["active", "expired", "revoked", "key_rotated", "owner_not_admin"]

#: What recording a use of the shared ``ADMIN_TOKEN`` came to: a new row, or a
#: recent row that already covers the use. ``None`` means no row was written.
SharedUseRecord = Literal["recorded", "covered"]

DEFAULT_EXPIRY_DAYS = 90
MAX_EXPIRY_DAYS = 365

#: Unique among unrevoked tokens, ignoring case.
NAME_PATTERN = r"^[A-Za-z0-9][A-Za-z0-9._-]{0,63}$"
MAX_NAME_CHARS = 64
MAX_PURPOSE_CHARS = 500

SHARED_ADMIN_TOKEN_ACTOR = "admin-token"

#: Uses of the shared token are recorded at most once per client in this many seconds, so a script
#: that polls cannot flood the audit trail.
SHARED_USE_WINDOW_S = 3600

READS = frozenset({"GET", "HEAD"})


class AdminTokenNameTaken(Exception):
    """Another unrevoked token has this name, ignoring case."""


class AdminTokenAuditFailed(Exception):
    """A token's creation or revocation could not be recorded, so it was not made.

    The change and its audit row are one transaction: when the row cannot be
    written, the change rolls back with it.
    """


# The one place that says which admin routes a named token reaches, by method and the path template
# the app matches: every scope reads any admin route outside NEVER, and writes only what WRITES
# lists. docs/developer/local-accounts.md lists them.

#: Route families no named token reaches, by path-template prefix: account administration, mail,
#: lists of accounts by email (teams, who used a provided model), the tokens themselves, pgAdmin (it
#: opens the database as its owner) and what people wrote.
NEVER: tuple[str, ...] = (
    "/v1/admin/accounts",
    "/v1/admin/account-mail",
    "/admin/agent/teams",
    "/admin/agent/operator-model-connections/{connection_id}/usage",
    "/admin/agent/admin-tokens",
    "/admin/agent/pgadmin",
    "/admin/agent/conversations",
    "/admin/agent/sandboxes/{sandbox_id}/history",
    # COMPAT(remove-after=2027-01-31): the history's former address is no longer served.
    "/admin/agent/sandboxes/{sandbox_id}/trajectory",
)

#: What a deployment does to each server while it replaces the control plane.
_FENCE: frozenset[tuple[str, str]] = frozenset(
    {
        ("POST", "/admin/agent/runner-hosts/{host}/drain"),
        ("POST", "/admin/agent/runner-hosts/{host}/undrain"),
    }
)

#: Managing servers, but not the settings they use, cloud accounts or SSH keys.
#: Three of them save a value: a server's slots, the server that takes new sandboxes, and the policy
#: of an allocation. No named token saves the configuration, so these routes stay for scripts even
#: where the admin pages save the same value with it. They run the same code as the pages.
_SERVERS: frozenset[tuple[str, str]] = _FENCE | frozenset(
    {
        ("POST", "/admin/agent/runner-hosts/enroll-token"),
        ("PUT", "/admin/agent/runner-hosts/active"),
        ("PUT", "/admin/agent/runner-hosts/{host}/slots"),
        ("POST", "/admin/agent/runner-hosts/{host}/remove"),
        ("DELETE", "/admin/agent/runner-hosts/{host}"),
        ("POST", "/admin/agent/servers"),
        ("POST", "/admin/agent/servers/check"),
        ("DELETE", "/admin/agent/servers/{allocation_id}"),
        ("POST", "/admin/agent/compute-allocations/import"),
        ("POST", "/admin/agent/compute-allocations/{allocation_id}/extend"),
        ("PATCH", "/admin/agent/compute-allocations/{allocation_id}/policy"),
        ("POST", "/admin/agent/compute-allocations/{allocation_id}/rotate"),
        ("POST", "/admin/agent/compute-allocations/{allocation_id}/retire"),
        ("POST", "/admin/agent/compute-operations/{operation_id}/retry"),
        ("POST", "/admin/agent/compute-operations/{operation_id}/cancel"),
        ("POST", "/admin/agent/compute-operations/{operation_id}/resolve"),
        ("POST", "/admin/agent/compute-operations/{operation_id}/confirm-absent"),
    }
)

WRITES: dict[str, frozenset[tuple[str, str]]] = {
    "read": frozenset(),
    "deploy": _FENCE,
    "servers": _SERVERS,
}


def never_reached(route: str) -> bool:
    """Whether ``route`` is in a family no named token reaches."""
    return any(route == prefix or route.startswith(f"{prefix}/") for prefix in NEVER)


def allows(scope: str, method: str, route: str) -> bool:
    """Whether a named token of ``scope`` may call ``method`` on the path template ``route``."""
    if never_reached(route):
        return False
    if method in READS:
        return True
    return (method, route) in WRITES.get(scope, frozenset())


def is_administrator(actor: str | None) -> bool:
    """Whether an administrator asked, not the control plane itself."""
    return actor == SHARED_ADMIN_TOKEN_ACTOR or (actor or "").startswith(
        ("admin:", NAMED_TOKEN_ACTOR)
    )


def administrator(actor: str | None) -> dict[str, str | None] | None:
    """An administrator's id, type and account; ``None`` where the control plane itself asked."""
    if actor is None or not is_administrator(actor):
        return None
    actor_type: ActorType = "admin"
    if actor == SHARED_ADMIN_TOKEN_ACTOR:
        actor_type = "break_glass"
    elif is_named_token(actor):
        actor_type = "named_token"
    return {
        "actor_id": actor,
        "actor_type": actor_type,
        "actor_account_id": actor_account_id(actor),
    }


def is_named_token(actor: str) -> bool:
    """Whether a named token asked."""
    return actor.startswith(NAMED_TOKEN_ACTOR)


def token_actor(token_id: str) -> str:
    """The audit actor of the named token ``token_id``."""
    return f"{NAMED_TOKEN_ACTOR}{token_id}"

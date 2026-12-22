"""Named admin tokens: what one may reach, how it is named, and how long it lives.

A named admin token is a bearer credential for automation that calls the admin
API: a deployment holding the host fence, a job that adds and removes servers,
a monitor that reads the pool. Each has a name, an owner (the administrator who
created it), a purpose, a scope and an expiry. The audit trail records what it
did as ``token:<id>``, which the Audit log reads as "Admin token · <name> ·
owned by <owner>".

A token works only while it is unexpired and unrevoked and its owner is still
an administrator, and only on the routes its scope allows (:func:`allows`).
Account administration and the tokens themselves are never among them: those
need a person's browser session, or the deployment's ``ADMIN_TOKEN``, which
stays the operator's recovery access and is recorded on every use.
"""

from __future__ import annotations

import re
from typing import Literal

from cloud_agent.domain.audit import NAMED_TOKEN_ACTOR

#: What a token may do. Each scope reads, and the wider ones also write.
AdminTokenScope = Literal["read", "deploy", "servers"]
SCOPES: tuple[AdminTokenScope, ...] = ("read", "deploy", "servers")

#: ``active`` works. The others are refused: ``expired``, ``revoked`` and
#: ``key_rotated`` (made before ``AGENT_LOCAL_SESSION_SECRET`` was rotated) for
#: good, ``owner_not_admin`` while its owner holds no administrator access.
AdminTokenState = Literal["active", "expired", "revoked", "key_rotated", "owner_not_admin"]

#: How long a new token lives unless its creator chooses, and the longest it may.
DEFAULT_EXPIRY_DAYS = 90
MAX_EXPIRY_DAYS = 365

#: A name the audit log can show as it is: letters, digits, ``.``, ``_`` and
#: ``-``, starting with a letter or digit. Unique among unrevoked tokens,
#: ignoring case, so one name means one live token.
NAME_PATTERN = r"^[A-Za-z0-9][A-Za-z0-9._-]{0,63}$"
MAX_NAME_CHARS = 64
MAX_PURPOSE_CHARS = 500

#: The actor the deployment's shared ``ADMIN_TOKEN`` acts as.
SHARED_ADMIN_TOKEN_ACTOR = "admin-token"

#: Uses of the shared token are recorded at most once per client in this many
#: seconds, so a script that polls cannot flood the audit trail. A client is its
#: address or, for a proxy's or a tunnel's address, that address and the
#: request's User-Agent.
SHARED_USE_WINDOW_S = 3600

#: The methods that only read.
READS = frozenset({"GET", "HEAD"})

# ── The scope-to-route rule ────────────────────────────────────────────
#
# The one place that says which admin routes a named token reaches. Routes are
# named by method and by the path template the app matches them with, so a
# rule names a route, never one request's path. A named token may:
#
# - read (GET or HEAD) any admin route outside NEVER, whatever its scope;
# - write only the routes its scope lists in WRITES; every other write, the
#   settings, sandboxes, measurements, provided models, the GitHub App and the
#   database browser included, needs a person or the recovery token.
#
# tests/unit/test_admin_token_scopes.py checks every route named here exists,
# and docs/developer/local-accounts.md lists them.

#: Route families no named token reaches, by the prefix of their path template,
#: whatever the method and scope: account administration (approve, withdraw,
#: suspend, delete, erase, administrator and team changes, notes, sign-in
#: events and sign-up domains), mail to accounts, the admin tokens themselves,
#: pgAdmin, which opens the database as its owner, and what people wrote
#: (their conversations and a sandbox's trajectory).
NEVER: tuple[str, ...] = (
    "/v1/admin/accounts",
    "/v1/admin/account-mail",
    "/admin/agent/admin-tokens",
    "/admin/agent/pgadmin",
    "/admin/agent/conversations",
    "/admin/agent/sandboxes/{sandbox_id}/trajectory",
)

#: Holding the deployment fence: what a deployment does to each server while
#: it replaces the control plane (docs/developer/deployment-reliability.md).
_FENCE: frozenset[tuple[str, str]] = frozenset(
    {
        ("POST", "/admin/agent/runner-hosts/{host}/drain"),
        ("POST", "/admin/agent/runner-hosts/{host}/undrain"),
    }
)

#: Managing servers: enrolling, pausing, resuming, removing and placing them,
#: and adding, checking, renewing, rotating and retiring compute servers and
#: their operations. Not the settings servers use, and not saving a cloud
#: account or an SSH key.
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

#: The writes each scope allows, beside the reads every scope has.
WRITES: dict[str, frozenset[tuple[str, str]]] = {
    "read": frozenset(),
    "deploy": _FENCE,
    "servers": _SERVERS,
}


def never_reached(route: str) -> bool:
    """Whether ``route`` is in a family no named token reaches."""
    return any(route == prefix or route.startswith(f"{prefix}/") for prefix in NEVER)


def allows(scope: str, method: str, route: str) -> bool:
    """Whether a named token of ``scope`` may call ``method route``.

    Args:
        scope: The token's scope. An unknown one reads only.
        method: The request's method, in capitals.
        route: The path template of the route that matched, such as
            ``/admin/agent/runner-hosts/{host}/drain``.
    """
    if never_reached(route):
        return False
    if method in READS:
        return True
    return (method, route) in WRITES.get(scope, frozenset())


def token_actor(token_id: str) -> str:
    """The audit actor of the named token ``token_id``."""
    return f"{NAMED_TOKEN_ACTOR}{token_id}"


def valid_name(name: str) -> bool:
    """Whether ``name`` may name a token."""
    return re.fullmatch(NAME_PATTERN, name) is not None


__all__ = [
    "DEFAULT_EXPIRY_DAYS",
    "MAX_EXPIRY_DAYS",
    "MAX_NAME_CHARS",
    "MAX_PURPOSE_CHARS",
    "NAME_PATTERN",
    "NEVER",
    "READS",
    "SCOPES",
    "SHARED_ADMIN_TOKEN_ACTOR",
    "SHARED_USE_WINDOW_S",
    "WRITES",
    "AdminTokenScope",
    "AdminTokenState",
    "allows",
    "never_reached",
    "token_actor",
    "valid_name",
]

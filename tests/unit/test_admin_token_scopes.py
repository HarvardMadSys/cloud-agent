"""Which admin routes a named admin token reaches (``cloud_agent.domain.admin_tokens``).

The rule names routes by method and path template. A route that is renamed or
removed would leave a rule naming nothing, and a token that used to reach it
would quietly stop working, or a family meant to be out of reach would quietly
come back in. So this walks the application ``create_app`` serves and checks
that every route the rule names is one it serves, behind the admin gate, and
that no other read answers with an account's email or name.
"""

from __future__ import annotations

import re
from typing import TYPE_CHECKING, Any

import pytest
from fastapi.routing import APIRoute

from cloud_agent.api.deps import verify_admin_access
from cloud_agent.domain.admin_tokens import (
    NAME_PATTERN,
    NEVER,
    READS,
    WRITES,
    allows,
    never_reached,
)

if TYPE_CHECKING:
    from fastapi import FastAPI


def _walk(entries: list[Any]) -> list[Any]:
    found: list[Any] = []
    for entry in entries:
        candidates = getattr(entry, "effective_candidates", None)
        if candidates is not None:
            found.extend(_walk(candidates()))
        elif isinstance(getattr(entry, "original_route", entry), APIRoute):
            found.append(entry)
    return found


def _gated(route: Any) -> bool:
    stack = list(route.dependant.dependencies)
    while stack:
        current = stack.pop()
        if current.call is verify_admin_access:
            return True
        stack.extend(current.dependencies)
    return False


@pytest.fixture(scope="module")
def served() -> FastAPI:
    """The application as it is served."""
    from cloud_agent.app import create_app

    with pytest.MonkeyPatch.context() as patch:
        patch.delenv("ADMIN_TOKEN", raising=False)
        return create_app()


@pytest.fixture(scope="module")
def admin_routes(served) -> set[tuple[str, str]]:
    """Every (method, path template) the served application guards with the admin gate."""
    return {
        (method, route.path)
        for route in _walk(served.router.routes)
        if _gated(route)
        for method in route.methods
    }


def test_every_write_a_scope_allows_is_a_served_admin_route(admin_routes) -> None:
    missing = sorted(
        f"{method} {path}"
        for scope in WRITES
        for method, path in WRITES[scope]
        if (method, path) not in admin_routes
    )
    assert not missing, f"the scope rule names routes the app does not serve: {missing}"


def test_every_family_out_of_reach_is_served(admin_routes) -> None:
    for prefix in NEVER:
        assert any(never_reached(path) and path.startswith(prefix) for _, path in admin_routes), (
            f"{prefix} names no admin route; the rule is guarding nothing"
        )


def test_no_scope_reaches_account_administration_or_the_tokens(admin_routes) -> None:
    """Approve, withdraw, suspend, delete, erase, role and team changes: a person, always."""
    reached = sorted(
        f"{scope}: {method} {path}"
        for scope in WRITES
        for method, path in admin_routes
        if never_reached(path) and allows(scope, method, path)
    )
    assert not reached, f"a named token reaches a route only a person may call: {reached}"
    for path in (
        "/v1/admin/accounts/{account_id}",
        "/v1/admin/accounts/{account_id}/erase",
        "/v1/admin/accounts/{account_id}/teams/{team_id}/transfer",
        "/admin/agent/admin-tokens",
        "/admin/agent/admin-tokens/{token_id}/revoke",
        "/admin/agent/conversations/{thread_id}",
        "/admin/agent/sandboxes/{sandbox_id}/history",
        "/admin/agent/sandboxes/{sandbox_id}/trajectory",
    ):
        assert never_reached(path), path


def test_account_administration_is_among_the_served_routes_refused(admin_routes) -> None:
    """The routes the Users page changes an account with are each refused."""
    for route in (
        ("PATCH", "/v1/admin/accounts/{account_id}"),
        ("POST", "/v1/admin/accounts/{account_id}/erase"),
        ("POST", "/v1/admin/accounts/{account_id}/teams/{team_id}/transfer"),
        ("PATCH", "/v1/admin/accounts/{account_id}/notes"),
        ("PATCH", "/v1/admin/accounts/{account_id}/values"),
        ("GET", "/v1/admin/accounts"),
        ("GET", "/v1/admin/accounts/{account_id}/impact"),
        ("GET", "/v1/admin/accounts/provider-links"),
        ("GET", "/v1/admin/accounts/github-tokens"),
        ("GET", "/admin/agent/teams"),
        ("GET", "/admin/agent/teams/{team_id}"),
        ("GET", "/admin/agent/teams/{team_id}/audit-events"),
        ("GET", "/admin/agent/operator-model-connections/{connection_id}/usage"),
        ("POST", "/admin/agent/admin-tokens"),
        ("POST", "/admin/agent/admin-tokens/{token_id}/revoke"),
        ("GET", "/admin/agent/admin-tokens"),
    ):
        assert route in admin_routes, route
        assert not any(allows(scope, *route) for scope in WRITES), route


#: The response fields that hold an account's email or name.
_ACCOUNT_NAME_FIELDS = frozenset(
    {
        "email",
        "login_name",
        "phone",
        "user_name",
        "display_name",
        "names",
        "actor_label",
        "subject_label",
        "target_label",
        "owner_label",
    }
)

#: Reads open to a token although they name an account: the audit trail's rows, also as the history
#: of the configuration, and the administrator who added a cloud account or SSH key, which the
#: ``servers`` scope lists to use.
#: The Overview names who waits for approval, but not to a token (``test_admin_overview.py``).
_READS_THAT_NAME_ACCOUNTS = frozenset(
    {
        "/admin/agent/audit-log",
        "/admin/agent/configuration/history",
        "/admin/agent/overview",
        "/admin/agent/compute-connections",
    }
)

#: Reads whose response model declares no fields, looked through by hand: none looks an account up.
#: The settings show only the addresses an administrator saved there.
_READS_WITHOUT_DECLARED_FIELDS = frozenset(
    {
        "/admin/agent/compute-autoscaling/cloudlab",
        "/admin/agent/compute-deployment-profiles",
        "/admin/agent/settings",
    }
)


def _declared_fields(node: Any, schemas: dict[str, Any], seen: set[str]) -> set[str]:
    """Every property name a response's schema declares, at any depth."""
    if isinstance(node, list):
        return set().union(*(_declared_fields(item, schemas, seen) for item in node))
    if not isinstance(node, dict):
        return set()
    properties = node.get("properties")
    found = set(properties) if isinstance(properties, dict) else set()
    reference = node.get("$ref")
    if isinstance(reference, str) and reference not in seen:
        seen.add(reference)
        found |= _declared_fields(schemas[reference.rsplit("/", 1)[1]], schemas, seen)
    return found.union(*(_declared_fields(value, schemas, seen) for value in node.values()))


def test_a_read_that_names_accounts_is_out_of_reach_or_listed(served, admin_routes) -> None:
    """A read added later that answers with emails or names is put out of reach, or this fails."""
    document = served.openapi()
    schemas = document["components"]["schemas"]
    naming, undeclared = set(), set()
    for method, path in admin_routes:
        if method != "GET" or never_reached(path):
            continue
        fields = _declared_fields(
            document["paths"][path]["get"]["responses"]["200"], schemas, set()
        )
        if not fields:
            undeclared.add(path)
        elif fields & _ACCOUNT_NAME_FIELDS:
            naming.add(path)
    assert naming == _READS_THAT_NAME_ACCOUNTS
    assert undeclared == _READS_WITHOUT_DECLARED_FIELDS


def test_every_scope_reads_outside_the_families_out_of_reach(admin_routes) -> None:
    reads = [(m, p) for m, p in admin_routes if m in READS and not never_reached(p)]
    assert ("GET", "/admin/agent/runner-hosts") in reads
    for scope in WRITES:
        assert all(allows(scope, method, path) for method, path in reads), scope


def test_deploy_holds_the_fence_and_nothing_else() -> None:
    drain = ("POST", "/admin/agent/runner-hosts/{host}/drain")
    undrain = ("POST", "/admin/agent/runner-hosts/{host}/undrain")
    assert allows("deploy", *drain)
    assert allows("deploy", *undrain)
    assert not allows("read", *drain)
    assert not allows("deploy", "POST", "/admin/agent/servers")
    assert not allows("deploy", "PUT", "/admin/agent/runner-hosts/active")
    assert WRITES["deploy"] == {drain, undrain}


def test_servers_manages_servers_but_not_settings_or_credentials() -> None:
    for route in (
        ("POST", "/admin/agent/runner-hosts/{host}/drain"),
        ("POST", "/admin/agent/servers"),
        ("DELETE", "/admin/agent/runner-hosts/{host}"),
        ("POST", "/admin/agent/compute-allocations/{allocation_id}/retire"),
    ):
        assert allows("servers", *route), route
    for route in (
        ("PUT", "/admin/agent/settings"),
        ("PUT", "/admin/agent/configuration"),
        ("PUT", "/admin/agent/runner-hosts/{host}/settings"),
        ("POST", "/admin/agent/compute-connections"),
        ("PUT", "/admin/agent/compute-ssh-key"),
        ("POST", "/admin/agent/database/query"),
        ("POST", "/admin/agent/database-backup"),
        ("POST", "/admin/agent/sandboxes/{sandbox_id}/delete"),
    ):
        assert not allows("servers", *route), route


def test_a_write_the_rule_does_not_name_is_refused_to_every_scope(admin_routes) -> None:
    named = set().union(*WRITES.values())
    unnamed = [(m, p) for m, p in admin_routes if m not in READS and (m, p) not in named]
    assert unnamed, "every admin write is open to some token; the rule lists too much"
    for scope in WRITES:
        assert not any(allows(scope, method, path) for method, path in unnamed), scope


def test_an_unknown_scope_only_reads() -> None:
    assert allows("everything", "GET", "/admin/agent/runner-hosts")
    assert not allows("everything", "POST", "/admin/agent/runner-hosts/{host}/drain")


def test_a_prefix_is_matched_as_a_path_segment() -> None:
    assert never_reached("/admin/agent/admin-tokens")
    assert never_reached("/admin/agent/pgadmin/{path:path}")
    assert not never_reached("/admin/agent/admin-tokens-report")
    assert not never_reached("/admin/agent/pgadmin-status")


def test_a_name_the_audit_log_can_show_as_it_is() -> None:
    expected = [
        ("deploy-bot", True),
        ("ci.nightly_2", True),
        ("A", True),
        ("x" * 64, True),
        ("x" * 65, False),
        ("-leading-dash", False),
        ("has space", False),
        ("owned·by", False),
        ("", False),
    ]
    assert [
        (name, re.fullmatch(NAME_PATTERN, name) is not None) for name, _ in expected
    ] == expected

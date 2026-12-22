"""Which admin routes a named admin token reaches (``cloud_agent.domain.admin_tokens``).

The rule names routes by method and path template. A route that is renamed or
removed would leave a rule naming nothing, and a token that used to reach it
would quietly stop working, or a family meant to be out of reach would quietly
come back in. So this walks the application ``create_app`` serves and checks
that every route the rule names is one it serves, behind the admin gate.
"""

from __future__ import annotations

import re
from typing import Any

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
def admin_routes() -> set[tuple[str, str]]:
    """Every (method, path template) the served application guards with the admin gate."""
    from cloud_agent.app import create_app

    with pytest.MonkeyPatch.context() as patch:
        patch.delenv("ADMIN_TOKEN", raising=False)
        app = create_app()
    return {
        (method, route.path)
        for route in _walk(app.router.routes)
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
    ):
        assert never_reached(path), path


def test_account_administration_is_among_the_served_routes_refused(admin_routes) -> None:
    """The routes the Users page changes an account with are each refused."""
    for route in (
        ("PATCH", "/v1/admin/accounts/{account_id}"),
        ("POST", "/v1/admin/accounts/{account_id}/erase"),
        ("POST", "/v1/admin/accounts/{account_id}/teams/{team_id}/transfer"),
        ("PATCH", "/v1/admin/accounts/{account_id}/notes"),
        ("GET", "/v1/admin/accounts"),
        ("GET", "/v1/admin/accounts/{account_id}/impact"),
        ("GET", "/v1/admin/accounts/provider-links"),
        ("POST", "/admin/agent/admin-tokens"),
        ("POST", "/admin/agent/admin-tokens/{token_id}/revoke"),
        ("GET", "/admin/agent/admin-tokens"),
    ):
        assert route in admin_routes, route
        assert not any(allows(scope, *route) for scope in WRITES), route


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
        ("PUT", "/admin/agent/host-settings"),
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


@pytest.mark.parametrize(
    ("name", "valid"),
    [
        ("deploy-bot", True),
        ("ci.nightly_2", True),
        ("A", True),
        ("x" * 64, True),
        ("x" * 65, False),
        ("-leading-dash", False),
        ("has space", False),
        ("owned·by", False),
        ("", False),
    ],
)
def test_a_name_the_audit_log_can_show_as_it_is(name: str, valid: bool) -> None:
    assert (re.fullmatch(NAME_PATTERN, name) is not None) is valid

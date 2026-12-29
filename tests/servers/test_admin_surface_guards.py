"""Every administrator route is behind ``verify_admin_access`` and answers ``no-store``."""

from __future__ import annotations

import inspect
import re
from types import UnionType
from typing import Any, Union, get_args, get_origin

import pytest
from fastapi import APIRouter, Depends, FastAPI, Response
from fastapi.dependencies.utils import get_typed_return_annotation
from fastapi.routing import APIRoute
from httpx import ASGITransport, AsyncClient
from tests.support.services import use_services

from cloud_agent.api._admin_router import admin_router
from cloud_agent.api._sensitive_routes import SensitiveRoute, never_cached
from cloud_agent.api.deps import verify_admin_access

#: Whose routers do not carry the guard, each route does: a write there refuses a body that is
#: not JSON before it asks who sent it.
GUARDED_PER_ROUTE = ("/v1/admin/accounts", "/v1/admin/account-mail")

#: Whose handlers return a ``Response`` of their own, which no dependency can mark: each sets
#: ``no-store`` itself (test_admin_database.py, test_admin_database_backup.py).
OWN_RESPONSES = {
    "/admin/agent/pgadmin",
    "/admin/agent/pgadmin/{path:path}",
    "/admin/agent/database-backup",
}


def _flatten(routes: list[Any]) -> list[Any]:
    """Read served paths and dependency trees, including include-time settings."""
    resolved: list[Any] = []
    for route in routes:
        if isinstance(route, APIRoute):
            resolved.append(route)
            continue
        contexts = getattr(route, "effective_route_contexts", None)
        if contexts is not None:
            resolved.extend(
                context for context in contexts() if isinstance(context.original_route, APIRoute)
            )
    return resolved


def _depends_on(route: Any, wanted: Any) -> bool:
    """Require the real callable, including inherited dependencies."""
    stack = list(getattr(route.dependant, "dependencies", []))
    while stack:
        current = stack.pop()
        if current.call is wanted:
            return True
        stack.extend(getattr(current, "dependencies", None) or [])
    return False


def _has_admin_gate(route: Any) -> bool:
    return _depends_on(route, verify_admin_access)


def _may_return_own_response(endpoint: Any) -> bool:
    """Whether a handler's annotation allows a ``Response``; one that says nothing allows it."""
    if inspect.signature(endpoint).return_annotation is inspect.Signature.empty:
        return True
    returned = get_typed_return_annotation(endpoint)
    members = get_args(returned) if get_origin(returned) in (Union, UnionType) else (returned,)
    return any(
        member is Any or (isinstance(member, type) and issubclass(member, Response))
        for member in members
    )


def _is_under(path: str, *prefixes: str) -> bool:
    return any(path == prefix or path.startswith(f"{prefix}/") for prefix in prefixes)


def _is_admin_path(path: str) -> bool:
    return _is_under(path, "/admin", "/v1/admin")


def _admin_routes(app: FastAPI) -> list[Any]:
    """Every served route whose path is an administrator's."""
    return [route for route in _flatten(app.routes) if _is_admin_path(route.path)]


@pytest.fixture(scope="module")
def served_app():
    """The application ``create_app`` serves, assembled once, without an admin token."""
    from cloud_agent.app import create_app

    with pytest.MonkeyPatch.context() as patch:
        patch.delenv("ADMIN_TOKEN", raising=False)
        app = create_app()
        use_services(app)
        yield app


def test_every_admin_route_authenticates_the_admin_gate(served_app):
    """An administrator route without the gate is a finding, not a style note."""
    routes = _admin_routes(served_app)
    paths = {route.path for route in routes}
    assert paths, "the /admin routers are not mounted, or the walk cannot see them"
    for expected in (
        "/admin/agent/runs",
        "/admin/agent/runner-hosts",
        "/admin/agent/audit-log",
        "/admin/agent/overview",
        "/admin/agent/overview/security-checks",
        "/admin/agent/overview/top-users",
        "/admin/agent/usage",
        "/admin/agent/conversations",
        "/v1/admin/accounts",
        "/v1/admin/account-mail",
    ):
        assert expected in paths, f"{expected} is no longer served; the admin UI calls it"
    unguarded = [
        f"{sorted(route.methods)} {route.path}" for route in routes if not _has_admin_gate(route)
    ]
    assert not unguarded, (
        "these administrator routes do not authenticate verify_admin_access; put them "
        f"on an admin_router() so the next route inherits it: {unguarded}"
    )


def test_every_admin_route_answers_no_store(served_app):
    """What an administrator reads is current and private: no cache may keep it."""
    routes = [
        route
        for route in _admin_routes(served_app)
        if not isinstance(route.original_route, SensitiveRoute)
    ]
    cacheable = {route.path for route in routes if not _depends_on(route, never_cached)}
    assert not cacheable, f"put these on an admin_router(): {sorted(cacheable)}"
    own = {route.path for route in routes if _may_return_own_response(route.endpoint)}
    assert own == OWN_RESPONSES, (
        "a handler that returns its own Response must set no-store on it, have a test for "
        "that, and be listed in OWN_RESPONSES; any other must say what it returns"
    )


def test_a_handler_that_may_return_its_own_response_is_found():
    def plain() -> dict[str, bool]: ...
    def nothing() -> None: ...
    def alone() -> Response: ...
    def one_of_two() -> dict[str, bool] | Response: ...
    def optional() -> Response | None: ...
    def anything() -> Any: ...
    def silent(): ...

    found = [
        handler.__name__
        for handler in (plain, nothing, alone, one_of_two, optional, anything, silent)
        if _may_return_own_response(handler)
    ]
    assert found == ["alone", "one_of_two", "optional", "anything", "silent"]


async def test_an_admin_router_guards_and_marks_a_new_route():
    """A route that names neither inherits both, and a refusal comes before the handler."""
    router = admin_router("/admin/probe")
    sensitive = admin_router("/admin/sensitive", route_class=SensitiveRoute)
    seen: list[str] = []

    @router.get("")
    @sensitive.get("")
    async def probe() -> dict[str, bool]:
        seen.append("ran")
        return {"ok": True}

    app = FastAPI()
    use_services(app)
    app.include_router(router)
    app.include_router(sensitive)
    async with AsyncClient(transport=ASGITransport(app=app), base_url="https://test") as client:
        for path in ("/admin/probe", "/admin/sensitive"):
            assert (await client.get(path)).status_code == 401
        assert seen == []
        app.dependency_overrides[verify_admin_access] = lambda: "admin-1"
        for path in ("/admin/probe", "/admin/sensitive"):
            answer = await client.get(path)
            assert answer.json() == {"ok": True}
            assert answer.headers.get_list("cache-control") == ["no-store"]


def _included_routers(routes: list[Any]) -> list[Any]:
    included: list[Any] = []
    for route in routes:
        candidates = getattr(route, "effective_candidates", None)
        if candidates is not None:
            included.append(route)
            included.extend(_included_routers(candidates()))
    return included


def test_admin_routers_guard_future_routes(served_app):
    """Existing per-handler guards cannot protect a new handler by default."""
    included = _included_routers(served_app.routes)
    assert included, "the route walk cannot inspect included routers"
    unguarded = []
    for route in included:
        paths = [
            context.path
            for context in route.effective_candidates()
            if isinstance(getattr(context, "original_route", None), APIRoute)
            and _is_admin_path(context.path)
            and not _is_under(context.path, *GUARDED_PER_ROUTE)
        ]
        dependencies = [*route.include_context.dependencies, *route.original_router.dependencies]
        if not any(dependency.dependency is verify_admin_access for dependency in dependencies):
            unguarded.extend(paths)
    assert not unguarded, f"these admin surfaces need a router-level guard: {unguarded}"


async def test_every_admin_refusal_is_kept_out_of_caches(served_app, monkeypatch):
    """A refusal from any admin route carries ``no-store``, not only a success.

    Without a JSON body, the account routes may refuse the body before they ask who sent it.
    """
    monkeypatch.delenv("ADMIN_TOKEN", raising=False)
    routes = _admin_routes(served_app)
    assert routes
    cacheable = []
    async with AsyncClient(
        transport=ASGITransport(app=served_app), base_url="https://test"
    ) as client:
        for route in routes:
            method = sorted(route.methods)[0]
            path = re.sub(r"\{[^}]+\}", "x", route.path)
            early = {415} if _is_under(route.path, *GUARDED_PER_ROUTE) else set()
            for sent, refusals in (({"json": {}}, {401}), ({}, {401} | early)):
                answer = await client.request(method, path, **sent)
                kept_out = answer.headers.get("cache-control") == "no-store"
                if answer.status_code not in refusals or not kept_out:
                    cacheable.append(f"{method} {route.path} {sent} -> {answer.status_code}")
    assert not cacheable, f"these admin refusals can be stored by an intermediary: {cacheable}"


def test_nested_includes_preserve_the_served_path_and_guard():
    """The mount supplies the admin prefix and permission, not the leaf router."""
    leaf = APIRouter()

    @leaf.get("/probe", include_in_schema=False)
    async def probe():
        return {}

    parent = APIRouter()
    parent.include_router(leaf, prefix="/agent")
    app = FastAPI()
    use_services(app)
    app.include_router(parent, prefix="/admin", dependencies=[Depends(verify_admin_access)])

    routes = _flatten(app.routes)
    matching = [route for route in routes if route.path == "/admin/agent/probe"]
    assert len(matching) == 1
    assert _has_admin_gate(matching[0])


def test_an_unguarded_route_under_an_include_prefix_is_detected():
    leaf = APIRouter()

    @leaf.get("/probe")
    async def probe():
        return {}

    app = FastAPI()
    use_services(app)
    app.include_router(leaf, prefix="/admin")
    routes = _admin_routes(app)
    assert len(routes) == 1
    assert routes[0].path == "/admin/probe"
    assert not _has_admin_gate(routes[0])


def test_a_dependency_named_like_the_guard_does_not_count():
    async def impostor():
        return "not-an-admin"

    impostor.__name__ = verify_admin_access.__name__
    app = FastAPI()
    use_services(app)

    @app.get("/admin/probe", dependencies=[Depends(impostor)])
    async def probe():
        return {}

    assert not _has_admin_gate(_admin_routes(app)[0])

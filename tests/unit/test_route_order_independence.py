"""Router order decides how soon a request finds its route, and nothing else.

FastAPI 0.141.1 keeps each included router as a lazy wrapper and tries routes in
registration order until one fully matches: once to find the router, and again
inside it. ``api/routes.py`` and ``app.create_app`` therefore register the
busiest routers first: a host's event batch, sent about five times a second per
streaming turn, would otherwise be compared with every route registered ahead of
it, twice, before reaching its own.

Reordering is only safe if no request is fully matched (path and method) by
routes of two different routers. If one were, the router registered first would
answer it, and moving a router would change the handler. These tests prove that
no such request exists for any pair of routes in the app, and that the check
finds one when a shadowing router is registered in front.

Two routes of one router may still accept the same request:
``POST /v1/agent/worker/environment-runs/claim`` is also a ``{run_id}``. That
router's own order answers it, because it lists ``claim`` first, and moving a
router does not reorder the routes inside it.
"""

from __future__ import annotations

import re
from typing import TYPE_CHECKING, Any

import pytest
from fastapi import APIRouter, FastAPI
from starlette.routing import Match

from cloud_agent.api import hosts, routes
from cloud_agent.app import create_app

if TYPE_CHECKING:
    from collections.abc import Iterable, Iterator

AGENT_PREFIX = "/v1/agent"

#: What a parameter takes in a request built from templates. Where both
#: templates have a parameter, any non-empty segment satisfies both.
SAMPLE = "sample"

#: A whole-segment parameter: ``{name}``, or ``{name:path}``.
_PARAMETER = re.compile(r"\{[A-Za-z_]\w*(?P<rest>:path)?\}")

LITERAL, ONE, REST = "literal", "one segment", "the rest"

#: (router that declares the route, the route as the app matches it), in order.
Table = list[tuple[object, Any]]


def _route_table(app: FastAPI) -> Table:
    """Every route the app tries, in its order, with the router that declares it.

    An included router is a lazy wrapper whose candidates are its own routes
    and the routers it includes, with their prefixes composed.
    """

    def walk(entries: Iterable[Any], owner: object) -> Iterator[tuple[object, Any]]:
        for entry in entries:
            candidates = getattr(entry, "effective_candidates", None)
            if candidates is not None:
                yield from walk(candidates(), entry.original_router)
                continue
            assert getattr(entry, "methods", None), (
                f"{type(entry).__name__} {getattr(entry, 'path', '')!r} has no methods; "
                "this file only knows HTTP routes"
            )
            yield owner, entry

    return list(walk(app.router.routes, app.router))


def _segments(template: str) -> list[tuple[str, str]]:
    """Each segment of the template, with what it accepts.

    Starlette's ``{name}`` is ``[^/]+``, one whole non-empty segment, and a
    trailing ``{name:path}`` is ``.*``, the rest of the path. Any other shape
    (a parameter inside a segment, another convertor, ``path`` before the end)
    needs its own rule in ``_witness`` before this file can vouch for it.
    """
    parts = template.split("/")
    segments = []
    for index, part in enumerate(parts):
        if "{" not in part and "}" not in part:
            segments.append((LITERAL, part))
            continue
        match = _PARAMETER.fullmatch(part)
        assert match and (not match["rest"] or index == len(parts) - 1), (
            f"{template}: teach _witness the segment {part!r}"
        )
        segments.append((REST if match["rest"] else ONE, part))
    return segments


def _value(segment: tuple[str, str]) -> str:
    kind, text = segment
    return text if kind == LITERAL else SAMPLE


def _witness(left: str, right: str) -> str | None:
    """The path both templates could accept, if their segments can agree.

    Each segment is a literal where either template has one, and SAMPLE where
    both have a parameter. A trailing ``{name:path}`` takes the other template's
    remaining segments. Parameters match whole segments, so any path that both
    templates accept agrees with this one wherever this one is fixed: if the two
    routes do not both accept it, they accept no path in common.
    """
    a, b = _segments(left), _segments(right)
    end = (None, "")
    path: list[str] = []
    for index in range(max(len(a), len(b))):
        x = a[index] if index < len(a) else end
        y = b[index] if index < len(b) else end
        if REST in (x[0], y[0]):
            remainder = (b if x[0] == REST else a)[index:]
            if not remainder:
                return None
            return "/".join(path + [_value(segment) for segment in remainder])
        if end in (x, y) or (x[0] == y[0] == LITERAL and x[1] != y[1]):
            return None
        path.append(x[1] if x[0] == LITERAL else _value(y))
    return "/".join(path)


def _fully_matches(route: Any, method: str, path: str) -> bool:
    scope = {"type": "http", "method": method, "path": path, "root_path": ""}
    return route.matches(scope)[0] == Match.FULL


def _clashes(table: Table) -> list[str]:
    """Requests that routes of two different routers both fully match.

    Checking one shared method is enough: once the method is in both sets,
    whether each route matches depends only on the path.
    """
    found = []
    for index, (left_owner, left) in enumerate(table):
        for right_owner, right in table[index + 1 :]:
            shared = left.methods & right.methods
            if left_owner is right_owner or not shared:
                continue
            path = _witness(left.path, right.path)
            method = min(shared)
            if path and _fully_matches(left, method, path) and _fully_matches(right, method, path):
                found.append(f"{method} {path}: {left.path} and {right.path}")
    return found


def _shared_own_requests(table: Table) -> list[str]:
    """Each route's own request, built from its template, that another router matches too."""
    found = []
    for owner, route in table:
        path = "/".join(_value(segment) for segment in _segments(route.path))
        for method in sorted(route.methods):
            assert _fully_matches(route, method, path), f"{method} {path} misses {route.path}"
            others = sorted(
                other.path
                for other_owner, other in table
                if other_owner is not owner and _fully_matches(other, method, path)
            )
            if others:
                found.append(f"{method} {path}: {route.path} and {', '.join(others)}")
    return found


def _app_of(*routers: APIRouter) -> FastAPI:
    app = FastAPI()
    for router in routers:
        app.include_router(router)
    return app


def _router(*declared: tuple[str, str]) -> APIRouter:
    router = APIRouter(prefix=AGENT_PREFIX)
    for method, path in declared:
        router.add_api_route(path, lambda: None, methods=[method])
    return router


@pytest.fixture(scope="module")
def table() -> Table:
    """The app's route table, checked to contain the routers the order is for."""
    table = _route_table(create_app())
    served = {(route.path, method) for _owner, route in table for method in route.methods}
    for router in (*routes.SURFACE_ROUTERS, hosts.router):
        for route in router.routes:
            assert {(route.path, method) for method in route.methods} <= served, route.path
    return table


def test_no_request_is_fully_matched_by_two_routers(table: Table) -> None:
    clashes = _clashes(table)
    assert not clashes, (
        "routes of two routers fully match these requests, so whichever router is "
        "registered first answers them, and reordering routers in api/routes.py or "
        "app.py would change the handler:\n" + "\n".join(clashes)
    )


def test_each_routes_own_request_is_matched_by_its_router_alone(table: Table) -> None:
    shared = _shared_own_requests(table)
    assert not shared, "these requests are fully matched by two routers:\n" + "\n".join(shared)


def test_a_shadowing_router_registered_in_front_is_found() -> None:
    """The agent API with a catch-all for job actions mounted ahead of it."""
    shadow = _router(("POST", "/worker/jobs/{job_id}/{action}"))
    table = _route_table(_app_of(shadow, routes.router))
    request = "POST /v1/agent/worker/jobs/sample/events:batch"
    events = f"{AGENT_PREFIX}/worker/jobs/{{job_id}}/events:batch"
    catch_all = f"{AGENT_PREFIX}/worker/jobs/{{job_id}}/{{action}}"

    assert f"{request}: {catch_all} and {events}" in _clashes(table)
    assert f"{request}: {events} and {catch_all}" in _shared_own_requests(table)


def test_the_pair_check_finds_an_overlap_no_routes_own_request_shows() -> None:
    """Neither route's own request reaches the other; the path built from both does."""
    latest, job = "/{kind}/latest", "/jobs/{job_id}"
    table = _route_table(_app_of(_router(("GET", latest)), _router(("GET", job))))

    assert not _shared_own_requests(table)
    assert _clashes(table) == [
        f"GET {AGENT_PREFIX}/jobs/latest: {AGENT_PREFIX}{latest} and {AGENT_PREFIX}{job}"
    ]


def test_a_trailing_path_parameter_reaches_every_deeper_route() -> None:
    proxy, edit = "/pgadmin/{path:path}", "/pgadmin/{page}/edit"
    table = _route_table(_app_of(_router(("GET", proxy)), _router(("GET", edit))))

    assert _clashes(table) == [
        f"GET {AGENT_PREFIX}/pgadmin/sample/edit: {AGENT_PREFIX}{proxy} and {AGENT_PREFIX}{edit}"
    ]


def test_two_routes_of_one_router_are_left_to_its_order() -> None:
    table = _route_table(_app_of(_router(("POST", "/runs/claim"), ("POST", "/runs/{run_id}"))))

    assert not _clashes(table)
    assert not _shared_own_requests(table)


@pytest.mark.parametrize(
    "template", ["/files/{name}.json", "/files/{size:int}", "/{rest:path}/meta"]
)
def test_the_witness_refuses_a_template_it_cannot_reason_about(template: str) -> None:
    with pytest.raises(AssertionError, match="teach _witness"):
        _segments(template)

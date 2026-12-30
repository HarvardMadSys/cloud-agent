"""No answer about a person is left for a browser or a proxy to keep on its own judgement.

Every route of the main listener is looked at, so a new one says how its answer may be kept
before it ships.
"""

from __future__ import annotations

import re
from typing import TYPE_CHECKING, Any

import pytest
from starlette.responses import Response
from tests.unit.test_route_order_independence import _route_table

from cloud_agent.api._sensitive_routes import SensitiveRoute, never_cached
from cloud_agent.app import create_app

if TYPE_CHECKING:
    from collections.abc import Iterator

    from fastapi.dependencies.models import Dependant

#: What a host, a probe or anyone at all is answered, and an administrator, whose routes take
#: ``never_cached`` from ``admin_router``.
_NOT_AN_OWNERS = re.compile(
    r"/v1/agent/(worker|hosts?|site-config)(/|$)"
    r"|/(admin|docs|redoc|openapi\.json|healthz|readyz)(/|$)"
)

#: The routes that state a policy themselves, because ``never_cached`` does not reach a response
#: that a route builds, or must not: a stream needs ``no-transform`` and a revalidated page is kept.
_STATES_ITS_OWN = {
    # Event streams.
    "GET /v1/agent/changes",
    "GET /v1/agent/jobs/{job_id}/trajectory/stream",
    "GET /v1/agent/jobs/{job_id}/terminals/{terminal_id}/stream",
    "POST /v1/agent/jobs/{job_id}/terminals/open",
    "POST /v1/agent/jobs/{job_id}/fork",
    # Kept by the browser, which asks before each use.
    "GET /v1/agent/jobs/{job_id}/thread/trajectory",
    # ``no-store`` on the response they build.
    "GET /v1/agent/jobs/{job_id}/attempts/{attempt_id}/records",
    "GET /v1/agent/jobs/{job_id}/files",
    "GET /v1/agent/jobs/{job_id}/files/image",
    "GET /v1/agent/jobs/{job_id}/files/download",
    "GET /v1/agent/jobs/{job_id}/git/file",
    "GET /v1/agent/jobs/{job_id}/workspace/archive",
    "GET /v1/agent/jobs/{job_id}/terminals",
    "POST /v1/agent/jobs/{job_id}/terminals",
    # A 302, which nothing keeps unless it is told to.
    "GET /v1/agent/mcp/oauth/callback/{provider}",
    # ``no-store`` set in each route, not by the router.
    "GET /v1/agent/insights",
    "GET /v1/agent/ssh-servers",
    "POST /v1/agent/ssh-servers",
    "PATCH /v1/agent/ssh-servers/{server_id}",
    "POST /v1/agent/ssh-servers/{server_id}/scan",
    "POST /v1/agent/ssh-servers/{server_id}/verify",
    "POST /v1/agent/ssh-servers/{server_id}/rotate-key",
    "DELETE /v1/agent/ssh-servers/{server_id}",
    "GET /v1/agent/ssh-servers/threads/{thread_id}/bindings",
    "PUT /v1/agent/ssh-servers/threads/{thread_id}/bindings",
}


def _dependencies(dependant: Dependant) -> Iterator[Any]:
    for needed in dependant.dependencies:
        yield needed.call
        yield from _dependencies(needed)


def _response_classes(of: type[Response] = Response) -> Iterator[str]:
    yield of.__name__
    for narrower in of.__subclasses__():
        yield from _response_classes(narrower)


def _builds_its_response(route: Any) -> bool:
    """Whether a route may return a response with a body, for which FastAPI drops the header."""
    returned = re.findall(r"\w+", str(route.endpoint.__annotations__.get("return")))
    return route.status_code != 204 and not {*_response_classes()}.isdisjoint(returned)


@pytest.fixture(scope="module")
def personal() -> dict[str, Any]:
    """The routes whose answers can be about a person, by method and path."""
    return {
        f"{method} {route.path}": route
        for _owner, route in _route_table(create_app())
        for method in route.methods
        if not _NOT_AN_OWNERS.match(route.path)
        # These mark every answer, whoever built it.
        and not isinstance(getattr(route, "original_route", route), SensitiveRoute)
    }


def test_every_route_about_a_person_says_its_answer_is_not_kept(personal: dict[str, Any]) -> None:
    assert "GET /v1/session/me" in personal and "GET /v1/agent/jobs/{job_id}" in personal
    silent = [
        name
        for name, route in personal.items()
        if name not in _STATES_ITS_OWN and never_cached not in _dependencies(route.dependant)
    ]
    assert not silent, (
        "these answers have no Cache-Control: give their router "
        f"`dependencies=[Depends(never_cached)]`: {silent}"
    )


def test_a_route_that_builds_its_response_is_listed(personal: dict[str, Any]) -> None:
    unlisted = [
        name
        for name, route in personal.items()
        if name not in _STATES_ITS_OWN and _builds_its_response(route)
    ]
    assert not unlisted, (
        "`never_cached` does not reach the response these routes build: set its Cache-Control "
        f"(`no_store`), test it, and list the route in `_STATES_ITS_OWN`: {unlisted}"
    )
    assert personal.keys() >= _STATES_ITS_OWN

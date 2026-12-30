"""The control plane counts a start for exactly the requests that may start a chat's container."""

from __future__ import annotations

from unittest.mock import AsyncMock

import httpx
import pytest
from fastapi.routing import APIRoute
from starlette.routing import Match
from tests.support.control_plane_calls import SENT
from tests.support.host_calls import TERMINAL_LIMITS, terminal
from tests.unit.test_sandbox_manager_routes import _app

from cloud_agent.sandbox_manager import sandbox_manager_client
from cloud_agent.sandbox_manager.sandbox_manager_client import SandboxManagerClient
from cloud_agent_host.manager_api.context import _start_fence

#: What the types of the answers need, together.
_ANSWER = {
    **{"path": "", "kind": "file", "size": 0, "images": [], "available": True},
    **{"binding_id": "bind", "container_id": "c1", "boot_id": "b1", "steps": [], "ready": True},
    **{"newest": True, "running": True, "ok": True, "suspended": 0, "resumed": 0},
    **{"terminals": [], **TERMINAL_LIMITS, **terminal()},
}


@pytest.fixture(scope="module")
def host_routes() -> list[APIRoute]:
    return [
        route
        for route in _app().routes
        if isinstance(route, APIRoute) and route.path.startswith("/workspaces/")
    ]


def _takes_the_fence(route: APIRoute) -> bool:
    return any(needed.call is _start_fence for needed in route.dependant.dependencies)


def _route(routes: list[APIRoute], request: httpx.Request) -> APIRoute:
    scope = {"type": "http", "method": request.method, "path": request.url.path}
    return next(route for route in routes if route.matches(scope)[0] is Match.FULL)


@pytest.mark.asyncio
async def test_a_request_counts_a_start_where_its_route_on_the_host_takes_the_fence(
    host_routes: list[APIRoute], monkeypatch: pytest.MonkeyPatch
) -> None:
    sent: list[httpx.Request] = []

    def answer(request: httpx.Request) -> httpx.Response:
        sent.append(request)
        return httpx.Response(200, json=_ANSWER)

    def http() -> httpx.AsyncClient:
        return httpx.AsyncClient(transport=httpx.MockTransport(answer))

    monkeypatch.setattr(sandbox_manager_client, "_stream_client", http)
    reached = set()
    async with http() as pool:
        host = SandboxManagerClient("http://manager.test", "token", client=pool)
        for call, send in SENT.items():
            if not call.path.startswith("/workspaces/"):
                assert not call.may_start
                continue
            count_start = AsyncMock(return_value=27)
            await send(host.with_start_fence(count_start))
            route = _route(host_routes, sent[-1])
            assert count_start.await_count == call.may_start == _takes_the_fence(route), call.path
            reached.add(route.name)
    # The runner cancels a preparation, and the control plane never does.
    assert {route.name for route in host_routes} - reached == {"environment_cancel"}

"""The control plane counts a start for exactly the requests that may start a chat's container."""

from __future__ import annotations

from types import SimpleNamespace
from typing import TYPE_CHECKING, Any
from unittest.mock import AsyncMock

import httpx
import pytest
from fastapi.routing import APIRoute
from starlette.routing import Match
from tests.support.start_fences import MAY_START
from tests.unit.test_sandbox_manager_routes import _app

from cloud_agent.sandbox_manager import sandbox_manager_client
from cloud_agent.sandbox_manager.sandbox_manager_client import SandboxManagerClient
from cloud_agent_host.manager_api.context import _start_fence
from cloud_agent_shared.environment import BoundEnvironment

if TYPE_CHECKING:
    from collections.abc import Awaitable, Callable

_CHAT, _TERMINAL, _POINT = "athr_one", "term_a", "0123456789abcdef"
_JOB = {"job_id": "ajob_one"}
_ACCESS: Any = SimpleNamespace(model_dump=lambda mode: {})

#: Each request that the control plane sends about a chat's workspace.
_CALLS: dict[str, Callable[[SandboxManagerClient], Awaitable[Any]]] = {
    "files": lambda host: host.files(_CHAT, ""),
    "file_image": lambda host: host.file_image(_CHAT, "a.png"),
    "file_bytes": lambda host: host.file_bytes(_CHAT, "a"),
    "artifact_images": lambda host: host.artifact_images(_CHAT, 0.0),
    "write_file": lambda host: host.write_file(_CHAT, "a", "x"),
    "compare_files": lambda host: host.compare_files(_CHAT, _POINT),
    "restore_files": lambda host: host.restore_files(_CHAT, _POINT, request_id="r", asked_at=1),
    "workspace_archive": lambda host: host.workspace_archive(_CHAT),
    "git": lambda host: host.git(_CHAT),
    "git_metadata": lambda host: host.git_metadata(_CHAT),
    "git_file": lambda host: host.git_file(_CHAT, "a"),
    "prepare_environment": lambda host: host.prepare_environment(
        _CHAT, BoundEnvironment(binding_id="bind")
    ),
    "environment_status": lambda host: host.environment_status(_CHAT, "bind"),
    "sync_ssh_access": lambda host: host.sync_ssh_access(_CHAT, _ACCESS),
    "create_terminal": lambda host: host.create_terminal(_CHAT, rows=24, cols=80),
    "list_terminals": lambda host: host.list_terminals(_CHAT),
    "stream_terminal": lambda host: host.stream_terminal(_CHAT, _TERMINAL, after=0),
    "terminal_input": lambda host: host.terminal_input(_CHAT, _TERMINAL, data=""),
    "terminal_output": lambda host: host.terminal_output(_CHAT, _TERMINAL),
    "resize_terminal": lambda host: host.resize_terminal(_CHAT, _TERMINAL, rows=1, cols=1),
    "delete_terminal": lambda host: host.delete_terminal(_CHAT, _TERMINAL),
    "suspend_terminals": lambda host: host.suspend_terminals(_CHAT, **_JOB),
    "resume_terminals": lambda host: host.resume_terminals(_CHAT, **_JOB),
    "resume_settled_terminals": lambda host: host.resume_settled_terminals(_CHAT, **_JOB),
}

#: What the types of the answers need, together.
_ANSWER = {"path": "", "kind": "file", "size": 0, "images": [], "available": True}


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
    counted, reached = set(), set()
    async with http() as pool:
        host = SandboxManagerClient("http://manager.test", "token", client=pool)
        for name, call in _CALLS.items():
            count_start = AsyncMock(return_value=27)
            await call(host.with_start_fence(count_start))
            route = _route(host_routes, sent[-1])
            assert count_start.await_count == _takes_the_fence(route), name
            reached.add(route.name)
            if count_start.await_count:
                counted.add(name)
    assert {route.name for route in host_routes if _takes_the_fence(route)} <= reached
    assert counted == MAY_START

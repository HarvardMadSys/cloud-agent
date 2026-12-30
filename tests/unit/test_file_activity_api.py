"""The File Activity routes: ownership, cursors, filters and cache policy."""

from __future__ import annotations

from types import SimpleNamespace
from typing import Any

import pytest
from fastapi import FastAPI
from httpx import ASGITransport, AsyncClient

from cloud_agent.api import file_activity as file_activity_api
from cloud_agent.api.deps import get_storage
from cloud_agent.domain.tool_calls import ConversationCalls

USER = {"user_id": "owner-a", "email": "a@example.com"}


class _Calls:
    """The ``ToolCalls`` of a conversation that has none."""

    def __init__(self, *, missing: bool = False) -> None:
        self.missing = missing
        self.asked: list[tuple[str, str]] = []

    async def file_calls(self, job_id: str, *, user_id: str, limit: int) -> Any:
        self.asked.append((job_id, user_id))
        if self.missing:
            return None
        return ConversationCalls(turns=1, copied_turns=0, attempts=1, total=0, calls=[])


def _client(calls: _Calls) -> AsyncClient:
    app = FastAPI()
    app.include_router(file_activity_api.router)
    app.dependency_overrides[get_storage] = lambda: SimpleNamespace(tool_calls=calls)
    app.dependency_overrides[file_activity_api.require_agent_owner] = lambda: USER
    return AsyncClient(transport=ASGITransport(app=app), base_url="http://test")


FILES = "/v1/agent/jobs/job-1/thread/files"
OPERATIONS = f"{FILES}/operations"


@pytest.mark.asyncio
@pytest.mark.parametrize(
    ("path", "params"),
    [
        (FILES, {"sort": "lines", "filter": "written", "q": "src", "limit": 10}),
        (OPERATIONS, {"path": "/w/a.py", "limit": 5}),
    ],
)
async def test_the_callers_own_conversation_is_read_and_never_cached(path, params):
    calls = _Calls()
    async with _client(calls) as http:
        response = await http.get(path, params=params)
    assert response.status_code == 200
    assert response.headers["cache-control"] == "no-store"
    assert response.json()["next_cursor"] is None
    assert calls.asked == [("job-1", USER["user_id"])]


@pytest.mark.asyncio
@pytest.mark.parametrize(("path", "params"), [(FILES, {}), (OPERATIONS, {"path": "/w/a.py"})])
async def test_a_conversation_that_is_not_the_callers_is_absent(path, params):
    async with _client(_Calls(missing=True)) as http:
        response = await http.get(path, params=params)
    assert response.status_code == 404


@pytest.mark.asyncio
@pytest.mark.parametrize(("path", "params"), [(FILES, {}), (OPERATIONS, {"path": "/w/a.py"})])
async def test_a_cursor_that_is_none_is_refused(path, params):
    async with _client(_Calls()) as http:
        response = await http.get(path, params={**params, "cursor": "stale"})
    assert response.status_code == 422
    assert "cursor" in response.json()["detail"]["error"]["message"]


@pytest.mark.asyncio
@pytest.mark.parametrize(
    ("path", "params"),
    [
        (FILES, {"sort": "fastest"}),
        (FILES, {"filter": "deleted"}),
        (FILES, {"q": "x" * 500}),
        (FILES, {"limit": 0}),
        (OPERATIONS, {}),
        (OPERATIONS, {"path": "a", "limit": 500}),
    ],
)
async def test_a_bad_request_reads_nothing(path, params):
    calls = _Calls()
    async with _client(calls) as http:
        response = await http.get(path, params=params)
    assert response.status_code == 422
    assert calls.asked == []

"""The admin reads of startups: who may read, what a query asks for, and what is refused."""

from __future__ import annotations

from datetime import UTC, datetime, timedelta
from types import SimpleNamespace
from typing import TYPE_CHECKING, Any
from unittest.mock import AsyncMock

import pytest
from fastapi import FastAPI
from httpx import ASGITransport, AsyncClient
from tests.support.owners import use_session_secret
from tests.support.services import use_services

from cloud_agent.api import admin_startups
from cloud_agent.api.deps import get_storage
from cloud_agent.domain.cursors import cursor_scope, encode_cursor
from cloud_agent.ports.admin_queries import StartupWindowTooWide
from cloud_agent.schemas.admin_startups import (
    AdminStartupList,
    AdminStartupSummary,
    AdminStartupTotals,
    StartupCursor,
    StartupFilters,
    StartupListFilters,
)

if TYPE_CHECKING:
    from httpx import Response

ADMIN = {"Authorization": "Bearer admin-startups-test"}
LIST = "/admin/agent/startups"
SUMMARY = f"{LIST}/summary"
NOON = datetime(2026, 12, 29, 12, tzinfo=UTC)
WEEK = timedelta(days=7)


@pytest.fixture
def queries(monkeypatch) -> SimpleNamespace:
    monkeypatch.setenv("ADMIN_TOKEN", "admin-startups-test")
    use_session_secret(monkeypatch)
    nothing = AdminStartupTotals(
        count=0, failed=0, p50_ms=None, p95_ms=None, min_ms=None, max_ms=None,
        done=0, stopped=0, lost=0, open=0,
    )  # fmt: skip
    return SimpleNamespace(
        list_startups=AsyncMock(
            return_value=AdminStartupList(startups=[], since=NOON - WEEK, until=NOON)
        ),
        summary=AsyncMock(
            return_value=AdminStartupSummary(
                since=NOON - WEEK,
                until=NOON,
                recorded_since=None,
                attempts=0,
                never_started=0,
                startups=nothing,
                groups=[],
                stages_one_in=1,
                stages=[],
            )
        ),
    )


async def _read(queries: Any, url: str, headers: dict[str, str] = ADMIN, **params: Any) -> Response:
    app = FastAPI()
    use_services(app)
    app.include_router(admin_startups.router)
    app.dependency_overrides[get_storage] = lambda: SimpleNamespace(admin_startups=queries)
    transport = ASGITransport(app=app)
    async with AsyncClient(transport=transport, base_url="http://test") as client:
        return await client.get(url, headers=headers, params=params)


@pytest.mark.parametrize("url", [LIST, SUMMARY])
async def test_only_an_administrator_reads_startups_and_no_cache_keeps_them(queries, url) -> None:
    for headers in ({}, {"Authorization": "Bearer not-an-admin-token"}):
        assert (await _read(queries, url, headers=headers)).status_code == 401
    queries.list_startups.assert_not_awaited()
    queries.summary.assert_not_awaited()

    admitted = await _read(queries, url)

    assert admitted.status_code == 200
    assert admitted.headers["cache-control"] == "no-store"


async def test_a_summary_passes_on_its_window_and_filters(queries) -> None:
    filters = {
        "runtime": "codex",
        "runtime_version": "1.2.3",
        "execution_profile": "trusted-v1",
        "path": "new_group",
        "host": "runner-one",
    }
    since, until = NOON - timedelta(days=30), NOON

    await _read(queries, SUMMARY, since=since.isoformat(), until=until.isoformat(), **filters)

    queries.summary.assert_awaited_once_with(
        filters=StartupFilters(**filters), since=since, until=until
    )


async def test_figures_that_nothing_is_known_of_are_null_and_not_zero(queries) -> None:
    body = (await _read(queries, SUMMARY)).json()
    assert body["recorded_since"] is None
    assert (
        body["startups"] | {"p50_ms": None, "p95_ms": None, "min_ms": None, "max_ms": None}
        == (body["startups"])
    )


async def test_a_window_with_too_many_startups_is_refused_with_what_to_do(queries) -> None:
    queries.summary.side_effect = StartupWindowTooWide

    refused = await _read(queries, SUMMARY)

    assert refused.status_code == 422
    assert refused.json()["detail"]["error"]["type"] == "window_too_wide"


async def test_a_list_is_of_the_last_week_unless_a_window_is_given(queries) -> None:
    await _read(queries, LIST, state="lost", limit=5)

    asked = queries.list_startups.await_args.kwargs
    assert asked["filters"] == StartupListFilters(state="lost")
    assert asked["until"] - asked["since"] == WEEK
    assert (asked["cursor"], asked["limit"]) == (None, 5)


@pytest.mark.parametrize("name", [{"job_id": "a"}, {"thread_id": "a"}, {"attempt_id": 7}])
async def test_what_is_named_is_listed_from_any_time(queries, name) -> None:
    await _read(queries, LIST, **name)
    assert queries.list_startups.await_args.kwargs["since"] is None

    await _read(queries, LIST, since=(NOON - WEEK).isoformat(), until=NOON.isoformat(), **name)
    assert queries.list_startups.await_args.kwargs["since"] == NOON - WEEK


async def test_a_later_page_keeps_the_window_of_the_first(queries) -> None:
    filters = StartupListFilters(runtime="codex")
    cursor = StartupCursor(
        scope=cursor_scope(filters.model_dump()),
        since=NOON - WEEK,
        until=NOON,
        started_at=NOON - timedelta(hours=1),
        attempt_id=7,
    )
    after = encode_cursor(cursor)

    assert (await _read(queries, LIST, runtime="codex", cursor=after)).status_code == 200

    asked = queries.list_startups.await_args.kwargs
    assert (asked["since"], asked["until"], asked["cursor"]) == (NOON - WEEK, NOON, cursor)
    # Another filter or window would skip rows without a word.
    for other in ({"runtime": "pi"}, {"runtime": "codex", "until": NOON + WEEK}):
        params = {name: str(value) for name, value in other.items()}
        assert (await _read(queries, LIST, cursor=after, **params)).status_code == 422


@pytest.mark.parametrize(
    ("url", "params"),
    [
        (LIST, {"state": "left"}),
        (LIST, {"attempt_id": 2**63}),
        (LIST, {"limit": 201}),
        (LIST, {"cursor": "made-up"}),
        (LIST, {"since": "2024-01-01T00:00:00Z", "until": "2026-01-01T00:00:00Z"}),
        (LIST, {"since": "2026-01-01T00:00:00"}),
        (SUMMARY, {"since": "2024-01-01T00:00:00Z", "until": "2026-01-01T00:00:00Z"}),
        (SUMMARY, {"since": "2026-01-02T00:00:00Z", "until": "2026-01-01T00:00:00Z"}),
    ],
)
async def test_a_query_that_means_nothing_is_refused(queries, url, params) -> None:
    assert (await _read(queries, url, **params)).status_code == 422
    queries.list_startups.assert_not_awaited()
    queries.summary.assert_not_awaited()

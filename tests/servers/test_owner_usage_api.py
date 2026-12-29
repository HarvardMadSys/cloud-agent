"""The Usage page reads only its owner's containers and runs, and is never cached."""

from __future__ import annotations

from datetime import UTC, datetime, timedelta
from itertools import pairwise
from types import SimpleNamespace
from unittest.mock import AsyncMock

import httpx
import pytest
from fastapi import FastAPI
from tests.support.owners import SESSIONS, use_session_secret
from tests.support.usage import FakeUsageSums, reported_run

from cloud_agent.accounts.agent_access import AgentAccess
from cloud_agent.api import owner_usage
from cloud_agent.api.deps import get_owner_directory, get_storage
from cloud_agent.domain.cursors import encode_cursor
from cloud_agent.ports.admin_queries import UsageQueryUnavailable, UsageSelection
from cloud_agent.usage.owner_usage import (
    CONTAINER_CURSOR_SCOPE,
    OwnerContainerCursor,
    OwnerContainerList,
    OwnerCurrentUse,
    OwnerResourceDay,
    OwnerResourceHistory,
    OwnerResourceTotals,
)

NOW = datetime(2026, 10, 15, 12, tzinfo=UTC)
ZERO = OwnerResourceTotals(
    running_seconds=0, measured_seconds=0, cpu_core_seconds=0, memory_byte_seconds=0
)


@pytest.fixture()
def app(monkeypatch):
    use_session_secret(monkeypatch)
    application = FastAPI()
    application.include_router(owner_usage.router)
    queries = AsyncMock()
    queries.containers.return_value = OwnerContainerList(
        observed_at=NOW,
        counts={"running": 0},
        total_count=0,
        current=OwnerCurrentUse(cpu_cores=0, memory_bytes=0, measured=0, unmeasured=0),
        containers=[],
    )
    queries.resource_history.return_value = OwnerResourceHistory(
        since=NOW, until=NOW, generated_at=NOW, totals=ZERO, days=[]
    )
    queries.first_record_at.return_value = None
    usage = FakeUsageSums()
    gateway = AsyncMock()
    gateway.agent_access.side_effect = lambda owner: AgentAccess(
        allowed=True, permissions=["agent.use"]
    )
    application.dependency_overrides[get_owner_directory] = lambda: gateway
    application.dependency_overrides[get_storage] = lambda: SimpleNamespace(
        local_accounts=SESSIONS, owner_usage=queries, admin_usage=usage
    )
    application.state.queries = queries
    application.state.usage = usage
    return application


async def _get(app, path, *, owner="owner-1", **params):
    headers = {"Authorization": f"Bearer {SESSIONS.sign_in(owner)}"} if owner else {}
    async with httpx.AsyncClient(
        transport=httpx.ASGITransport(app=app), base_url="https://agent.example"
    ) as http:
        return await http.get(path, headers=headers, params=params)


@pytest.mark.parametrize("path", ["containers", "resources", "tokens"])
async def test_every_read_needs_a_signed_in_owner_and_is_never_cached(app, path):
    anonymous = await _get(app, f"/v1/agent/usage/{path}", owner=None)
    read = await _get(app, f"/v1/agent/usage/{path}")
    assert anonymous.status_code == 401
    assert read.status_code == 200
    assert read.headers["cache-control"] == "no-store"


async def test_containers_are_the_owners_and_continue_from_a_cursor(app):
    first = await _get(app, "/v1/agent/usage/containers")
    assert first.status_code == 200
    app.state.queries.containers.assert_awaited_once_with("owner-1", cursor=None, limit=50)
    cursor = OwnerContainerCursor(
        scope=CONTAINER_CURSOR_SCOPE, rank=1, last_activity_at=NOW, id="asbx_last"
    )
    later = await _get(app, "/v1/agent/usage/containers", cursor=encode_cursor(cursor), limit=10)
    assert later.status_code == 200
    assert app.state.queries.containers.await_args.args == ("owner-1",)
    assert app.state.queries.containers.await_args.kwargs == {"cursor": cursor, "limit": 10}


@pytest.mark.parametrize(
    "params",
    [
        {
            "cursor": encode_cursor(
                OwnerContainerCursor(scope="another-list", rank=0, last_activity_at=NOW, id="x")
            )
        },
        {"limit": 101},
    ],
)
async def test_a_bad_container_page_request_is_refused_before_any_read(app, params):
    response = await _get(app, "/v1/agent/usage/containers", **params)
    assert response.status_code == 422
    app.state.queries.containers.assert_not_awaited()


async def test_tokens_select_only_the_owners_runs(app):
    response = await _get(app, "/v1/agent/usage/tokens", range="7d")
    assert response.status_code == 200
    body = response.json()
    [(selection, keys, bucket)] = app.state.usage.asked
    assert selection == UsageSelection(
        user_id="owner-1",
        since=datetime.fromisoformat(body["period"]["since"]),
        until=datetime.fromisoformat(body["period"]["until"]),
    )
    assert (set(keys), bucket) == ({"bucket", "model"}, "day")
    assert body["summary"]["run_count"] == 0
    assert len(body["days"]) == 7
    assert body["by_model"]["groups"] == []
    assert body["period"]["preset"] == "7d" and body["period"]["bucket"] == "day"
    assert "by_user" not in body


async def test_tokens_are_shown_by_day_and_by_model(app):
    run = reported_run(tokens_in=100, tokens_out=10)
    today = datetime.now(UTC).date().isoformat()
    app.state.usage.groups = {"bucket": {today: run}, "model": {"model-a": run}}
    body = (await _get(app, "/v1/agent/usage/tokens")).json()
    usage = run.model_dump(mode="json")
    assert body["summary"] == usage
    assert body["by_model"] == {
        "group_count": 1,
        "groups": [{"key": "model-a", "usage": usage}],
        "other": None,
    }
    assert [day["usage"]["run_count"] for day in body["days"]] == [0] * 6 + [1]


async def test_tokens_refuse_rather_than_return_a_partial_sum(app):
    app.state.usage.error = UsageQueryUnavailable()
    response = await _get(app, "/v1/agent/usage/tokens")
    assert response.status_code == 503
    assert "summary" not in response.text
    # A typed reason the page translates, not prose it shows as sent.
    error = response.json()["detail"]["error"]
    assert (error["type"], error["code"]) == ("usage_temporarily_unavailable", 503)


async def test_tokens_too_many_to_send_are_refused_whole(app, monkeypatch):
    monkeypatch.setattr(owner_usage, "MAX_USAGE_RESPONSE_BYTES", 32)
    response = await _get(app, "/v1/agent/usage/tokens")
    assert response.status_code == 422
    assert "summary" not in response.text


@pytest.mark.parametrize(("preset", "count"), [("today", 1), ("30d", 30)])
@pytest.mark.parametrize("path", ["tokens"])
async def test_each_preset_reads_its_utc_days(app, path, preset, count):
    response = await _get(app, f"/v1/agent/usage/{path}", range=preset)
    assert response.status_code == 200
    period = response.json()["period"]
    assert period["preset"] == preset
    assert period["bucket"] == "day"
    if path == "resources":
        # The owner's history is read as one contiguous bucket per UTC day.
        call = app.state.queries.resource_history.await_args
        assert call.args == ("owner-1",)
        buckets = call.kwargs["buckets"]
        assert len(buckets) == count
        assert buckets[0][0].hour == 0 and buckets[0][0].tzinfo is not None
        assert all(earlier[1] == later[0] for earlier, later in pairwise(buckets))
    else:
        assert len(response.json()["days"]) == count
    since = datetime.fromisoformat(period["since"])
    assert (since.hour, since.minute, since.tzinfo is not None) == (0, 0, True)
    app.state.queries.first_record_at.assert_not_awaited()


async def test_both_histories_name_a_first_week_cut_short_by_the_day_it_starts(app):
    first = datetime(2024, 3, 9, tzinfo=UTC)
    app.state.queries.first_record_at.return_value = first

    async def history(_owner, *, buckets):
        days = [
            OwnerResourceDay(
                **ZERO.model_dump(), date=start.date().isoformat(), since=start, until=end
            )
            for start, end in buckets
        ]
        return OwnerResourceHistory(
            since=first, until=NOW, generated_at=NOW, totals=ZERO, days=days
        )

    app.state.queries.resource_history.side_effect = history
    resources = (await _get(app, "/v1/agent/usage/resources", range="all")).json()
    tokens = (await _get(app, "/v1/agent/usage/tokens", range="all")).json()

    assert resources["period"]["bucket"] == tokens["period"]["bucket"] == "week"
    assert resources["days"][0]["date"] == "2024-03-04"
    assert [day["date"] for day in resources["days"]] == [day["date"] for day in tokens["days"]]


async def test_all_starts_at_the_first_record_and_is_not_capped(app):
    first = datetime(2024, 3, 9, 17, 30, tzinfo=UTC)
    app.state.queries.first_record_at.return_value = first
    tokens = await _get(app, "/v1/agent/usage/tokens", range="all")
    resources = await _get(app, "/v1/agent/usage/resources", range="all")
    assert tokens.status_code == resources.status_code == 200
    # Both halves of the page describe the same interval.
    assert tokens.json()["period"]["since"] == resources.json()["period"]["since"]
    period = tokens.json()["period"]
    assert datetime.fromisoformat(period["since"]) == datetime(2024, 3, 9, tzinfo=UTC)
    assert datetime.fromisoformat(period["first_record_at"]) == first
    # More than two years: drawn by week, every week present, the first one
    # clipped to the first record's day.
    assert period["bucket"] == "week"
    days = tokens.json()["days"]
    assert datetime.fromisoformat(days[0]["since"]) == datetime(2024, 3, 9, tzinfo=UTC)
    assert days[0]["date"] == "2024-03-04"  # that week's Monday
    assert len(days) > 100
    [(selection, _, bucket)] = app.state.usage.asked
    assert (selection.since, bucket) == (datetime(2024, 3, 9, tzinfo=UTC), "week")
    buckets = app.state.queries.resource_history.await_args.kwargs["buckets"]
    assert buckets[0][0] == datetime(2024, 3, 9, tzinfo=UTC)
    assert all(earlier[1] == later[0] for earlier, later in pairwise(buckets))


async def test_all_without_any_record_is_today(app):
    response = await _get(app, "/v1/agent/usage/tokens", range="all")
    period = response.json()["period"]
    assert period["first_record_at"] is None
    assert len(response.json()["days"]) == 1


@pytest.mark.parametrize("path", ["tokens"])
async def test_no_period_reads_the_last_seven_utc_days(app, path):
    period = (await _get(app, f"/v1/agent/usage/{path}")).json()["period"]
    assert period["preset"] == "7d"
    span = datetime.fromisoformat(period["until"]) - datetime.fromisoformat(period["since"])
    assert timedelta(days=6) <= span < timedelta(days=7)
    app.state.queries.first_record_at.assert_not_awaited()


@pytest.mark.parametrize("path", ["tokens"])
async def test_an_unknown_range_is_refused(app, path):
    assert (await _get(app, f"/v1/agent/usage/{path}", range="90d")).status_code == 422

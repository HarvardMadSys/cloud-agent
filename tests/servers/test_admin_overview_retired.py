"""What the Overview page of the release before reads, which may be open during an update.

Step Z1 of the admin redesign deletes this file, with ``/top-users``.
"""

from __future__ import annotations

from datetime import datetime, timedelta
from types import SimpleNamespace

import pytest
from fastapi import FastAPI
from httpx import ASGITransport, AsyncClient
from tests.support.services import use_services
from tests.support.usage import FakeUsageSums, reported_run

from cloud_agent.api import admin_overview
from cloud_agent.ports.admin_queries import UsageQueryUnavailable, UsageSelection
from cloud_agent.usage.admin_usage import ranked_breakdown

ADMIN = {"Authorization": "Bearer test-overview-admin"}


@pytest.fixture
async def overview_api(monkeypatch):
    monkeypatch.setenv("ADMIN_TOKEN", "test-overview-admin")
    app = FastAPI()
    use_services(
        app,
        storage=SimpleNamespace(admin_usage=FakeUsageSums()),
    )
    app.include_router(admin_overview.router)
    async with AsyncClient(transport=ASGITransport(app=app), base_url="http://test") as client:
        yield client, app


@pytest.mark.asyncio
async def test_only_an_admin_reads_the_top_users(overview_api) -> None:
    client, app = overview_api
    response = await client.get("/admin/agent/overview/top-users")
    assert response.status_code in {401, 403}
    assert app.state.services.storage.admin_usage.asked == []


@pytest.mark.asyncio
async def test_the_top_users_are_the_first_five_and_the_rest_are_one_row(overview_api) -> None:
    client, app = overview_api
    usage = app.state.services.storage.admin_usage
    runs = {f"acct-{index}": reported_run(tokens_in=10 + index, tokens_out=1) for index in range(7)}
    usage.groups = {"user_id": runs}

    response = await client.get("/admin/agent/overview/top-users", headers=ADMIN)

    assert response.status_code == 200
    assert response.headers["cache-control"] == "no-store"
    body = response.json()
    assert body["by_user"] == ranked_breakdown(runs, top=5).model_dump(mode="json")
    assert [group["key"] for group in body["by_user"]["groups"]] == [
        "acct-6",
        "acct-5",
        "acct-4",
        "acct-3",
        "acct-2",
    ]
    assert body["by_user"]["group_count"] == 7
    assert body["by_user"]["other"]["usage"]["run_count"] == 2
    assert body["summary"]["run_count"] == 7


@pytest.mark.asyncio
async def test_top_users_count_the_last_seven_days_up_to_each_read(overview_api) -> None:
    """Every owner's turns; the window ends at the read and comes back with the answer."""
    client, app = overview_api
    usage = app.state.services.storage.admin_usage

    first = (await client.get("/admin/agent/overview/top-users", headers=ADMIN)).json()
    second = (await client.get("/admin/agent/overview/top-users", headers=ADMIN)).json()

    selections = [selection for selection, _, _ in usage.asked]
    for selection, body in zip(selections, (first, second), strict=True):
        until = datetime.fromisoformat(body["until"])
        assert selection == UsageSelection(since=until - timedelta(days=7), until=until)
        assert datetime.fromisoformat(body["since"]) == selection.since
        assert body["until"] == body["generated_at"]
    # A second read, Retry included, counts up to its own moment.
    assert selections[1].until > selections[0].until
    assert first["summary"]["run_count"] == 0
    assert first["by_user"] == {"group_count": 0, "groups": [], "other": None}


@pytest.mark.asyncio
async def test_top_users_that_cannot_be_summed_return_no_partial_sum(overview_api) -> None:
    client, app = overview_api
    app.state.services.storage.admin_usage.error = UsageQueryUnavailable()

    response = await client.get("/admin/agent/overview/top-users", headers=ADMIN)

    assert response.status_code == 503
    assert response.json()["detail"]["error"]["type"] == "usage_temporarily_unavailable"
    assert "summary" not in response.json()

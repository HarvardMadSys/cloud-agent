"""The admin Overview routes: what they ask the store and the trail for, and what they answer."""

from __future__ import annotations

from datetime import UTC, datetime, timedelta
from types import SimpleNamespace
from typing import Any

import pytest
from fastapi import FastAPI
from httpx import ASGITransport, AsyncClient
from tests.support.services import use_services
from tests.support.usage import FakeUsageSums, reported_run

from cloud_agent.api import admin_overview
from cloud_agent.domain.audit import ACTIONS, PEOPLE, SENSITIVE_ACTIONS, actions_in
from cloud_agent.ports.admin_queries import UsageQueryUnavailable, UsageSelection
from cloud_agent.usage.admin_usage import ranked_breakdown

ADMIN = {"Authorization": "Bearer test-overview-admin"}
SUBMITTED = datetime(2026, 12, 11, 9, 30, tzinfo=UTC)


def _row(row_id: int, action: str, **over: Any) -> dict[str, Any]:
    return {
        "id": row_id,
        "action": action,
        "actor_id": "admin:u-1",
        "actor_type": "admin",
        "actor_label": "Ada",
        "actor_deleted": False,
        "admin_ip": "203.0.113.9",
        "target_user_id": "acct-7",
        "subject_label": "probe@example.com",
        "subject_deleted": False,
        "target_type": "account",
        "target_id": "acct-7",
        "target_label": None,
        "details": None,
        "success": True,
        "outcome": "applied",
        "reason": "probe campaign",
        "correlation_id": None,
        "result": None,
        "result_at": None,
        "created_at": datetime(2026, 12, 20, 12, 0, tzinfo=UTC),
        **over,
    }


class FakeOverview:
    """Canned counts, remembering the window it was asked about."""

    def __init__(self) -> None:
        self.windows: list[tuple[datetime, datetime]] = []

    async def pending_applications(self) -> tuple[int, datetime | None]:
        return 3, SUBMITTED

    async def failed_turns(self, *, since: datetime, until: datetime) -> int:
        self.windows.append((since, until))
        return 7


class FakeTrail:
    """Canned rows, newest first, remembering how it was asked."""

    def __init__(self) -> None:
        self.rows: list[dict[str, Any]] = []
        self.calls: list[dict[str, Any]] = []

    async def list_admin_actions(self, **kwargs: Any) -> list[dict[str, Any]]:
        self.calls.append(kwargs)
        return self.rows[: kwargs["limit"]]


@pytest.fixture
async def overview_api(monkeypatch):
    monkeypatch.setenv("ADMIN_TOKEN", "test-overview-admin")
    overview = FakeOverview()
    trail = FakeTrail()
    app = FastAPI()
    use_services(
        app,
        storage=SimpleNamespace(
            admin_overview=overview, audit_log=trail, admin_usage=FakeUsageSums()
        ),
    )
    app.include_router(admin_overview.router)
    async with AsyncClient(transport=ASGITransport(app=app), base_url="http://test") as client:
        yield client, overview, trail, app


@pytest.mark.asyncio
async def test_only_an_admin_reads_the_overview(overview_api) -> None:
    client, overview, trail, _ = overview_api
    response = await client.get("/admin/agent/overview")
    assert response.status_code in {401, 403}
    assert overview.windows == []
    assert trail.calls == []


@pytest.mark.asyncio
async def test_the_overview_counts_and_lists_what_an_administrator_acts_on(overview_api) -> None:
    client, overview, trail, _ = overview_api
    trail.rows = [_row(9, "agent.local_account.suspend"), _row(8, "agent.settings.update")]

    response = await client.get("/admin/agent/overview", headers=ADMIN)

    assert response.status_code == 200
    assert response.headers["cache-control"] == "no-store"
    body = response.json()
    assert body["pending_applications"] == {
        "count": 3,
        "oldest_submitted_at": "2026-12-11T09:30:00Z",
    }
    assert body["failed_turns"]["count"] == 7
    # The last 24 hours, ending when the answer was made.
    ((since, until),) = overview.windows
    assert until - since == timedelta(hours=24)
    assert body["failed_turns"]["since"] == since.isoformat().replace("+00:00", "Z")
    assert body["failed_turns"]["until"] == body["generated_at"]
    # Read as the Audit log reads a row.
    first = body["sensitive_events"][0]
    assert [event["id"] for event in body["sensitive_events"]] == [9, 8]
    assert first["category"] == "accounts"
    assert first["actor_account_id"] == "u-1"
    assert first["subject_label"] == "probe@example.com"
    assert first["reason"] == "probe campaign"


@pytest.mark.asyncio
async def test_sensitive_actions_are_the_named_list_by_people(overview_api) -> None:
    """The same people the Audit log shows by default, and only the listed actions."""
    client, _, trail, _ = overview_api

    await client.get("/admin/agent/overview", headers=ADMIN)

    (call,) = trail.calls
    # Nothing else narrows it: no user, target or page.
    assert call == {
        "actions": SENSITIVE_ACTIONS,
        "actor_types": PEOPLE,
        "limit": admin_overview.SENSITIVE_EVENTS,
    }


def test_every_sensitive_action_is_one_the_trail_declares() -> None:
    """A misspelled name would match no row and quietly drop out of the card."""
    assert len(set(SENSITIVE_ACTIONS)) == len(SENSITIVE_ACTIONS)
    assert set(SENSITIVE_ACTIONS) <= set(ACTIONS)


def test_sensitive_actions_cover_what_the_list_promises() -> None:
    """Suspensions, deletions, roles, access, every settings change, removal and lease policy."""
    sensitive = set(SENSITIVE_ACTIONS)
    assert set(actions_in("settings")) <= sensitive
    assert set(actions_in("access_control")) <= sensitive
    for name in (
        "agent.local_account.suspend",
        "agent.local_account.revoke",
        "agent.local_account.delete",
        "agent.local_account.erase",
        "agent.local_account.grant_admin",
        "agent.local_account.revoke_admin",
        "agent.runner_host.remove",
        "agent.compute.server.remove",
        "agent.compute.server.force_remove",
        "agent.compute.allocation.policy",
    ):
        assert name in sensitive, name
    # Routine work stays on the Audit log only.
    for name in (
        "agent.local_account.approve",
        "agent.local_account.reject",
        "agent.local_account.annotate",
        "agent.sandbox.stop",
        "agent.database.query",
    ):
        assert name not in sensitive, name


@pytest.mark.asyncio
async def test_without_a_database_the_route_says_so(overview_api) -> None:
    client, _, _, app = overview_api
    use_services(app, storage=None)
    response = await client.get("/admin/agent/overview", headers=ADMIN)
    assert response.status_code == 503


@pytest.mark.asyncio
async def test_only_an_admin_reads_the_top_users(overview_api) -> None:
    client, _, _, app = overview_api
    response = await client.get("/admin/agent/overview/top-users")
    assert response.status_code in {401, 403}
    assert app.state.services.storage.admin_usage.asked == []


@pytest.mark.asyncio
async def test_the_top_users_are_the_first_five_and_the_rest_are_one_row(overview_api) -> None:
    client, _, _, app = overview_api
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
    client, _, _, app = overview_api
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
    client, _, _, app = overview_api
    app.state.services.storage.admin_usage.error = UsageQueryUnavailable()

    response = await client.get("/admin/agent/overview/top-users", headers=ADMIN)

    assert response.status_code == 503
    assert response.json()["detail"]["error"]["type"] == "usage_temporarily_unavailable"
    assert "summary" not in response.json()

"""The admin Overview route: what it asks the store and the trail for, and what it answers.

The two counts' SQL is pinned against Postgres in
``tests/integration/storage/test_admin_overview_store.py``. This file pins the
route's side: the admin gate, the 24-hour window, that the sensitive actions
are read from the trail as the Audit log's people view reads them, and how
the answer reads.
"""

from __future__ import annotations

from datetime import UTC, datetime, timedelta
from types import SimpleNamespace
from typing import Any

import pytest
from fastapi import FastAPI
from httpx import ASGITransport, AsyncClient

from cloud_agent.api import admin_overview
from cloud_agent.domain.audit import ACTIONS, PEOPLE, SENSITIVE_ACTIONS, actions_in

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
    app.state.storage = SimpleNamespace(admin_overview=overview, audit_log=trail)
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
    app.state.storage = None
    response = await client.get("/admin/agent/overview", headers=ADMIN)
    assert response.status_code == 503

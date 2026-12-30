"""The admin Overview route: what it asks the store for, and what it answers."""

from __future__ import annotations

from datetime import UTC, datetime, timedelta
from types import SimpleNamespace
from typing import Any

import pytest
from fastapi import FastAPI
from httpx import ASGITransport, AsyncClient
from tests.support.services import use_services

from cloud_agent.api import admin_overview
from cloud_agent.api.deps import verify_admin_access
from cloud_agent.domain.admin_overview import (
    FailedTurns,
    HostTurns,
    PendingApplications,
    SandboxDeletion,
    UnfinishedDeletions,
    UnfinishedTurns,
)
from cloud_agent.domain.audit import PEOPLE, ROUTINE_ACTIONS, SENSITIVE_ACTIONS, actions_in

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
        "changes": [],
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
    """Canned counts, remembering what it was asked."""

    def __init__(self) -> None:
        self.named: list[int] = []
        self.windows: list[tuple[datetime, datetime]] = []
        self.deletions_asked: list[tuple[datetime, int]] = []
        self.failed = FailedTurns(
            count=7, most_on=HostTurns(host="compute-1", name="maple", count=5)
        )

    async def pending_applications(self, *, named: int) -> PendingApplications:
        self.named.append(named)
        return PendingApplications(count=4, oldest_submitted_at=SUBMITTED, names=["Ada", "Ben"])

    async def unfinished_turns(self) -> UnfinishedTurns:
        return UnfinishedTurns(running=14, waiting=2)

    async def failed_turns(self, *, since: datetime, until: datetime) -> FailedTurns:
        self.windows.append((since, until))
        return self.failed

    async def unfinished_deletions(self, *, before: datetime, named: int) -> UnfinishedDeletions:
        self.deletions_asked.append((before, named))
        return UnfinishedDeletions(count=5, oldest=[SandboxDeletion("asbx_1", SUBMITTED)])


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
    use_services(app, storage=SimpleNamespace(admin_overview=overview, audit_log=trail))
    app.include_router(admin_overview.router)
    async with AsyncClient(transport=ASGITransport(app=app), base_url="http://test") as client:
        yield client, overview, trail, app


@pytest.mark.asyncio
async def test_only_an_admin_reads_the_overview(overview_api) -> None:
    client, overview, _, _ = overview_api
    response = await client.get("/admin/agent/overview")
    assert response.status_code in {401, 403}
    assert overview.windows == []


@pytest.mark.asyncio
async def test_the_overview_counts_what_an_administrator_acts_on(overview_api) -> None:
    client, overview, _, _ = overview_api

    response = await client.get("/admin/agent/overview", headers=ADMIN)

    assert response.status_code == 200
    assert response.headers["cache-control"] == "no-store"
    body = response.json()
    assert overview.named == [3]
    assert body["pending_applications"] == {
        "count": 4,
        "oldest_submitted_at": "2026-12-11T09:30:00Z",
        "names": ["Ada", "Ben"],
    }
    assert body["turns"] == {"running": 14, "waiting": 2}
    # The last 24 hours, ending when the answer was made.
    ((since, until),) = overview.windows
    assert until - since == timedelta(hours=24)
    assert body["failed_turns"] == {
        "count": 7,
        "since": since.isoformat().replace("+00:00", "Z"),
        "until": body["generated_at"],
        "most_on": {"host": "compute-1", "name": "maple", "count": 5},
    }
    # A deletion takes minutes, so it is called out after six hours, as the Audit log does.
    ((before, named),) = overview.deletions_asked
    assert (until - before, named) == (timedelta(hours=6), 3)
    assert body["unfinished_deletions"] == {
        "count": 5,
        "oldest": [{"sandbox_id": "asbx_1", "requested_at": "2026-12-11T09:30:00Z"}],
    }


@pytest.mark.asyncio
async def test_a_named_token_reads_how_many_wait_but_not_who(overview_api) -> None:
    client, _, _, app = overview_api
    app.dependency_overrides[verify_admin_access] = lambda: "token:atok_1"

    body = (await client.get("/admin/agent/overview")).json()

    assert body["pending_applications"]["count"] == 4
    assert body["pending_applications"]["names"] == []


@pytest.mark.asyncio
async def test_failures_that_no_server_had_name_none(overview_api) -> None:
    client, overview, _, _ = overview_api
    overview.failed = FailedTurns(count=1, most_on=None)

    body = (await client.get("/admin/agent/overview", headers=ADMIN)).json()

    assert body["failed_turns"]["count"] == 1
    assert body["failed_turns"]["most_on"] is None


@pytest.mark.asyncio
async def test_without_a_database_the_route_says_so(overview_api) -> None:
    client, _, _, app = overview_api
    use_services(app, storage=None)
    response = await client.get("/admin/agent/overview", headers=ADMIN)
    assert response.status_code == 503


@pytest.mark.asyncio
async def test_sensitive_actions_are_the_named_list_by_people(overview_api) -> None:
    """The same people the Audit log shows by default, and only the listed actions."""
    client, _, trail, _ = overview_api
    trail.rows = [_row(9, "agent.local_account.suspend"), _row(8, "agent.settings.update")]

    body = (await client.get("/admin/agent/overview", headers=ADMIN)).json()

    # Read as the Audit log reads a row.
    first, second = body["sensitive_events"]
    assert (first["id"], second["id"]) == (9, 8)
    assert (first["category"], first["actor_account_id"]) == ("accounts", "u-1")
    assert (first["subject_label"], first["reason"]) == ("probe@example.com", "probe campaign")
    (call,) = trail.calls
    # Nothing else narrows it: no user, target or page.
    assert call == {
        "actions": SENSITIVE_ACTIONS,
        "actor_types": PEOPLE,
        "limit": admin_overview.SENSITIVE_EVENTS,
    }


def test_every_change_is_in_the_list_or_left_out_on_purpose() -> None:
    """A new action must be put into one of the two, and a misspelled one matches no row."""
    listed, left_out = set(SENSITIVE_ACTIONS), set(ROUTINE_ACTIONS)
    assert len(listed) == len(SENSITIVE_ACTIONS)
    assert not listed & left_out
    assert listed | left_out == set(actions_in(kind="change"))


def test_the_list_has_access_settings_and_what_is_rented() -> None:
    """What its line on the page promises, action by action where a whole category is not in it."""
    listed = set(SENSITIVE_ACTIONS)
    assert set(actions_in("settings")) <= listed
    assert set(actions_in("access_control")) <= listed
    for name in (
        "local_account.approve",
        "local_account.reject",
        "local_account.import",
        "local_account.set_running_turns",
        "local_account.delete",
        "local_account.grant_admin",
        "admin_token.create",
        "admin_token.revoke",
        "compute.connection.create",
        "compute.connection.update",
        "compute.connection.remove",
        "compute.server.add",
        "compute.server.force_remove",
        "compute.allocation.extend",
        "compute.allocation.rotate",
        "compute.allocation.policy",
        "compute.autoscaling.retry",
        "runner_host.remove",
        "runner_host.set_active",
        "runner_host.set_slots",
    ):
        assert f"agent.{name}" in listed, name
    for name in ("runner_host.drain", "sandbox.stop"):
        assert f"agent.{name}" in ROUTINE_ACTIONS, name

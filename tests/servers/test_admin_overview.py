"""The admin Overview route: what it asks the store for, and what it answers."""

from __future__ import annotations

from datetime import UTC, datetime, timedelta
from types import SimpleNamespace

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

ADMIN = {"Authorization": "Bearer test-overview-admin"}
SUBMITTED = datetime(2026, 12, 11, 9, 30, tzinfo=UTC)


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


class NoTrail:
    """An audit trail without rows."""

    async def list_admin_actions(self, **_kwargs: object) -> list[dict[str, object]]:
        return []


@pytest.fixture
async def overview_api(monkeypatch):
    monkeypatch.setenv("ADMIN_TOKEN", "test-overview-admin")
    overview = FakeOverview()
    app = FastAPI()
    use_services(app, storage=SimpleNamespace(admin_overview=overview, audit_log=NoTrail()))
    app.include_router(admin_overview.router)
    async with AsyncClient(transport=ASGITransport(app=app), base_url="http://test") as client:
        yield client, overview, app


@pytest.mark.asyncio
async def test_only_an_admin_reads_the_overview(overview_api) -> None:
    client, overview, _ = overview_api
    response = await client.get("/admin/agent/overview")
    assert response.status_code in {401, 403}
    assert overview.windows == []


@pytest.mark.asyncio
async def test_the_overview_counts_what_an_administrator_acts_on(overview_api) -> None:
    client, overview, _ = overview_api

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
    client, _, app = overview_api
    app.dependency_overrides[verify_admin_access] = lambda: "token:atok_1"

    body = (await client.get("/admin/agent/overview")).json()

    assert body["pending_applications"]["count"] == 4
    assert body["pending_applications"]["names"] == []


@pytest.mark.asyncio
async def test_failures_that_no_server_had_name_none(overview_api) -> None:
    client, overview, _ = overview_api
    overview.failed = FailedTurns(count=1, most_on=None)

    body = (await client.get("/admin/agent/overview", headers=ADMIN)).json()

    assert body["failed_turns"]["count"] == 1
    assert body["failed_turns"]["most_on"] is None


@pytest.mark.asyncio
async def test_without_a_database_the_route_says_so(overview_api) -> None:
    client, _, app = overview_api
    use_services(app, storage=None)
    response = await client.get("/admin/agent/overview", headers=ADMIN)
    assert response.status_code == 503

"""The admin Overview routes: what they ask the store and the trail for, and what they answer.

The two counts' SQL is pinned against Postgres in
``tests/integration/storage/test_admin_overview_store.py``. This file pins the
routes' side: the admin gate, the 24-hour window, that the sensitive actions
are read from the trail as the Audit log's people view reads them, that the
top token users are the Usage page's for a week too large for one Usage read,
and how the answers read.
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
from cloud_agent.domain.execution import TERMINAL_STATES
from cloud_agent.ports.admin_queries import UsageQueryTooLarge, UsageQueryUnavailable
from cloud_agent.usage.admin_usage import (
    MAX_USAGE_RUNS,
    aggregate_prepared,
    breakdown,
    prepare_jobs,
)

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


class FakeUsage:
    """Every owner's runs, handed out in batches of ``max_runs`` as the keyset read does.

    The single Usage read refuses a selection over its run budget; asked for
    one, this fake always refuses, so a route that used it could not answer.
    """

    def __init__(self) -> None:
        self.jobs: list[dict[str, Any]] = []
        self.calls: list[dict[str, Any]] = []
        self.batches = 0
        self.error: Exception | None = None

    async def selection(self, **_: Any) -> Any:
        raise UsageQueryTooLarge

    async def batched_selection(self, *, max_runs: int, **kwargs: Any):
        self.calls.append({"max_runs": max_runs, **kwargs})
        if self.error is not None:
            raise self.error
        for offset in range(0, len(self.jobs), max_runs):
            batch = self.jobs[offset : offset + max_runs]
            self.batches += 1
            yield (
                [{key: value for key, value in job.items() if key != "usage"} for job in batch],
                [row for job in batch for row in job["usage"]],
            )


def _turn(index: int, user_id: str, tokens: int) -> dict[str, Any]:
    """One finished Claude Code turn whose agent reported ``tokens`` input and 1 output."""
    job_id = f"ajob_{index:06d}"
    return {
        "id": job_id,
        "user_id": user_id,
        "thread_id": f"athr_{index % 3}",
        "model": "claude",
        "runtime": "claude-code",
        "repo": None,
        "state": "succeeded",
        "created_at": datetime(2026, 12, 20, tzinfo=UTC) + timedelta(seconds=index),
        "usage": [
            {
                "job_id": job_id,
                "attempt_id": index,
                "attempt_no": 1,
                "saw_usage": True,
                "input_tokens": tokens,
                "output_tokens": 1,
                "cache_read_tokens": 0,
                "cache_write_tokens": 0,
                "reasoning_tokens": None,
            }
        ],
    }


@pytest.fixture
async def overview_api(monkeypatch):
    monkeypatch.setenv("ADMIN_TOKEN", "test-overview-admin")
    overview = FakeOverview()
    trail = FakeTrail()
    app = FastAPI()
    app.state.storage = SimpleNamespace(
        admin_overview=overview, audit_log=trail, admin_usage=FakeUsage()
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
    app.state.storage = None
    response = await client.get("/admin/agent/overview", headers=ADMIN)
    assert response.status_code == 503


@pytest.mark.asyncio
async def test_only_an_admin_reads_the_top_users(overview_api) -> None:
    client, _, _, app = overview_api
    response = await client.get("/admin/agent/overview/top-users")
    assert response.status_code in {401, 403}
    assert app.state.storage.admin_usage.calls == []


@pytest.mark.asyncio
async def test_top_users_sum_a_week_too_large_for_one_usage_read(overview_api) -> None:
    """More turns than ``MAX_USAGE_RUNS`` is summed in batches; the Usage read would refuse it."""
    client, _, _, app = overview_api
    usage = app.state.storage.admin_usage
    # Seven accounts, so five are ranked and two go to the remainder.
    usage.jobs = [
        _turn(index, f"acct-{index % 7}", 10 + index % 7) for index in range(MAX_USAGE_RUNS + 1)
    ]

    response = await client.get("/admin/agent/overview/top-users", headers=ADMIN)

    assert response.status_code == 200
    assert response.headers["cache-control"] == "no-store"
    assert usage.batches == 2
    body = response.json()
    prepared = prepare_jobs(usage.jobs, terminal_states=TERMINAL_STATES)
    assert body["summary"] == aggregate_prepared(prepared).model_dump(mode="json")
    # The first five of the Usage page's ``by_user`` breakdown, and the rest as one row.
    expected = breakdown(prepared, dimension="user_id", top=admin_overview.TOP_USERS)
    assert body["by_user"] == expected.model_dump(mode="json")
    assert [group["key"] for group in body["by_user"]["groups"]] == [
        "acct-6",
        "acct-5",
        "acct-4",
        "acct-3",
        "acct-2",
    ]
    assert body["by_user"]["group_count"] == 7
    assert body["summary"]["run_count"] == MAX_USAGE_RUNS + 1


@pytest.mark.asyncio
async def test_top_users_count_the_last_seven_days_up_to_each_read(overview_api) -> None:
    """Every owner's turns; the window ends at the read and comes back with the answer."""
    client, _, _, app = overview_api
    usage = app.state.storage.admin_usage

    first = (await client.get("/admin/agent/overview/top-users", headers=ADMIN)).json()
    second = (await client.get("/admin/agent/overview/top-users", headers=ADMIN)).json()

    assert [call["user_id"] for call in usage.calls] == [None, None]
    assert [call["thread_ids"] for call in usage.calls] == [None, None]
    for call, body in zip(usage.calls, (first, second), strict=True):
        assert call["until"] - call["since"] == timedelta(days=7)
        assert body["since"] == call["since"].isoformat().replace("+00:00", "Z")
        assert body["until"] == call["until"].isoformat().replace("+00:00", "Z")
        assert body["until"] == body["generated_at"]
    # A second read, Retry included, counts up to its own moment.
    assert usage.calls[1]["until"] > usage.calls[0]["until"]
    assert first["summary"]["run_count"] == 0
    assert first["by_user"] == {"group_count": 0, "groups": [], "other": None}


@pytest.mark.asyncio
@pytest.mark.parametrize(
    ("error", "status", "error_type"),
    [
        (UsageQueryUnavailable(), 503, "usage_temporarily_unavailable"),
        (UsageQueryTooLarge(), 422, "usage_query_too_large"),
    ],
)
async def test_top_users_that_cannot_be_summed_return_no_partial_sum(
    overview_api, error: Exception, status: int, error_type: str
) -> None:
    client, _, _, app = overview_api
    app.state.storage.admin_usage.error = error

    response = await client.get("/admin/agent/overview/top-users", headers=ADMIN)

    assert response.status_code == status
    assert response.json()["detail"]["error"]["type"] == error_type
    assert "summary" not in response.json()

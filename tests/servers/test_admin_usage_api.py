"""Admin usage aggregation: authorization, bounds and content-free responses."""

from __future__ import annotations

import asyncio
import threading
from datetime import UTC, date, datetime, timedelta
from types import SimpleNamespace
from unittest.mock import AsyncMock

import pytest
from fastapi import FastAPI  # noqa: TC002 — used in a runtime annotation.
from httpx import ASGITransport, AsyncClient
from tests.support.owners import use_session_secret

from cloud_agent.api import admin_usage
from cloud_agent.api.deps import get_storage
from cloud_agent.app import create_app
from cloud_agent.ports.admin_queries import (
    UsageQueryTooLarge,
    UsageQueryUnavailable,
)
from cloud_agent.usage.admin_usage import MAX_USAGE_RESPONSE_BYTES, MAX_USAGE_RUNS

ADMIN = {"Authorization": "Bearer admin-usage-test"}
PATH = "/admin/agent/usage"
PERSONAL = "private prompt"
START = datetime(2026, 9, 9, 10, tzinfo=UTC)


def row(
    *,
    job_id: str = "ajob_one",
    user_id: str = "owner-one",
    model: str = "model-a",
    state: str = "succeeded",
    created_at: datetime = START,
    usage: list[dict] | None = None,
) -> dict:
    """One projected job row, including fields the response must never echo."""
    return {
        "id": job_id,
        "user_id": user_id,
        "model": model,
        "runtime": "claude-code",
        "repo": "example/repository",
        "state": state,
        "created_at": created_at,
        "task_prompt": PERSONAL,
        "metadata": {"token": "private credential"},
    }


def usage_for(job_id: str, *, output: int = 10) -> dict:
    """One attempt's agent-reported usage, as the bounded read returns it."""
    return {
        "job_id": job_id,
        "attempt_id": 101,
        "attempt_no": 1,
        "saw_usage": True,
        "input_tokens": 20,
        "output_tokens": output,
        "cache_read_tokens": 80,
        "cache_write_tokens": 0,
    }


@pytest.fixture
def queries():
    """A stub query layer that records exactly what the route asked for."""
    stub = SimpleNamespace(
        # One call, one read view: the cohort and its usage rows come back
        # together so the route cannot count a run and sum another's usage.
        selection=AsyncMock(return_value=([row()], [usage_for("ajob_one")])),
        # No ranked owner is a local account, and the relay recorded nothing.
        account_states=AsyncMock(return_value={}),
        provided_cost=AsyncMock(return_value=[]),
    )
    return stub


@pytest.fixture(scope="module")
def full_app():
    """The real app, built once: preparing every route of a fresh app costs each test."""
    with pytest.MonkeyPatch.context() as patch:
        patch.setenv("ADMIN_TOKEN", "admin-usage-test")
        use_session_secret(patch)
        yield create_app()


@pytest.fixture
def setup(monkeypatch, queries, full_app):
    monkeypatch.setenv("ADMIN_TOKEN", "admin-usage-test")
    use_session_secret(monkeypatch)
    full_app.dependency_overrides[admin_usage.get_admin_usage_queries] = lambda: queries
    full_app.dependency_overrides[get_storage] = lambda: None
    yield full_app, queries
    full_app.dependency_overrides.clear()


async def get(app: FastAPI, path: str = PATH, headers: dict | None = None):
    async with AsyncClient(transport=ASGITransport(app=app), base_url="http://test") as client:
        return await client.get(path, headers=ADMIN if headers is None else headers)


async def test_an_administrator_reads_totals_days_and_both_breakdowns(setup):
    app, _ = setup
    response = await get(app, f"{PATH}?since=2026-09-09T00:00:00Z&until=2026-09-11T00:00:00Z")
    assert response.status_code == 200
    body = response.json()
    assert body["schema_version"] == 2
    assert body["source"] == "runtime_reported"
    assert body["finalized"] is False
    assert body["selection"]["time_basis"] == "job_created_at"
    assert body["selection"]["day_timezone"] == "UTC"
    assert body["selection"]["model_basis"] == "job_configured_model"
    assert body["summary"]["run_count"] == 1
    assert body["summary"]["totals"]["tokens_in"] == 100
    assert body["summary"]["totals"]["tokens_out"] == 10
    # The owner's provider bills the turn; nothing here knows the cost.
    assert body["summary"]["totals"]["spent_usd"] is None
    assert body["summary"]["totals"]["calls"] is None
    assert body["summary"]["runs_with_snapshot"] == 1
    assert [day["date"] for day in body["days"]] == ["2026-09-09", "2026-09-10"]
    assert body["by_user"]["groups"][0]["key"] == "owner-one"
    assert body["by_model"]["groups"][0]["key"] == "model-a"
    assert response.headers["cache-control"] == "no-store"
    # The rows carry a prompt and a credential; no content or identity canary leaves.
    assert PERSONAL not in response.text
    assert "private credential" not in response.text
    for private in ("agr_actual", "gw_one", "usage_id", "binding"):
        assert private not in response.text


async def test_defaults_are_the_last_seven_days_and_filters_pass_through(setup):
    app, queries = setup
    await get(app, f"{PATH}?user_id=owner-two&model=model-b&runtime=codex&repo=org/repo")
    kwargs = queries.selection.await_args.kwargs
    assert kwargs["user_id"] == "owner-two"
    assert kwargs["model"] == "model-b"
    assert kwargs["runtime"] == "codex"
    assert kwargs["repo"] == "org/repo"
    assert kwargs["max_runs"] == MAX_USAGE_RUNS
    assert kwargs["until"] - kwargs["since"] == timedelta(days=7)
    assert kwargs["since"].tzinfo is not None


@pytest.mark.parametrize(
    "query",
    [
        "since=2026-09-11T00:00:00Z&until=2026-09-09T00:00:00Z",
        "since=2026-01-01T00:00:00Z&until=2026-09-09T00:00:00Z",
        # Past the calendar's edges in UTC: no default week before the year
        # 1, no UTC instant for a boundary whose offset crosses it.
        "until=0001-01-03T00:00:00Z",
        "since=9999-12-31T00:00:00Z&until=9999-12-31T23:00:00-05:00",
        "user_id=",
    ],
)
async def test_an_unusable_filter_is_rejected_before_any_query(setup, query):
    app, queries = setup
    response = await get(app, f"{PATH}?{query}")
    assert response.status_code == 422
    queries.selection.assert_not_awaited()


async def test_a_window_ending_on_the_calendars_last_day_is_read(setup):
    app, queries = setup
    queries.selection.return_value = ([], [])
    response = await get(app, f"{PATH}?since=9999-12-30T00:00:00Z&until=9999-12-31T23:59:59Z")
    assert response.status_code == 200
    assert [day["date"] for day in response.json()["days"]] == ["9999-12-30", "9999-12-31"]


async def test_a_naive_or_unknown_bound_is_rejected_before_any_query(setup):
    app, queries = setup
    for query in (
        "since=2026-09-09T00:00:00",
        "until=2026-09-11T00:00:00",
        "since=yesterday",
        "host=runner-one",
        "group_by=model",
    ):
        response = await get(app, f"{PATH}?{query}")
        assert response.status_code == 422, query
    queries.selection.assert_not_awaited()


async def test_too_many_runs_refuses_the_whole_selection_without_totals(setup):
    app, queries = setup
    # The store refuses from inside its own read view, before it projects a
    # single snapshot, so the route can only answer with that refusal.
    queries.selection.side_effect = UsageQueryTooLarge
    response = await get(app, PATH)
    assert response.status_code == 422
    detail = response.json()["detail"]["error"]
    assert detail["type"] == "usage_query_too_large"
    assert detail["code"] == 422
    assert "totals" not in response.json()
    assert MAX_USAGE_RUNS == 10_000


async def test_a_response_over_its_byte_budget_is_refused_whole(setup, monkeypatch):
    """The bound is checked on the bytes that would actually leave.

    Wide counters are protocol-legal, cheap to store and bounded by nothing in
    the row or snapshot budgets, so the guard has to look at the serialized
    response. The bound is lowered here because reaching 1 MiB needs counters
    no real gateway report carries; the message that would be returned is the
    same one a real oversized selection gets.
    """
    app, _ = setup
    monkeypatch.setattr(admin_usage, "MAX_USAGE_RESPONSE_BYTES", 2_000)
    response = await get(app, PATH)
    assert response.status_code == 422
    assert response.json()["detail"]["error"]["type"] == "usage_query_too_large"
    assert "totals" not in response.json()
    assert MAX_USAGE_RESPONSE_BYTES == 1024 * 1024


async def test_the_reduction_runs_without_holding_the_event_loop(setup, monkeypatch):
    """Host heartbeats, claims and streams share this loop with a wide selection."""
    app, _ = setup
    reducing, served = threading.Event(), threading.Event()
    answered: list[bool] = []
    original = admin_usage.prepare_jobs

    def prepare_jobs(*args, **kwargs):
        reducing.set()
        # Only the event loop can answer; reducing on it would wait in vain.
        answered.append(served.wait(timeout=5))
        return original(*args, **kwargs)

    async def serve() -> None:
        while not reducing.is_set():
            await asyncio.sleep(0.001)
        served.set()

    monkeypatch.setattr(admin_usage, "prepare_jobs", prepare_jobs)
    server = asyncio.create_task(serve())
    response = await get(app, PATH)
    await asyncio.wait_for(server, timeout=5)
    assert answered == [True]
    assert response.status_code == 200
    assert response.json()["summary"]["totals"]["tokens_out"] == 10


async def test_an_unreadable_selection_returns_503_not_a_partial_total(setup):
    app, queries = setup
    queries.selection.side_effect = UsageQueryUnavailable
    response = await get(app, PATH)
    assert response.status_code == 503
    assert response.json()["detail"]["error"]["type"] == "usage_temporarily_unavailable"


@pytest.mark.parametrize("headers", [{}, {"Authorization": "Bearer not-an-admin"}])
async def test_a_non_administrator_is_refused_without_running_the_query(setup, headers):
    app, queries = setup
    response = await get(app, PATH, headers=headers)
    assert response.status_code in (401, 403)
    queries.selection.assert_not_awaited()
    queries.account_states.assert_not_awaited()
    queries.provided_cost.assert_not_awaited()


async def test_jobs_are_paired_with_their_own_usage_rows(setup):
    """A job's usage must never be attributed to a neighbouring run."""
    app, queries = setup
    queries.selection.return_value = (
        [
            row(job_id="ajob_one", user_id="owner-one", model="model-a"),
            row(job_id="ajob_two", user_id="owner-two", model="model-b"),
        ],
        [
            usage_for("ajob_two", output=2),
            usage_for("ajob_one", output=1),
        ],
    )
    response = await get(app, PATH)
    body = response.json()
    groups = {group["key"]: group for group in body["by_user"]["groups"]}
    assert groups["owner-one"]["usage"]["totals"]["tokens_out"] == 1
    assert groups["owner-two"]["usage"]["totals"]["tokens_out"] == 2
    assert body["summary"]["totals"]["tokens_out"] == 3


async def test_days_cover_the_selection_and_empty_days_stay_visible(setup):
    app, queries = setup
    queries.selection.return_value = (
        [row(created_at=datetime(2026, 9, 8, 12, tzinfo=UTC))],
        [usage_for("ajob_one")],
    )
    response = await get(app, f"{PATH}?since=2026-09-08T06:00:00Z&until=2026-09-10T06:00:00Z")
    body = response.json()
    assert [day["date"] for day in body["days"]] == ["2026-09-08", "2026-09-09", "2026-09-10"]
    assert body["days"][0]["since"] == "2026-09-08T06:00:00Z"
    assert body["days"][-1]["until"] == "2026-09-10T06:00:00Z"
    assert [day["usage"]["run_count"] for day in body["days"]] == [1, 0, 0]
    assert body["days"][1]["usage"]["totals"] is None


async def test_unstarted_terminal_runs_count_as_unavailable_not_as_zero(setup):
    app, queries = setup
    queries.selection.return_value = ([row(state="cancelled")], [])
    response = await get(app, PATH)
    body = response.json()
    assert body["summary"]["run_count"] == 1
    assert body["summary"]["runs_with_snapshot"] == 0
    assert body["summary"]["status_counts"]["unavailable"] == 1
    assert body["summary"]["totals"] is None


async def test_each_ranked_account_carries_the_states_people_shows(setup):
    """A suspended or withdrawn account is marked where it ranks; a non-account is absent."""
    app, queries = setup
    queries.selection.return_value = (
        [
            row(job_id="ajob_one", user_id="owner-one"),
            row(job_id="ajob_two", user_id="owner-two"),
            row(job_id="ajob_three", user_id="service-principal"),
        ],
        [usage_for("ajob_one"), usage_for("ajob_two"), usage_for("ajob_three")],
    )
    queries.account_states.return_value = {
        "owner-one": ("suspended", "revoked"),
        "owner-two": ("active", "revoked"),
    }
    response = await get(app, PATH)
    assert response.status_code == 200
    assert sorted(queries.account_states.await_args.args[0]) == [
        "owner-one",
        "owner-two",
        "service-principal",
    ]
    assert response.json()["accounts"] == {
        "owner-one": {"status": "suspended", "admission": "revoked"},
        "owner-two": {"status": "active", "admission": "revoked"},
    }


async def test_provided_models_cost_is_the_relays_record_over_the_windows_utc_days(setup):
    app, queries = setup
    queries.selection.return_value = (
        [
            row(job_id="ajob_one", user_id="owner-one", model="model-a"),
            row(job_id="ajob_two", user_id="owner-two", model="model-b"),
        ],
        [usage_for("ajob_one"), usage_for("ajob_two")],
    )
    queries.provided_cost.return_value = [
        {
            "level": "total",
            "user_id": None,
            "model": None,
            "cost_microusd": 1_250_000,
            "requests": 12,
            "estimated_requests": 1,
        },
        {
            "level": "user",
            "user_id": "owner-one",
            "model": None,
            "cost_microusd": 1_000_000,
            "requests": 9,
            "estimated_requests": 1,
        },
        {
            "level": "model",
            "user_id": None,
            "model": "model-a",
            "cost_microusd": 1_250_000,
            "requests": 12,
            "estimated_requests": 1,
        },
    ]
    response = await get(
        app, f"{PATH}?since=2026-09-08T06:00:00Z&until=2026-09-10T06:00:00Z&user_id=owner-one"
    )
    assert response.status_code == 200
    # The first read is the window's; the second, the days before it.
    kwargs = queries.provided_cost.await_args_list[0].kwargs
    # Whole UTC days: the relay records a day, not an instant.
    assert (kwargs["first_day"], kwargs["last_day"]) == (date(2026, 9, 8), date(2026, 9, 10))
    assert (kwargs["user_id"], kwargs["model"]) == ("owner-one", None)
    assert sorted(kwargs["user_ids"]) == ["owner-one", "owner-two"]
    assert sorted(kwargs["models"]) == ["model-a", "model-b"]
    assert response.json()["provided_cost"] == {
        "first_day": "2026-09-08",
        "last_day": "2026-09-10",
        "cost_microusd": 1_250_000,
        "requests": 12,
        "estimated_requests": 1,
        "by_user": {"owner-one": 1_000_000},
        "by_model": {"model-a": 1_250_000},
        # The stub answers the days before with the same rows.
        "previous": {
            "first_day": "2026-09-05",
            "last_day": "2026-09-07",
            "cost_microusd": 1_250_000,
            "requests": 12,
        },
    }


async def test_a_window_ending_at_midnight_does_not_reach_the_next_day(setup):
    app, queries = setup
    await get(app, f"{PATH}?since=2026-09-03T00:00:00Z&until=2026-09-10T00:00:00Z")
    window, before = (call.kwargs for call in queries.provided_cost.await_args_list)
    assert (window["first_day"], window["last_day"]) == (date(2026, 9, 3), date(2026, 9, 9))
    # The days before are the previous window's own days here.
    assert (before["first_day"], before["last_day"]) == (date(2026, 8, 27), date(2026, 9, 2))
    # Nothing recorded is a zero, and still an answer.
    assert (await get(app, PATH)).json()["provided_cost"]["cost_microusd"] == 0


def cost_total(cost_microusd: int, requests: int) -> list[dict]:
    """The relay's record as one total row, the only row a read for no ranked key returns."""
    return [
        {
            "level": "total",
            "user_id": None,
            "model": None,
            "cost_microusd": cost_microusd,
            "requests": requests,
            "estimated_requests": 0,
        }
    ]


async def test_the_cost_is_compared_with_as_many_utc_days_just_before_its_own(setup):
    """The relay cannot split a day, so the comparison's days never include one of the window's.

    The window before a rolling window starts and ends mid-day too, so its UTC
    days would share the day this window starts in.
    """
    app, queries = setup
    queries.provided_cost.side_effect = [cost_total(1_250_000, 12), cost_total(1_000_000, 10)]
    response = await get(
        app, f"{PATH}?since=2026-09-03T15:00:00Z&until=2026-09-10T15:00:00Z&model=model-a"
    )
    assert response.status_code == 200
    window, before = queries.provided_cost.await_args_list
    assert (window.kwargs["first_day"], window.kwargs["last_day"]) == (
        date(2026, 9, 3),
        date(2026, 9, 10),
    )
    # Eight UTC days each, the earlier eight ending the day before Sep 3.
    assert (before.kwargs["first_day"], before.kwargs["last_day"]) == (
        date(2026, 8, 26),
        date(2026, 9, 2),
    )
    assert (before.kwargs["user_id"], before.kwargs["model"]) == (None, "model-a")
    assert (before.kwargs["user_ids"], before.kwargs["models"]) == ([], [])
    cost = response.json()["provided_cost"]
    assert cost["cost_microusd"] == 1_250_000
    assert cost["previous"] == {
        "first_day": "2026-08-26",
        "last_day": "2026-09-02",
        "cost_microusd": 1_000_000,
        "requests": 10,
    }


@pytest.mark.parametrize("narrowed", ["runtime=codex", "repo=org/repo"])
async def test_no_provided_cost_where_the_relay_cannot_narrow_its_record(setup, narrowed):
    """The relay records requests by account and model, never by agent or repository."""
    app, queries = setup
    response = await get(app, f"{PATH}?{narrowed}")
    assert response.status_code == 200
    assert response.json()["provided_cost"] is None
    queries.provided_cost.assert_not_awaited()


async def test_unreadable_account_states_return_503_not_unmarked_rows(setup):
    app, queries = setup
    queries.account_states.side_effect = UsageQueryUnavailable
    response = await get(app, PATH)
    assert response.status_code == 503
    assert response.json()["detail"]["error"]["type"] == "usage_temporarily_unavailable"

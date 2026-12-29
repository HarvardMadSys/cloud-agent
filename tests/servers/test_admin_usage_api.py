"""Admin usage aggregation: authorization, bounds and content-free responses."""

from __future__ import annotations

import asyncio
import threading
from datetime import UTC, date, datetime, timedelta
from unittest.mock import AsyncMock

import pytest
from fastapi import FastAPI  # noqa: TC002 — used in a runtime annotation.
from httpx import ASGITransport, AsyncClient
from tests.support.owners import use_session_secret
from tests.support.run_sums import run_parts
from tests.support.services import use_services
from tests.support.usage import attempt_row

from cloud_agent.api import admin_usage
from cloud_agent.api.deps import get_storage
from cloud_agent.app import create_app
from cloud_agent.ports.admin_queries import (
    UsageQueryTooLarge,
    UsageQueryUnavailable,
)
from cloud_agent.usage import usage_batches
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
    counts = {
        "input_tokens": 20,
        "output_tokens": output,
        "cache_read_tokens": 80,
        "cache_write_tokens": 0,
    }
    return attempt_row(job_id, 101, counts)


class FakeQueries:
    """A query layer that records exactly what the route asked for."""

    def __init__(self) -> None:
        #: The selected jobs and their attempts' usage.
        self.selected: tuple[list[dict], list[dict]] = ([row()], [usage_for("ajob_one")])
        #: Whether the database can sum them, or hands them out as a batch.
        self.summed = True
        self.error: Exception | None = None
        self.asked: list[dict] = []
        # No ranked owner is a local account, and the relay recorded nothing.
        self.account_states = AsyncMock(return_value={})
        self.provided_cost = AsyncMock(return_value=[])

    async def run_sums(self, **kwargs):
        self.asked.append(kwargs)
        if self.error is not None:
            raise self.error
        jobs, rows = self.selected
        whole = [{**job, "usage": [r for r in rows if r["job_id"] == job["id"]]} for job in jobs]
        summed, unsummed = (whole, []) if self.summed else ([], whole)
        for part in run_parts(summed, unsummed, max_runs=kwargs["max_runs"]):
            yield part


@pytest.fixture
def queries():
    return FakeQueries()


@pytest.fixture(scope="module")
def full_app():
    """The real app, built once: preparing every route of a fresh app costs each test."""
    with pytest.MonkeyPatch.context() as patch:
        patch.setenv("ADMIN_TOKEN", "admin-usage-test")
        use_session_secret(patch)
        app = create_app()
        use_services(app)
        yield app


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
    assert body["summary"]["run_count"] == 1
    assert body["summary"]["totals"]["tokens_in"] == 100
    assert body["summary"]["totals"]["tokens_out"] == 10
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
    (kwargs,) = queries.asked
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
        # Nor days before the first to compare the window with.
        "since=0001-01-01T00:00:00Z&until=0001-01-03T00:00:00Z",
        "since=9999-12-31T00:00:00Z&until=9999-12-31T23:00:00-05:00",
        "user_id=",
    ],
)
async def test_an_unusable_filter_is_rejected_before_any_query(setup, query):
    app, queries = setup
    response = await get(app, f"{PATH}?{query}")
    assert response.status_code == 422
    assert not queries.asked


async def test_a_window_ending_on_the_calendars_last_day_is_read(setup):
    app, queries = setup
    queries.selected = ([], [])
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
    assert not queries.asked


async def test_a_selection_the_store_refuses_answers_without_totals(setup):
    app, queries = setup
    queries.error = UsageQueryTooLarge()
    response = await get(app, PATH)
    assert response.status_code == 422
    detail = response.json()["detail"]["error"]
    assert detail["type"] == "usage_query_too_large"
    assert detail["code"] == 422
    assert "totals" not in response.json()


async def test_a_response_over_its_byte_budget_is_refused_whole(setup, monkeypatch):
    """The bound is checked on the bytes that would actually leave."""
    app, _ = setup
    monkeypatch.setattr(admin_usage, "MAX_USAGE_RESPONSE_BYTES", 2_000)
    response = await get(app, PATH)
    assert response.status_code == 422
    assert response.json()["detail"]["error"]["type"] == "usage_query_too_large"
    assert "totals" not in response.json()
    assert MAX_USAGE_RESPONSE_BYTES == 1024 * 1024


async def test_the_reduction_runs_without_holding_the_event_loop(setup, monkeypatch):
    """Host heartbeats, claims and streams share this loop with a wide selection."""
    app, queries = setup
    queries.summed = False
    reducing, served = threading.Event(), threading.Event()
    answered: list[bool] = []
    original = usage_batches.prepare_jobs

    def prepare_jobs(*args, **kwargs):
        reducing.set()
        # Only the event loop can answer; reducing on it would wait in vain.
        answered.append(served.wait(timeout=30))
        return original(*args, **kwargs)

    async def serve() -> None:
        while not reducing.is_set():
            await asyncio.sleep(0.001)
        served.set()

    monkeypatch.setattr(usage_batches, "prepare_jobs", prepare_jobs)
    server = asyncio.create_task(serve())
    response = await get(app, PATH)
    await asyncio.wait_for(server, timeout=30)
    assert answered == [True]
    assert response.status_code == 200
    assert response.json()["summary"]["totals"]["tokens_out"] == 10


async def test_an_unreadable_selection_returns_503_not_a_partial_total(setup):
    app, queries = setup
    queries.error = UsageQueryUnavailable()
    response = await get(app, PATH)
    assert response.status_code == 503
    assert response.json()["detail"]["error"]["type"] == "usage_temporarily_unavailable"


@pytest.mark.parametrize("headers", [{}, {"Authorization": "Bearer not-an-admin"}])
async def test_a_non_administrator_is_refused_without_running_the_query(setup, headers):
    app, queries = setup
    response = await get(app, PATH, headers=headers)
    assert response.status_code in (401, 403)
    assert not queries.asked
    queries.account_states.assert_not_awaited()
    queries.provided_cost.assert_not_awaited()


async def test_jobs_are_paired_with_their_own_usage_rows(setup):
    """A job's usage must never be attributed to a neighbouring run."""
    app, queries = setup
    queries.selected = (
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
    queries.selected = (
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
    queries.selected = ([row(state="cancelled")], [])
    response = await get(app, PATH)
    body = response.json()
    assert body["summary"]["run_count"] == 1
    assert body["summary"]["status_counts"]["unavailable"] == 1
    assert body["summary"]["totals"] is None


async def test_each_ranked_account_carries_the_states_people_shows(setup):
    """A suspended or withdrawn account is marked where it ranks; a non-account is absent."""
    app, queries = setup
    queries.selected = (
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
    queries.selected = (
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
            "unpriced_requests": 0,
        },
        {
            "level": "user",
            "user_id": "owner-one",
            "model": None,
            "cost_microusd": 1_000_000,
            "requests": 9,
            "estimated_requests": 1,
            "unpriced_requests": 0,
        },
        {
            "level": "model",
            "user_id": None,
            "model": "model-a",
            "cost_microusd": 1_250_000,
            "requests": 12,
            "estimated_requests": 1,
            "unpriced_requests": 0,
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
        "unpriced_requests": 0,
        "by_user": {"owner-one": 1_000_000},
        "by_model": {"model-a": 1_250_000},
        "by_day": [
            {"date": day, "cost_microusd": 0, "requests": 0, "unpriced_requests": 0}
            for day in ("2026-09-08", "2026-09-09", "2026-09-10")
        ],
        # The stub answers the days before with the same rows.
        "previous": {
            "first_day": "2026-09-05",
            "last_day": "2026-09-07",
            "cost_microusd": 1_250_000,
            "requests": 12,
            "unpriced_requests": 0,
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


def cost_total(cost_microusd: int, requests: int, unpriced: int = 0) -> list[dict]:
    """The relay's record as one total row, the only row a read for no ranked key returns."""
    return [
        {
            "level": "total",
            "user_id": None,
            "model": None,
            "cost_microusd": cost_microusd,
            "requests": requests,
            "estimated_requests": 0,
            "unpriced_requests": unpriced,
        }
    ]


async def test_the_cost_is_compared_with_as_many_utc_days_just_before_its_own(setup):
    """The relay cannot split a day, so the comparison's days never include one of the window's."""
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
        "unpriced_requests": 0,
    }


def cost_day(day: date, cost_microusd: int, requests: int, unpriced: int = 0) -> dict:
    """The relay's record of one day, as a read by day returns it."""
    [row] = cost_total(cost_microusd, requests, unpriced)
    return {**row, "level": "day", "day": day}


async def test_the_cost_of_each_day_is_of_the_whole_utc_day_the_window_touches(setup):
    """From within a day to within another: the first counts in full, the last up to now."""
    app, queries = setup
    queries.provided_cost.side_effect = [
        [
            *cost_total(1_250_000, 14, 4),
            # In the order the database groups them. No request on Sep 9.
            cost_day(date(2026, 9, 11), 250_000, 2, 1),
            cost_day(date(2026, 9, 8), 1_000_000, 9),
            # Requests of a model without a price.
            cost_day(date(2026, 9, 10), 0, 3, 3),
        ],
        cost_total(0, 5, 5),
    ]
    response = await get(app, f"{PATH}?since=2026-09-08T18:00:00Z&until=2026-09-11T06:00:00Z")
    assert response.status_code == 200
    body = response.json()
    cost = body["provided_cost"]
    assert cost["by_day"] == [
        {"date": day, "cost_microusd": cost, "requests": requests, "unpriced_requests": unpriced}
        for day, cost, requests, unpriced in (
            ("2026-09-08", 1_000_000, 9, 0),
            ("2026-09-09", 0, 0, 0),
            ("2026-09-10", 0, 3, 3),
            ("2026-09-11", 250_000, 2, 1),
        )
    ]
    assert (cost["unpriced_requests"], cost["previous"]["unpriced_requests"]) == (4, 5)
    assert sum(day["cost_microusd"] for day in cost["by_day"]) == cost["cost_microusd"]
    # The same days as the turns are counted by.
    assert [day["date"] for day in cost["by_day"]] == [day["date"] for day in body["days"]]
    # One read has every day; the days before are compared as a whole.
    assert [call.kwargs["by_day"] for call in queries.provided_cost.await_args_list] == [
        True,
        False,
    ]


async def test_a_cost_that_no_price_is_known_for_is_left_out_of_the_rankings(setup):
    """As one without a recorded request is. A free model costs nothing, and says so."""
    app, queries = setup
    queries.provided_cost.side_effect = [
        [
            *cost_total(1_000, 9, 4),
            *(
                {**total, "level": level, column: key}
                for level, column, key, [total] in (
                    ("user", "user_id", "owner-one", cost_total(1_000, 6, 1)),
                    ("user", "user_id", "owner-two", cost_total(0, 3, 3)),
                    ("model", "model", "model-a", cost_total(0, 2, 0)),
                    ("model", "model", "model-b", cost_total(0, 4, 4)),
                )
            ),
        ],
        cost_total(0, 0),
    ]
    cost = (await get(app, PATH)).json()["provided_cost"]
    assert cost["by_user"] == {"owner-one": 1_000}
    assert cost["by_model"] == {"model-a": 0}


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

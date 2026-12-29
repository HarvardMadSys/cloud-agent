"""Real admin authorization and bounded, audited observation API responses."""

from __future__ import annotations

from datetime import timedelta
from types import SimpleNamespace
from typing import TYPE_CHECKING, Any
from unittest.mock import AsyncMock

import pytest
from fastapi import FastAPI
from httpx import ASGITransport, AsyncClient
from tests.servers.test_owner_revalidation import _Directory
from tests.support.owners import SESSIONS, use_session_secret
from tests.support.services import use_services
from tests.support.storage import OneFake
from tests.support.trajectories import attempt
from tests.support.usage import END, START

from cloud_agent.accounts.config import LOCAL_SESSION_COOKIE
from cloud_agent.api import admin_runs, usage
from cloud_agent.api._owner_auth import require_agent_owner
from cloud_agent.api.deps import get_owner_directory, get_storage
from cloud_agent.schemas.admin_observability import (
    AdminRunCounts,
    AdminRunList,
)
from cloud_agent_shared.trajectory.records import ATTEMPT
from cloud_agent_shared.trajectory.spans import Span

if TYPE_CHECKING:
    from httpx import Response

    from cloud_agent.domain.trajectory import AttemptTrajectory

ADMIN = {"Authorization": "Bearer admin-observations-test"}
PREFIX = "/admin/agent/runs"
PATHS = [
    ("GET", PREFIX),
    ("GET", PREFIX + "/counts"),
    ("GET", PREFIX + "/ajob_other"),
    ("GET", PREFIX + "/ajob_other/attempts/10/trajectory"),
]


def _admin_run_row() -> dict:
    """One run row in the shape ``AdminRunQueries.list_runs`` returns."""
    return {
        "id": "ajob_other",
        "thread_id": "athr_other",
        "title": "A task title",
        "turn_no": 2,
        "user_id": "other-owner",
        "repo": "example/repository",
        "runtime": "claude-code",
        "model": "example-model",
        "execution_profile": "untrusted-kata-v1",
        "state": "succeeded",
        "created_at": START,
        "updated_at": END,
        "hosts": ["example-runner"],
        "tool_calls": 1,
        # A response model is a second boundary even if a future query grows.
        "task_prompt": "private prompt",
        "detail": "private exception output",
        "metadata": {"token": "private credential"},
    }


@pytest.fixture
def setup(monkeypatch):
    monkeypatch.setenv("ADMIN_TOKEN", "admin-observations-test")
    use_session_secret(monkeypatch)
    run = _admin_run_row()
    events = [
        {
            "job_id": run["id"],
            "attempt_id": attempt,
            "event_type": kind,
            "seq": seq,
            "created_at": END,
            "payload": {
                "usage_id": "same-response",
                "usage": {
                    "input_tokens": 100,
                    "output_tokens": 10,
                    "cache_read_input_tokens": 80,
                    "cache_creation_input_tokens": 20,
                },
            },
        }
        for attempt in (10, 11)
        for seq, kind in enumerate(("thinking", "tool_use", "message"), start=1)
    ]
    queries = SimpleNamespace(
        list_runs=AsyncMock(return_value=AdminRunList(runs=[], since=START, until=END)),
        count_runs=AsyncMock(
            return_value=AdminRunCounts(since=START, until=END, step_hours=6, counts=[])
        ),
        get_run=AsyncMock(return_value=run),
        attempts=AsyncMock(return_value=[]),
        usage_inputs=AsyncMock(
            return_value={"job_ids": [run["id"]], "attempts": [], "events": events}
        ),
    )
    call = Span(
        no=1, kind="tool", name="Bash", state="done", duration_ms=25, facts={"call_id": "t1"}
    )

    async def job_usage_reads(*, job_id: str, user_id: str) -> dict | None:
        # The one-snapshot owner read, scoped the way the real one is: None
        # for a job that is not this caller's. The fixture's run belongs to
        # another owner, so an owner-route read by the admin's own identity
        # is refused here — the admin surface never comes through this read
        # at all, it supplies its own projected inputs.
        if job_id != run["id"] or user_id != run["user_id"]:
            return None
        return {
            "job": run,
            "rollups": [],
            "version": "00000000000000000001.000000",
        }

    store = OneFake(
        SimpleNamespace(
            get_job=AsyncMock(return_value=run),
            record_admin_action=AsyncMock(return_value=1),
            job_usage_reads=AsyncMock(side_effect=job_usage_reads),
            trajectories=SimpleNamespace(attempt=AsyncMock(return_value=attempt(call, id=10))),
        )
    )
    store.local_accounts = SESSIONS
    owners = _Directory(["agent.use", "agent.admin"])
    app = FastAPI()
    use_services(app)
    app.include_router(admin_runs.router)
    app.include_router(usage.router)
    app.dependency_overrides[admin_runs.get_admin_run_queries] = lambda: queries
    app.dependency_overrides[get_storage] = lambda: store
    app.dependency_overrides[get_owner_directory] = lambda: owners
    app.dependency_overrides[require_agent_owner] = lambda: {"user_id": "admin-person"}
    return app, queries, store, owners


@pytest.mark.parametrize(
    ("auth", "method", "path"),
    [
        (auth, *route)
        for auth, route in zip(("missing", "invalid", "revoked", "missing"), PATHS, strict=True)
    ],
)
async def test_every_read_requires_current_admin_permission(setup, method, path, auth):
    app, queries, store, owners = setup
    owners.permissions = ["agent.use"]
    async with AsyncClient(transport=ASGITransport(app=app), base_url="http://test") as client:
        headers = {}
        if auth == "invalid":
            headers = {"Authorization": "Bearer not-an-admin-token"}
        elif auth == "revoked":
            client.cookies.set(
                LOCAL_SESSION_COOKIE,
                SESSIONS.sign_in("admin-person"),
            )
        response = await client.request(method, path, headers=headers)
    assert response.status_code == (403 if auth == "revoked" else 401)
    for function in (*vars(queries).values(), store.trajectories.attempt):
        function.assert_not_awaited()
    store.record_admin_action.assert_not_awaited()


async def test_admin_reads_another_owner_but_owner_routes_are_unchanged(setup):
    app, _queries, store, _ = setup
    async with AsyncClient(transport=ASGITransport(app=app), base_url="http://test") as client:
        admin = await client.get(PREFIX + "/ajob_other", headers=ADMIN)
        owner = await client.get("/v1/agent/jobs/ajob_other/usage")
    assert admin.status_code == 200
    assert admin.headers["cache-control"] == "no-store"
    assert owner.status_code == 404
    body = admin.json()
    assert body["run"]["user_id"] == "other-owner"
    assert body["usage"]["runtime"]["input_tokens"] == 200  # two attempts, not six blocks
    assert body["usage"]["runtime"]["normalized_input_tokens"] == 400
    # The agent's report alone: no Gateway ledger, conversation total or cost.
    assert set(body["usage"]) == {"runtime", "source", "version"}
    assert "capabilities" not in body
    assert "private" not in admin.text
    assert "grant_id" not in admin.text
    assert "binding_id" not in admin.text
    # The owner route reached the snapshot read and was refused in it; the
    # admin read above it must never come through this owner-scoped path.
    store.job_usage_reads.assert_awaited_once_with(job_id="ajob_other", user_id="admin-person")
    store.record_admin_action.assert_not_awaited()


async def test_empty_terminal_turn_has_no_promised_future_usage(setup):
    app, queries, _store, _ = setup
    queries.usage_inputs.return_value = {"job_ids": ["ajob_other"], "attempts": [], "events": []}
    async with AsyncClient(transport=ASGITransport(app=app), base_url="http://test") as client:
        response = await client.get(PREFIX + "/ajob_other", headers=ADMIN)
    assert response.json()["usage"]["runtime"]["input_tokens"] is None
    assert response.json()["session_statistics"] == {
        "model_seconds": None,
        "tool_seconds": None,
        "first_output_seconds": None,
        "output_tokens_per_second": None,
    }


async def test_session_statistics_reuses_safe_usage_inputs_without_additional_reads(setup):
    app, queries, store, owners = setup
    queries.usage_inputs.return_value = {
        "job_ids": ["ajob_other"],
        "attempts": [{"job_id": "ajob_other", "attempt_id": 10, "started_at": START}],
        "events": [
            {
                "job_id": "ajob_other",
                "attempt_id": 10,
                "event_type": kind,
                "seq": seq,
                "created_at": START + timedelta(seconds=seconds),
                "payload": payload,
            }
            for seq, (seconds, kind, payload) in enumerate(
                [
                    (0, "lifecycle", {}),
                    (2, "tool_use", {"id": "hashed-identity"}),
                    (8, "tool_result", {"tool_use_id": "hashed-identity"}),
                    (10, "message", {"usage": {"output_tokens": 80}}),
                ],
                start=1,
            )
        ],
    }
    async with AsyncClient(transport=ASGITransport(app=app), base_url="http://test") as client:
        response = await client.get(PREFIX + "/ajob_other", headers=ADMIN)
    assert response.status_code == 200
    assert response.json()["session_statistics"] == {
        "model_seconds": 4,
        "tool_seconds": 6,
        "first_output_seconds": 2,
        "output_tokens_per_second": 20,
    }
    assert "hashed-identity" not in response.text
    queries.usage_inputs.assert_awaited_once_with("ajob_other")
    store.trajectories.attempt.assert_not_awaited()
    store.get_job.assert_not_awaited()
    store.job_usage_reads.assert_not_awaited()
    store.record_admin_action.assert_not_awaited()
    assert owners.asked == []


async def _read_attempt(app: FastAPI, attempt_id: int = 10, **params: Any) -> Response:
    async with AsyncClient(transport=ASGITransport(app=app), base_url="http://test") as client:
        return await client.get(
            f"{PREFIX}/ajob_other/attempts/{attempt_id}/trajectory", headers=ADMIN, params=params
        )


async def test_an_attempt_nothing_measured_has_no_figures(setup):
    app, _, store, _ = setup
    response = await _read_attempt(app)
    assert response.status_code == 200
    assert response.headers["cache-control"] == "no-store"
    read = response.json()
    assert read["member_window"] is None
    assert read["tool_time_ms"] is None
    [call] = read["spans"]
    assert (call["clock"], call["duration_ms"]) == ("read", 25)
    assert call["facts"] == {"call_id": "t1"}
    store.trajectories.attempt.assert_awaited_once_with(
        job_id="ajob_other", attempt_id=10, kinds=("attempt", "tool", "process"), limit=5_000
    )
    store.get_job.assert_not_awaited()


async def test_the_stages_of_a_startup_are_read_when_they_are_asked_for(setup):
    app, _, store, _ = setup
    startup = Span(no=1, kind="stage", name="startup", facts={"startup_path": "new_group"})
    unknown = Span(no=2, kind="stage", parent=1, state="done", duration_ms=0)
    store.trajectories.attempt.return_value = attempt(startup, unknown, status="superseded")

    read = (await _read_attempt(app, kind="stage")).json()

    assert store.trajectories.attempt.await_args.kwargs["kinds"] == ("attempt", "stage")
    assert [(span["name"], span["parent"], span["state"]) for span in read["spans"]] == [
        ("startup", 0, "lost"),
        (None, 1, "done"),
    ]
    assert read["spans"][0]["facts"] == {"startup_path": "new_group"}
    assert (await _read_attempt(app, kind="screenshot")).status_code == 422


def _member_window(*, state: str, observed_through_ms: int) -> dict[str, Any]:
    """One stored snapshot in the canonical shape the route reduces."""
    return {
        "schema_version": 1,
        "measurement_id": "00000000-0000-4000-8000-000000000001",
        "report_seq": 9,
        "state": state,
        "scope": "member_execution_window",
        "source": "kata-guest-member-window-v1",
        "window": {
            "duration_ms": 130_000,
            "observed_through_ms": observed_through_ms,
            "open_scan_ms": 12,
            "close_scan_ms": 15,
        },
        "cpu": {
            "status": "available",
            "method": "live_and_exit_task_counters",
            "usec": 80_000_000,
            "reason_codes": [],
        },
        "memory": {
            "status": "available",
            "method": "sampled_member_pss",
            "peak_bytes": 1_288_490_189,
            "sample_interval_ms": 1000,
            "valid_samples": 131,
            "expected_samples": 131,
            "max_gap_ms": 1000,
            "reason_codes": [],
        },
        "storage_io": {
            "status": "unavailable",
            "method": "task_io_accounting",
            "read_bytes": None,
            "write_bytes": None,
            "reason_codes": ["filesystem_attribution_unverified"],
        },
    }


def _measured(window: dict[str, Any], **time: Any) -> AttemptTrajectory:
    return attempt(Span(no=ATTEMPT, kind="attempt", facts={"member_window": window}), **time)


@pytest.mark.parametrize(
    ("status", "state"), [("running", "collecting"), ("finished", "interrupted")]
)
async def test_an_attempt_that_ended_reports_its_prefix_as_interrupted_not_final(
    setup, status, state
):
    """The derived state is the reason the reducer exists on this path."""
    app, _, store, _ = setup
    window = _member_window(state="collecting", observed_through_ms=12_000)
    store.trajectories.attempt.return_value = _measured(window, status=status)

    response = await _read_attempt(app)

    assert response.status_code == 200
    shown = response.json()["member_window"]
    assert shown["state"] == state
    assert shown["window"]["observed_through_ms"] == 12_000
    assert shown["window"]["duration_ms"] == 130_000
    assert shown["cpu"]["usec"] == 80_000_000


async def test_an_unreadable_snapshot_does_not_break_the_detail_view(setup):
    """A damaged row must not fail an admin page; it reports no summary."""
    app, _, store, _ = setup
    damaged = _member_window(state="final", observed_through_ms=130_000)
    damaged["cpu"]["usec"] = None
    for unreadable in ({"schema_version": 99}, damaged):
        store.trajectories.attempt.return_value = _measured(unreadable)

        response = await _read_attempt(app)

        assert response.status_code == 200
        assert response.json()["member_window"] is None


async def test_attempt_ids_are_scoped_to_the_requested_job(setup):
    app, _, store, _ = setup
    store.trajectories.attempt.return_value = None
    response = await _read_attempt(app, 11)
    assert response.status_code == 404
    store.record_admin_action.assert_not_awaited()


async def test_list_default_window_and_exact_filters_are_forwarded(setup):
    app, queries, _, _ = setup
    async with AsyncClient(transport=ASGITransport(app=app), base_url="http://test") as client:
        response = await client.get(
            PREFIX, params={"repo": "example/repository", "user_id": "other-owner"}, headers=ADMIN
        )
    assert response.status_code == 200
    args = queries.list_runs.await_args.kwargs
    assert args["until"] - args["since"] == timedelta(days=7)
    assert args["filters"].repo == "example/repository"
    assert args["filters"].user_id == "other-owner"
    assert args["limit"] == 50


@pytest.mark.parametrize(
    "query",
    [
        {"cursor": "not-a-cursor"},
        {"limit": 201},
        {"since": "2026-01-01T00:00:00", "until": "2026-01-02T00:00:00Z"},
        {"since": "2024-01-01T00:00:00Z", "until": "2026-01-01T00:00:00Z"},
        # Past the calendar's edges in UTC: no default week before the year
        # 1, no UTC instant for a boundary whose offset crosses it.
        {"until": "0001-01-03T00:00:00Z"},
        {"since": "9999-12-31T00:00:00Z", "until": "9999-12-31T23:00:00-05:00"},
    ],
)
async def test_invalid_or_unbounded_queries_are_rejected_before_store_reads(setup, query):
    app, queries, _, _ = setup
    async with AsyncClient(transport=ASGITransport(app=app), base_url="http://test") as client:
        response = await client.get(PREFIX, params=query, headers=ADMIN)
    assert response.status_code == 422
    queries.list_runs.assert_not_awaited()


async def test_an_attempt_id_no_column_holds_never_reaches_sql(setup):
    app, _, store, _ = setup
    assert (await _read_attempt(app, 2**63)).status_code == 422
    store.trajectories.attempt.assert_not_awaited()


async def test_the_measured_cpu_quota_and_window_are_shown_as_recorded(setup):
    """The page's denominator is the recorded window and its captured quota."""
    app, _, store, _ = setup
    window = _member_window(state="final", observed_through_ms=130_000)
    window["cpu"]["capacity_cores"] = 2.0
    store.trajectories.attempt.return_value = _measured(window)
    response = await _read_attempt(app)
    assert response.status_code == 200
    shown = response.json()["member_window"]
    assert shown["cpu"]["capacity_cores"] == 2.0
    assert shown["window"]["duration_ms"] == 130_000
    assert "duration_ms" not in shown


async def test_admin_usage_preserves_the_turns_provider_source(setup):
    """Whether the owner's provider bills the turn survives; which connection does not."""
    app, queries, _store, _ = setup
    connection = "mconn_" + "a" * 32
    queries.get_run.return_value["model_connection_id"] = connection
    async with AsyncClient(transport=ASGITransport(app=app), base_url="http://test") as client:
        response = await client.get(PREFIX + "/ajob_other", headers=ADMIN)
    assert response.status_code == 200
    assert response.json()["usage"]["source"] == "personal"
    assert connection not in response.json()["usage"].__repr__()


async def test_counts_take_the_lists_filters_and_leave_out_its_state(setup):
    app, queries, _store, _ = setup
    window = {"since": START.isoformat(), "until": (START + timedelta(days=7)).isoformat()}
    async with AsyncClient(transport=ASGITransport(app=app), base_url="http://test") as client:
        response = await client.get(
            PREFIX + "/counts",
            params={**window, "user_id": "other-owner", "step_hours": 12},
            headers=ADMIN,
        )
        too_many = await client.get(
            PREFIX + "/counts",
            params={**window, "since": (START - timedelta(days=20)).isoformat(), "step_hours": 1},
            headers=ADMIN,
        )
    assert response.status_code == 200, response.text
    assert response.json()["counts"] == []
    args = queries.count_runs.await_args.kwargs
    assert args["filters"].user_id == "other-owner"
    assert args["filters"].state is None
    assert args["step_hours"] == 12
    assert too_many.status_code == 422
    assert "at most 400 steps" in too_many.json()["detail"]
    queries.count_runs.assert_awaited_once()

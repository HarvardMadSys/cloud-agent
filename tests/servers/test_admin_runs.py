"""Real admin authorization and bounded, audited observation API responses."""

from __future__ import annotations

from datetime import timedelta
from types import SimpleNamespace
from unittest.mock import AsyncMock

import pytest
from fastapi import FastAPI
from httpx import ASGITransport, AsyncClient
from tests.servers.test_owner_revalidation import _Directory
from tests.support.owners import SESSIONS, use_session_secret
from tests.support.services import use_services
from tests.support.storage import OneFake
from tests.support.usage import END, START

from cloud_agent.accounts.config import LOCAL_SESSION_COOKIE
from cloud_agent.api import admin_runs, usage
from cloud_agent.api._owner_auth import require_agent_owner
from cloud_agent.api.deps import get_owner_directory, get_storage
from cloud_agent.schemas.admin_observability import (
    AdminRunCounts,
    AdminRunList,
)

ADMIN = {"Authorization": "Bearer admin-observations-test"}
PREFIX = "/admin/agent/runs"
PATHS = [
    ("GET", PREFIX),
    ("GET", PREFIX + "/counts"),
    ("GET", PREFIX + "/ajob_other"),
    ("GET", PREFIX + "/ajob_other/attempts/10/resources"),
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
        resources=AsyncMock(
            return_value={
                "attempt_id": 10,
                "attempt_no": 1,
                "started_at": START,
                "finished_at": END,
                "sampler_version": "shared-member-v1",
                "coverage": 0,
                "tool_calls": [
                    {
                        "call_seq": 1,
                        "tool_use_id": "t1",
                        "tool_name": "Bash",
                        "timing_source": "message",
                        "duration_ms": 25,
                    }
                ],
            }
        ),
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
    for function in vars(queries).values():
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
    queries.resources.assert_not_awaited()
    store.get_job.assert_not_awaited()
    store.job_usage_reads.assert_not_awaited()
    store.record_admin_action.assert_not_awaited()
    assert owners.asked == []


async def test_resource_read_keeps_message_timing_and_unavailable_whole_turn(setup):
    app, queries, store, _ = setup
    async with AsyncClient(transport=ASGITransport(app=app), base_url="http://test") as client:
        response = await client.get(PREFIX + "/ajob_other/attempts/10/resources", headers=ADMIN)
    assert response.status_code == 200
    resource = response.json()["resources"]
    assert resource["coverage"] == 0
    assert resource["cpu_usec"] is None
    assert resource["tool_calls"][0]["timing_source"] == "message"
    assert resource["tool_calls"][0]["duration_ms"] == 25
    queries.resources.assert_awaited_once_with("ajob_other", 10)
    store.get_job.assert_not_awaited()


def _turn_summary_snapshot(*, state: str, observed_through_ms: int) -> dict[str, object]:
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


async def test_a_terminal_attempt_reports_its_prefix_as_interrupted_not_final(setup):
    """The derived state is the reason the reducer exists on this path."""
    app, queries, _, _ = setup
    queries.resources.return_value.update(
        {
            "attempt_terminal": True,
            "turn_summary_received_at": END,
            "turn_summary": _turn_summary_snapshot(state="collecting", observed_through_ms=12_000),
        }
    )

    async with AsyncClient(transport=ASGITransport(app=app), base_url="http://test") as client:
        response = await client.get(PREFIX + "/ajob_other/attempts/10/resources", headers=ADMIN)

    assert response.status_code == 200
    turn = response.json()["resources"]["turn_summary"]
    assert turn["state"] == "interrupted"
    assert turn["window"]["observed_through_ms"] == 12_000
    assert turn["window"]["duration_ms"] == 130_000
    assert turn["cpu"]["usec"] == 80_000_000


async def test_an_unreadable_snapshot_does_not_break_the_detail_view(setup):
    """A damaged row must not fail an admin page; it reports no summary."""
    app, queries, _, _ = setup
    queries.resources.return_value["turn_summary"] = {"schema_version": 99}

    async with AsyncClient(transport=ASGITransport(app=app), base_url="http://test") as client:
        response = await client.get(PREFIX + "/ajob_other/attempts/10/resources", headers=ADMIN)

    assert response.status_code == 200
    assert response.json()["resources"]["turn_summary"] is None


async def test_attempt_ids_are_scoped_to_the_requested_job(setup):
    app, queries, store, _ = setup
    queries.resources.return_value = None
    async with AsyncClient(transport=ASGITransport(app=app), base_url="http://test") as client:
        resources = await client.get(PREFIX + "/ajob_other/attempts/11/resources", headers=ADMIN)
    assert resources.status_code == 404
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


@pytest.mark.parametrize(
    "method,path",
    [
        ("GET", f"/ajob_other/attempts/{2**63}/resources"),
    ],
)
async def test_path_and_query_identity_overflow_never_reaches_sql(setup, method, path):
    app, queries, _, _ = setup
    async with AsyncClient(transport=ASGITransport(app=app), base_url="http://test") as client:
        response = await client.request(method, PREFIX + path, headers=ADMIN)
    assert response.status_code == 422
    for function in vars(queries).values():
        function.assert_not_awaited()


async def test_resource_read_preserves_the_measured_cpu_quota_and_nested_window(setup):
    """The frontend denominator is the recorded window and its captured quota."""
    app, queries, _, _ = setup
    stored = _turn_summary_snapshot(state="final", observed_through_ms=130_000)
    stored["cpu"]["capacity_cores"] = 2.0
    queries.resources.return_value.update({"attempt_terminal": True, "turn_summary": stored})
    async with AsyncClient(transport=ASGITransport(app=app), base_url="http://test") as client:
        response = await client.get(PREFIX + "/ajob_other/attempts/10/resources", headers=ADMIN)
    assert response.status_code == 200
    summary = response.json()["resources"]["turn_summary"]
    assert summary["cpu"]["capacity_cores"] == 2.0
    assert summary["window"]["duration_ms"] == 130_000
    assert "duration_ms" not in summary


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

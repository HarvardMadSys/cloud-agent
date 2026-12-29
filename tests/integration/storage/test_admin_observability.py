"""Real SQL checks for content boundaries, accounting and cross-attempt pages."""

from __future__ import annotations

import json
from datetime import timedelta

import pytest
from fastapi import FastAPI
from httpx import ASGITransport, AsyncClient
from tests.support.admin_observability import safe_title as _safe_title
from tests.support.admin_sandboxes import member as _member, seed as _seed_sandbox
from tests.support.agent_jobs import claim_job, create_job as _create_job
from tests.support.attempt_ledger import seed_attempt as _seed_attempt
from tests.support.services import use_services
from tests.support.usage import END, START, job_usage_inputs

from cloud_agent.api import admin_runs
from cloud_agent.api._trajectory_views import trajectory_fields
from cloud_agent.api.deps import get_storage
from cloud_agent.domain.cursors import cursor_scope, decode_cursor
from cloud_agent.domain.execution import ReportedEvent
from cloud_agent.domain.thread_stats import reduce_attempts
from cloud_agent.schemas.admin_observability import RunCursor, RunFilters
from cloud_agent.schemas.resources import WorkerResourcesRequest
from cloud_agent.schemas.trajectory import AgentAttemptTrajectory
from cloud_agent.usage.turn_report import summarize_job_rollups

pytestmark = [pytest.mark.dbtest, pytest.mark.asyncio]


async def _event(db, store, job, attempt_id, seq, event_type="message", payload=None):
    async with db.acquire() as conn:
        return await conn.fetchval(
            """INSERT INTO agent_job_events (job_id, attempt_id, seq, event_type, payload)
               VALUES ($1, $2, $3, $4, $5::jsonb) RETURNING id""",
            job["id"],
            attempt_id,
            seq,
            event_type,
            json.dumps(payload or {}),
        )


async def test_list_is_cross_user_content_free_and_filters_do_not_duplicate_turns(
    ledger_db, ledger_store
):
    first = await _create_job(
        ledger_store,
        user_id="owner-one",
        task_prompt="PRIVATE-PROMPT",
        metadata={"auth": "PRIVATE-METADATA"},
    )
    second = await _create_job(ledger_store, user_id="owner-two", model="other-model")
    _, a1 = await _seed_attempt(ledger_db, ledger_store, job=first)
    _, a2 = await _seed_attempt(ledger_db, ledger_store, job=first, attempt_no=2)
    _, b1 = await _seed_attempt(ledger_db, ledger_store, job=second)
    await _safe_title(ledger_db, ledger_store, first, "Approved title " + "x" * 500)
    await _safe_title(ledger_db, ledger_store, second)
    async with ledger_db.acquire() as conn:
        await conn.execute("UPDATE agent_jobs SET created_at = $1, detail = 'PRIVATE-ERROR'", START)
        await conn.execute(
            "INSERT INTO agent_runner_hosts (host, first_seen_at, last_seen_at) VALUES ('runner-one', NOW(), NOW())"
        )
        await conn.execute(
            "UPDATE agent_attempts SET host_id = 'runner-one' WHERE id = ANY($1::bigint[])",
            [a1, a2],
        )
    await _event(ledger_db, ledger_store, first, a1, 1, "tool_use", {"input": "PRIVATE-INPUT"})
    await _event(ledger_db, ledger_store, first, a2, 1, "tool_use", {"input": "PRIVATE-INPUT"})
    await _event(ledger_db, ledger_store, second, b1, 1, "message", {"text": "PRIVATE-OUTPUT"})
    queries = ledger_store.admin_runs

    async def page(**filters):
        return await queries.list_runs(
            filters=RunFilters(**filters),
            since=START - timedelta(days=1),
            until=END + timedelta(days=1),
            cursor=None,
            limit=20,
        )

    all_runs = await page()
    assert {run.user_id for run in all_runs.runs} == {"owner-one", "owner-two"}
    assert "PRIVATE" not in all_runs.model_dump_json()
    by_id = {run.id: run for run in all_runs.runs}
    assert by_id[first["id"]].tool_calls == 2
    assert "event_count" not in all_runs.model_dump_json()
    assert by_id[first["id"]].hosts == ["runner-one"]
    assert len(by_id[first["id"]].title) == 160
    assert [row.id for row in (await page(host="runner-one")).runs] == [first["id"]]
    assert [row.id for row in (await page(user_id="owner-two", model="other-model")).runs] == [
        second["id"]
    ]
    assert (await page(repo="unrelated/repo")).runs == []
    assert (await page(state="failed")).runs == []
    run = await queries.get_run(first["id"])
    assert "PRIVATE" not in json.dumps(run, default=str)
    assert "event_count" not in run


async def test_run_physical_hosts_group_runners_without_changing_ids_or_filters(
    ledger_db, ledger_store
):
    job = await _create_job(ledger_store)
    hosts = {
        "gpu-box": {"physical_host": "gpu-box"},
        "gpu-box-kata": {"physical_host": "  gpu-box  "},
        "legacy-kata": {},
        "blank-label": {"physical_host": "   "},
        "invalid-label": {"physical_host": {"unexpected": "object"}},
        "null-label": {"physical_host": None},
    }
    for number, (host, labels) in enumerate(hosts.items(), 1):
        _, attempt = await _seed_attempt(ledger_db, ledger_store, job=job, attempt_no=number)
        async with ledger_db.acquire() as conn:
            await conn.execute(
                "INSERT INTO agent_runner_hosts (host, labels, first_seen_at, last_seen_at) "
                "VALUES ($1, $2::jsonb, NOW(), NOW())",
                host,
                json.dumps(labels),
            )
            await conn.execute(
                "UPDATE agent_attempts SET host_id = $1 WHERE id = $2", host, attempt
            )
    async with ledger_db.acquire() as conn:
        await conn.execute("UPDATE agent_jobs SET created_at = $1 WHERE id = $2", START, job["id"])
    queries = ledger_store.admin_runs
    # Filtering still targets the exact runner, even when its display name is shared.
    page = await queries.list_runs(
        filters=RunFilters(host="gpu-box-kata"), since=START, until=END, cursor=None, limit=20
    )
    assert [run.id for run in page.runs] == [job["id"]]
    expected = ["blank-label", "gpu-box", "invalid-label", "legacy-kata", "null-label"]
    assert page.runs[0].physical_hosts == expected
    assert page.runs[0].hosts == sorted(hosts)
    detail = await queries.get_run(job["id"])
    assert detail["physical_hosts"] == expected
    assert detail["hosts"] == sorted(hosts)
    # Each run is named the same way, beside the ID that stays its identity.
    attempts = await queries.attempts(job["id"])
    assert [(row["host"], row["physical_host"]) for row in attempts] == [
        ("gpu-box", "gpu-box"),
        ("gpu-box-kata", "gpu-box"),
        ("legacy-kata", "legacy-kata"),
        ("blank-label", "blank-label"),
        ("invalid-label", "invalid-label"),
        ("null-label", "null-label"),
    ]


async def test_an_attempt_no_host_claimed_has_no_server_name(ledger_db, ledger_store):
    job = await _create_job(ledger_store)
    await _seed_attempt(ledger_db, ledger_store, job=job)
    async with ledger_db.acquire() as conn:
        await conn.execute("UPDATE agent_attempts SET host_id = NULL WHERE job_id = $1", job["id"])
    attempts = await ledger_store.admin_runs.attempts(job["id"])
    assert [(row["host"], row["physical_host"]) for row in attempts] == [(None, None)]


async def _failed(ledger_db, ledger_store, detail, *, state="failed"):
    job = await _create_job(ledger_store, task_prompt="PRIVATE-PROMPT")
    async with ledger_db.acquire() as conn:
        await conn.execute(
            "UPDATE agent_jobs SET state = $2, detail = $3, "
            "native_turn_no = CASE WHEN $2 = 'succeeded' THEN 1 END WHERE id = $1",
            job["id"],
            state,
            detail,
        )
    return job


@pytest.mark.parametrize(
    ("detail", "state", "reason", "exit_code"),
    [
        ("agent exited 137: PRIVATE-TAIL of the agent's output", "failed", "agent_exited", 137),
        ("setup failed (2): PRIVATE-SETUP output", "failed", "setup_failed", 2),
        ("Environment start failed (3): PRIVATE-START output", "failed", "setup_failed", 3),
        ("agent server failed: PRIVATE-BRIDGE", "failed", "agent_server_failed", None),
        ("agent reported an error: PRIVATE-PROVIDER message", "failed", "agent_error", None),
        ("agent exited 12345678901: PRIVATE-OVERFLOW", "failed", "agent_exited", None),
        ("exhausted 3 attempts (lease expired)", "failed", "server_lost", None),
        (
            "sandbox failed: PRIVATE-SANDBOX output (subscription_sign_in_required)",
            "failed",
            "sandbox_failed",
            None,
        ),
        (
            "sandbox could not be prepared for this message",
            "failed",
            "sandbox_not_prepared",
            None,
        ),
        ("agent could not be started for this message", "failed", "agent_not_started", None),
        (
            "sandbox has no process left for this message",
            "failed",
            "sandbox_processes_full",
            None,
        ),
        (
            "sandbox has no disk space left for this message",
            "failed",
            "sandbox_disk_full",
            None,
        ),
        ("PRIVATE-ERROR", "failed", "unrecognized", None),
        ("  ", "failed", "not_recorded", None),
        (None, "failed", "not_recorded", None),
        ("agent exited 1: PRIVATE-TAIL", "cancelled", None, None),
        (None, "succeeded", None, None),
    ],
)
async def test_a_failed_turn_names_its_reason_and_never_its_message(
    ledger_db, ledger_store, monkeypatch, detail, state, reason, exit_code
):
    job = await _failed(ledger_db, ledger_store, detail, state=state)
    run = await ledger_store.admin_runs.get_run(job["id"])
    assert (run["failure_reason"], run["failure_exit_code"]) == (reason, exit_code)
    monkeypatch.setenv("ADMIN_TOKEN", "db-admin-observation-test")
    app = FastAPI()
    use_services(app)
    app.include_router(admin_runs.router)
    app.dependency_overrides[get_storage] = lambda: ledger_store
    async with AsyncClient(transport=ASGITransport(app=app), base_url="http://test") as client:
        response = await client.get(
            f"/admin/agent/runs/{job['id']}",
            headers={"Authorization": "Bearer db-admin-observation-test"},
        )
    assert response.status_code == 200, response.text
    assert "PRIVATE" not in response.text
    expected = None if reason is None else {"reason": reason, "exit_code": exit_code}
    assert response.json()["failure"] == expected


async def test_the_turn_detail_names_its_sessions_sandbox(ledger_db, ledger_store):
    alone = await _create_job(ledger_store)
    assert (await ledger_store.admin_runs.get_run(alone["id"]))["sandbox_id"] is None
    origin = await _seed_sandbox(ledger_db, ledger_store, "asbx_turn_detail")
    await _member(ledger_db, "asbx_turn_detail", origin, 0)
    assert (await ledger_store.admin_runs.get_run(origin["id"]))["sandbox_id"] == (
        "asbx_turn_detail"
    )


@pytest.mark.parametrize("title_source", ["fallback", "generated"])
async def test_admin_metadata_routes_hide_prompt_fallback_titles(
    ledger_db, ledger_store, monkeypatch, title_source
):
    job = await _create_job(
        ledger_store, task_prompt="PRIVATE-PROMPT-FIRST-LINE\nMore private content"
    )
    expected = None if title_source == "fallback" else "Approved task title"
    async with ledger_db.acquire() as conn:
        await conn.execute("UPDATE agent_jobs SET created_at = $1 WHERE id = $2", START, job["id"])
        if expected is not None:
            await conn.execute(
                "UPDATE agent_threads SET title = $2, title_source = $3 WHERE id = $1",
                job["thread_id"],
                expected,
                title_source,
            )
        else:
            assert (
                await conn.fetchval(
                    "SELECT title FROM agent_threads WHERE id = $1", job["thread_id"]
                )
                == "PRIVATE-PROMPT-FIRST-LINE"
            )
    monkeypatch.setenv("ADMIN_TOKEN", "db-admin-observation-test")
    app = FastAPI()
    use_services(app)
    app.include_router(admin_runs.router)
    app.dependency_overrides[get_storage] = lambda: ledger_store
    async with AsyncClient(transport=ASGITransport(app=app), base_url="http://test") as client:
        headers = {"Authorization": "Bearer db-admin-observation-test"}
        listing = await client.get(
            "/admin/agent/runs",
            params={"since": START.isoformat(), "until": END.isoformat()},
            headers=headers,
        )
        detail = await client.get(f"/admin/agent/runs/{job['id']}", headers=headers)
    for response in (listing, detail):
        assert response.status_code == 200, response.text
        assert "PRIVATE" not in response.text
        assert "event_count" not in response.text
    assert listing.json()["runs"][0]["title"] == expected
    assert detail.json()["run"]["title"] == expected


async def test_run_status_filters_exact_states_before_pagination(
    ledger_db, ledger_store, monkeypatch
):
    states = ("queued", "running", "succeeded", "failed", "cancelled")
    jobs = {}
    for state in states:
        job = await _create_job(ledger_store)
        jobs[state] = job["id"]
        async with ledger_db.acquire() as conn:
            await conn.execute(
                "UPDATE agent_jobs SET state = $2, created_at = $3, "
                "native_turn_no = CASE WHEN $2 = 'succeeded' THEN 1 END WHERE id = $1",
                job["id"],
                state,
                START,
            )
    monkeypatch.setenv("ADMIN_TOKEN", "db-admin-observation-test")
    app = FastAPI()
    use_services(app)
    app.include_router(admin_runs.router)
    app.dependency_overrides[get_storage] = lambda: ledger_store
    async with AsyncClient(transport=ASGITransport(app=app), base_url="http://test") as client:
        for selected in (None, *states):
            expected = states if selected is None else (selected,)
            params = {"since": START.isoformat(), "until": END.isoformat(), "limit": 1}
            if selected is not None:
                params["state"] = selected
            seen = []
            for _ in range(len(states) + 1):
                response = await client.get(
                    "/admin/agent/runs",
                    params=params,
                    headers={"Authorization": "Bearer db-admin-observation-test"},
                )
                assert response.status_code == 200, response.text
                page = response.json()
                seen.extend((run["id"], run["state"]) for run in page["runs"])
                if page["next_cursor"] is None:
                    break
                params["cursor"] = page["next_cursor"]
            else:
                pytest.fail("Run status pagination did not terminate")
            assert seen == sorted(((jobs[state], state) for state in expected), reverse=True)


async def test_counts_are_of_the_turns_that_the_list_shows_by_when_they_were_created(
    ledger_db, ledger_store
):
    created = [
        (timedelta(0), "succeeded"),
        (timedelta(hours=1), "failed"),
        (timedelta(hours=1), "running"),
        (timedelta(hours=30), "failed"),
        (timedelta(days=2), "failed"),  # The window's end is not in it.
    ]
    for after, state in created:
        job = await _create_job(ledger_store)
        async with ledger_db.acquire() as conn:
            await conn.execute(
                "UPDATE agent_jobs SET state = $2, created_at = $3, "
                "native_turn_no = CASE WHEN $2 = 'succeeded' THEN 1 END WHERE id = $1",
                job["id"],
                state,
                START + after,
            )
    copied = await _create_job(ledger_store)
    async with ledger_db.acquire() as conn:
        await conn.execute(
            "UPDATE agent_jobs SET created_at = $2, fork_source_job_id = $3, state = 'failed' "
            "WHERE id = $1",
            copied["id"],
            START,
            job["id"],
        )
    queries = ledger_store.admin_runs

    async def count(step_hours, **filters):
        window = {
            "filters": RunFilters(**filters),
            "since": START,
            "until": START + timedelta(days=2),
        }
        found = await queries.count_runs(**window, step_hours=step_hours)
        listed = await queries.list_runs(**window, cursor=None, limit=50)
        assert sum(step.turns for step in found.counts) == len(listed.runs)
        assert sum(step.failed for step in found.counts) == sum(
            run.state == "failed" for run in listed.runs
        )
        return found.counts

    # The window starts at 10:00, and the steps at midnight.
    day = START.replace(hour=0)
    for hours, expected in {
        1: [(10, 1, 0), (11, 2, 1), (40, 1, 1)],
        6: [(6, 3, 1), (36, 1, 1)],
        24: [(0, 3, 1), (24, 1, 1)],
    }.items():
        counts = await count(hours)
        assert [(step.since, step.turns, step.failed) for step in counts] == [
            (day + timedelta(hours=after), turns, failed) for after, turns, failed in expected
        ]
    assert await count(6, user_id="nobody") == []


async def test_run_cursor_keeps_tied_timestamps_and_the_original_filter_window(
    ledger_db, ledger_store
):
    jobs = [await _create_job(ledger_store) for _ in range(4)]
    async with ledger_db.acquire() as conn:
        await conn.execute("UPDATE agent_jobs SET created_at = $1", START)
    queries = ledger_store.admin_runs
    filters = RunFilters()
    cursor = None
    seen = []
    while True:
        page = await queries.list_runs(
            filters=filters, since=START, until=END, cursor=cursor, limit=1
        )
        seen.extend(row.id for row in page.runs)
        if page.next_cursor is None:
            break
        cursor = decode_cursor(page.next_cursor, RunCursor, cursor_scope(filters.model_dump()))
        assert cursor.since == START
        assert cursor.until == END
        with pytest.raises(ValueError, match="Invalid pagination"):
            decode_cursor(
                page.next_cursor, RunCursor, cursor_scope(RunFilters(user_id="other").model_dump())
            )
    assert seen == sorted((job["id"] for job in jobs), reverse=True)
    assert len(set(seen)) == 4


async def test_usage_projection_never_fetches_nested_content(ledger_db, ledger_store):
    job, attempt = await _seed_attempt(ledger_db, ledger_store)
    payload = {
        "id": "PRIVATE-ID" * 200,
        "name": "tool-" * 10_000,
        "input": {"command": "PRIVATE-COMMAND"},
        "text": "PRIVATE-TEXT",
        "detail": "PRIVATE-DETAIL",
        "extra": {"nested": "PRIVATE-EXTRA"},
        "usage": {
            "input_tokens": {"content": "PRIVATE-COUNTER"},
            "output_tokens": 20,
            "secret": "PRIVATE-USAGE",
        },
        "usage_id": "PRIVATE-IDENTITY",
        "usage_scope": "PRIVATE-SCOPE",
    }
    await _event(ledger_db, ledger_store, job, attempt, 1, "tool_use", payload)
    queries = ledger_store.admin_runs
    inputs = await queries.usage_inputs(job["id"])
    assert "PRIVATE" not in json.dumps(inputs, default=str)
    projected = inputs["events"][0]["payload"]
    assert set(projected) == {"usage", "usage_id", "usage_scope", "has_text", "id", "tool_use_id"}
    assert projected["usage"] == {"output_tokens": 20}
    assert len(projected["usage_id"]) == 64
    assert len(projected["id"]) == 64
    assert projected["tool_use_id"] is None
    assert inputs["attempts"][0]["attempt_id"] == attempt


async def test_usage_projection_pairs_hashed_tools_without_fetching_their_content(
    ledger_db, ledger_store
):
    job, attempt = await _seed_attempt(ledger_db, ledger_store)
    identity = "PRIVATE-TOOL-IDENTITY"
    await _event(
        ledger_db,
        ledger_store,
        job,
        attempt,
        1,
        "tool_use",
        {"id": identity, "input": "PRIVATE-INPUT"},
    )
    await _event(
        ledger_db,
        ledger_store,
        job,
        attempt,
        2,
        "tool_result",
        {"tool_use_id": identity, "text": "PRIVATE-RESULT"},
    )
    await _event(
        ledger_db, ledger_store, job, attempt, 3, "tool_use", {"id": {"hidden": "PRIVATE-OBJECT"}}
    )
    inputs = await ledger_store.admin_runs.usage_inputs(job["id"])
    assert "PRIVATE" not in json.dumps(inputs, default=str)
    start, result, malformed = [event["payload"] for event in inputs["events"]]
    assert start["id"] == result["tool_use_id"]
    assert len(start["id"]) == 64
    assert malformed["id"] is None


async def test_numeric_projection_matches_owner_accounting_for_blocks_and_attempt_totals(
    ledger_db, ledger_store
):
    job, first = await _seed_attempt(ledger_db, ledger_store)
    _, second = await _seed_attempt(ledger_db, ledger_store, job=job, attempt_no=2)
    shared = {
        "usage_id": "same-response",
        "usage": {
            "input_tokens": 10,
            "output_tokens": 2,
            "cache_read_input_tokens": 8,
            "cache_creation_input_tokens": 2,
        },
    }
    for attempt in (first, second):
        for seq, kind in enumerate(("thinking", "tool_use", "message"), start=1):
            await _event(
                ledger_db, ledger_store, job, attempt, seq, kind, {**shared, "text": "PRIVATE"}
            )
    await _event(
        ledger_db,
        ledger_store,
        job,
        second,
        4,
        "usage",
        {
            "usage_scope": "attempt",
            "usage": {
                "input_tokens": 30,
                "output_tokens": 6,
                "cache_read_input_tokens": 24,
                "cache_creation_input_tokens": 6,
            },
        },
    )
    queries = ledger_store.admin_runs
    admin_inputs = await queries.usage_inputs(job["id"])
    owner_inputs = await job_usage_inputs(ledger_db, job_id=job["id"])
    admin = summarize_job_rollups(
        rollups=reduce_attempts(admin_inputs["events"]), runtime="claude-code"
    )
    owner = summarize_job_rollups(
        rollups=reduce_attempts(owner_inputs["events"]), runtime="claude-code"
    )
    assert admin == owner
    assert admin.runtime.input_tokens == 40
    assert admin.runtime.output_tokens == 8
    assert admin.runtime.normalized_input_tokens == 80
    assert "PRIVATE" not in json.dumps(admin_inputs, default=str)


async def test_an_attempts_measurements_keep_their_scope_and_say_nothing_private(ledger_store):
    """One call that the sandbox measured, one that the host only read, and a process."""
    job = await _create_job(ledger_store)
    claim = await claim_job(ledger_store, worker_id="w1", lease_ttl_seconds=60)
    fence = {"attempt_id": claim["attempt_id"], "lease_generation": claim["lease_generation"]}
    commands = ledger_store.attempt_commands
    told = [
        ("tool_use", {"id": "measured", "name": "Bash", "input": "PRIVATE-INPUT"}),
        ("tool_result", {"tool_use_id": "measured", "content": "PRIVATE-OUTPUT"}),
        ("tool_use", {"id": "read", "name": "Bash", "input": "PRIVATE-INPUT"}),
    ]
    events = [ReportedEvent(kind, payload, no, START) for no, (kind, payload) in enumerate(told, 1)]
    assert await commands.append_events(**fence, events=events)
    measured = {
        "timing_source": "exact",
        "started_at": START,
        "duration_ms": 35,
        "process_count": 1,
        "process_cpu_usec": 1200,
    }
    process = {
        "process_seq": 1,
        "uid": 1000,
        "pid": 42,
        "tgid": 42,
        "comm": "python",
        "started_offset_ms": 5,
        "observed_exit": True,
        "tool_call_seqs": [1],
        "cpu_usec": 1200,
        "mem_peak_bytes": 4096,
    }
    report = WorkerResourcesRequest.model_validate(
        {
            "sampler_version": "shared-member-v1",
            "process_observer": "kata-guest-ebpf-v1",
            "process_observation_complete": True,
            "tool_calls": [
                {"call_seq": 1, "tool_use_id": "measured", "tool_name": "Bash", **measured},
                {"call_seq": 2, "tool_use_id": "read", "tool_name": "Bash"},
            ],
            "processes": [process],
        }
    )
    assert await commands.record_attempt_resources(**fence, rollup=report.model_dump())

    trajectory = await ledger_store.trajectories.attempt(
        job_id=job["id"],
        attempt_id=claim["attempt_id"],
        kinds=("attempt", "tool", "process"),
        limit=10,
    )

    shown = AgentAttemptTrajectory(**trajectory_fields(trajectory))
    assert "PRIVATE" not in shown.model_dump_json()
    attempt, first, second, python = shown.spans
    assert attempt.facts["process_observation_complete"] is True
    assert (first.clock, first.duration_ms, first.facts["cpu_usec"]) == ("exact", 35, 1200)
    assert "mem_peak_bytes" not in first.facts, "what was not measured is not a zero"
    assert (second.clock, "cpu_usec" in second.facts) == ("read", False)
    assert (python.name, python.parent) == ("python", first.no)
    assert (python.facts["cpu_usec"], python.facts["mem_peak_bytes"]) == (1200, 4096)

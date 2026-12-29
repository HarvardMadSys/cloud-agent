"""Real Postgres acceptance for usage aggregation over agent-reported tokens.

A turn runs on its owner's model connection, and its agent's own usage report
is what the Usage pages sum. These tests write that report as the agent's
events, read it through the owner and admin routes, and check that the totals
are those events' tokens, counted once per attempt, beside the same thread's
statistics.
"""

from __future__ import annotations

import asyncio
import json
import random
import time
from dataclasses import replace
from datetime import UTC, datetime, timedelta

import pytest
from fastapi import FastAPI
from httpx import ASGITransport, AsyncClient
from tests.support.agent_jobs import create_job as _create_job
from tests.support.follow_ups import append_follow_up
from tests.support.owners import CONNECTION_ID, use_session_secret
from tests.support.run_sums import aggregate_prepared, breakdown, days_of
from tests.support.services import use_services
from tests.unit.test_codex_usage import _completed, _run, _session, _spawn, _usage

from cloud_agent.api import admin_usage, owner_usage, usage
from cloud_agent.api._owner_auth import require_agent_owner
from cloud_agent.api.deps import get_storage
from cloud_agent.domain.execution import TERMINAL_STATES
from cloud_agent.ports import admin_queries
from cloud_agent.storage._sql.attempt_rollups import RefreshedRollups
from cloud_agent.storage.repositories.admin._common import read_view
from cloud_agent.usage import usage_batches
from cloud_agent.usage.admin_usage import (
    MAX_USAGE_ATTEMPTS,
    MAX_USAGE_RUNS,
    Prepared,
    day_buckets,
    prepare_jobs,
)
from cloud_agent.usage.usage_batches import WindowUsage, window_usage

pytestmark = [pytest.mark.dbtest, pytest.mark.asyncio]

START = datetime(2026, 9, 9, 10, tzinfo=UTC)
WINDOW = {"since": "2026-09-09T00:00:00Z", "until": "2026-09-11T00:00:00Z"}
ADMIN = {"Authorization": "Bearer admin-usage-integration-test"}


def report(
    usage_id: str,
    *,
    uncached: int = 20,
    output: int = 10,
    cache_read: int = 80,
    cache_write: int = 0,
) -> dict:
    """One model response's usage, as Claude Code reports it: disjoint counters."""
    return {
        "text": "Working.",
        "usage_id": usage_id,
        "usage": {
            "input_tokens": uncached,
            "output_tokens": output,
            "cache_read_input_tokens": cache_read,
            "cache_creation_input_tokens": cache_write,
        },
    }


async def _attempt(db, job: dict, *, attempt_no: int = 1, events: list[tuple] = ()) -> int:
    """An attempt of ``job`` and the events its agent emitted, in order."""
    async with db.acquire() as conn:
        attempt_id = await conn.fetchval(
            """
            INSERT INTO agent_attempts (
                job_id, thread_id, attempt_no, lease_owner, lease_generation,
                lease_expires_at, started_at, finished_at, status
            ) VALUES ($1, $3, $2, 'usage-test', $2::integer, NOW() + INTERVAL '1 hour',
                      NOW() - INTERVAL '10 seconds', NOW(), 'finished')
            RETURNING id
            """,
            job["id"],
            attempt_no,
            job["thread_id"],
        )
        await conn.executemany(
            "INSERT INTO agent_job_events (job_id, attempt_id, seq, event_type, payload)"
            " VALUES ($1, $2, $3, $4, $5::jsonb)",
            [
                (job["id"], attempt_id, seq, event_type, json.dumps(payload))
                for seq, (event_type, payload) in enumerate(events, start=1)
            ],
        )
    return attempt_id


async def _settle(db, job_ids: list[str], created_at: datetime, *, state: str = "succeeded"):
    """Place runs in the past and in ``state``; a succeeded one names its native turn."""
    async with db.acquire() as conn:
        await conn.execute(
            "UPDATE agent_jobs SET created_at = $2, state = $3,"
            " native_turn_no = CASE WHEN $3 = 'succeeded' THEN turn_no ELSE native_turn_no END"
            " WHERE id = ANY($1::text[])",
            job_ids,
            created_at,
            state,
        )


async def _turn(db, store, *, user_id="owner-one", model="model-a", created_at=START, **job):
    created = await _create_job(store, user_id=user_id, model=model, **job)
    await _attempt(db, created, events=[("message", report(f"msg-{created['id']}"))])
    await _settle(db, [created["id"]], created_at)
    return created


def _client(store, *, owner: str | None = None) -> AsyncClient:
    app = FastAPI()
    use_services(app)
    app.include_router(admin_usage.router)
    app.include_router(owner_usage.router)
    app.include_router(usage.router)
    app.dependency_overrides[admin_usage.get_admin_usage_queries] = lambda: store.admin_usage
    app.dependency_overrides[get_storage] = lambda: store
    if owner is not None:
        app.dependency_overrides[require_agent_owner] = lambda: {"user_id": owner}
    return AsyncClient(transport=ASGITransport(app=app), base_url="http://test")


async def _every_run(db, store, **changes) -> list[Prepared]:
    """The window's runs read as rows and reduced here, which the sums must equal."""
    arguments = {
        "since": datetime(2026, 9, 9, tzinfo=UTC),
        "until": datetime(2026, 9, 11, tzinfo=UTC),
        "max_runs": MAX_USAGE_RUNS,
        "max_attempts": MAX_USAGE_ATTEMPTS,
        "deadline": time.monotonic() + 30,
        **changes,
    }
    async with read_view(db) as conn:
        read = store.admin_usage._batches(conn, RefreshedRollups(), **arguments)
        batches = [batch async for batch in read]
    jobs = [
        {**job, "usage": [row for row in rows if row["job_id"] == job["id"]]}
        for cohort, rows in batches
        for job in cohort
    ]
    return prepare_jobs(jobs, terminal_states=TERMINAL_STATES)


@pytest.fixture
def admin_token(monkeypatch):
    monkeypatch.setenv("ADMIN_TOKEN", "admin-usage-integration-test")
    use_session_secret(monkeypatch)
    return ADMIN


async def test_a_finished_connection_turn_shows_its_agents_tokens(
    ledger_db, ledger_store, admin_token
):
    """The owner's Usage page sums what the agent reported, never a cost.

    Two events carry the same response's usage (Claude Code repeats it on a
    tool call), and the conversation's next turn is its own run: each response
    counts once, each turn once.
    """
    first = await _create_job(ledger_store, user_id="owner-one", model_connection_id=CONNECTION_ID)
    await _attempt(
        ledger_db,
        first,
        events=[
            ("message", report("msg_1")),
            ("tool_use", {"name": "Edit", "id": "call-1", **report("msg_1")}),
            ("message", report("msg_2", uncached=5, output=9, cache_read=100, cache_write=20)),
        ],
    )
    # The conversation's next turn, written as production writes it.
    follow_up = await append_follow_up(
        ledger_db, parent_job_id=first["id"], user_id="owner-one", prompt="and the docs"
    )
    assert follow_up is not None and "error" not in follow_up
    await _attempt(ledger_db, follow_up, events=[("message", report("msg_3", output=1))])
    await _settle(ledger_db, [first["id"], follow_up["id"]], START)

    async with _client(ledger_store, owner="owner-one") as client:
        mine = await client.get("/v1/agent/usage/tokens", params={"range": "all"})
        admin = await client.get("/admin/agent/usage", params=WINDOW, headers=admin_token)
    assert mine.status_code == 200, mine.text
    body = mine.json()
    totals = body["summary"]["totals"]
    # Cache-inclusive input: 20+80+0 for msg_1, 5+100+20 for msg_2, 20+80 for msg_3.
    assert totals["tokens_in"] == 100 + 125 + 100
    assert totals["tokens_out"] == 10 + 9 + 1
    assert totals["cache_read"] == 80 + 100 + 80
    assert totals["cache_write"] == 20
    # Claude Code does not report reasoning.
    assert totals["reasoning"] is None
    assert body["summary"]["run_count"] == 2
    assert body["by_model"]["groups"][0]["usage"]["totals"]["tokens_out"] == 20
    assert admin.json()["summary"]["totals"] == totals

    # The same rollups now serve the thread's statistics, without a rescan.
    stats = await ledger_store.execution_queries.thread_stats(
        job_id=first["id"], user_id="owner-one"
    )
    assert stats is not None
    assert stats["stats"].output_tokens == 20
    async with ledger_db.acquire() as conn:
        assert await conn.fetchval("SELECT COUNT(*) FROM agent_attempt_thread_stats") == 2


async def test_codex_turns_show_what_the_app_server_reported_once_each(
    ledger_db, ledger_store, admin_token, tmp_path
):
    """Codex's ``thread/tokenUsage/updated``, as its driver stores it, reaches the Usage page.

    Two turns run on one resident thread; the first spawns a subagent and one
    notification repeats. Each model call counts once, in the turn it ran in,
    and the reasoning Codex reports is shown as part of output.
    """
    process, session = _session(tmp_path)
    first_events = _run(
        process,
        session,
        "turn-a",
        _usage("thread-a", "turn-a", last=(1000, 800, 50, 20), total=(1000, 800, 50, 20)),
        _usage("thread-a", "turn-a", last=(1000, 800, 50, 20), total=(1000, 800, 50, 20)),
        _spawn("thread-a", "child-t"),
        _usage("child-t", "child-turn", last=(300, 0, 40, 10), total=(300, 0, 40, 10)),
        _completed("thread-a", "turn-a"),
    )
    second_events = _run(
        process,
        session,
        "turn-b",
        _usage("thread-a", "turn-b", last=(1500, 1400, 70, 30), total=(2500, 2200, 120, 50)),
        _completed("thread-a", "turn-b"),
    )
    first = await _create_job(
        ledger_store, user_id="owner-one", runtime="codex", model_connection_id=CONNECTION_ID
    )
    await _attempt(ledger_db, first, events=[(e.event_type, e.payload) for e in first_events])
    follow_up = await append_follow_up(
        ledger_db, parent_job_id=first["id"], user_id="owner-one", prompt="and the docs"
    )
    assert follow_up is not None and "error" not in follow_up
    await _attempt(ledger_db, follow_up, events=[(e.event_type, e.payload) for e in second_events])
    await _settle(ledger_db, [first["id"], follow_up["id"]], START)

    async with _client(ledger_store, owner="owner-one") as client:
        mine = await client.get("/v1/agent/usage/tokens", params={"range": "all"})
        admin = await client.get("/admin/agent/usage", params=WINDOW, headers=admin_token)
    assert mine.status_code == 200, mine.text
    body = mine.json()
    totals = body["summary"]["totals"]
    # Codex input already includes cached input.
    assert totals["tokens_in"] == 1000 + 300 + 1500
    assert totals["tokens_out"] == 50 + 40 + 70
    assert totals["cache_read"] == 800 + 0 + 1400
    assert totals["cache_write"] == 0
    assert totals["reasoning"] == 20 + 10 + 30
    assert body["summary"]["unknown_rows"]["reasoning"] == 0
    assert admin.json()["summary"]["totals"] == totals
    stats = await ledger_store.execution_queries.thread_stats(
        job_id=first["id"], user_id="owner-one"
    )
    assert stats is not None and stats["stats"].output_tokens == 160


async def test_another_owners_turns_are_not_in_mine(ledger_db, ledger_store, admin_token):
    await _turn(ledger_db, ledger_store, user_id="owner-one")
    await _turn(ledger_db, ledger_store, user_id="owner-two")
    async with _client(ledger_store, owner="owner-two") as client:
        body = (await client.get("/v1/agent/usage/tokens", params={"range": "all"})).json()
    assert body["summary"]["run_count"] == 1
    assert body["summary"]["totals"]["tokens_out"] == 10


async def test_a_turn_that_reported_nothing_is_coverage_not_zero(
    ledger_db, ledger_store, admin_token
):
    unstarted = await _create_job(ledger_store, user_id="owner-one", model="model-a")
    silent = await _create_job(ledger_store, user_id="owner-one", model="model-a")
    await _attempt(ledger_db, silent, events=[("message", {"text": "no usage here"})])
    running = await _create_job(ledger_store, user_id="owner-one", model="model-a")
    await _attempt(ledger_db, running)
    await _settle(ledger_db, [unstarted["id"], silent["id"]], START)
    await _settle(ledger_db, [running["id"]], START, state="running")

    async with _client(ledger_store) as client:
        summary = (
            await client.get("/admin/agent/usage", params=WINDOW, headers=admin_token)
        ).json()["summary"]
    assert summary["run_count"] == 3
    assert summary["totals"] is None
    assert summary["status_counts"]["unavailable"] == 2
    assert summary["status_counts"]["pending"] == 1
    assert summary["active_runs"] == 1


async def test_a_retry_adds_its_own_report_and_the_silent_attempt_is_missing(
    ledger_db, ledger_store, admin_token
):
    job = await _create_job(ledger_store, user_id="owner-one", model="model-a")
    await _attempt(ledger_db, job, attempt_no=1, events=[("message", {"text": "crashed"})])
    await _attempt(ledger_db, job, attempt_no=2, events=[("message", report("msg_retry"))])
    await _settle(ledger_db, [job["id"]], START)
    async with _client(ledger_store) as client:
        summary = (
            await client.get("/admin/agent/usage", params=WINDOW, headers=admin_token)
        ).json()["summary"]
    assert summary["status_counts"]["partial"] == 1
    assert summary["totals"]["tokens_out"] == 10


async def test_a_forks_copied_turns_are_not_counted_as_runs(ledger_db, ledger_store, admin_token):
    """A Fork's copies of its source's turns are history to display, not runs."""
    source = await _turn(ledger_db, ledger_store)
    copy = await _create_job(ledger_store, user_id="owner-one", model="model-a")
    await _settle(ledger_db, [copy["id"]], START)
    async with ledger_db.acquire() as conn:
        await conn.execute(
            "UPDATE agent_jobs SET fork_source_job_id = $2 WHERE id = $1", copy["id"], source["id"]
        )
    async with _client(ledger_store) as client:
        summary = (
            await client.get("/admin/agent/usage", params=WINDOW, headers=admin_token)
        ).json()["summary"]
    assert summary["run_count"] == 1
    assert summary["status_counts"]["unavailable"] == 0
    assert [job["id"] for job, _ in await _every_run(ledger_db, ledger_store)] == [source["id"]]


async def test_the_window_is_half_open_on_job_creation_time(ledger_db, ledger_store, admin_token):
    """A run is counted once, on its creation day, even one created just before midnight."""
    await _turn(ledger_db, ledger_store, created_at=datetime(2026, 9, 9, 23, 59, tzinfo=UTC))
    await _turn(ledger_db, ledger_store, created_at=datetime(2026, 9, 11, tzinfo=UTC))
    await _turn(ledger_db, ledger_store, created_at=datetime(2026, 9, 8, 23, 59, 59, tzinfo=UTC))
    async with _client(ledger_store) as client:
        response = await client.get("/admin/agent/usage", params=WINDOW, headers=admin_token)
        offset = await client.get(
            "/admin/agent/usage",
            params={"since": "2026-09-09T09:00:00+09:00", "until": "2026-09-11T09:00:00+09:00"},
            headers=admin_token,
        )
    body = response.json()
    assert body["summary"]["run_count"] == 1
    assert offset.json()["summary"]["run_count"] == 1
    assert [day["date"] for day in body["days"]] == ["2026-09-09", "2026-09-10"]
    days = {day["date"]: day for day in body["days"]}
    assert days["2026-09-09"]["usage"]["totals"]["tokens_out"] == 10
    assert days["2026-09-10"]["usage"]["totals"] is None


async def test_every_day_and_both_breakdowns_add_up_to_the_summary(
    ledger_db, ledger_store, admin_token
):
    users = ["owner-one", "owner-two"]
    models = ["model-a", "model-b", ""]
    for index in range(6):
        await _turn(
            ledger_db,
            ledger_store,
            user_id=users[index % 2],
            model=models[index % 3],
            created_at=datetime(2026, 9, 9, tzinfo=UTC) + timedelta(days=index % 2, hours=index),
        )
    async with _client(ledger_store) as client:
        body = (await client.get("/admin/agent/usage", params=WINDOW, headers=admin_token)).json()
        filtered = (
            await client.get(
                "/admin/agent/usage", params={**WINDOW, "user_id": "owner-two"}, headers=admin_token
            )
        ).json()
    summary = body["summary"]
    assert summary["run_count"] == 6
    assert summary["totals"]["tokens_out"] == 60
    assert sum(day["usage"]["totals"]["tokens_out"] for day in body["days"]) == 60
    for grouped in (body["by_user"], body["by_model"]):
        shown = sum(group["usage"]["run_count"] for group in grouped["groups"])
        rest = grouped["other"]["usage"]["run_count"] if grouped["other"] else 0
        assert shown + rest == 6
    assert {group["key"] for group in body["by_model"]["groups"]} == {"model-a", "model-b", None}
    # An exact filter selects only that group.
    assert filtered["summary"]["run_count"] == 3
    assert filtered["by_user"]["groups"][0]["key"] == "owner-two"


async def test_more_runs_than_one_batch_holds_are_summed(
    ledger_db, ledger_store, admin_token, monkeypatch
):
    for minute in range(5):
        await _turn(ledger_db, ledger_store, created_at=START + timedelta(minutes=minute))
    # Nothing is stored yet, so the runs are read as rows, two at a time.
    monkeypatch.setitem(window_usage.__kwdefaults__, "max_runs", 2)
    async with _client(ledger_store) as client:
        body = (await client.get("/admin/agent/usage", params=WINDOW, headers=admin_token)).json()
    assert (body["summary"]["run_count"], body["summary"]["totals"]["tokens_out"]) == (5, 50)


async def test_the_runs_and_their_usage_come_from_one_read_view(
    ledger_db, ledger_store, admin_token, monkeypatch
):
    """A run selected as active is never summed with events written after the read began."""
    job = await _create_job(ledger_store, user_id="owner-one", model="model-a")
    attempt_id = await _attempt(ledger_db, job, events=[("message", report("msg_1"))])
    await _settle(ledger_db, [job["id"]], START, state="running")

    queries = ledger_store.admin_usage
    original = queries._attempt_usage
    ready = asyncio.Event()
    updated = asyncio.Event()

    async def usage_after_update(conn, **kwargs):
        ready.set()
        await updated.wait()
        return await original(conn, **kwargs)

    monkeypatch.setattr(queries, "_attempt_usage", usage_after_update)
    async with _client(ledger_store) as client:
        request = asyncio.create_task(
            client.get("/admin/agent/usage", params=WINDOW, headers=admin_token)
        )
        await ready.wait()
        async with ledger_db.acquire() as conn:
            await conn.execute(
                "UPDATE agent_jobs SET state = 'succeeded', native_turn_no = 1 WHERE id = $1",
                job["id"],
            )
            await conn.execute(
                "INSERT INTO agent_job_events (job_id, attempt_id, seq, event_type, payload)"
                " VALUES ($1, $2, 2, 'message', $3::jsonb)",
                job["id"],
                attempt_id,
                json.dumps(report("msg_2")),
            )
        updated.set()
        response = await request
    summary = response.json()["summary"]
    pair = (summary["active_runs"], summary["totals"]["tokens_out"])
    assert pair in {(1, 10), (0, 20)}, pair


async def test_a_stale_rollup_is_reduced_again_and_stored(ledger_db, ledger_store, admin_token):
    job = await _create_job(ledger_store, user_id="owner-one", model="model-a")
    attempt_id = await _attempt(ledger_db, job, events=[("message", report("msg_1"))])
    await _settle(ledger_db, [job["id"]], START)
    async with _client(ledger_store) as client:
        await client.get("/admin/agent/usage", params=WINDOW, headers=admin_token)
        async with ledger_db.acquire() as conn:
            await conn.execute(
                "INSERT INTO agent_job_events (job_id, attempt_id, seq, event_type, payload)"
                " VALUES ($1, $2, 2, 'message', $3::jsonb)",
                job["id"],
                attempt_id,
                json.dumps(report("msg_2", output=5)),
            )
        body = (await client.get("/admin/agent/usage", params=WINDOW, headers=admin_token)).json()
    assert body["summary"]["totals"]["tokens_out"] == 15
    async with ledger_db.acquire() as conn:
        assert (
            await conn.fetchval(
                "SELECT event_seq FROM agent_attempt_thread_stats WHERE attempt_id = $1", attempt_id
            )
            == 2
        )


async def _run_at(db, store, created_at: datetime, *, user_id: str = "owner-one") -> dict:
    job = await _create_job(store, user_id=user_id, model="model-a")
    await _settle(db, [job["id"]], created_at)
    return job


async def test_batches_partition_exactly_the_runs_the_cohort_selects(ledger_db, ledger_store):
    """Batches read every selected run once, in order, with its attempts' usage.

    A Fork's copy and another owner's run are not counted.
    """
    day = datetime(2026, 9, 1, tzinfo=UTC)
    until = day + timedelta(days=3, hours=18)
    first = await _run_at(ledger_db, ledger_store, day + timedelta(hours=10))
    others = [
        await _run_at(ledger_db, ledger_store, day + timedelta(days=1, hours=8)),
        await _run_at(ledger_db, ledger_store, day + timedelta(days=1, hours=9)),
        await _run_at(ledger_db, ledger_store, day + timedelta(days=2, hours=12)),
    ]
    attempt_id = await _attempt(ledger_db, first, events=[("message", report("msg-first"))])
    copy = await _run_at(ledger_db, ledger_store, day - timedelta(days=5))
    async with ledger_db.acquire() as conn:
        await conn.execute(
            "UPDATE agent_jobs SET fork_source_job_id = $2 WHERE id = $1", copy["id"], first["id"]
        )
    await _run_at(ledger_db, ledger_store, day - timedelta(days=9), user_id="owner-two")
    await _run_at(ledger_db, ledger_store, until)

    async def batches(**changes) -> list[tuple[list[dict], list[dict]]]:
        arguments = {
            "since": day - timedelta(days=30),
            "until": until,
            "user_id": "owner-one",
            "thread_ids": None,
            "max_runs": 2,
            "max_attempts": MAX_USAGE_ATTEMPTS,
            "deadline": time.monotonic() + 30,
            **changes,
        }
        return [batch async for batch in ledger_store.admin_usage.batched_selection(**arguments)]

    read = await batches()
    assert [len(cohort) for cohort, _ in read] == [2, 2]
    assert [row["id"] for cohort, _ in read for row in cohort] == [
        first["id"],
        *(job["id"] for job in others),
    ]
    (rows,) = [rows for _, rows in read if rows]
    assert [(row["job_id"], row["attempt_id"], row["rollup"].output_tokens) for row in rows] == [
        (first["id"], attempt_id, 10)
    ]
    only = await batches(thread_ids=[others[0]["thread_id"]])
    assert [row["id"] for cohort, _ in only for row in cohort] == [others[0]["id"]]
    # Too many attempts in even the smallest batch is refused, never trimmed.
    with pytest.raises(admin_queries.UsageQueryTooLarge):
        await batches(max_attempts=0)
    with pytest.raises(admin_queries.UsageQueryUnavailable):
        await batches(deadline=time.monotonic() - 1)


async def _window(store, *, max_runs: int = MAX_USAGE_RUNS) -> WindowUsage:
    since, until = datetime(2026, 9, 9, tzinfo=UTC), datetime(2026, 9, 11, tzinfo=UTC)
    return await window_usage(store.admin_usage, since=since, until=until, max_runs=max_runs)


def _page_of(prepared: list[Prepared]) -> dict:
    """What the Usage page says of these runs, from one reduction of all of them."""
    since, until = (datetime.fromisoformat(WINDOW[edge]) for edge in ("since", "until"))
    return {
        "summary": aggregate_prepared(prepared).model_dump(mode="json"),
        "days": [
            day.model_dump(mode="json")
            for day in days_of(prepared, buckets=day_buckets(since=since, until=until))
        ],
        "by_user": breakdown(prepared, dimension="user_id").model_dump(mode="json"),
        "by_model": breakdown(prepared, dimension="model").model_dump(mode="json"),
    }


async def _assert_the_page_adds_up(db, store, headers, **filters: str) -> dict:
    """The page's sums equal one reduction of every run that ``filters`` selects."""
    async with _client(store) as client:
        answer = await client.get(
            "/admin/agent/usage", params={**WINDOW, **filters}, headers=headers
        )
    page = answer.json()
    runs = await _every_run(db, store)
    selected = [run for run in runs if all(run[0][k] == v for k, v in filters.items())]
    assert {name: page[name] for name in ("summary", "days", "by_user", "by_model")} == _page_of(
        selected
    )
    return page


def _reported(index: int) -> dict:
    """One of the shapes an agent's report takes: whole, without a counter, wide, or none."""
    usage = {
        "input_tokens": 100 + index,
        "output_tokens": 10 + index,
        "cache_read_input_tokens": 1000 + index,
        "cache_creation_input_tokens": index,
    }
    if index % 5 == 0:
        usage["reasoning_output_tokens"] = 1 + index
    if index % 5 == 1:
        del usage["cache_creation_input_tokens"]
    if index % 5 == 2:
        usage = {"output_tokens": 7}
    if index % 5 == 3:
        usage["output_tokens"] = 10**25 + index
    payload = {"text": "Working.", "usage_id": f"msg-{index}"}
    return payload if index % 5 == 4 else {**payload, "usage": usage}


async def _mixed_runs(db, store) -> list[int]:
    """Runs of four owners, one unnamed, in every state and runtime, with up to three attempts.

    Their models, repositories and times are drawn at random.
    """
    draw = random.Random(20260909)
    attempts = []
    for index in range(48):
        owner = ("owner-0", "owner-1", "owner-2", "")[index % 4]
        model = draw.choice(("model-a", "model-b", "Modèle", ""))
        repo = draw.choice(("org/one", "org/two"))
        job = await _create_job(store, user_id=owner, model=model, repo=repo)
        for attempt_no in range(1, index % 7 % 4 + 1):
            step = index + attempt_no
            # An attempt whose agent never wrote an event has no stored usage to be stale.
            events = [] if step % 6 == 0 else [("message", _reported(step))]
            attempts.append(await _attempt(db, job, attempt_no=attempt_no, events=events))
        state = ("succeeded", "failed", "cancelled", "running", "queued")[index % 5]
        created_at = datetime(2026, 9, 9, tzinfo=UTC) + timedelta(
            microseconds=draw.randrange(2 * 86_400_000_000)
        )
        await _settle(db, [job["id"]], created_at, state=state)
        runtime = ("claude-code", "codex", "pi", "opencode")[index // 4 % 4]
        async with db.acquire() as conn:
            await conn.execute(
                "UPDATE agent_jobs SET runtime = $2 WHERE id = $1", job["id"], runtime
            )
    return attempts


async def test_the_usage_page_adds_up_to_one_reduction_of_every_run(
    ledger_db, ledger_store, admin_token
):
    """Before the runs' usage is stored, once it is, and when some of it is no longer current."""
    attempts = await _mixed_runs(ledger_db, ledger_store)
    since, until = datetime(2026, 9, 9, tzinfo=UTC), datetime(2026, 9, 11, tzinfo=UTC)
    await _turn(ledger_db, ledger_store, user_id="owner-at-start", created_at=since)
    # A Fork's copy, a run just before the window and one at its end count for nobody.
    outside = {
        "owner-copy": START,
        "owner-before": since - timedelta(microseconds=1),
        "owner-at-end": until,
    }
    left_out = {
        owner: await _turn(ledger_db, ledger_store, user_id=owner, created_at=created_at)
        for owner, created_at in outside.items()
    }
    # Their usage is stored and current, so only the window and the copy's mark leave them out.
    for owner in outside:
        stored = await window_usage(
            ledger_store.admin_usage,
            since=since - timedelta(days=1),
            until=until + timedelta(days=1),
            user_id=owner,
        )
        assert stored.summary.run_count == stored.batches == 1
    async with ledger_db.acquire() as conn:
        await conn.execute(
            "UPDATE agent_jobs SET fork_source_job_id = (SELECT id FROM agent_jobs WHERE id <> $1"
            " LIMIT 1) WHERE id = $1",
            left_out["owner-copy"]["id"],
        )

    first = await _window(ledger_store, max_runs=9)
    assert first.batches > 1
    # That read stored what it reduced, so the database now sums every run.
    second = await _window(ledger_store)
    assert second.batches == 0
    assert replace(first, batches=0) == second
    page = await _assert_the_page_adds_up(ledger_db, ledger_store, admin_token)
    assert page["summary"] == second.summary.model_dump(mode="json")
    for filters in (
        {"user_id": "owner-1"},
        {"model": "Modèle"},
        {"runtime": "codex"},
        {"repo": "org/two"},
        {"user_id": "owner-2", "model": "model-b", "runtime": "pi", "repo": "org/one"},
    ):
        await _assert_the_page_adds_up(ledger_db, ledger_store, admin_token, **filters)
    owners = {group["key"] for group in page["by_user"]["groups"]}
    assert owners == {"owner-0", "owner-1", "owner-2", None, "owner-at-start"}
    # The runs cover every status, a sum wider than a bigint and a counter some reports lack.
    assert all(page["summary"]["status_counts"].values()), page["summary"]
    assert page["summary"]["active_runs"] > 0
    assert page["summary"]["totals"]["tokens_out"] > 2**63
    assert page["summary"]["unknown_rows"]["cache_write"] > 0
    assert page["summary"]["totals"]["reasoning"] > 0

    async with ledger_db.acquire() as conn:
        # One reporting attempt of each of five runs, so that each run differs in one way.
        stored = await conn.fetch(
            "SELECT DISTINCT ON (a.job_id) a.id, s.rollup->'output_tokens' AS output"
            " FROM agent_attempt_thread_stats s"
            " JOIN agent_attempts a ON a.id = s.attempt_id"
            " WHERE a.id = ANY($1::bigint[]) AND s.rollup->'saw_usage' = 'true'"
            " AND s.rollup->'output_tokens' < '1000' ORDER BY a.job_id, a.id LIMIT 5",
            attempts,
        )
        missing, older, malformed, behind, emptied = (row["id"] for row in stored)
        await conn.execute("DELETE FROM agent_attempt_thread_stats WHERE attempt_id = $1", missing)
        await conn.execute(
            "UPDATE agent_attempt_thread_stats SET reducer_version = 1,"
            " rollup = rollup || '{\"output_tokens\": 999999}' WHERE attempt_id = $1",
            older,
        )
        await conn.execute(
            "UPDATE agent_attempt_thread_stats SET rollup = '{}' WHERE attempt_id = $1", malformed
        )
        await conn.execute(
            "INSERT INTO agent_job_events (job_id, attempt_id, seq, event_type, payload)"
            " SELECT job_id, id, 2, 'message', $2::jsonb FROM agent_attempts WHERE id = $1",
            behind,
            json.dumps(report("msg-later", output=5000)),
        )
        # Without its events an attempt reported nothing, whatever is stored for it.
        await conn.execute("DELETE FROM agent_job_events WHERE attempt_id = $1", emptied)
    third = await _window(ledger_store)
    assert third.batches == 1
    # Only the later report and the deleted one changed what the runs add up to.
    changed = 5000 - int(stored[-1]["output"])
    assert third.summary.totals.tokens_out == second.summary.totals.tokens_out + changed
    await _assert_the_page_adds_up(ledger_db, ledger_store, admin_token)


async def test_a_call_without_its_cache_counters_leaves_the_input_unknown_everywhere(
    ledger_db, ledger_store, admin_token
):
    """The turn's own usage and both Usage pages count input alike."""
    job = await _create_job(ledger_store, user_id="owner-one", model_connection_id=CONNECTION_ID)
    first = report("msg_1")
    del first["usage"]["cache_read_input_tokens"], first["usage"]["cache_creation_input_tokens"]
    events = [("message", first), ("message", report("msg_2", output=9))]
    await _attempt(ledger_db, job, events=events)
    await _settle(ledger_db, [job["id"]], START, state="cancelled")

    async with _client(ledger_store, owner="owner-one") as client:
        turn = await client.get(f"/v1/agent/jobs/{job['id']}/usage")
        mine = await client.get("/v1/agent/usage/tokens", params={"range": "all"})
    assert turn.json()["runtime"]["normalized_input_tokens"] is None
    summed = await _window(ledger_store)
    # The reads before stored the turn's usage, so the database summed it.
    assert summed.batches == 0
    page = await _assert_the_page_adds_up(ledger_db, ledger_store, admin_token)
    for summary in (mine.json()["summary"], page["summary"]):
        assert (summary["totals"]["tokens_in"], summary["totals"]["tokens_out"]) == (None, 19)
        assert summary["unknown_rows"]["tokens_in"] == 1


async def test_only_the_runs_the_database_cannot_sum_are_read(ledger_db, ledger_store):
    """The sums come first; then a run with a stale attempt comes whole, its other one included."""
    current = await _turn(ledger_db, ledger_store, user_id="owner-one")
    retried = await _create_job(ledger_store, user_id="owner-one", model="model-a")
    for attempt_no in (1, 2):
        events = [("message", report(f"msg-{attempt_no}"))]
        await _attempt(ledger_db, retried, attempt_no=attempt_no, events=events)
    await _settle(ledger_db, [retried["id"]], START)
    await _window(ledger_store)
    async with ledger_db.acquire() as conn:
        await conn.execute(
            "DELETE FROM agent_attempt_thread_stats s USING agent_attempts a"
            " WHERE a.id = s.attempt_id AND a.job_id = $1 AND a.attempt_no = 2",
            retried["id"],
        )

    async def parts(**changes):
        arguments = {
            "since": START - timedelta(hours=1),
            "until": START + timedelta(hours=1),
            "max_runs": MAX_USAGE_RUNS,
            "max_attempts": MAX_USAGE_ATTEMPTS,
            "deadline": time.monotonic() + 30,
            **changes,
        }
        return [part async for part in ledger_store.admin_usage.run_sums(**arguments)]

    (sums, *none), (no_sums, cohort, rows) = await parts()
    assert none == [[], []] and no_sums == []
    assert {(row["level"], row["key"], row["run_count"]) for row in sums} == {
        ("all", None, 1),
        ("user_id", "owner-one", 1),
        ("model", "model-a", 1),
        ("day", "2026-09-09", 1),
    }
    assert [row["id"] for row in cohort] == [retried["id"]] != [current["id"]]
    assert [(row["attempt_no"], row["rollup"].saw_usage) for row in rows] == [(1, True), (2, True)]
    # Read once, it is stored: nothing is left to reduce.
    ((sums, *none),) = await parts()
    assert none == [[], []] and [row["run_count"] for row in sums] == [2] * 4

    with pytest.raises(admin_queries.UsageQueryUnavailable):
        await parts(deadline=time.monotonic() - 1)


async def test_a_read_past_its_deadline_keeps_what_it_reduced(ledger_db, ledger_store):
    """So the next read has less to reduce, and a window too large for one read is read in the end."""
    for minute in range(3):
        await _turn(ledger_db, ledger_store, created_at=START + timedelta(minutes=minute))
    window = {"since": START, "until": START + timedelta(days=1), "max_runs": 1}
    queries = ledger_store.admin_usage
    batches, reduced = queries._batches, 0

    async def one_batch(*args, **kwargs):
        nonlocal reduced
        async for batch in batches(*args, **kwargs):
            yield batch
            reduced += 1
            raise admin_queries.UsageQueryUnavailable

    queries._batches = one_batch
    for _ in range(3):
        with pytest.raises(admin_queries.UsageQueryUnavailable):
            await window_usage(queries, **window)
    usage = await window_usage(queries, **window)
    assert (reduced, usage.batches, usage.summary.run_count) == (3, 0, 3)


async def test_a_range_too_large_for_one_read_is_read_when_opened_again(
    ledger_db, ledger_store, monkeypatch
):
    """Every read here ends early, waiting behind other large reads, until little is left."""
    monkeypatch.setattr(usage_batches, "_SLOTS", asyncio.Semaphore(0))
    for minute in range(5):
        await _turn(ledger_db, ledger_store, created_at=START + timedelta(minutes=minute))
    window = {"since": START, "until": START + timedelta(days=1), "max_runs": 1}
    queries = ledger_store.admin_usage
    stored = []
    for _ in range(2):
        with pytest.raises(admin_queries.UsageQueryUnavailable):
            await window_usage(queries, **window, deadline_s=1)
        stored.append(await ledger_db.fetchval("SELECT count(*) FROM agent_attempt_thread_stats"))
        # Its view of the database is closed with it, not when the generator is collected.
        assert ledger_db.get_idle_size() == ledger_db.get_size()
    usage = await window_usage(queries, **window)
    assert (stored, usage.batches, usage.summary.run_count) == ([2, 4], 1, 5)


async def test_the_sums_may_run_until_the_deadline_and_no_longer(ledger_db, ledger_store):
    """The one statement over the window has the read's deadline; the others keep five seconds."""
    since, until = START, START + timedelta(days=1)
    async with read_view(ledger_db) as conn:
        await ledger_store.admin_usage._current_sums(
            conn, (since, until, None, None, None, None), deadline=time.monotonic() + 30
        )
        assert await conn.fetchval("SHOW statement_timeout") == "5s"

    async with ledger_db.acquire() as conn, conn.transaction():
        await conn.execute("LOCK TABLE agent_attempt_thread_stats IN ACCESS EXCLUSIVE MODE")
        started = time.monotonic()
        with pytest.raises(admin_queries.UsageQueryUnavailable):
            await window_usage(ledger_store.admin_usage, since=since, until=until, deadline_s=0.3)
        assert time.monotonic() - started < 4

"""Execution reads, against a real database.

The unit tier drives these through fakes, so it pins what the *code* does with
rows it is handed. What only Postgres can settle:

- **The scoping is in the query.** `list_thread_events_after` and
  `thread_stats` answer ``None`` for a job that is not the caller's --
  the same answer they give for a job that does not exist, which is what stops
  the difference between the two from being observable.
- **The aggregate reads are scoped too.** `thread_stats` joins the thread
  through the same owner check as the event read, so a stranger's summary is
  as unavailable as their transcript. It refreshes only stale attempt rollups.
- **Payloads survive the round trip.** `list_thread_events_after` keeps them,
  because reconstructing what an earlier turn did needs the tool inputs, and
  JSONB comes back as text from a bare fetch -- the read decodes it.

Setup goes through the store: a job and its claim are ConversationCommands' and
AttemptCommands' to create, and neither has moved. The assertions go through
this repository.
"""

from __future__ import annotations

import gc
import json
import random
import time
import tracemalloc
from dataclasses import replace
from itertools import pairwise

import pytest
import pytest_asyncio
from tests.support.agent_jobs import claim_job as _claim, create_job as _create_job
from tests.support.db import db as db, db_config
from tests.support.execution_queries import (
    MeasuredPool as _MeasuredPool,
    new_measurements as _new_measurements,
)
from tests.support.follow_ups import append_follow_up
from tests.support.usage import job_usage_inputs

from cloud_agent.domain.execution import JobStreamState
from cloud_agent.domain.thread_stats import ATTEMPT_ROLLUP_VERSION
from cloud_agent.storage.assembly import Storage
from cloud_agent.storage.repositories.execution_queries import (
    THREAD_STATS_EVENT_PAGE_SIZE,
    PostgresExecutionQueries,
)

pytestmark = [pytest.mark.dbtest, pytest.mark.asyncio]

_OWNER = "user-1"
_OTHER = "user-2"


@pytest_asyncio.fixture
async def store(db):
    """Everything this test needs, to create a job, claim it and append."""
    return Storage(db)


@pytest_asyncio.fixture
async def queries(db):
    """The capability under test, on the repository that owns it."""
    return PostgresExecutionQueries(db)


async def _running_job(store: Storage, **overrides):
    """A job with one live claim and two appended events."""
    job = await _create_job(store, user_id=_OWNER, **overrides)
    claim = await _claim(store, worker_id="w1", lease_ttl_seconds=60)
    assert claim is not None
    for seq, text in enumerate(["first", "second"], start=1):
        await store.attempt_commands.append_event(
            attempt_id=claim["attempt_id"],
            lease_generation=claim["lease_generation"],
            event_type="message",
            payload={"text": text, "seq": seq},
        )
    return job, claim


# ── Thread and job event reads ────────────────────────────────────────


async def test_a_stream_page_is_current_and_scoped_to_the_owner(
    store: Storage, queries: PostgresExecutionQueries, db
) -> None:
    """A wake-up's read: the next events and how the owned job stands, or nothing."""
    job, _ = await _running_job(store)

    page = await queries.job_stream_page(job_id=job["id"], user_id=_OWNER, after_id=0, limit=500)
    assert page is not None
    events, state = page
    assert [event["payload_json"] for event in events] == [
        '{"seq": 1, "text": "first"}',
        '{"seq": 2, "text": "second"}',
    ]
    assert state == JobStreamState("running", None)
    first, second = events
    page_of_one = await queries.job_stream_page(
        job_id=job["id"], user_id=_OWNER, after_id=0, limit=1
    )
    assert page_of_one == ([first], state)
    after_first = await queries.job_stream_page(
        job_id=job["id"], user_id=_OWNER, after_id=first["id"], limit=500
    )
    assert after_first == ([second], state)
    # Nothing new still says how the job stands; a stranger, or no job, gets nothing.
    caught_up = await queries.job_stream_page(
        job_id=job["id"], user_id=_OWNER, after_id=second["id"], limit=500
    )
    assert caught_up == ([], state)
    assert (
        await queries.job_stream_page(job_id=job["id"], user_id=_OTHER, after_id=0, limit=500)
        is None
    )
    assert (
        await queries.job_stream_page(job_id="ajob_missing", user_id=_OWNER, after_id=0, limit=500)
        is None
    )

    finished = await _create_job(store, user_id=_OWNER)
    async with db.acquire() as conn:
        await conn.execute(
            "UPDATE agent_jobs SET state = 'succeeded', native_turn_no = 1, "
            "published_pr_url = $2 WHERE id = $1",
            finished["id"],
            "https://example.test/pr/42",
        )
    assert await queries.job_stream_page(
        job_id=finished["id"], user_id=_OWNER, after_id=0, limit=500
    ) == ([], JobStreamState("succeeded", "https://example.test/pr/42"))


async def test_the_thread_read_answers_nothing_for_a_stranger(
    store: Storage, queries: PostgresExecutionQueries
) -> None:
    """Absence and refusal are the same answer, which callers rely on."""
    job, _ = await _running_job(store)

    assert await queries.list_thread_events_after(job_id=job["id"], user_id=_OWNER) is not None
    assert await queries.list_thread_events_after(job_id=job["id"], user_id=_OTHER) is None
    assert await queries.list_thread_events_after(job_id="ajob_missing", user_id=_OWNER) is None


async def test_the_thread_read_returns_decoded_payloads_in_order(
    store: Storage, queries: PostgresExecutionQueries
) -> None:
    """A payload is JSONB, and reconstructing a turn needs it decoded."""
    job, _ = await _running_job(store)

    events = await queries.list_thread_events_after(job_id=job["id"], user_id=_OWNER)

    assert events is not None
    assert [event["payload"]["text"] for event in events] == ["first", "second"]
    assert [event["seq"] for event in events] == [1, 2]


async def test_the_thread_read_pages_by_event_id(
    store: Storage, queries: PostgresExecutionQueries
) -> None:
    """``after_id`` is the caller's cursor into a long thread."""
    job, _ = await _running_job(store)
    everything = await queries.list_thread_events_after(job_id=job["id"], user_id=_OWNER)
    assert everything is not None and len(everything) == 2

    after_first = await queries.list_thread_events_after(
        job_id=job["id"], user_id=_OWNER, after_id=everything[0]["id"]
    )

    assert after_first is not None
    assert [event["payload"]["text"] for event in after_first] == ["second"]


async def test_the_thread_read_pages_identically_when_other_threads_interleave(
    db, store: Storage, queries: PostgresExecutionQueries
) -> None:
    """Every page is the same rows in the same order as one unpaged read.

    A stranger's thread is created between this thread's turns, so its events
    interleave in the id range, and the thread's own events span turns
    (jobs) -- exactly the shape the page-ids-first statement must not distort
    (issue #810).
    """
    parent, parent_claim = await _running_job(store)
    stranger_job, stranger_claim = await _running_job(store)
    assert stranger_claim is not None and stranger_job["id"] == stranger_claim["id"]
    turns = [parent]
    # The parent's turn must go terminal before a follow-up can claim;
    # "failed" is terminal without the native-context settlement "succeeded"
    # requires, which this read never exercises.
    await store.attempt_commands.transition(
        job_id=parent["id"],
        attempt_id=parent_claim["attempt_id"],
        lease_generation=parent_claim["lease_generation"],
        from_states=("running",),
        to_state="failed",
    )
    for number in range(2, 5):
        follow_up = await append_follow_up(
            db, parent_job_id=turns[-1]["id"], user_id=_OWNER, prompt=f"turn {number}"
        )
        assert follow_up is not None
        claim = await _claim(
            store,
            worker_id=f"w{number}",
            lease_ttl_seconds=60,
            host="runner-a",
        )
        assert claim is not None and claim["id"] == follow_up["id"]
        for seq in range(1, 4):
            await store.attempt_commands.append_event(
                attempt_id=claim["attempt_id"],
                lease_generation=claim["lease_generation"],
                event_type="message",
                payload={"text": f"t{number}-{seq}", "seq": seq},
            )
        await store.attempt_commands.transition(
            job_id=follow_up["id"],
            attempt_id=claim["attempt_id"],
            lease_generation=claim["lease_generation"],
            from_states=("running",),
            to_state="failed",
        )
        turns.append(follow_up)
    # Extra events on the stranger's job, interleaved after this thread's.
    for seq in range(3, 8):
        await store.attempt_commands.append_event(
            attempt_id=stranger_claim["attempt_id"],
            lease_generation=stranger_claim["lease_generation"],
            event_type="message",
            payload={"text": f"stranger-{seq}", "seq": seq},
        )

    pages: list[dict] = []
    after = 0
    while True:
        page = await queries.list_thread_events_after(
            job_id=parent["id"], user_id=_OWNER, after_id=after, limit=4
        )
        if page is None or not page:
            break
        pages.extend(page)
        after = page[-1]["id"]
    everything = await queries.list_thread_events_after(job_id=parent["id"], user_id=_OWNER)
    assert everything is not None
    # Paged reads reconstruct exactly the unpaged read: no missing, no
    # duplicate, no stranger row, same order.
    assert [event["id"] for event in pages] == [event["id"] for event in everything]
    assert [event["payload"]["text"] for event in everything] == [
        "first",
        "second",
        "t2-1",
        "t2-2",
        "t2-3",
        "t3-1",
        "t3-2",
        "t3-3",
        "t4-1",
        "t4-2",
        "t4-3",
    ]
    assert {event["job_id"] for event in everything} == {turn["id"] for turn in turns}


async def test_any_cursor_pages_the_thread_like_one_ordered_read(
    db, store: Storage, queries: PostgresExecutionQueries
) -> None:
    """Every page is its slice of the whole thread read in id order.

    The page's ids are picked per turn, under a cap taken from the cursor's
    turn onwards, and then merged. So the turns here write in shuffled id
    order, earlier turns after later ones, with a stranger's events between
    theirs. One turn has no events, and the others are longer and shorter
    than the pages. Cursors land on the thread's ids, beside them, on the
    stranger's and past both ends.
    """
    rng = random.Random(1225)
    root = await _create_job(store, user_id=_OWNER)
    stranger = await _create_job(store, user_id=_OTHER)
    async with db.acquire() as conn:
        await conn.execute(
            "INSERT INTO agent_jobs (id, thread_id, user_id, parent_job_id, turn_no, "
            "native_turn_no, task_prompt, runtime, model, state) "
            "SELECT 'paged_' || n, $1, $2, $3, n, n, 'turn ' || n, 'codex', 'model', "
            "'succeeded' FROM generate_series(2, 6) n",
            root["thread_id"],
            _OWNER,
            root["id"],
        )
        attempts = {
            row["job_id"]: row["id"]
            for row in await conn.fetch(
                "INSERT INTO agent_attempts (job_id, thread_id, attempt_no, lease_owner, "
                "lease_generation, lease_expires_at, status, finished_at) "
                "SELECT id, thread_id, 1, 'runner', 1, now(), 'finished', now() "
                "FROM agent_jobs WHERE thread_id = ANY($1::text[]) RETURNING id, job_id",
                [root["thread_id"], stranger["thread_id"]],
            )
        }
        sizes = {root["id"]: 9, "paged_2": 23, "paged_3": 1, "paged_4": 0, "paged_5": 31}
        sizes |= {"paged_6": 4, stranger["id"]: 25}
        writers = [job for job, size in sizes.items() for _ in range(size)]
        rng.shuffle(writers)
        seqs = dict.fromkeys(sizes, 0)
        rows = []
        for number, job in enumerate(writers):
            seqs[job] += 1
            rows.append((job, attempts[job], seqs[job], json.dumps({"n": number})))
        await conn.executemany(
            "INSERT INTO agent_job_events (job_id, attempt_id, seq, event_type, payload) "
            "VALUES ($1, $2, $3, 'message', $4)",
            rows,
        )
        everything = [
            {**dict(row), "payload": json.loads(row["payload"])}
            for row in await conn.fetch(
                "SELECT e.id, e.job_id, j.turn_no, e.attempt_id, e.seq, e.event_type, "
                "e.payload, e.created_at FROM agent_job_events e "
                "JOIN agent_jobs j ON j.id = e.job_id WHERE j.thread_id = $1 ORDER BY e.id",
                root["thread_id"],
            )
        ]
        strangers = await conn.fetchval(
            "SELECT array_agg(id) FROM agent_job_events WHERE job_id = $1", stranger["id"]
        )
    ids = [event["id"] for event in everything]
    assert len(ids) == 68
    # The premise: the turns interleave with each other and with the stranger.
    switches = sum(a["job_id"] != b["job_id"] for a, b in pairwise(everything))
    assert switches >= len({event["job_id"] for event in everything})
    assert any(ids[0] < stranger_id < ids[-1] for stranger_id in strangers)

    cursors = [0, ids[0] - 1, ids[-1], max(ids[-1], *strangers) + 1]
    cursors += rng.sample(ids, 24) + rng.sample(strangers, 8)
    cursors += [cursor + 1 for cursor in rng.sample(ids, 8)]
    for cursor in cursors:
        limit = rng.choice((1, 2, 3, 4, 5, 9, 10, 23, 31, 32, 100))
        page = await queries.list_thread_events_after(
            job_id=root["id"], user_id=_OWNER, after_id=cursor, limit=limit
        )
        expected = [event for event in everything if event["id"] > cursor][:limit]
        assert page == expected, (cursor, limit)

    walked: list[dict] = []
    cursor = 0
    while page := await queries.list_thread_events_after(
        job_id="paged_5", user_id=_OWNER, after_id=cursor, limit=rng.randint(1, 12)
    ):
        walked.extend(page)
        cursor = page[-1]["id"]
    assert walked == everything


async def test_the_per_job_read_returns_the_same_turn(
    store: Storage, queries: PostgresExecutionQueries
) -> None:
    """The per-job read is scoped to the turn being watched, not the thread."""
    job, _ = await _running_job(store)

    events = await queries.list_events_after(job_id=job["id"])

    assert [event["payload"]["text"] for event in events] == ["first", "second"]


# ── Aggregates ────────────────────────────────────────────────────────


async def test_the_stats_inputs_answer_nothing_for_a_stranger(
    store: Storage, queries: PostgresExecutionQueries
) -> None:
    """The summary of a thread is as private as the thread."""
    job, _ = await _running_job(store)

    assert await queries.thread_stats(job_id=job["id"], user_id=_OWNER) is not None
    assert await queries.thread_stats(job_id=job["id"], user_id=_OTHER) is None


async def test_the_stats_read_persists_and_reuses_attempt_rollups(
    db, store: Storage, queries: PostgresExecutionQueries
) -> None:
    """One read reduces stale events and leaves a reusable attempt summary."""
    job, claim = await _running_job(store)

    result = await queries.thread_stats(job_id=job["id"], user_id=_OWNER)

    assert result is not None
    assert result["thread_id"] == job["thread_id"]
    assert result["stats"].turns == 1
    async with db.acquire() as conn:
        cached = await conn.fetchrow(
            "SELECT event_seq, reducer_version, rollup "
            "FROM agent_attempt_thread_stats WHERE attempt_id = $1",
            claim["attempt_id"],
        )
    assert cached is not None
    assert cached["event_seq"] == 2
    assert cached["reducer_version"] == ATTEMPT_ROLLUP_VERSION

    assert await store.attempt_commands.append_event(
        attempt_id=claim["attempt_id"],
        lease_generation=claim["lease_generation"],
        event_type="tool_use",
        payload={"id": "after-cache"},
    )
    refreshed = await queries.thread_stats(job_id=job["id"], user_id=_OWNER)
    assert refreshed is not None and refreshed["stats"].tool_calls == 1
    async with db.acquire() as conn:
        sequence = await conn.fetchval(
            "SELECT event_seq FROM agent_attempt_thread_stats WHERE attempt_id = $1",
            claim["attempt_id"],
        )
        await conn.execute(
            "UPDATE agent_attempt_thread_stats "
            "SET reducer_version = 999, rollup = '{\"invalid\":true}'::jsonb "
            "WHERE attempt_id = $1",
            claim["attempt_id"],
        )
    assert sequence == 3

    rebuilt = await queries.thread_stats(job_id=job["id"], user_id=_OWNER)
    assert rebuilt == refreshed
    async with db.acquire() as conn:
        assert (
            await conn.fetchval(
                "SELECT reducer_version FROM agent_attempt_thread_stats WHERE attempt_id = $1",
                claim["attempt_id"],
            )
            == ATTEMPT_ROLLUP_VERSION
        )


async def test_hundred_thousand_event_stats_reads_use_bounded_pages(db, store: Storage) -> None:
    """Cold and stale reductions stay bounded while preserving a fixed target.

    A stale read resumes from the state the last reduction stored and reads only
    the events after it; one without a usable state starts at the first event,
    in the same bounded pages.
    """
    job = await _create_job(store, user_id=_OWNER)
    claim = await _claim(store, worker_id="w1", lease_ttl_seconds=60)
    assert claim is not None
    async with db.acquire() as conn:
        await conn.execute(
            """
            INSERT INTO agent_job_events
                (job_id, attempt_id, seq, event_type, payload, created_at)
            SELECT $1,
                   $2,
                   n,
                   CASE n % 1000
                       WHEN 1 THEN 'tool_use'
                       WHEN 2 THEN 'tool_result'
                       WHEN 3 THEN 'message'
                       ELSE 'raw'
                   END,
                   CASE n % 1000
                       WHEN 1 THEN jsonb_build_object('id', 'tool-' || n::text)
                       WHEN 2 THEN jsonb_build_object(
                           'tool_use_id', 'tool-' || (n - 1)::text,
                           'is_error', n % 2000 = 2
                       )
                       WHEN 3 THEN jsonb_build_object(
                           'has_text', true,
                           'usage_id', 'response-' || n::text,
                           'usage', jsonb_build_object(
                               'input_tokens', 10,
                               'output_tokens', 5,
                               'cache_read_input_tokens', 2
                           )
                       )
                       ELSE '{}'::jsonb
                   END,
                   TIMESTAMPTZ '2026-01-01 00:00:00+00'
                       + n * INTERVAL '1 millisecond'
            FROM generate_series(1, 100000) AS generated(n)
            """,
            job["id"],
            claim["attempt_id"],
        )

    async def append_after_target_was_captured() -> None:
        async with db.acquire() as conn:
            await conn.execute(
                """
                INSERT INTO agent_job_events
                    (job_id, attempt_id, seq, event_type, payload, created_at)
                VALUES (
                    $1, $2, 100001, 'tool_use', '{"id":"concurrent"}'::jsonb,
                    TIMESTAMPTZ '2026-01-01 00:00:00+00'
                        + 100000 * INTERVAL '1 millisecond'
                )
                """,
                job["id"],
                claim["attempt_id"],
            )

    cold_counts = _new_measurements()
    measured = PostgresExecutionQueries(
        _MeasuredPool(
            db,
            cold_counts,
            after_first_event_page=append_after_target_was_captured,
        )
    )
    gc.collect()
    tracemalloc.start()
    started = time.perf_counter()
    try:
        cold = await measured.thread_stats(job_id=job["id"], user_id=_OWNER)
        cold_seconds = time.perf_counter() - started
        _, cold_peak_bytes = tracemalloc.get_traced_memory()
    finally:
        tracemalloc.stop()
    assert cold is not None
    assert cold_counts == {
        "queries": 102,
        "event_rows": 100_000,
        "event_pages": 100,
        "max_event_rows": THREAD_STATS_EVENT_PAGE_SIZE,
    }
    assert cold_peak_bytes < 16 * 1024 * 1024
    assert cold["stats"].tool_calls == 100
    assert cold["stats"].failed_tool_calls == 50
    assert cold["stats"].input_tokens == 1_000
    assert cold["stats"].output_tokens == 500
    async with db.acquire() as conn:
        assert (
            await conn.fetchval(
                "SELECT event_seq FROM agent_attempt_thread_stats WHERE attempt_id = $1",
                claim["attempt_id"],
            )
            == 100_000
        )

    # The cold read stored its reduction's state at the sequence it reached, so
    # the read after the concurrent append resumes there and reads that event.
    resumed_counts = _new_measurements()
    measured = PostgresExecutionQueries(_MeasuredPool(db, resumed_counts))
    gc.collect()
    tracemalloc.start()
    try:
        resumed = await measured.thread_stats(job_id=job["id"], user_id=_OWNER)
        _, resumed_peak_bytes = tracemalloc.get_traced_memory()
    finally:
        tracemalloc.stop()
    assert resumed is not None
    assert resumed_counts == {
        "queries": 3,
        "event_rows": 1,
        "event_pages": 1,
        "max_event_rows": 1,
    }
    assert resumed_peak_bytes < 16 * 1024 * 1024
    assert resumed["stats"] == replace(cold["stats"], tool_calls=101)
    async with db.acquire() as conn:
        assert (
            await conn.fetchval(
                "SELECT event_seq FROM agent_attempt_thread_stats WHERE attempt_id = $1",
                claim["attempt_id"],
            )
            == 100_001
        )
        # A row an earlier reducer wrote has no state to resume from.
        await conn.execute(
            "UPDATE agent_attempt_thread_stats SET state = NULL WHERE attempt_id = $1",
            claim["attempt_id"],
        )
        await conn.execute(
            """
            INSERT INTO agent_job_events
                (job_id, attempt_id, seq, event_type, payload, created_at)
            VALUES (
                $1, $2, 100002, 'tool_use', '{"id":"after-resume"}'::jsonb,
                TIMESTAMPTZ '2026-01-01 00:00:00+00' + 100000 * INTERVAL '1 millisecond'
            )
            """,
            job["id"],
            claim["attempt_id"],
        )

    stale_counts = _new_measurements()
    measured = PostgresExecutionQueries(_MeasuredPool(db, stale_counts))
    gc.collect()
    tracemalloc.start()
    try:
        stale = await measured.thread_stats(job_id=job["id"], user_id=_OWNER)
        _, stale_peak_bytes = tracemalloc.get_traced_memory()
    finally:
        tracemalloc.stop()
    assert stale is not None
    assert stale_counts == {
        "queries": 103,
        "event_rows": 100_002,
        "event_pages": 101,
        "max_event_rows": THREAD_STATS_EVENT_PAGE_SIZE,
    }
    assert stale_peak_bytes < 16 * 1024 * 1024
    assert stale["stats"] == replace(cold["stats"], tool_calls=102)
    async with db.acquire() as conn:
        assert (
            await conn.fetchval(
                "SELECT event_seq FROM agent_attempt_thread_stats WHERE attempt_id = $1",
                claim["attempt_id"],
            )
            == 100_002
        )

    warm_counts = _new_measurements()
    measured = PostgresExecutionQueries(_MeasuredPool(db, warm_counts))
    gc.collect()
    tracemalloc.start()
    started = time.perf_counter()
    try:
        warm = await measured.thread_stats(job_id=job["id"], user_id=_OWNER)
        warm_seconds = time.perf_counter() - started
        _, peak_bytes = tracemalloc.get_traced_memory()
    finally:
        tracemalloc.stop()

    assert warm == stale
    assert warm_counts == {
        "queries": 1,
        "event_rows": 0,
        "event_pages": 0,
        "max_event_rows": 0,
    }
    assert peak_bytes < 4 * 1024 * 1024
    assert warm_seconds < 2.0
    assert warm_seconds < cold_seconds


async def test_the_usage_inputs_and_telemetry_answer_for_their_job(
    db, store: Storage, queries: PostgresExecutionQueries
) -> None:
    """Three aggregates read the same turn from different tables."""
    job, claim = await _running_job(store)

    usage = await job_usage_inputs(db, job_id=job["id"])
    attempts = await queries.job_attempts_telemetry(job_id=job["id"])
    turn = await queries.job_turn_telemetry(job_id=job["id"], attempt_id=claim["attempt_id"])

    assert usage["job_ids"] == [job["id"]]
    assert [row["attempt_id"] for row in attempts] == [claim["attempt_id"]]
    assert turn is not None and turn["processes"] == []


async def test_turn_telemetry_answers_nothing_for_an_attempt_the_job_never_had(
    store: Storage, queries: PostgresExecutionQueries
) -> None:
    """An attempt id that is not this job's is not this job's telemetry."""
    job, claim = await _running_job(store)

    assert (
        await queries.job_turn_telemetry(job_id=job["id"], attempt_id=claim["attempt_id"] + 10_000)
        is None
    )


async def test_trajectory_timings_are_one_query_for_one_hundred_turns_and_match_detail(db) -> None:
    """Three retries per turn stay one SQL statement and retain old semantics."""
    import asyncpg

    thread_id = "athread_trajectory_batch"
    job_ids = [f"ajob_trajectory_{number:03d}" for number in range(1, 101)]
    async with db.acquire() as conn:
        await conn.execute(
            """
            INSERT INTO agent_threads (id, user_id, repo, title, execution_profile)
            VALUES ($1, $2, 'owner/name', 'Trajectory batch', 'trusted-v1')
            """,
            thread_id,
            _OWNER,
        )
        await conn.executemany(
            """
            INSERT INTO agent_jobs (
                id, thread_id, user_id, parent_job_id, turn_no,
                task_prompt, runtime, model, state
            )
            VALUES ($1, $2, $3, $4, $5, $6, 'codex', 'gpt-5', 'running')
            """,
            [
                (
                    job_id,
                    thread_id,
                    _OWNER,
                    job_ids[index - 1] if index else None,
                    index + 1,
                    f"turn {index + 1}",
                )
                for index, job_id in enumerate(job_ids)
            ],
        )
        await conn.execute(
            """
            INSERT INTO agent_attempts (
                job_id, thread_id, attempt_no, lease_owner, lease_generation,
                lease_expires_at, status, started_at, finished_at,
                continuity_mode, context_status
            )
            SELECT job.id, job.thread_id, attempt_no, 'worker-test', attempt_no,
                   NOW() + INTERVAL '1 hour',
                   CASE WHEN attempt_no = 3 THEN 'running' ELSE 'finished' END,
                   TIMESTAMPTZ '2026-10-20 12:00:00+00'
                       + job.turn_no * INTERVAL '1 minute'
                       + attempt_no * INTERVAL '5 seconds',
                   CASE WHEN attempt_no = 3 THEN NULL
                        ELSE TIMESTAMPTZ '2026-10-20 12:00:00+00'
                             + job.turn_no * INTERVAL '1 minute'
                             + attempt_no * INTERVAL '5 seconds'
                             + attempt_no * INTERVAL '1 second' END,
                   CASE WHEN attempt_no = 1 THEN NULL
                        WHEN attempt_no = 2 THEN 'warm_native' ELSE 'hot' END,
                   CASE WHEN attempt_no = 1 THEN 'new'
                        WHEN attempt_no = 2 THEN 'restored' ELSE 'live' END
            FROM agent_jobs job
            CROSS JOIN generate_series(1, 3) AS attempt_no
            WHERE job.thread_id = $1
            """,
            thread_id,
        )
        await conn.execute(
            """
            INSERT INTO agent_attempt_resources (
                attempt_id, job_id, sampler_version, tool_time_ms, tool_calls_truncated
            )
            SELECT id, job_id, 'shared-member-v1', attempt_no * 100,
                   attempt_no = 2
            FROM agent_attempts
            WHERE thread_id = $1 AND attempt_no <= 2
            """,
            thread_id,
        )
        await conn.execute(
            """
            INSERT INTO agent_tool_call_resources (
                attempt_id, call_seq, tool_use_id, tool_name, timing_source
            )
            SELECT id, 1, 'tool-' || id, 'Read',
                   CASE WHEN attempt_no = 1 THEN 'exact' ELSE 'message' END
            FROM agent_attempts
            WHERE thread_id = $1 AND attempt_no <= 2
            """,
            thread_id,
        )

    logged = []

    async def attach_query_logger(conn) -> None:
        conn.add_query_logger(logged.append)

    reading_pool = await asyncpg.create_pool(
        **db_config(),
        min_size=1,
        max_size=1,
        init=attach_query_logger,
    )
    try:
        batch_queries = PostgresExecutionQueries(reading_pool)
        requested = list(reversed(job_ids))
        result = await batch_queries.trajectory_timings(
            job_ids=requested, user_id=_OWNER, max_attempts=2_000
        )

        data_queries = [
            record.query
            for record in logged
            if not record.query.startswith("SELECT pg_advisory_unlock_all()")
        ]
        assert len(data_queries) == 1, data_queries
        assert "WITH requested AS MATERIALIZED" in data_queries[0]
        assert result["owned_count"] == 100
        assert result["attempt_count"] == 300
        assert len(result["attempts"]) == 300
        assert [row["job_id"] for row in result["attempts"][::3]] == requested
        assert [row["attempt_no"] for row in result["attempts"][:3]] == [1, 2, 3]
    finally:
        await reading_pool.close()

    representative = requested[0]
    old_attempts = await PostgresExecutionQueries(db).job_attempts_telemetry(job_id=representative)
    compact = [row for row in result["attempts"] if row["job_id"] == representative]
    assert [
        (
            row["attempt_id"],
            row["attempt_no"],
            row["continuity_mode"],
            row["context_status"],
            row["started_at"],
            row["finished_at"],
        )
        for row in compact
    ] == [
        (
            row["attempt_id"],
            row["attempt_no"],
            row["continuity_mode"],
            row["context_status"],
            row["started_at"],
            row["finished_at"],
        )
        for row in old_attempts
    ]
    for row in compact:
        detail = await PostgresExecutionQueries(db).job_turn_telemetry(
            job_id=representative, attempt_id=row["attempt_id"]
        )
        assert detail is not None
        calls = detail.get("tool_calls") or []
        assert row["tool_time_ms"] == detail.get("tool_time_ms")
        assert row["tool_calls_truncated"] is bool(detail.get("tool_calls_truncated"))
        assert row["tool_timing_exact"] is (
            bool(calls) and all(call["timing_source"] == "exact" for call in calls)
        )

    refused = await PostgresExecutionQueries(db).trajectory_timings(
        job_ids=[representative], user_id=_OTHER, max_attempts=2_000
    )
    assert refused == {"owned_count": 0, "attempt_count": 0, "attempts": []}

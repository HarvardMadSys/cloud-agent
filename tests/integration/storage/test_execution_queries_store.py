"""Execution reads, against a real database."""

from __future__ import annotations

import json
import random
from itertools import pairwise

import pytest
import pytest_asyncio
from tests.support.agent_jobs import claim_job as _claim, create_job as _create_job
from tests.support.follow_ups import append_follow_up

from cloud_agent.domain.execution import JobStreamState
from cloud_agent.storage.assembly import Storage
from cloud_agent.storage.repositories.execution_queries import PostgresExecutionQueries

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


async def test_a_stream_page_is_current_and_scoped_to_the_owner(
    store: Storage, queries: PostgresExecutionQueries, db
) -> None:
    """A wake-up's read: the next events and how the owned job stands, or nothing."""
    job, _ = await _running_job(store)

    page = await queries.job_stream_page(job_id=job["id"], user_id=_OWNER, after_id=0, limit=500)
    assert page is not None
    events, state, more = page
    assert not more
    assert [event["payload_json"] for event in events] == [
        '{"seq": 1, "text": "first"}',
        '{"seq": 2, "text": "second"}',
    ]
    assert state == JobStreamState("running", None)
    first, second = events
    page_of_one = await queries.job_stream_page(
        job_id=job["id"], user_id=_OWNER, after_id=0, limit=1
    )
    assert page_of_one == ([first], state, True)
    after_first = await queries.job_stream_page(
        job_id=job["id"], user_id=_OWNER, after_id=first["id"], limit=500
    )
    assert after_first == ([second], state, False)
    # Nothing new still says how the job stands; a stranger, or no job, gets nothing.
    caught_up = await queries.job_stream_page(
        job_id=job["id"], user_id=_OWNER, after_id=second["id"], limit=500
    )
    assert caught_up == ([], state, False)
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
    ) == ([], JobStreamState("succeeded", "https://example.test/pr/42"), False)


async def test_the_thread_read_answers_nothing_for_a_stranger(
    store: Storage, queries: PostgresExecutionQueries
) -> None:
    """Absence and refusal are the same answer, which callers rely on."""
    job, _ = await _running_job(store)

    assert await queries.list_thread_events_after(job_id=job["id"], user_id=_OWNER) is not None
    assert await queries.list_thread_events_after(job_id=job["id"], user_id=_OTHER) is None
    assert await queries.list_thread_events_after(job_id="ajob_missing", user_id=_OWNER) is None


async def test_the_thread_read_returns_the_stored_payload_texts_in_order(
    store: Storage, queries: PostgresExecutionQueries
) -> None:
    """A payload is JSONB, and its text goes into the answer as it is."""
    job, _ = await _running_job(store)

    page = await queries.list_thread_events_after(job_id=job["id"], user_id=_OWNER)

    assert page is not None
    events, more = page
    assert [event["payload_json"] for event in events] == [
        '{"seq": 1, "text": "first"}',
        '{"seq": 2, "text": "second"}',
    ]
    assert [event["seq"] for event in events] == [1, 2]
    assert more is False

    assert await queries.list_thread_events_after(
        job_id=job["id"], user_id=_OWNER, after_id=events[0]["id"]
    ) == (events[1:], False)
    # The turn's own events are the thread's, without its number.
    per_job = [{key: value for key, value in event.items() if key != "turn_no"} for event in events]
    assert await queries.list_events_after(job_id=job["id"]) == (per_job, False)
    assert await queries.list_events_after(job_id=job["id"], limit=1) == (per_job[:1], True)


async def test_the_thread_read_pages_identically_when_other_threads_interleave(
    db, store: Storage, queries: PostgresExecutionQueries
) -> None:
    """Every page is the same rows in the same order as one unpaged read."""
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
        assert page is not None
        pages.extend(page[0])
        if not page[1]:
            break
        after = page[0][-1]["id"]
    whole = await queries.list_thread_events_after(job_id=parent["id"], user_id=_OWNER)
    assert whole is not None
    everything = whole[0]
    # Paged reads reconstruct exactly the unpaged read: no missing, no
    # duplicate, no stranger row, same order.
    assert [event["id"] for event in pages] == [event["id"] for event in everything]
    assert [json.loads(event["payload_json"])["text"] for event in everything] == [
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
    """Every page is its slice of the whole thread read in id order."""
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
            dict(row)
            for row in await conn.fetch(
                "SELECT e.id, e.job_id, j.turn_no, e.attempt_id, e.seq, e.event_type, "
                "e.payload AS payload_json, e.created_at FROM agent_job_events e "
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
        assert page == (expected, len(expected) == limit), (cursor, limit)

    walked: list[dict] = []
    more = True
    while more:
        page = await queries.list_thread_events_after(
            job_id="paged_5",
            user_id=_OWNER,
            after_id=walked[-1]["id"] if walked else 0,
            limit=rng.randint(1, 12),
        )
        assert page is not None
        walked.extend(page[0])
        more = page[1]
    assert walked == everything


async def test_the_telemetry_answers_for_its_job(
    store: Storage, queries: PostgresExecutionQueries
) -> None:
    job, claim = await _running_job(store)

    attempts = await queries.job_attempts_telemetry(job_id=job["id"])

    assert [row["attempt_id"] for row in attempts] == [claim["attempt_id"]]

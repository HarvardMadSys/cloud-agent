"""A runner's batch of events, appended in one transaction on Postgres.

Negative answers use a sentinel, as in ``test_job_event_notify.py``.
"""

from __future__ import annotations

import asyncio
import json
import re
from datetime import UTC, datetime, timedelta

import asyncpg
import pytest
from tests.support.agent_jobs import (
    claim_job as _claim,
    create_job as _create_job,
    expire_attempt as _expire_attempt,
)
from tests.support.db import db_config

from cloud_agent.domain.execution import ReportedEvent
from cloud_agent.ports.change_wakes import (
    JOB_EVENTS_CHANNEL as JOB_EVENTS,
    OWNER_CHANGES_CHANNEL as OWNER,
)
from cloud_agent.schemas.events import WorkerEventRequest
from cloud_agent.storage._sql import event_batches

pytestmark = [pytest.mark.dbtest, pytest.mark.asyncio]

_SENTINEL = "sentinel"


class Heard:
    """A connection listening on one channel, and what it has heard so far."""

    def __init__(self, connection: asyncpg.Connection, channel: str) -> None:
        self.connection = connection
        self.channel = channel
        self.payloads: asyncio.Queue[str] = asyncio.Queue()

    async def until_quiet(self, pool) -> list[str]:
        """Everything heard before a sentinel sent now, in order."""
        async with pool.acquire() as conn:
            await conn.execute("SELECT pg_notify($1, $2)", self.channel, _SENTINEL)
        heard = []
        while (payload := await asyncio.wait_for(self.payloads.get(), 30)) != _SENTINEL:
            heard.append(payload)
        return heard


async def _listen(channel: str) -> Heard:
    heard = Heard(await asyncpg.connect(**db_config()), channel)
    await heard.connection.add_listener(
        channel, lambda _c, _pid, _channel, payload: heard.payloads.put_nowait(payload)
    )
    return heard


async def _claimed(store) -> tuple[dict, dict]:
    """A job and the fence of the attempt claiming it."""
    job = await _create_job(store)
    claim = await _claim(store, worker_id="w1", lease_ttl_seconds=60)
    assert claim is not None and claim["id"] == job["id"]
    return job, {"attempt_id": claim["attempt_id"], "lease_generation": claim["lease_generation"]}


async def _stored(pool, attempt_id: int) -> list[tuple[int, int | None, str]]:
    async with pool.acquire() as conn:
        rows = await conn.fetch(
            "SELECT seq, client_seq, event_type FROM agent_job_events "
            "WHERE attempt_id = $1 ORDER BY seq",
            attempt_id,
        )
    return [(row["seq"], row["client_seq"], row["event_type"]) for row in rows]


async def _assistant_messages(pool, job_id: str) -> list[str]:
    async with pool.acquire() as conn:
        rows = await conn.fetch(
            "SELECT content FROM agent_thread_messages "
            "WHERE job_id = $1 AND role = 'assistant' ORDER BY id",
            job_id,
        )
    return [row["content"] for row in rows]


async def test_question_change_notifies_only_for_the_current_live_attempt(job_store, job_pool):
    job, fence = await _claimed(job_store)
    heard = await _listen(OWNER)
    try:
        assert not await job_store.attempt_commands.notify_question_change(
            job_id=job["id"],
            attempt_id=fence["attempt_id"],
            lease_generation=fence["lease_generation"] + 1,
        )
        assert await heard.until_quiet(job_pool) == []

        assert await job_store.attempt_commands.notify_question_change(job_id=job["id"], **fence)
        payloads = await heard.until_quiet(job_pool)
    finally:
        await heard.connection.close()

    assert [json.loads(payload) for payload in payloads] == [
        {"user": job["user_id"], "kind": "question", "id": job["thread_id"]}
    ]


async def test_question_change_for_deleted_thread_is_a_noop_not_lease_loss(job_store, job_pool):
    job, fence = await _claimed(job_store)
    await job_pool.execute(
        "UPDATE agent_threads SET deleted_at = clock_timestamp() WHERE id = $1",
        job["thread_id"],
    )
    heard = await _listen(OWNER)
    try:
        assert await job_store.attempt_commands.notify_question_change(job_id=job["id"], **fence)
        assert await heard.until_quiet(job_pool) == []
    finally:
        await heard.connection.close()


async def test_a_batch_that_fails_part_way_stores_none_of_it(job_store, job_pool, monkeypatch):
    job, fence = await _claimed(job_store)
    original = event_batches.mirror_landed_event

    async def refuse_the_second(conn, **fields):
        if fields["payload"] == {"text": "second"}:
            raise RuntimeError("the second event could not be stored")
        return await original(conn, **fields)

    monkeypatch.setattr(event_batches, "mirror_landed_event", refuse_the_second)
    heard = await _listen(JOB_EVENTS)
    try:
        with pytest.raises(RuntimeError, match="second event"):
            await job_store.attempt_commands.append_events(
                **fence,
                events=[
                    ReportedEvent("message", {"text": "first"}, 1),
                    ReportedEvent("message", {"text": "second"}, 2),
                ],
            )
        assert await heard.until_quiet(job_pool) == [], "nothing committed, so nothing to read"
    finally:
        await heard.connection.close()

    assert await _stored(job_pool, fence["attempt_id"]) == []
    assert await _assistant_messages(job_pool, job["id"]) == []


async def test_a_batch_sent_again_whole_stores_nothing_twice(job_store, job_pool):
    """A lost answer is retried whole, and a control plane rolled back gets the same numbers."""
    job, fence = await _claimed(job_store)
    batch = [
        ReportedEvent("message", {"text": "the answer"}, 1),
        ReportedEvent("tool_use", {"name": "ls"}, 2),
    ]

    first = await job_store.attempt_commands.append_events(**fence, events=batch)
    replay = await job_store.attempt_commands.append_events(**fence, events=batch)
    overlap = await job_store.attempt_commands.append_events(
        **fence, events=[batch[1], ReportedEvent("message", {"text": "and more"}, 3)]
    )
    single = await job_store.attempt_commands.append_event(
        **fence, event_type="message", payload={"text": "and more"}, event_seq=3
    )

    assert first is not None and overlap is not None
    assert replay == first
    assert overlap.event_ids[0] == first.event_ids[1]
    assert overlap.event_ids[1] not in first.event_ids
    assert single == overlap.event_ids[1]
    assert await _stored(job_pool, fence["attempt_id"]) == [
        (1, 1, "message"),
        (2, 2, "tool_use"),
        (3, 3, "message"),
    ]
    assert await _assistant_messages(job_pool, job["id"]) == ["the answer", "and more"]


@pytest.mark.parametrize("alone", [True, False], ids=["single_insert", "batch_insert"])
async def test_an_event_keeps_when_it_happened_beside_when_it_arrived(job_store, job_pool, alone):
    """A sender's batch gives many rows one arrival; what happened first stays visible."""
    _, fence = await _claimed(job_store)
    happened = datetime(2026, 1, 1, 12, 0, 0, 250_000, tzinfo=UTC)
    events = [
        ReportedEvent("tool_use", {"id": "a", "name": "ls"}, 1, happened),
        ReportedEvent("tool_result", {"tool_use_id": "a"}, 2, happened + timedelta(milliseconds=3)),
        ReportedEvent("message", {"text": "from a host that states no time"}, 3),
    ]
    for batch in [[event] for event in events] if alone else [events]:
        await job_store.attempt_commands.append_events(**fence, events=batch)
    # Sent again with another time, as no runner does: the stored one stands.
    await job_store.attempt_commands.append_events(
        **fence, events=[events[0]._replace(occurred_at=datetime.now(UTC))]
    )

    rows = await job_pool.fetch(
        "SELECT occurred_at, created_at FROM agent_job_events WHERE attempt_id = $1 ORDER BY seq",
        fence["attempt_id"],
    )
    assert [row["occurred_at"] for row in rows] == [event.occurred_at for event in events]
    assert all(row["created_at"] > happened for row in rows)


async def test_an_event_the_control_plane_writes_says_when(job_store, job_pool):
    _, fence = await _claimed(job_store)
    before = datetime.now(UTC)
    event_id = await job_store.attempt_commands.append_event(
        **fence, event_type="lifecycle", payload={"phase": "workspace_preparing"}
    )
    occurred_at = await job_pool.fetchval(
        "SELECT occurred_at FROM agent_job_events WHERE id = $1", event_id
    )
    assert before <= occurred_at <= datetime.now(UTC)


async def test_a_batchs_side_effects_run_in_its_order(job_store, job_pool):
    """Terminal readiness follows each phase in turn; usage tells the owner once."""
    job, fence = await _claimed(job_store)
    usage = {"input_tokens": 3, "output_tokens": 1}

    async def terminal_ready() -> bool:
        async with job_pool.acquire() as conn:
            return await conn.fetchval(
                "SELECT terminal_ready FROM agent_attempts WHERE id = $1", fence["attempt_id"]
            )

    owner = await _listen(OWNER)

    async def usage_hints() -> list[str]:
        heard = [json.loads(payload) for payload in await owner.until_quiet(job_pool)]
        return [item["id"] for item in heard if item["kind"] == "usage"]

    try:
        await owner.until_quiet(job_pool)
        await job_store.attempt_commands.append_events(
            **fence,
            events=[
                ReportedEvent("lifecycle", {"phase": "workspace_preparing"}, 1),
                ReportedEvent("message", {"text": "one", "usage": usage}, 2),
                ReportedEvent("lifecycle", {"phase": "workspace_ready"}, 3),
                ReportedEvent("message", {"text": "two", "usage": usage}, 4),
            ],
        )
        assert await usage_hints() == [job["id"]]
        assert await terminal_ready() is True

        await job_store.attempt_commands.append_events(
            **fence,
            events=[
                ReportedEvent("lifecycle", {"phase": "workspace_ready"}, 5),
                ReportedEvent("lifecycle", {"phase": "workspace_preparing"}, 6),
            ],
        )
        assert await usage_hints() == [], "no usage, no hint"
        assert await terminal_ready() is False
    finally:
        await owner.connection.close()


async def test_a_batch_without_its_lease_stores_none_of_it(job_store, job_pool):
    """A Stop does not turn a lost lease into an answer: the fence still refuses first."""
    job, fence = await _claimed(job_store)
    stale = {**fence, "lease_generation": fence["lease_generation"] + 1}
    batch = [ReportedEvent("message", {"text": "late"}, 1)]

    assert await job_store.attempt_commands.append_events(**stale, events=batch) is None
    await _expire_attempt(job_pool, job_store, fence["attempt_id"])
    assert await job_store.attempt_commands.append_events(**fence, events=batch) is None
    assert await job_store.attempt_commands.request_cancel(job_id=job["id"]) == "running"
    assert await job_store.attempt_commands.append_events(**fence, events=batch) is None
    assert await job_store.attempt_commands.append_event(**fence, event_type="message") is None
    assert await _stored(job_pool, fence["attempt_id"]) == []


async def test_a_batch_answers_whether_its_job_was_asked_to_stop(job_store, job_pool):
    """Read in the batch's own transaction: a replay reads it again, and a Stop refuses nothing."""
    job, fence = await _claimed(job_store)
    batch = [ReportedEvent("message", {"text": "working"}, 1)]

    before = await job_store.attempt_commands.append_events(**fence, events=batch)
    assert await job_store.attempt_commands.request_cancel(job_id=job["id"]) == "running"
    replay = await job_store.attempt_commands.append_events(**fence, events=batch)
    after = await job_store.attempt_commands.append_events(
        **fence, events=[ReportedEvent("lifecycle", {"phase": "cancelled_by_owner"}, 2)]
    )

    assert before is not None and replay is not None and after is not None
    assert before.cancel_requested is False
    assert replay.event_ids == before.event_ids and replay.cancel_requested is True
    assert after.cancel_requested is True
    assert await _stored(job_pool, fence["attempt_id"]) == [(1, 1, "message"), (2, 2, "lifecycle")]
    beat = await job_store.attempt_commands.heartbeat(**fence, lease_ttl_seconds=60)
    assert beat["cancel_requested"] is True, "the same flag the heartbeat answers"


async def test_a_batch_refreshes_the_thread_stats_read_before_it(job_store, job_pool):
    """An attempt's stored stats rollup is reduced again once a batch adds to it."""
    job, fence = await _claimed(job_store)
    looking = await job_store.attempt_commands.append_events(
        **fence, events=[ReportedEvent("message", {"text": "Looking."}, 1)]
    )
    assert looking is not None and looking.event_ids
    before = await job_store.execution_queries.thread_stats(
        job_id=job["id"], user_id=job["user_id"]
    )
    assert before is not None and before["stats"].tool_calls == 0

    calls = await job_store.attempt_commands.append_events(
        **fence,
        events=[
            ReportedEvent("tool_use", {"id": "call-1", "name": "ls"}, 2),
            ReportedEvent("tool_use", {"id": "call-2"}, 3),
        ],
    )
    assert calls is not None and calls.event_ids
    after = await job_store.execution_queries.thread_stats(job_id=job["id"], user_id=job["user_id"])

    assert after is not None and after["stats"].tool_calls == 2
    async with job_pool.acquire() as conn:
        reduced_at = await conn.fetchval(
            "SELECT event_seq FROM agent_attempt_thread_stats WHERE attempt_id = $1",
            fence["attempt_id"],
        )
    assert reduced_at == 3


_USAGE = {"input_tokens": 3, "output_tokens": 1}


def _as_the_route_sends(events: list) -> list:
    """Numbered events with their payloads validated, so each carries its one encoding."""
    return [
        event._replace(
            payload=WorkerEventRequest(event_type=event.event_type, payload=event.payload).payload
        )
        for event in events
    ]


async def _attempt_state(pool, fence: dict, thread_id: str) -> dict:
    """The ids by sequence, terminal readiness and told incidents a batch leaves behind."""
    async with pool.acquire() as conn:
        ids = await conn.fetch(
            "SELECT id FROM agent_job_events WHERE attempt_id = $1 ORDER BY seq",
            fence["attempt_id"],
        )
        terminal_ready = await conn.fetchval(
            "SELECT terminal_ready FROM agent_attempts WHERE id = $1", fence["attempt_id"]
        )
        told_through = await conn.fetchval(
            "SELECT told_through FROM agent_thread_incident_cursors WHERE thread_id = $1",
            thread_id,
        )
    return {
        "ids": [row["id"] for row in ids],
        "terminal_ready": terminal_ready,
        "told_through": told_through,
    }


async def _thread_revision(pool, thread_id: str) -> int:
    async with pool.acquire() as conn:
        return await conn.fetchval("SELECT revision FROM agent_threads WHERE id = $1", thread_id)


async def _transcript(pool, job_id: str) -> list[tuple[str, str, int, bool]]:
    """What the turn's events put in the transcript, in the order they put it there."""
    async with pool.acquire() as conn:
        rows = await conn.fetch(
            "SELECT role, content, source_event_id, mid_turn FROM agent_thread_messages "
            "WHERE job_id = $1 AND source_event_id IS NOT NULL ORDER BY id",
            job_id,
        )
    return [(row["role"], row["content"], row["source_event_id"], row["mid_turn"]) for row in rows]


async def test_a_mixed_batch_is_stored_as_one_append_after_another_stored_it(job_store, job_pool):
    """Rows, numbers, ids and side effects, in order, as the per-row path left them."""
    job, fence = await _claimed(job_store)
    await job_store.sandbox_incidents.mark_attempt_incidents(
        attempt_id=fence["attempt_id"], thread_id=job["thread_id"], through_id=7
    )
    answer = {"text": "Preparing — one moment.", "usage": _USAGE}
    first = await job_store.attempt_commands.append_events(
        **fence,
        events=_as_the_route_sends(
            [
                ReportedEvent("message", {"text": "Looking."}, 1),
                ReportedEvent("tool_use", {"name": "ls"}, 2),
            ]
        ),
    )
    owner = await _listen(OWNER)
    try:
        await owner.until_quiet(job_pool)
        mixed = await job_store.attempt_commands.append_events(
            **fence,
            events=[
                *_as_the_route_sends(
                    [
                        ReportedEvent("tool_use", {"name": "ls"}, 2),
                        ReportedEvent("lifecycle", {"phase": "workspace_preparing"}, 3),
                        ReportedEvent("message", answer, 4),
                        ReportedEvent("user_message", {"text": "Also run the linter."}, 5),
                        ReportedEvent("lifecycle", {"phase": "workspace_ready"}, 6),
                        ReportedEvent("lifecycle", {"phase": "turn_started"}, 7),
                    ]
                ),
                ReportedEvent(
                    "lifecycle", {"phase": "sandbox_incident", "incident": "out_of_memory"}, None
                ),
                *_as_the_route_sends(
                    [
                        ReportedEvent("message", {"text": "Ready."}, 8),
                        ReportedEvent("usage", {"usage": _USAGE}, 9),
                    ]
                ),
            ],
        )
        hints = [json.loads(payload) for payload in await owner.until_quiet(job_pool)]
    finally:
        await owner.connection.close()

    assert first is not None and mixed is not None
    ids = mixed.event_ids
    assert ids[0] == first.event_ids[1], "a stored number answers with its row"
    assert ids[1:] == sorted(ids[1:]) and ids[1] > first.event_ids[1]
    assert await _stored(job_pool, fence["attempt_id"]) == [
        (1, 1, "message"),
        (2, 2, "tool_use"),
        (3, 3, "lifecycle"),
        (4, 4, "message"),
        (5, 5, "user_message"),
        (6, 6, "lifecycle"),
        (7, 7, "lifecycle"),
        (8, None, "lifecycle"),
        (9, 8, "message"),
        (10, 9, "usage"),
    ]
    assert await _attempt_state(job_pool, fence, job["thread_id"]) == {
        "ids": [*first.event_ids, *ids[1:]],
        "terminal_ready": True,
        "told_through": 7,
    }
    transcript = [
        ("assistant", "Looking.", first.event_ids[0], False),
        ("assistant", "Preparing — one moment.", ids[2], False),
        ("user", "Also run the linter.", ids[3], True),
        ("assistant", "Ready.", ids[7], False),
    ]
    assert await _transcript(job_pool, job["id"]) == transcript
    assert [hint["id"] for hint in hints if hint["kind"] == "usage"] == [job["id"]]
    async with job_pool.acquire() as conn:
        row = await conn.fetchrow(
            "SELECT payload, usage_summary FROM agent_job_events WHERE id = $1", ids[2]
        )
    assert json.loads(row["payload"]) == answer
    assert json.loads(row["usage_summary"])["usage"] == _USAGE

    revision = await _thread_revision(job_pool, job["thread_id"])
    again = await job_store.attempt_commands.append_events(
        **fence,
        events=_as_the_route_sends(
            [
                ReportedEvent("lifecycle", {"phase": "workspace_preparing"}, 3),
                ReportedEvent("message", answer, 4),
            ]
        ),
    )
    assert again is not None and again.event_ids == ids[1:3]
    state = await _attempt_state(job_pool, fence, job["thread_id"])
    assert state["ids"] == [*first.event_ids, *ids[1:]]
    assert state["terminal_ready"] is False, "a replayed phase is set again"
    assert await _transcript(job_pool, job["id"]) == transcript
    assert await _thread_revision(job_pool, job["thread_id"]) == revision, (
        "nor is it mirrored again"
    )


async def test_a_batch_stores_its_rows_in_one_statement(job_store, job_pool):
    """However many events a batch holds, its rows are one statement.

    Counted with a query logger rather than timed: the fence, the insert, the read
    of the open spans and the insert of the records in a savepoint, then each event's
    own side effects in the batch's order, and nothing that notifies. The one usage notice a batch sends, however many of its events
    carry usage, goes once the transaction has committed
    (``test_job_event_notify.py``).
    One event takes the single insert. A connection reads the array types the
    batch insert takes the first time it sends it, so the count starts after.
    """
    _job, fence = await _claimed(job_store)

    def deltas(numbers: range) -> list:
        return [
            ReportedEvent(
                "raw", {"protocol": "reply-preview", "preview_id": "p", "delta": f"piece {n}"}, n
            )
            for n in numbers
        ]

    async with job_pool.acquire() as conn:
        logged: list = []
        conn.add_query_logger(logged.append)

        async def statements(events: list) -> list[str]:
            logged.clear()
            async with conn.transaction():
                stored = await event_batches.append_attempt_events(conn, **fence, events=events)
            await asyncio.sleep(0)  # The logger hears each statement just after it.
            assert stored is not None and len(stored) == len(events)
            # asyncpg numbers its savepoints.
            return [re.sub(r"(SAVEPOINT) .*", r"\1", entry.query) for entry in logged]

        await statements(deltas(range(1, 3)))
        one = await statements(deltas(range(3, 4)))
        two = await statements(deltas(range(4, 6)))
        hundred = await statements(deltas(range(6, 106)))
        mixed = await statements(
            [
                ReportedEvent("lifecycle", {"phase": "workspace_ready"}, 106),
                *deltas(range(107, 149)),
                ReportedEvent("tool_use", {"name": "ls", "usage": _USAGE}, 149),
                ReportedEvent("message", {"text": "Done.", "usage": _USAGE}, 150),
            ]
        )
        conn.remove_query_logger(logged.append)

    assert len(two) == len(hundred) == 8, "a hundred events send what two do"
    begin, fence_sql, insert, savepoint, known, records, release, commit = hundred
    assert (savepoint, release) == ("SAVEPOINT", "RELEASE SAVEPOINT")
    assert "FROM agent_spans" in known and "INSERT INTO agent_records" in records
    assert (begin, commit) == ("BEGIN;", "COMMIT;") and two == hundred
    assert len(one) == 8 and one[:2] == [begin, fence_sql] and one[3:] == hundred[3:]
    assert one[2] != insert, "one event takes the single insert"
    assert mixed[:6] == hundred[:6] and mixed[7] == release and mixed[-1] == commit
    assert "INSERT INTO agent_spans" in mixed[6], "its call and its message are spans"
    side_effects = mixed[8:-1]
    assert len(side_effects) == 3
    assert "terminal_ready = TRUE" in side_effects[0]
    assert "UPDATE agent_threads" in side_effects[1]
    assert "INSERT INTO agent_thread_messages" in side_effects[2]
    assert not any("notify" in query.lower() for query in mixed), "no notify lock at its commit"


async def test_a_number_a_batch_repeats_lands_once(job_store, job_pool):
    """Its later event answers with the row the first stored, as a second insert found it."""
    job, fence = await _claimed(job_store)

    appended = await job_store.attempt_commands.append_events(
        **fence,
        events=[
            ReportedEvent("message", {"text": "once"}, 1),
            ReportedEvent("raw", {"delta": "unnumbered"}, None),
            ReportedEvent("message", {"text": "twice"}, 1),
        ],
    )

    assert appended is not None
    first, unnumbered, repeated = appended.event_ids
    assert repeated == first and unnumbered > first
    assert await _stored(job_pool, fence["attempt_id"]) == [(1, 1, "message"), (2, None, "raw")]
    assert await _assistant_messages(job_pool, job["id"]) == ["once"]

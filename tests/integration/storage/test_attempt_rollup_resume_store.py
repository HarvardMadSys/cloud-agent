"""Thread stats and the owner's usage resume each attempt's rollup, on Postgres.

Each read stores an attempt's reduction with the sequence it reached, and the
next read reduces only the events after it. What only Postgres settles is that
the ledger allows it: each event takes the next sequence under the attempt's
lock, so a read sees a prefix of the attempt, and nothing it saw changes. Here
events arrive through the runners' batch path the way runners send them, in
batches of any size, a batch sent again whole when its response was lost (the
same ``client_seq`` values, which store nothing twice), batches out of client
order, and a retry's second attempt; every read, thread stats or the owner's
usage, is held to the full reduction of everything stored so far. The others
pin what a read costs: the events after the stored state, not the attempt;
and what the upsert keeps: a state that covers a prefix of its row's rollup,
and none that a read could not resume through.
"""

from __future__ import annotations

import logging
import random
from dataclasses import replace
from typing import Any

import pytest
from tests.support.agent_jobs import claim_job as _claim, create_job as _create_job
from tests.support.execution_queries import (
    MeasuredPool as _MeasuredPool,
    new_measurements as _new_measurements,
)
from tests.support.usage import job_usage_inputs

from cloud_agent.domain import thread_stats
from cloud_agent.domain.attempt_rollup_state import RECENT_RESPONSES
from cloud_agent.domain.thread_stats import AttemptStatsRollup, summarize_thread
from cloud_agent.storage._sql import attempt_rollups
from cloud_agent.storage._sql.attempt_rollups import STATE_REWRITE_EVENTS
from cloud_agent.storage.assembly import Storage
from cloud_agent.usage.turn_report import summarize_job_rollups, summarize_job_usage

pytestmark = [pytest.mark.dbtest, pytest.mark.asyncio]


class _Turn:
    """What one attempt's runtime reports, an event at a time."""

    def __init__(self, rng: random.Random) -> None:
        self.rng = rng
        self.calls = 0
        self.open: list[str] = []
        self.responses: list[str] = []

    def usage(self) -> dict[str, int]:
        keys = ("input_tokens", "output_tokens", "cache_read_input_tokens")
        usage = {key: self.rng.randrange(0, 20_000) for key in keys if self.rng.random() < 0.85}
        if self.rng.random() < 0.7:
            usage["cache_creation_input_tokens"] = self.rng.randrange(0, 500)
        return usage

    def usage_id(self) -> str | None:
        roll = self.rng.random()
        if roll < 0.1:
            return None
        if self.responses and roll < 0.55:
            return self.responses[-1]
        if len(self.responses) > RECENT_RESPONSES and roll < 0.555:
            # A call folded long ago reports again.
            return self.rng.choice(self.responses[:-RECENT_RESPONSES])
        self.responses.append(f"msg_{len(self.responses)}")
        return self.responses[-1]

    def event(self) -> tuple[str, dict[str, Any]]:
        roll = self.rng.random()
        if roll < 0.25:
            self.calls += 1
            self.open.append(f"toolu_{self.calls}")
            payload = {"id": self.open[-1], "name": "Bash", "input": {"command": "pytest"}}
            return "tool_use", {**payload, "usage": self.usage(), "usage_id": self.usage_id()}
        if roll < 0.5 and self.open:
            call = self.open.pop(0 if self.rng.random() < 0.8 else -1)
            return "tool_result", {
                "tool_use_id": call,
                "is_error": self.rng.random() < 0.1,
                "content": "x" * 300,
            }
        if roll < 0.7:
            return "thinking", {"text": "...", "usage": self.usage(), "usage_id": self.usage_id()}
        if roll < 0.8:
            text = self.rng.choice(["", "Done."])
            return "message", {"text": text, "usage": self.usage(), "usage_id": self.usage_id()}
        if roll < 0.9:
            output = {"output_tokens": self.rng.randrange(0, 900)}
            return "usage", {"usage": output, "usage_id": self.usage_id()}
        if roll < 0.905:
            return "lifecycle", {"phase": "result", "usage_scope": "attempt", "usage": self.usage()}
        return "raw", {"text": "partial answer"}


async def _claimed(store: Storage) -> tuple[dict[str, Any], dict[str, int]]:
    job = await _create_job(store)
    claim = await _claim(store, worker_id="w1", lease_ttl_seconds=3_600)
    assert claim is not None and claim["id"] == job["id"]
    return job, {"attempt_id": claim["attempt_id"], "lease_generation": claim["lease_generation"]}


async def _retry(pool, job: dict[str, Any], fence: dict[str, int]) -> dict[str, int]:
    """Supersede the attempt, as the reaper does, and start the job's next one."""
    async with pool.acquire() as conn:
        await conn.execute(
            "UPDATE agent_attempts SET status = 'superseded', finished_at = NOW() WHERE id = $1",
            fence["attempt_id"],
        )
        await conn.execute(
            """
            INSERT INTO agent_job_events (job_id, attempt_id, seq, event_type, payload)
            SELECT $1, $2, COALESCE(MAX(seq), 0) + 1, 'lifecycle',
                   '{"phase": "attempt_superseded"}'::jsonb
            FROM agent_job_events WHERE attempt_id = $2
            """,
            job["id"],
            fence["attempt_id"],
        )
        attempt_id = await conn.fetchval(
            """
            INSERT INTO agent_attempts (
                job_id, thread_id, attempt_no, lease_owner, lease_generation, lease_expires_at
            ) VALUES ($1, $2, 2, 'w2', 1, NOW() + INTERVAL '1 hour')
            RETURNING id
            """,
            job["id"],
            job["thread_id"],
        )
    return {"attempt_id": attempt_id, "lease_generation": 1}


async def _appended(store: Storage, fence: dict[str, int], events: list[tuple]) -> None:
    assert await store.attempt_commands.append_events(**fence, events=events) is not None


async def _stored_events(pool, job: dict[str, Any]) -> int:
    async with pool.acquire() as conn:
        return int(
            await conn.fetchval(
                "SELECT COUNT(*) FROM agent_job_events WHERE job_id = $1", job["id"]
            )
        )


async def _thread_stats_hold(measured: Storage, pool, job: dict[str, Any]) -> None:
    """The thread's stats are what reducing every stored event gives."""
    inputs = await job_usage_inputs(pool, job_id=job["id"])
    thread = await measured.execution_queries.thread_stats(job_id=job["id"], user_id=job["user_id"])
    assert thread is not None
    assert thread["stats"] == summarize_thread(
        job_ids=[job["id"]],
        attempts=inputs["attempts"],
        events=inputs["events"],
        runtimes={job["id"]: job["runtime"]},
    )


async def _usage_holds(measured: Storage, pool, job: dict[str, Any]) -> None:
    """The owner's usage is what summing every stored event gives."""
    inputs = await job_usage_inputs(pool, job_id=job["id"])
    reads = await measured.ledger.job_usage_reads(job_id=job["id"], user_id=job["user_id"])
    assert reads is not None
    assert summarize_job_rollups(
        rollups=reads["rollups"], runtime=job["runtime"]
    ) == summarize_job_usage(runtime_inputs=inputs, runtime=job["runtime"])


async def test_resumed_reads_equal_the_full_reduction_through_the_batch_path(job_store, job_pool):
    rng = random.Random(20261201)
    counts = _new_measurements()
    measured = Storage(_MeasuredPool(job_pool, counts))
    job, fence = await _claimed(job_store)
    turn = _Turn(rng)
    sent: list[list[tuple]] = []
    held: list[tuple] | None = None
    client_seq = 0
    full_cost = last_read_at = 0
    retried = False
    for step in range(500):
        roll = rng.random()
        if roll < 0.1 and sent:
            # Its response was lost, so the runner sends the batch again whole.
            await _appended(job_store, fence, rng.choice(sent))
        elif roll < 0.3:
            stored = await _stored_events(job_pool, job)
            if stored > last_read_at:
                # A read that reduced every stored event would read this many.
                full_cost += stored
            last_read_at = stored
            if rng.random() < 0.5:
                await _thread_stats_hold(measured, job_pool, job)
            else:
                await _usage_holds(measured, job_pool, job)
        elif not retried and step > 200:
            fence = await _retry(job_pool, job, fence)
            turn, sent, held, retried = _Turn(rng), [], None, True
        else:
            batch = []
            for _ in range(rng.randrange(1, 9)):
                client_seq += 1
                batch.append((*turn.event(), client_seq))
            if rng.random() < 0.25:
                rng.shuffle(batch)
            if held is None and rng.random() < 0.15:
                # This batch arrives after the next one.
                held = batch
                continue
            await _appended(job_store, fence, batch)
            sent.append(batch)
            if held is not None:
                await _appended(job_store, fence, held)
                sent.append(held)
                held = None
    await _thread_stats_hold(measured, job_pool, job)
    await _usage_holds(measured, job_pool, job)
    assert retried
    # Each read after new events reduced what was new since the stored state:
    # far fewer rows than reducing every stored event each time. (This seed
    # reads 0.14 of them; with nothing resumed it reads 0.54, since a read
    # after the retry reduces the superseded attempt only once.)
    assert counts["event_rows"] < full_cost / 4
    async with job_pool.acquire() as conn:
        states = [
            row["state"]
            for row in await conn.fetch(
                "SELECT s.state::text AS state FROM agent_attempt_thread_stats s "
                "JOIN agent_attempts a ON a.id = s.attempt_id WHERE a.job_id = $1",
                job["id"],
            )
        ]
    # A state keeps identities, counts and times, never what a payload said.
    assert any(states)
    assert all(
        state is None or ("x" * 300 not in state and "pytest" not in state) for state in states
    )


async def _rows_read(counts: dict[str, int], read) -> int:
    before = counts["event_rows"]
    await read()
    return counts["event_rows"] - before


async def _stored_sequences(pool, attempt_id: int) -> tuple[int, int | None]:
    async with pool.acquire() as conn:
        row = await conn.fetchrow(
            "SELECT event_seq, (state->>'event_seq')::integer AS state_seq "
            "FROM agent_attempt_thread_stats WHERE attempt_id = $1",
            attempt_id,
        )
    assert row is not None
    return row["event_seq"], row["state_seq"]


def _calls(first: int, count: int, *, client_seq: int) -> list[tuple]:
    """``count`` model calls, each a thought and a tool call reporting its usage, and a result."""
    events: list[tuple] = []
    for call in range(first, first + count):
        usage = {"input_tokens": 5, "cache_read_input_tokens": 20_000 + call, "output_tokens": 50}
        for event_type, payload in (
            ("thinking", {"text": "...", "usage": usage, "usage_id": f"msg_{call}"}),
            ("tool_use", {"id": f"toolu_{call}", "usage": usage, "usage_id": f"msg_{call}"}),
            ("tool_result", {"tool_use_id": f"toolu_{call}", "is_error": False}),
        ):
            client_seq += 1
            events.append((event_type, payload, client_seq))
    return events


async def test_the_push_and_thread_stats_read_only_what_is_new_since_the_stored_state(
    job_store, job_pool
):
    """One stored reduction serves both, and it is written again only now and then."""
    counts = _new_measurements()
    measured = Storage(_MeasuredPool(job_pool, counts))
    job, fence = await _claimed(job_store)
    attempt_id = fence["attempt_id"]

    async def push() -> None:
        await _usage_holds(measured, job_pool, job)

    async def stats() -> None:
        await _thread_stats_hold(measured, job_pool, job)

    # A short attempt stores no state: reducing it from its first event costs
    # no more than a resumed read may.
    await _appended(job_store, fence, _calls(0, 60, client_seq=0))
    assert await _rows_read(counts, push) == 180
    assert await _stored_sequences(job_pool, attempt_id) == (180, None)
    await _appended(job_store, fence, _calls(60, 40, client_seq=180))
    assert await _rows_read(counts, stats) == 300
    assert await _stored_sequences(job_pool, attempt_id) == (300, 300)
    assert await _rows_read(counts, push) == 0

    # Five more events: thread stats resume from the state the push stored.
    await _appended(job_store, fence, _calls(100, 2, client_seq=300)[:5])
    assert await _rows_read(counts, stats) == 5
    # The state is written again only once it lags far enough behind.
    assert await _stored_sequences(job_pool, attempt_id) == (305, 300)
    assert await _rows_read(counts, push) == 0

    # Now the stored state is 305 events behind, which is far enough.
    await _appended(job_store, fence, _calls(102, 100, client_seq=305))
    assert STATE_REWRITE_EVENTS <= 305
    assert await _rows_read(counts, push) == 305
    assert await _stored_sequences(job_pool, attempt_id) == (605, 605)

    await _appended(job_store, fence, _calls(202, 1, client_seq=605)[:2])
    assert await _rows_read(counts, stats) == 2
    assert await _rows_read(counts, push) == 0


async def test_a_folded_call_reporting_again_is_reduced_from_the_first_event(job_store, job_pool):
    counts = _new_measurements()
    measured = Storage(_MeasuredPool(job_pool, counts))
    job, fence = await _claimed(job_store)
    # Long enough to store a state, which folds all but the newest calls.
    calls = 100
    assert 3 * calls >= STATE_REWRITE_EVENTS and calls > RECENT_RESPONSES
    await _appended(job_store, fence, _calls(0, calls, client_seq=0))
    await _usage_holds(measured, job_pool, job)

    # The first call, long folded into the stored totals, reports more output:
    # the read resumes, meets it, and reduces every event again.
    late = [("usage", {"usage": {"output_tokens": 900}, "usage_id": "msg_0"}, 3 * calls + 1)]
    await _appended(job_store, fence, late)
    read = await _rows_read(counts, lambda: _usage_holds(measured, job_pool, job))
    assert read == 1 + (3 * calls + 1)
    reads = await job_store.ledger.job_usage_reads(job_id=job["id"], user_id=job["user_id"])
    assert reads is not None
    usage = summarize_job_rollups(rollups=reads["rollups"], runtime=job["runtime"])
    assert usage.runtime.output_tokens == 50 * (calls - 1) + 900


async def test_a_reducer_version_bump_reduces_every_attempt_again(job_store, job_pool, monkeypatch):
    counts = _new_measurements()
    measured = Storage(_MeasuredPool(job_pool, counts))
    job, fence = await _claimed(job_store)
    attempt_id = fence["attempt_id"]
    await _appended(job_store, fence, _calls(0, 100, client_seq=0))
    await _thread_stats_hold(measured, job_pool, job)
    assert await _stored_sequences(job_pool, attempt_id) == (300, 300)
    await _appended(job_store, fence, _calls(100, 1, client_seq=300))

    bumped = thread_stats.ATTEMPT_ROLLUP_VERSION + 1
    monkeypatch.setattr(thread_stats, "ATTEMPT_ROLLUP_VERSION", bumped)
    monkeypatch.setattr(attempt_rollups, "ATTEMPT_ROLLUP_VERSION", bumped)

    # The stored state is the previous reducer's: none of it is resumed.
    assert await _rows_read(counts, lambda: _usage_holds(measured, job_pool, job)) == 303
    async with job_pool.acquire() as conn:
        row = await conn.fetchrow(
            "SELECT reducer_version, (state->>'reducer_version')::integer AS state_version "
            "FROM agent_attempt_thread_stats WHERE attempt_id = $1",
            attempt_id,
        )
    assert row is not None
    assert (row["reducer_version"], row["state_version"]) == (bumped, bumped)

    await _appended(job_store, fence, _calls(101, 1, client_seq=303))
    assert await _rows_read(counts, lambda: _thread_stats_hold(measured, job_pool, job)) == 3


async def test_a_state_that_failed_is_cleared_when_the_rebuild_leaves_none(
    job_store, job_pool, monkeypatch, caplog
):
    """Kept, the failed state would send every later read through it again."""
    counts = _new_measurements()
    measured = Storage(_MeasuredPool(job_pool, counts))
    job, fence = await _claimed(job_store)
    attempt_id = fence["attempt_id"]
    await _appended(job_store, fence, _calls(0, 100, client_seq=0))
    await _usage_holds(measured, job_pool, job)
    assert await _stored_sequences(job_pool, attempt_id) == (300, 300)

    # From here on a reduction with a call open stores no state, as one with
    # more calls open than a state keeps.
    monkeypatch.setattr(thread_stats, "MAX_OPEN_TOOLS", 0)
    late = [
        ("usage", {"usage": {"output_tokens": 900}, "usage_id": "msg_0"}, 301),
        ("tool_use", {"id": "toolu_open"}, 302),
    ]
    await _appended(job_store, fence, late)
    with caplog.at_level(logging.DEBUG, logger=attempt_rollups.__name__):
        # The stored state resumes, meets the folded call and starts over.
        assert await _rows_read(counts, lambda: _usage_holds(measured, job_pool, job)) == 2 + 302
    assert [
        (record.cause, record.state_seq, record.event_seq)
        for record in caplog.records
        if record.getMessage() == "agent_thread_stats_rollup_rebuilt"
    ] == [("response_folded", 300, 302)]
    assert await _stored_sequences(job_pool, attempt_id) == (302, None)

    # With no state left, the next read reduces from the first event once,
    # instead of resuming into the same call and starting over again.
    await _appended(job_store, fence, [("thinking", {"text": "..."}, 303)])
    assert await _rows_read(counts, lambda: _usage_holds(measured, job_pool, job)) == 303


async def _stored_row(pool, attempt_id: int) -> tuple[int, int, int | None]:
    async with pool.acquire() as conn:
        row = await conn.fetchrow(
            "SELECT event_seq, (rollup->>'tool_calls')::integer AS tool_calls, "
            "(state->>'event_seq')::integer AS state_seq "
            "FROM agent_attempt_thread_stats WHERE attempt_id = $1",
            attempt_id,
        )
    assert row is not None
    return row["event_seq"], row["tool_calls"], row["state_seq"]


async def _store(
    pool, rollup: AttemptStatsRollup, *, event_seq: int, state_seq: int | None, clear=False
) -> None:
    """Store one refresh of the attempt, as a read that reached ``event_seq`` leaves it."""
    target = {
        "attempt_id": rollup.attempt_id,
        "job_id": rollup.job_id,
        "event_seq": event_seq,
        "state": (
            None
            if state_seq is None
            else {"reducer_version": thread_stats.ATTEMPT_ROLLUP_VERSION, "event_seq": state_seq}
        ),
        "replace_state": clear,
    }
    async with pool.acquire() as conn:
        await attempt_rollups.store_attempt_rollups(conn, [target], [rollup])


async def test_storing_keeps_a_state_that_covers_a_prefix_of_the_rollup(job_store, job_pool):
    """A stored state never reaches past its row's rollup, whatever order refreshes land in."""
    job, fence = await _claimed(job_store)
    attempt_id = fence["attempt_id"]
    await _appended(job_store, fence, _calls(0, 100, client_seq=0))
    reads = await job_store.ledger.job_usage_reads(job_id=job["id"], user_id=job["user_id"])
    assert reads is not None
    [rollup] = reads["rollups"]
    assert await _stored_row(job_pool, attempt_id) == (300, 100, 300)

    # A refresh that resumed and wrote no state keeps the stored one, at the
    # same sequence and at a higher one.
    await _store(job_pool, rollup, event_seq=300, state_seq=None)
    assert await _stored_row(job_pool, attempt_id) == (300, 100, 300)
    await _store(job_pool, replace(rollup, tool_calls=101), event_seq=303, state_seq=None)
    assert await _stored_row(job_pool, attempt_id) == (303, 101, 300)

    # A lagging refresh, from a read that began before the newer one, changes
    # neither the rollup nor the state, whether it carries a state or clears it.
    await _store(job_pool, replace(rollup, tool_calls=7), event_seq=200, state_seq=200)
    assert await _stored_row(job_pool, attempt_id) == (303, 101, 300)
    await _store(job_pool, replace(rollup, tool_calls=7), event_seq=200, state_seq=None, clear=True)
    assert await _stored_row(job_pool, attempt_id) == (303, 101, 300)

    # A newer state replaces the stored one, and a refresh that could not
    # resume it replaces it even with none.
    await _store(job_pool, replace(rollup, tool_calls=102), event_seq=306, state_seq=306)
    assert await _stored_row(job_pool, attempt_id) == (306, 102, 306)
    await _store(
        job_pool, replace(rollup, tool_calls=103), event_seq=306, state_seq=None, clear=True
    )
    assert await _stored_row(job_pool, attempt_id) == (306, 103, None)

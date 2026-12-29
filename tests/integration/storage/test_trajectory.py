"""An attempt's log and its spans on Postgres: what is stored always adds up to what the log says."""

from __future__ import annotations

import asyncio
import json
import random
import re
from datetime import UTC, datetime, timedelta
from pathlib import Path
from typing import TYPE_CHECKING, Any, get_args

import asyncpg
import pytest
from tests.support.agent_jobs import claim_job, create_job

from cloud_agent.storage._sql.fences import lock_live_attempt
from cloud_agent.storage._sql.trajectory import append_records, read_records, read_spans
from cloud_agent_shared.trajectory.facts import Kind
from cloud_agent_shared.trajectory.records import (
    MAX_NO,
    Clock,
    End,
    Grow,
    Note,
    Open,
    State,
    Window,
    read_record,
)
from cloud_agent_shared.trajectory.spans import Span, fold

if TYPE_CHECKING:
    from collections.abc import Sequence

    from cloud_agent_shared.trajectory.records import Record

pytestmark = [pytest.mark.dbtest, pytest.mark.asyncio]

EXAMPLES = sorted((Path(__file__).parents[2] / "fixtures" / "trajectory").glob("*.json"))
NOON = datetime(2026, 12, 29, 12, tzinfo=UTC)


async def _attempt(store) -> int:
    await create_job(store)
    claim = await claim_job(store, worker_id="w1", lease_ttl_seconds=600)
    return int(claim["attempt_id"])


async def _append(pool, attempt_id: int, records: Sequence[Record]) -> None:
    async with pool.acquire() as conn, conn.transaction():
        assert await lock_live_attempt(conn, attempt_id, None) is not None
        await append_records(conn, attempt_id, records)


async def _read(pool, attempt_id: int) -> tuple[list[tuple[int, Record]], dict[int, Span]]:
    async with pool.acquire() as conn:
        return await read_records(conn, attempt_id), await read_spans(conn, attempt_id)


@pytest.mark.parametrize("path", EXAMPLES, ids=lambda path: path.stem)
@pytest.mark.parametrize("size", [1, 1000], ids=["one by one", "at once"])
async def test_each_example_is_stored_as_it_adds_up(job_store, job_pool, path, size) -> None:
    records = [read_record(value) for value in json.loads(path.read_text())["records"]]
    attempt_id = await _attempt(job_store)

    for start in range(0, len(records), size):
        await _append(job_pool, attempt_id, records[start : start + size])

    log, spans = await _read(job_pool, attempt_id)
    assert log == list(enumerate(records, start=1))
    assert spans == fold(log)


def _any_record(chance: random.Random) -> Record:
    """A record about one of a few spans, which often does not fit what came before it."""
    no = chance.choice([-1, 1, 2, 3, 4])
    at = NOON + timedelta(milliseconds=chance.randrange(5000))
    facts = chance.choice([{}, {"exit_code": chance.randrange(3)}, {"status": "ok"}])
    window = chance.choice([None, Window(at, chance.randrange(100))])
    make: list[Record] = [
        Open(no=no, kind=chance.choice(["tool", "text", "event"]), at=at, facts=facts),
        Open(no=no, kind="event", state="done", at=at, output={"a": [1, None, "é"]}),
        Grow(no=no, text="piece", reset=chance.random() < 0.2),
        End(no=no, at=at, state=chance.choice(["done", "failed"]), facts=facts),
        Note(no=chance.choice([0, no]), at=at, window=window, facts=facts),
    ]
    return chance.choice(make)


@pytest.mark.parametrize("seed", range(5))
async def test_any_log_in_any_uploads_is_stored_as_it_adds_up(job_store, job_pool, seed) -> None:
    chance = random.Random(seed)
    attempt_id = await _attempt(job_store)
    records: list[Record] = []

    for _ in range(20):
        upload = [_any_record(chance) for _ in range(chance.randrange(6))]
        await _append(job_pool, attempt_id, upload)
        records += upload
        log, spans = await _read(job_pool, attempt_id)
        assert log == list(enumerate(records, start=1))
        assert spans == fold(log)


async def test_growing_a_text_writes_no_span(job_store, job_pool) -> None:
    attempt_id = await _attempt(job_store)
    await _append(job_pool, attempt_id, [Open(no=1, kind="text")])
    version = "SELECT xmin::text FROM agent_spans WHERE attempt_id = $1 AND no = 1"
    before = await job_pool.fetchval(version, attempt_id)

    await _append(job_pool, attempt_id, [Grow(no=1, text="Hel"), Grow(no=1, text="lo")])
    # Nor does a record that changes nothing.
    await _append(job_pool, attempt_id, [Open(no=1, kind="tool")])

    assert await job_pool.fetchval(version, attempt_id) == before


async def test_a_reader_goes_on_from_the_last_record_it_has(job_store, job_pool) -> None:
    attempt_id = await _attempt(job_store)
    pieces = [Grow(no=1, text=str(n)) for n in range(5)]
    await _append(job_pool, attempt_id, pieces)

    async with job_pool.acquire() as conn:
        assert await read_records(conn, attempt_id, after=1, limit=2) == [
            (2, pieces[1]),
            (3, pieces[2]),
        ]
        assert await read_records(conn, attempt_id, after=5) == []


async def test_a_log_without_records_has_the_attempts_own_span(job_store, job_pool) -> None:
    attempt_id = await _attempt(job_store)
    await _append(job_pool, attempt_id, [])
    assert await _read(job_pool, attempt_id) == ([], {0: Span(no=0, kind="attempt")})


async def test_writers_at_once_leave_no_gap(job_store, job_pool) -> None:
    """Each waits for the attempt's row, so a record is stored after the one before it."""
    attempt_id = await _attempt(job_store)

    async def write(no: int) -> None:
        for _ in range(5):
            await _append(job_pool, attempt_id, [Grow(no=no, text="x"), Note(no=no)])

    await asyncio.gather(*(write(no) for no in (-2, -1, 1, 2)))

    log, spans = await _read(job_pool, attempt_id)
    assert [position for position, _ in log] == list(range(1, 41))
    assert spans == fold(log)
    times = await job_pool.fetch("SELECT stored_at FROM agent_records ORDER BY seq")
    assert times == sorted(times)


async def test_extreme_values_are_stored(job_store, job_pool) -> None:
    deep: Any = "end"
    for _ in range(3000):
        deep = [deep]
    first, last = datetime(1970, 1, 1, tzinfo=UTC), datetime(9998, 12, 31, 23, 59, 59, 999_999, UTC)
    attempt_id = await _attempt(job_store)

    await _append(
        job_pool,
        attempt_id,
        [
            Open(no=MAX_NO, kind="tool", name="a\x00b\ud800", at=first, input=deep),
            End(no=MAX_NO, at=last, output=[float("nan"), 10**400, "\x00"]),
            Open(no=-MAX_NO, kind="event", state="done", at=last),
        ],
    )

    log, spans = await _read(job_pool, attempt_id)
    assert spans == fold(log)
    assert spans[MAX_NO].name == "a\ufffdb\ufffd"
    assert (spans[MAX_NO].started_at, spans[-MAX_NO].started_at) == (first, last)
    ended = log[1][1]
    assert isinstance(ended, End)
    assert ended.output == [None, 10**400, "\ufffd"]


@pytest.mark.parametrize(
    ("constraint", "words"),
    [
        ("agent_spans_kind_check", Kind),
        ("agent_spans_state_check", State),
        ("agent_spans_clock_check", Clock),
    ],
)
async def test_the_schema_and_the_model_have_the_same_words(job_pool, constraint, words) -> None:
    definition = await job_pool.fetchval(
        "SELECT pg_get_constraintdef(oid) FROM pg_constraint WHERE conname = $1", constraint
    )
    assert set(re.findall(r"'(\w+)'", definition)) == set(get_args(words.__value__))


async def test_a_log_goes_with_its_attempt_and_needs_one(job_store, job_pool) -> None:
    attempt_id = await _attempt(job_store)
    await _append(job_pool, attempt_id, [Open(no=1, kind="tool")])

    async with job_pool.acquire() as conn:
        with pytest.raises(asyncpg.ForeignKeyViolationError):
            await append_records(conn, attempt_id + 1, [Grow(no=1, text="x")])
        await conn.execute("UPDATE agent_jobs SET current_attempt_id = NULL")
        await conn.execute("DELETE FROM agent_attempts WHERE id = $1", attempt_id)

    assert await job_pool.fetchval("SELECT COUNT(*) FROM agent_records") == 0
    assert await job_pool.fetchval("SELECT COUNT(*) FROM agent_spans") == 0

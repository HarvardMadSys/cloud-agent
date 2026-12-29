"""Turns read as their spans: whose turns, which spans, and how long the tools took."""

from __future__ import annotations

import random
from dataclasses import replace
from datetime import UTC, datetime, timedelta
from typing import TYPE_CHECKING, Any

import pytest
from tests.support.agent_jobs import create_job
from tests.support.attempt_ledger import seed_attempt
from tests.support.follow_ups import append_follow_up

from cloud_agent.storage._sql.trajectory import append_records
from cloud_agent.storage.repositories.trajectories import PostgresTrajectoryRepository
from cloud_agent_shared.trajectory.facts import MAX_COUNT
from cloud_agent_shared.trajectory.records import ATTEMPT, End, Note, Open, Window
from cloud_agent_shared.trajectory.spans import Span

if TYPE_CHECKING:
    from cloud_agent.domain.trajectory import Attempt
    from cloud_agent.storage.assembly import Storage
    from cloud_agent_shared.trajectory.records import Record

pytestmark = [pytest.mark.dbtest, pytest.mark.asyncio]

NOON = datetime(2026, 12, 29, 12, tzinfo=UTC)
#: The owner of the turns that ``create_job`` makes.
OWNER = "user-1"


async def _record(pool, attempt_id: int, *records: Record) -> None:
    async with pool.acquire() as conn, conn.transaction():
        await append_records(conn, attempt_id, records)


def _call(start: int, length: int | None, no: int = 1, **more: Any) -> Open:
    """A tool call that began ``start`` milliseconds past noon and is over."""
    at = NOON + timedelta(milliseconds=start)
    known: dict[str, Any] = {"kind": "tool", "state": "done", "at": at, "duration_ms": length}
    return Open(no=no, **known | more)


def _untimed(no: int) -> list[Record]:
    """A call that began and ended, and nobody knows when it ended."""
    return [_call(0, None, no, state="open"), End(no=no)]


async def _attempt(pool, store: Storage, *records: Record) -> Attempt:
    """A new attempt with ``records``, as it is read."""
    job, attempt_id = await seed_attempt(pool, store)
    await _record(pool, attempt_id, *records)
    [attempt] = (await store.trajectories.attempts([job["id"]], user_id=OWNER, limit=10))[job["id"]]
    return attempt


async def test_only_the_owners_turns_are_read_and_none_of_a_deleted_conversation(
    job_pool, job_store: Storage
) -> None:
    owned, attempt_id = await seed_attempt(job_pool, job_store)
    another = await create_job(job_store, user_id="user-2")
    deleted = await create_job(job_store)
    for job in (another, deleted):
        await seed_attempt(job_pool, job_store, job=job)
    await job_pool.execute(
        "UPDATE agent_threads SET deleted_at = NOW() WHERE id = $1", deleted["thread_id"]
    )
    asked = [owned["id"], another["id"], deleted["id"], "ajob_unknown"]

    turns = await job_store.trajectories.attempts(asked, user_id=OWNER, limit=10)

    assert {job_id: [attempt.id for attempt in runs] for job_id, runs in turns.items()} == {
        owned["id"]: [attempt_id]
    }


async def test_a_conversation_is_the_attempts_of_all_its_turns_in_their_order(
    job_pool, job_store: Storage
) -> None:
    """Whichever of its turns is named, and only to the owner while it is not deleted."""
    first, ran = await seed_attempt(job_pool, job_store, finished_at=NOON)
    waiting = await append_follow_up(
        job_pool, parent_job_id=first["id"], user_id=OWNER, prompt="and the docs"
    )
    assert waiting is not None
    await seed_attempt(job_pool, job_store)
    read = job_store.trajectories

    for turn in (first["id"], waiting["id"]):
        turns = await read.conversation(turn, user_id=OWNER)
        assert turns is not None
        assert [(job_id, [attempt.id for attempt in runs]) for job_id, runs in turns.items()] == [
            (first["id"], [ran]),
            (waiting["id"], []),
        ]
    own = await read.own_turn(first["id"], user_id=OWNER)
    assert own is not None
    assert own.attempts == await read.turn(first["id"]) == turns[first["id"]]

    assert await read.conversation(first["id"], user_id="user-2") is None
    assert await read.own_turn(first["id"], user_id="user-2") is None
    await job_pool.execute(
        "UPDATE agent_threads SET deleted_at = NOW() WHERE id = $1", first["thread_id"]
    )
    assert await read.conversation(first["id"], user_id=OWNER) is None
    assert await read.own_turn(first["id"], user_id=OWNER) is None


async def test_a_turn_that_has_not_run_has_no_attempts(job_store: Storage) -> None:
    job = await create_job(job_store)
    turns = await job_store.trajectories.attempts([job["id"]], user_id=OWNER, limit=10)
    assert turns == {job["id"]: []}


async def test_the_attempts_of_many_turns_are_read_in_one_statement(
    job_pool, job_store: Storage
) -> None:
    """Oldest first, and each as it is when it is read alone."""
    ran = {}
    for _ in range(3):
        # The later attempt has the lower id, so only its number can put it second.
        job, second_id = await seed_attempt(
            job_pool, job_store, attempt_no=2, started_at=NOON + timedelta(minutes=2)
        )
        _, first_id = await seed_attempt(
            job_pool,
            job_store,
            job=job,
            started_at=NOON,
            finished_at=NOON + timedelta(minutes=1),
        )
        await _record(job_pool, first_id, _call(0, 40))
        ran[job["id"]] = [first_id, second_id]
    await job_pool.execute(
        "UPDATE agent_attempts SET continuity_mode = 'hot', context_status = 'live' "
        "WHERE attempt_no = 2"
    )
    statements: list[Any] = []
    async with job_pool.acquire() as conn:
        with conn.query_logger(statements.append):
            turns = await PostgresTrajectoryRepository(conn).attempts(
                list(ran), user_id=OWNER, limit=10
            )

    assert len(statements) == 1
    assert {job_id: [attempt.id for attempt in runs] for job_id, runs in turns.items()} == ran
    for job_id, (first, second) in turns.items():
        assert (first.no, first.status, first.duration_ms) == (1, "finished", 60_000)
        assert (first.continuity_mode, first.context_status, first.tools_ms) == (None, None, 40)
        assert (second.no, second.status, second.duration_ms) == (2, "running", None)
        assert (second.continuity_mode, second.context_status) == ("hot", "live")
        for attempt in (first, second):
            alone = await job_store.trajectories.attempt(
                job_id=job_id, attempt_id=attempt.id, kinds=["tool"], limit=1
            )
            assert alone is not None and alone.attempt == attempt


async def test_a_turn_of_very_many_attempts_is_not_read_whole(job_pool, job_store: Storage) -> None:
    job, first = await seed_attempt(job_pool, job_store, finished_at=NOON)
    _, second = await seed_attempt(job_pool, job_store, job=job, attempt_no=2, finished_at=NOON)
    await seed_attempt(job_pool, job_store, job=job, attempt_no=3)

    turns = await job_store.trajectories.attempts([job["id"]], user_id=OWNER, limit=1)

    assert [attempt.id for attempt in turns[job["id"]]] == [first, second]


async def test_a_turn_without_attempts_takes_nothing_from_the_limit(
    job_pool, job_store: Storage
) -> None:
    """Only an answer with as many attempts as the limit can lack something."""
    waiting = [await create_job(job_store) for _ in range(2)]
    ran, _ = await seed_attempt(job_pool, job_store)
    asked = {job["id"] for job in (*waiting, ran)}

    turns = await job_store.trajectories.attempts(list(asked), user_id=OWNER, limit=2)

    assert turns.keys() == asked


async def test_an_attempt_is_read_only_as_part_of_its_own_turn(
    job_pool, job_store: Storage
) -> None:
    job, attempt_id = await seed_attempt(job_pool, job_store)
    another, _ = await seed_attempt(job_pool, job_store)

    async def read(job_id: str, attempt_id: int):
        return await job_store.trajectories.attempt(
            job_id=job_id, attempt_id=attempt_id, kinds=["tool"], limit=10
        )

    assert await read(job["id"], attempt_id) is not None
    assert await read(another["id"], attempt_id) is None
    assert await read(job["id"], 2**63 - 1) is None


async def test_an_attempt_has_its_spans_of_the_kinds_asked_for_in_the_order_they_opened(
    job_pool, job_store: Storage
) -> None:
    """Neither their numbers nor their times order them: hosts' clocks can disagree."""
    job, attempt_id = await seed_attempt(job_pool, job_store)
    began = NOON - timedelta(hours=1)
    await _record(
        job_pool,
        attempt_id,
        Open(no=1, kind="text", at=NOON),
        Open(no=3, kind="tool", at=NOON, name="Bash", facts={"call_id": "a"}),
        Open(no=2, kind="tool", at=NOON),
        Open(no=4, kind="process", at=began, name="make", parent=3, clock="exact"),
        Open(no=-1, kind="event", at=NOON),
        End(no=3, at=NOON + timedelta(seconds=2), state="failed", facts={"exit_code": 2}),
        Note(no=3, window=Window(began, 1500)),
        Note(no=ATTEMPT, facts={"process_events_lost": 0}),
    )

    async def read(kinds: list[Any], limit: int):
        trajectory = await job_store.trajectories.attempt(
            job_id=job["id"], attempt_id=attempt_id, kinds=kinds, limit=limit
        )
        assert trajectory is not None
        return [span.no for span in trajectory.spans], trajectory.cut, trajectory.spans

    numbers, cut, spans = await read(["tool", "process", "attempt"], 4)
    assert (numbers, cut) == ([ATTEMPT, 3, 2, 4], False)
    assert spans[1] == Span(
        no=3,
        kind="tool",
        name="Bash",
        state="failed",
        started_at=began,
        duration_ms=1500,
        clock="exact",
        facts={"call_id": "a", "exit_code": 2, "read_ms": 2000},
        opened=2,
        ended=6,
    )
    assert (await read(["tool", "process", "attempt"], 3))[:2] == ([ATTEMPT, 3, 2], True)
    assert (await read(["event"], 1))[:2] == ([-1], False)
    assert (await read(["request"], 1))[:2] == ([], False)


LATEST = datetime(9998, 12, 31, 23, 59, 59, 999_000, UTC)


@pytest.mark.parametrize(
    ("records", "took"),
    [
        pytest.param([], None, id="no spans"),
        pytest.param([Open(no=1, kind="text", at=NOON)], 0, id="no calls"),
        pytest.param([_call(0, 100), _call(200, 50, 2)], 150, id="one after another"),
        pytest.param([_call(0, 100), _call(100, 50, 2)], 150, id="at once after another"),
        pytest.param([_call(0, 100), _call(50, 100, 2)], 150, id="overlapping"),
        pytest.param([_call(0, 100), _call(20, 30, 2)], 100, id="one inside another"),
        pytest.param([_call(0, 100), _call(500, 0, 2)], 100, id="one of no length"),
        pytest.param([_call(0, 0)], 0, id="only one of no length"),
        pytest.param([_call(0, 100), _call(0, None, 2)], 100, id="one told of once it was over"),
        pytest.param([_call(0, None)], 0, id="only one told of once it was over"),
        pytest.param([_call(0, 100), *_untimed(2)], None, id="one without a length"),
        pytest.param([_call(0, 100), _call(0, None, 2, state="open")], None, id="one that runs"),
        pytest.param([_call(0, 100), _call(0, 9, 2, at=None)], None, id="one without a start"),
        pytest.param(
            [_call(0, 100), _call(500, 9000, 2, facts={"returned_ms": 7})], 107, id="returned early"
        ),
        pytest.param(
            [_call(0, None, state="open", facts={"returned_ms": 7})], 7, id="returned, still open"
        ),
        pytest.param([_call(0, MAX_COUNT)], MAX_COUNT, id="the largest length"),
        pytest.param([_call(0, MAX_COUNT, at=LATEST)], MAX_COUNT, id="the latest start"),
        pytest.param(
            [_call(0, 1, at=LATEST, facts={"returned_ms": MAX_COUNT})],
            MAX_COUNT,
            id="the latest return",
        ),
    ],
)
async def test_the_time_the_tools_took_counts_every_moment_once(
    job_pool, job_store: Storage, records, took
) -> None:
    assert (await _attempt(job_pool, job_store, *records)).tools_ms == took


@pytest.mark.parametrize(
    ("clocks", "exact"),
    [
        ([], False),
        (["exact"], True),
        (["read"], False),
        (["exact", "exact"], True),
        (["exact", "read"], False),
        (["exact", "stored"], False),
    ],
)
async def test_the_tools_time_is_exact_only_if_every_calls_is(
    job_pool, job_store: Storage, clocks, exact
) -> None:
    calls = [_call(0, 100, no, clock=clock) for no, clock in enumerate(clocks, start=1)]
    calls.append(_call(0, None, 8, clock="exact" if not exact else "read"))
    other = Open(no=9, kind="process", clock="exact" if not exact else "read")
    assert (await _attempt(job_pool, job_store, *calls, other)).tools_exact is exact


@pytest.mark.parametrize("measured", [True, False])
async def test_the_time_of_background_work_is_exact_if_its_launch_was_measured(
    job_pool, job_store: Storage, measured
) -> None:
    """The clock of the call says how the end of its work is known, which counts for no time."""
    facts = {"returned_ms": 7} | ({"returned_exact": True} if measured else {})
    attempt = await _attempt(
        job_pool, job_store, _call(0, 900, facts=facts), _call(20, 5, 2, clock="exact")
    )
    assert (attempt.tools_ms, attempt.tools_exact) == (12, measured)


async def test_the_tools_time_is_that_of_counting_the_milliseconds_one_by_one(
    job_pool, job_store: Storage
) -> None:
    chance = random.Random(20261229)
    millisecond = timedelta(milliseconds=1)
    job = await create_job(job_store)
    expected: list[int | None] = []
    for no in range(1, 301):
        _, attempt_id = await seed_attempt(
            job_pool, job_store, job=job, attempt_no=no, finished_at=NOON
        )
        calls = []
        ends: list[Record] = []
        busy: set[int] = set()
        for number in range(1, chance.randrange(2, 9)):
            start = timedelta(microseconds=chance.randrange(300_000))
            length = chance.choice([0, *(chance.randrange(100) for _ in range(30)), None])
            facts = {"returned_ms": chance.randrange(50)} if chance.random() < 0.2 else {}
            call = _call(0, length, number, at=NOON + start, facts=facts)
            if length is None:
                call = replace(call, state="open")
                ends.append(End(no=number))
            calls.append(call)
        lengths = [call.facts.get("returned_ms", call.duration_ms) for call in calls]
        for call, length in zip(calls, lengths, strict=True):
            first = (call.at - NOON) // millisecond
            busy.update(range(first, first + (length or 0)))
        expected.append(None if None in lengths else len(busy))
        await _record(job_pool, attempt_id, *calls, *ends)

    turns = await job_store.trajectories.attempts([job["id"]], user_id=OWNER, limit=300)

    assert None in expected and len(set(expected)) > 100
    assert [attempt.tools_ms for attempt in turns[job["id"]]] == expected

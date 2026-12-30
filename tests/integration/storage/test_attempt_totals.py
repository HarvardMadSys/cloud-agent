"""What an attempt's spans add up to, kept once it is over and otherwise added up when read."""

from __future__ import annotations

import random
from dataclasses import replace
from datetime import UTC, datetime, timedelta
from typing import TYPE_CHECKING, Any

import pytest
from tests.support.attempt_ledger import seed_attempt

from cloud_agent.domain.attempt_totals import TOKEN_COUNTS, AttemptTotals
from cloud_agent.storage._sql.trajectory import append_records
from cloud_agent.storage._sql.trajectory_events import forget_records, record_end
from cloud_agent_shared.trajectory.facts import MAX_COUNT
from cloud_agent_shared.trajectory.records import ATTEMPT, End, Note, Open

if TYPE_CHECKING:
    from cloud_agent.storage.assembly import Storage
    from cloud_agent_shared.trajectory.records import Record

pytestmark = [pytest.mark.dbtest, pytest.mark.asyncio]

NOON = datetime(2026, 12, 29, 12, tzinfo=UTC)
NOTHING: dict[str, Any] = {
    "tool_calls": 0,
    "failed_tool_calls": 0,
    "untimed_tool_calls": 0,
    "tools_ms": 0,
    "tools_exact": False,
    "recorded_ms": 0,
    "first_output_at": None,
    **dict.fromkeys(TOKEN_COUNTS),
}


def _at(milliseconds: int) -> datetime:
    return NOON + timedelta(milliseconds=milliseconds)


def _open(no: int, kind: Any, start: int = 0, length: int | None = 0, **more: Any) -> Open:
    """A span that began ``start`` milliseconds past noon and is over."""
    known: dict[str, Any] = {"state": "done", "at": _at(start), "duration_ms": length}
    return Open(no=no, kind=kind, **known | more)


def _answer(no: int, start: int = 0, length: int = 0, **tokens: int) -> Open:
    return _open(no, "answer", start, length, facts={f"{k}_tokens": n for k, n in tokens.items()})


async def _append(pool, attempt_id: int, *records: Record) -> None:
    async with pool.acquire() as conn, conn.transaction():
        await append_records(conn, attempt_id, records)


async def _kept(pool, attempt_id: int) -> bool:
    return await pool.fetchval(
        "SELECT EXISTS (SELECT FROM agent_attempt_totals WHERE attempt_id = $1)", attempt_id
    )


async def _totals(pool, store: Storage, *records: Record) -> AttemptTotals | None:
    """The totals of a new attempt that is over, the same whether or not they were kept."""
    job, attempt_id = await seed_attempt(pool, store, finished_at=NOON)
    await _append(pool, attempt_id, *records)
    assert await _kept(pool, attempt_id) is bool(records)
    [kept] = await store.trajectories.turn(job["id"])
    await pool.execute("DELETE FROM agent_attempt_totals WHERE attempt_id = $1", attempt_id)
    [summed] = await store.trajectories.turn(job["id"])
    assert summed == kept
    return kept.totals


@pytest.mark.parametrize(
    ("records", "expected"),
    [
        pytest.param([_open(1, "event")], {}, id="nothing that counts"),
        pytest.param(
            [_answer(1, input=5, output=7), _answer(2, input=1, output=2, reasoning=1)],
            {"input_tokens": 6, "output_tokens": 9, "reasoning_tokens": 1},
            id="answers add up",
        ),
        pytest.param(
            [_answer(1, prompt=50, output=1), _answer(2, prompt=70, output=1)],
            {"prompt_tokens": 120, "output_tokens": 2},
            id="all input",
        ),
        pytest.param(
            [_answer(1, prompt=50, output=1), _answer(2, output=1)],
            {"output_tokens": 2},
            id="one call did not say all its input",
        ),
        pytest.param(
            [_answer(1, prompt=50, output=1), _answer(2, input=0, output=0)],
            {"prompt_tokens": 50, "input_tokens": 0, "output_tokens": 1},
            id="a call that was cut takes nothing from the input of the others",
        ),
        pytest.param(
            [
                _answer(1, output=1),
                _answer(2, output=10),
                Note(no=ATTEMPT, facts={"output_tokens": 500, "counted_through": 1}),
            ],
            {"output_tokens": 510},
            id="the attempt's own count replaces the answers it covers",
        ),
        pytest.param(
            [_answer(1, output=MAX_COUNT), _answer(2, output=MAX_COUNT)],
            {"output_tokens": MAX_COUNT},
            id="no sum is larger than a count can be",
        ),
        pytest.param(
            [_answer(1, input=3, output=0)],
            {"input_tokens": 3, "output_tokens": 0},
            id="nothing was written",
        ),
        pytest.param(
            [_answer(1, input=3, output=0), _open(2, "text", 5, 5)],
            {"input_tokens": 3, "recorded_ms": 10, "first_output_at": _at(10)},
            id="no output beside a text is an unknown output",
        ),
        pytest.param(
            [_open(1, "tool", facts={"output_tokens": 4})], {"tool_calls": 1}, id="not of an answer"
        ),
    ],
)
async def test_every_token_counts_once(job_pool, job_store: Storage, records, expected) -> None:
    totals = await _totals(job_pool, job_store, *records)
    counts = {name: getattr(totals, name) for name in TOKEN_COUNTS}
    assert counts == {name: expected.get(name) for name in TOKEN_COUNTS}


@pytest.mark.parametrize(
    ("records", "expected"),
    [
        pytest.param(
            [
                _open(1, "tool", 0, 100, clock="exact"),
                _open(2, "tool", 50, 100, clock="exact", state="failed"),
                _open(3, "tool", 200, 10, clock="exact", state="stopped"),
            ],
            {
                "tool_calls": 3,
                "failed_tool_calls": 1,
                "tools_ms": 160,
                "tools_exact": True,
                "recorded_ms": 210,
                "first_output_at": NOON,
            },
            id="calls that overlap",
        ),
        pytest.param(
            [_open(1, "tool", 10, 20), _open(2, "tool", 0, None, state="open")],
            {
                "tool_calls": 2,
                "untimed_tool_calls": 1,
                "tools_ms": 20,
                "recorded_ms": 30,
                "first_output_at": NOON,
            },
            id="a call that never returned",
        ),
        pytest.param(
            [_open(1, "tool", 0, 900, facts={"returned_ms": 30}), _open(2, "text", 40, 60)],
            {"tool_calls": 1, "tools_ms": 30, "recorded_ms": 900, "first_output_at": NOON},
            id="a call that ran on after it returned",
        ),
        pytest.param(
            [_open(1, "answer", 100, 80), _open(2, "text", 110, 60), _open(3, "process", 0, 9000)],
            {"recorded_ms": 80, "first_output_at": _at(170)},
            id="a process that outlives everything",
        ),
        pytest.param(
            [
                _open(1, "answer", 100, 80),
                _open(2, "text", 110, 60),
                _open(3, "stage", -9000, 9000),
            ],
            {"recorded_ms": 80, "first_output_at": _at(170)},
            id="a startup before everything",
        ),
        pytest.param(
            [_open(1, "thinking", 5, 20), _open(2, "text", 30, None, state="open")],
            {"recorded_ms": 25, "first_output_at": _at(25)},
            id="a text that is not over is no output yet",
        ),
        pytest.param(
            [_open(1, "thinking", 5, None), _open(2, "text", 30, 20)],
            {"recorded_ms": 45, "first_output_at": _at(5)},
            id="a reasoning that came whole",
        ),
        pytest.param(
            [_open(1, "tool", 0, 100, clock="exact"), _open(2, "tool", 200, None)],
            {
                "tool_calls": 2,
                "tools_ms": 100,
                "tools_exact": True,
                "recorded_ms": 200,
                "first_output_at": NOON,
            },
            id="a call that was told of once it was over",
        ),
        pytest.param(
            [_open(1, "tool", 0, None, state="open"), End(no=1, state="stopped")],
            {"tool_calls": 1, "untimed_tool_calls": 1, "first_output_at": NOON},
            id="a call whose end has no time",
        ),
        pytest.param(
            [_open(1, "tool", 0, 5, at=None)],
            {"tool_calls": 1, "untimed_tool_calls": 1},
            id="a call that ran for a while, nobody knows when",
        ),
        pytest.param([_open(1, "text", 0, 5, at=None)], {}, id="no times"),
        pytest.param(
            [_open(1, "text", 0, MAX_COUNT)],
            {"recorded_ms": MAX_COUNT, "first_output_at": NOON + timedelta(days=7)},
            id="a length that nothing took",
        ),
    ],
)
async def test_the_times_leave_out_what_nobody_waited_for(
    job_pool, job_store: Storage, records, expected
) -> None:
    assert await _totals(job_pool, job_store, *records) == AttemptTotals(**NOTHING | expected)


def _event(no: int, name: str, start: int, length: int = 0, **more: Any) -> Open:
    return _open(no, "event", start, length, name=name, **more)


@pytest.mark.parametrize(
    ("records", "recorded_ms"),
    [
        pytest.param(
            [
                _event(1, "started", 0),
                _event(2, "workspace_preparing", 500, 9000),
                _event(3, "environment_prepared", 12_000),
                _event(4, "turn_started", 20_000),
                _event(5, "init", 20_100),
                _open(6, "text", 21_000, 2000),
                _event(7, "result", 23_800),
                _event(8, "shared_workspace_settled", 25_200),
            ],
            3800,
            id="from the prompt's handover to the result, without the wrap-up",
        ),
        pytest.param(
            [
                _event(1, "turn_started", 100),
                _open(2, "text", 90, 20),
                _event(3, "result", 200),
                _open(4, "text", 190, 30),
            ],
            130,
            id="the agent's own work always counts",
        ),
        pytest.param(
            [
                _event(1, "turn_started", 0),
                _event(2, "result", 100),
                _event(3, "result", 900),
                _event(4, "background_task_ended", 950),
            ],
            950,
            id="a turn that went on after a result",
        ),
        pytest.param(
            [
                _event(1, "turn_started", 0),
                _open(2, "text", 1000, 8000),
                _event(3, "result", 10_000),
                _event(4, "init", 12_000),
                *(_event(5 + n, "api_retry", 30_000 * (n + 1)) for n in range(9)),
                _event(14, "error", 300_000, state="failed"),
                _event(15, "shared_workspace_settled", 302_000),
            ],
            300_000,
            id="two results, of which the last is an error",
        ),
        pytest.param(
            [
                _event(1, "started", 0),
                _event(2, "turn_started", 20_000),
                _open(3, "text", 21_000, 2000),
                _event(4, "usage", 23_000),
                _event(5, "shared_tool_errors_observed", 25_000),
                _event(6, "shared_workspace_settled", 26_000),
            ],
            3000,
            id="an agent that tells of no result",
        ),
        pytest.param(
            [
                _event(1, "turn_started", 0),
                _open(2, "text", 1000, 4000),
                _event(-1, "sandbox_incident", 60_000),
                _event(-2, "attempt_superseded", 140_000),
            ],
            5000,
            id="a host that was lost",
        ),
        pytest.param(
            [
                _event(1, "turn_started", 0),
                _open(2, "text", 1000, 4000),
                _event(3, "cancelled_by_owner", 60_000),
                _event(4, "shared_workspace_settled", 61_000),
            ],
            60_000,
            id="an agent that worked in silence until its owner stopped it",
        ),
        pytest.param(
            [
                _event(1, "turn_started", 0),
                _open(2, "tool", 10, 80),
                _event(3, "result", 100, agent=2),
                _event(4, "error", 700),
            ],
            700,
            id="a subagent's result does not end the turn",
        ),
        pytest.param(
            [_event(1, "started", 0), _event(2, "init", 9000), _open(3, "text", 9500, 500)],
            1000,
            id="an older run that says when the CLI took the prompt",
        ),
        pytest.param(
            [_event(1, "started", 0), _open(2, "text", 9500, 500), _event(3, "error", 10_200)],
            700,
            id="an older run that says nothing of its prompt",
        ),
        pytest.param(
            [_event(1, "started", 0), _event(2, "error", 20_000)],
            0,
            id="a startup that failed",
        ),
    ],
)
async def test_the_start_of_the_sandbox_and_the_wrap_up_are_not_the_agents_time(
    job_pool, job_store: Storage, records, recorded_ms
) -> None:
    totals = await _totals(job_pool, job_store, *records)
    assert totals is not None
    assert totals.recorded_ms == recorded_ms


async def test_an_attempt_without_spans_has_no_totals(job_pool, job_store: Storage) -> None:
    assert await _totals(job_pool, job_store) is None


async def test_random_attempts_add_up_as_counting_them_by_hand_does(
    job_pool, job_store: Storage
) -> None:
    chance = random.Random(20261229)
    for _ in range(60):
        spans = [_random_span(chance, no) for no in range(1, chance.randrange(2, 14))]
        records: list[Record] = [*spans]
        untimed = [span for span in spans if span.duration_ms is None and chance.random() < 0.5]
        for span in untimed:
            records[span.no - 1] = replace(span, state="open")
            records.append(End(no=span.no, state=span.state))
        whole = {}
        if chance.random() < 0.3:
            whole = {"output_tokens": 1000, "counted_through": chance.randrange(1, 14)}
            records.append(Note(no=ATTEMPT, facts=whole))
        assert await _totals(job_pool, job_store, *records) == _by_hand(spans, whole, untimed)


def _random_span(chance: random.Random, no: int) -> Open:
    kind = chance.choice(
        ["answer", "thinking", "text", "tool", "tool", "process", "stage", "event"]
    )
    facts: dict[str, int] = {}
    if kind == "answer":
        facts = {name: chance.randrange(50) for name in TOKEN_COUNTS if chance.random() < 0.8}
    elif kind == "tool" and chance.random() < 0.2:
        facts = {"returned_ms": chance.randrange(50)}
        if chance.random() < 0.8:
            facts["returned_exact"] = True
    names = [None, "started", "turn_started", "init", "result", "shared_workspace_settled"]
    return _open(
        no,
        kind,
        chance.randrange(300),
        chance.choice([None, *(chance.randrange(100) for _ in range(9))]),
        state=chance.choice(["done", "failed", "stopped"]),
        clock=chance.choice(["exact", "exact", "read"]),
        name=chance.choice(names) if kind == "event" else None,
        facts=facts,
    )


def _by_hand(spans: list[Open], whole: dict[str, int], untimed: list[Open]) -> AttemptTotals:
    """The same totals, each millisecond and each count one by one."""
    tools = [span for span in spans if span.kind == "tool"]
    lengths = [span.facts.get("returned_ms", span.duration_ms) for span in tools]
    started = [(span.at - NOON) // timedelta(milliseconds=1) for span in spans]
    work = {"answer", "thinking", "text", "tool"}
    begun = [
        start
        for span, start in zip(spans, started, strict=True)
        if span.kind in work or span.name in ("turn_started", "init")
    ]
    platforms = ("started", "shared_workspace_settled")
    seen = [
        (start, start + (span.duration_ms or 0))
        for span, start in zip(spans, started, strict=True)
        if span.kind in work
        or (span.kind == "event" and span.name not in platforms and begun and start >= min(begun))
    ]
    busy = {
        (span.at - NOON) // timedelta(milliseconds=1) + passed
        for span, length in zip(tools, lengths, strict=True)
        for passed in range(length or 0)
    }
    output = [
        span.at + timedelta(milliseconds=0 if span.kind == "tool" else span.duration_ms or 0)
        for span in spans
        if span.kind in {"tool", "thinking", "text"}
    ]
    counted = [
        span.facts
        for span in spans
        if span.kind == "answer" and span.facts and span.no > whole.get("counted_through", 0)
    ]
    counted += [whole] if whole else []
    tokens = {
        name: sum(facts[name] for facts in counted if name in facts)
        if any(name in facts for facts in counted)
        else None
        for name in TOKEN_COUNTS
    }
    if not all("prompt_tokens" in facts or facts.get("input_tokens") == 0 for facts in counted):
        tokens["prompt_tokens"] = None
    if tokens["output_tokens"] == 0 and any(span.kind == "text" for span in spans):
        tokens["output_tokens"] = None
    return AttemptTotals(
        tool_calls=len(tools),
        failed_tool_calls=sum(span.state == "failed" for span in tools),
        untimed_tool_calls=sum(
            length is None and span in untimed for span, length in zip(tools, lengths, strict=True)
        ),
        tools_ms=len(busy),
        tools_exact={
            "returned_exact" in span.facts if "returned_ms" in span.facts else span.clock == "exact"
            for span, length in zip(tools, lengths, strict=True)
            if length is not None
        }
        == {True},
        recorded_ms=max(end for _, end in seen) - min(start for start, _ in seen) if seen else 0,
        first_output_at=min(output, default=None),
        **tokens,
    )


async def test_totals_are_kept_when_the_attempt_ends_and_follow_what_comes_after(
    job_pool, job_store: Storage
) -> None:
    job, attempt_id = await seed_attempt(job_pool, job_store)

    async def output() -> int | None:
        [attempt] = await job_store.trajectories.turn(job["id"])
        assert attempt.totals is not None
        return attempt.totals.output_tokens

    await _append(job_pool, attempt_id, _answer(1, output=5))
    assert (await _kept(job_pool, attempt_id), await output()) == (False, 5)

    await job_pool.execute(
        "UPDATE agent_attempts SET status = 'finished', finished_at = NOW() WHERE id = $1",
        attempt_id,
    )
    async with job_pool.acquire() as conn, conn.transaction():
        await record_end(conn, attempt_id)
    assert (await _kept(job_pool, attempt_id), await output()) == (True, 5)

    await _append(job_pool, attempt_id, _answer(2, output=3), End(no=1, at=_at(9)))
    assert (await _kept(job_pool, attempt_id), await output()) == (True, 8)

    async with job_pool.acquire() as conn, conn.transaction():
        await forget_records(conn, attempt_id)
    [attempt] = await job_store.trajectories.turn(job["id"])
    assert (await _kept(job_pool, attempt_id), attempt.totals) == (False, None)


async def test_an_attempt_ends_even_if_its_totals_cannot_be_kept(
    job_pool, job_store: Storage
) -> None:
    _, attempt_id = await seed_attempt(job_pool, job_store)
    await _append(job_pool, attempt_id, _answer(1, output=5))
    async with job_pool.acquire() as conn:
        await conn.execute("ALTER TABLE agent_attempt_totals RENAME TO agent_attempt_totals_away")
        try:
            async with conn.transaction():
                await conn.execute(
                    "UPDATE agent_attempts SET status = 'finished', finished_at = NOW() WHERE id = $1",
                    attempt_id,
                )
                await record_end(conn, attempt_id)
        finally:
            await conn.execute(
                "ALTER TABLE agent_attempt_totals_away RENAME TO agent_attempt_totals"
            )
    status = await job_pool.fetchval("SELECT status FROM agent_attempts WHERE id = $1", attempt_id)
    assert status == "finished"

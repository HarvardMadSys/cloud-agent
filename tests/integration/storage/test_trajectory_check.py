"""What the check of the logs finds before the events that they were made of can go."""

from __future__ import annotations

import asyncio
import json

import pytest
from tests.integration.storage.test_recorded_events import TURNS, _events, _fence
from tests.integration.storage.test_trajectory_conversion import _call, _end, _process, _report
from tests.support.db import db_config

from cloud_agent.deployment import check_trajectories
from cloud_agent.storage.repositories import trajectory_check
from cloud_agent_shared.trajectory.events import reader, resources
from cloud_agent_shared.trajectory.events.reader import EventReader

pytestmark = [pytest.mark.dbtest, pytest.mark.asyncio]


#: What a report says of the times of a call that the host read, and of one measured exactly.
TIMES = [
    {"started_at": "2026-12-29T12:00:01.234Z", "duration_ms": 1357},
    {"started_at": "2026-12-29T12:00:02.345Z", "duration_ms": 2468, "timing_source": "exact"},
]
MEASURED = {
    "ppid": 4321,
    "executable": "/usr/bin/make",
    "started_at": "2026-12-29T12:00:03.456Z",
    "started_offset_ms": 3579,
    "duration_ms": 4680,
    "exit_code": 137,
    "observed_exit": True,
    "cpu_usec": 57913,
    "mem_peak_bytes": 68024,
    "io_read_bytes": 79135,
    "io_write_bytes": 80246,
    "io_rchar_bytes": 91357,
    "io_wchar_bytes": 10468,
}


async def _ended_turn(job_store, job_pool, path) -> int:
    """A turn that was recorded as it ran, with a report of its processes. The id of its attempt."""
    turn = json.loads(path.read_text())
    fence = await _fence(job_store)
    await job_pool.execute("UPDATE agent_jobs SET runtime = $1", turn["runtime"])
    events, commands = _events(turn), job_store.attempt_commands
    await commands.append_events(**fence, events=events)
    called = [e.payload for e in events if e.event_type == "tool_use" and "id" in e.payload]
    calls = [
        _call(n, call["id"], tool_name=call["name"], **TIMES[n % 2])
        for n, call in enumerate(called, 1)
    ]
    report = _report(calls, [_process(1, []), _process(2, [1] if calls else [], **MEASURED)])
    assert await commands.record_attempt_resources(**fence, rollup=report)
    await _end(job_pool)
    return fence["attempt_id"]


async def _stored(job_pool) -> list[object]:
    return [
        await job_pool.fetch(f"SELECT * FROM {name} ORDER BY attempt_id, no, 3")
        for name in ("agent_records", "agent_spans")
    ]


#: Without the line of the prompt, which has Codex's ids of the thread and the turn.
SHORTENED = {"codex_plan_files_collab", "codex_repeat_and_interrupt"}


@pytest.mark.parametrize(
    "path", [path for path in TURNS if path.stem not in SHORTENED], ids=lambda path: path.stem
)
async def test_a_log_that_says_what_its_events_say_is_found_the_same(
    job_store, job_pool, capsys, path
) -> None:
    await _ended_turn(job_store, job_pool, path)
    before = await _stored(job_pool)

    assert await check_trajectories.check(job_store)

    assert capsys.readouterr().out == "the same: 1, different: 0\n"
    assert await _stored(job_pool) == before


async def test_a_difference_is_told_by_its_place_and_not_by_its_words(
    job_store, job_pool, capsys
) -> None:
    attempt = await _ended_turn(job_store, job_pool, TURNS[0])
    no = await job_pool.fetchval(
        """UPDATE agent_records r SET value = value || '{"output": "secret words"}'
           FROM agent_spans s
           WHERE s.kind = 'tool' AND r.attempt_id = s.attempt_id AND r.seq = s.ended
                 AND s.no = (SELECT MIN(no) FROM agent_spans WHERE kind = 'tool')
           RETURNING s.no"""
    )
    await job_pool.execute("UPDATE agent_spans SET duration_ms = 1 WHERE no = 0")

    assert not await check_trajectories.check(job_store)

    assert capsys.readouterr().out.splitlines() == [
        f"attempt {attempt}: span 0: its row is not what its records add up to",
        f"attempt {attempt}: span {no} (tool): output",
        "the same: 0, different: 1",
    ]
    assert await check_trajectories.check(job_store, after=attempt)


async def test_the_command_ends_with_1_while_a_log_is_still_to_be_made(
    job_store, job_pool, capsys, monkeypatch
) -> None:
    await _ended_turn(job_store, job_pool, TURNS[0])
    await job_pool.execute("DELETE FROM agent_records")
    dsn = "postgresql://{user}:{password}@{host}:{port}/{database}".format(**db_config())
    monkeypatch.setenv(check_trajectories.ENV_DATABASE_URL, dsn)
    monkeypatch.setattr("sys.argv", ["check_trajectories"])

    with pytest.raises(SystemExit) as ended:
        await asyncio.to_thread(check_trajectories.main)

    assert ended.value.code == 1
    assert capsys.readouterr().out == "the same: 0, different: 0, still to be made: 1\n"


async def test_a_span_without_its_row_is_told_of(job_store, job_pool, capsys) -> None:
    attempt = await _ended_turn(job_store, job_pool, TURNS[0])
    await job_pool.execute("DELETE FROM agent_spans WHERE no = 1")

    assert not await check_trajectories.check(job_store)

    assert capsys.readouterr().out.splitlines() == [
        f"attempt {attempt}: span 1: its row is not what its records add up to",
        "the same: 0, different: 1",
    ]


async def test_what_the_reader_leaves_out_is_told_of(
    job_store, job_pool, capsys, monkeypatch
) -> None:
    """A log that is made again lacks the same, so comparing the two would not show it."""
    monkeypatch.setitem(reader._READERS, "error", lambda *_args: None)
    monkeypatch.setattr(EventReader, "_add", lambda *_args, **_more: None)
    monkeypatch.setattr(resources, "_FACTS_OF_A_PROCESS", ("pid", "uid", "exit_code"))
    attempt = await _ended_turn(job_store, job_pool, TURNS[0])

    assert not await check_trajectories.check(job_store)

    told = capsys.readouterr().out
    assert f"attempt {attempt}: no record has error text (1)" in told
    assert f"attempt {attempt}: no record has report processes[].cpu_usec (1)" in told


async def test_a_report_without_an_event_is_told_of(job_store, job_pool, capsys) -> None:
    attempt = await _ended_turn(job_store, job_pool, TURNS[0])
    await job_pool.execute("DELETE FROM agent_records")
    await job_pool.execute("DELETE FROM agent_job_events")

    assert not await check_trajectories.check(job_store)

    assert capsys.readouterr().out.splitlines() == [
        f"attempt {attempt}: its report is in no log, as it has no event",
        "the same: 0, different: 1",
    ]


async def test_one_log_that_cannot_be_made_does_not_keep_others_from_being_compared(
    job_store, job_pool, capsys, monkeypatch
) -> None:
    first = await _ended_turn(job_store, job_pool, TURNS[0])
    await _ended_turn(job_store, job_pool, TURNS[1])
    make = trajectory_check.make_records

    async def make_or_fail(conn, attempt_id, *args) -> None:
        if attempt_id == first:
            await conn.execute("SELECT 1 / 0")
        await make(conn, attempt_id, *args)

    monkeypatch.setattr(trajectory_check, "make_records", make_or_fail)

    assert not await check_trajectories.check(job_store)

    assert capsys.readouterr().out.splitlines() == [
        f"attempt {first}: it cannot be made again: DivisionByZeroError",
        "the same: 1, different: 1",
    ]


@pytest.mark.parametrize(
    ("change", "outcome", "good"),
    [
        ("status = 'running', finished_at = NULL", "still running", False),
        ("uploads = 1", "written by its host", True),
    ],
)
async def test_a_log_that_is_not_compared_is_counted(
    job_store, job_pool, capsys, change, outcome, good
) -> None:
    await _ended_turn(job_store, job_pool, TURNS[0])
    await job_pool.execute(f"UPDATE agent_attempts SET {change}")

    assert await check_trajectories.check(job_store) is good

    assert capsys.readouterr().out == f"the same: 0, different: 0, {outcome}: 1\n"

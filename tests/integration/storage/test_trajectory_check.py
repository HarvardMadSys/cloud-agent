"""What the check of the logs finds before the events that they were made of can go."""

from __future__ import annotations

import asyncio
import json

import pytest
from tests.integration.storage.test_recorded_events import TURNS, _events, _fence
from tests.integration.storage.test_trajectory_conversion import _call, _end, _process, _report
from tests.support.db import db_config

from cloud_agent.deployment import check_trajectories
from cloud_agent_shared.trajectory.events.reader import EventReader

pytestmark = [pytest.mark.dbtest, pytest.mark.asyncio]


async def _ended_turn(job_store, job_pool, path) -> int:
    """A turn that was recorded as it ran, with a report of its processes. The id of its attempt."""
    turn = json.loads(path.read_text())
    fence = await _fence(job_store)
    await job_pool.execute("UPDATE agent_jobs SET runtime = $1", turn["runtime"])
    events, commands = _events(turn), job_store.attempt_commands
    await commands.append_events(**fence, events=events)
    called = [e.payload["id"] for e in events if e.event_type == "tool_use" and "id" in e.payload]
    report = _report([_call(n, name) for n, name in enumerate(called, 1)], [_process(1, [])])
    assert await commands.record_attempt_resources(**fence, rollup=report)
    await _end(job_pool)
    return fence["attempt_id"]


async def _stored(job_pool) -> list[object]:
    return [
        await job_pool.fetch(f"SELECT * FROM {name} ORDER BY attempt_id, no, 3")
        for name in ("agent_records", "agent_spans")
    ]


@pytest.mark.parametrize("path", TURNS, ids=lambda path: path.stem)
async def test_a_log_that_says_what_its_events_say_is_found_the_same(
    job_store, job_pool, capsys, path
) -> None:
    await _ended_turn(job_store, job_pool, path)
    before = await _stored(job_pool)

    assert await check_trajectories.check(job_store)

    assert capsys.readouterr().out == "the same: 1, different: 0, still to be made: 0\n"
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
        "the same: 0, different: 1, still to be made: 0",
    ]
    assert await check_trajectories.check(job_store, after=attempt)


async def test_the_command_ends_with_1_while_a_log_is_still_to_be_made(
    job_store, job_pool, capsys, monkeypatch
) -> None:
    attempt = await _ended_turn(job_store, job_pool, TURNS[0])
    await job_pool.execute("DELETE FROM agent_records")
    dsn = "postgresql://{user}:{password}@{host}:{port}/{database}".format(**db_config())
    monkeypatch.setenv(check_trajectories.ENV_DATABASE_URL, dsn)
    monkeypatch.setattr("sys.argv", ["check_trajectories"])

    with pytest.raises(SystemExit) as ended:
        await asyncio.to_thread(check_trajectories.main)

    assert ended.value.code == 1
    assert capsys.readouterr().out.splitlines() == [
        f"attempt {attempt}: its log is still to be made",
        "the same: 0, different: 0, still to be made: 1",
    ]


async def test_an_event_that_leaves_no_record_is_told_of(
    job_store, job_pool, capsys, monkeypatch
) -> None:
    attempt = await _ended_turn(job_store, job_pool, TURNS[0])
    monkeypatch.setattr(EventReader, "read_or_keep", lambda *_args, **_more: None)

    assert not await check_trajectories.check(job_store)

    assert f"attempt {attempt}: event 1: it leaves no record" in capsys.readouterr().out

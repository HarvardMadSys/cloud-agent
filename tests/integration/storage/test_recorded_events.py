"""Stored events and the records written beside them, through the path that hosts' uploads take."""

from __future__ import annotations

import asyncio
import json
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

import pytest
from tests.support.agent_jobs import claim_job, create_job

from cloud_agent.domain.execution import ReportedEvent
from cloud_agent.storage._sql import events as events_sql, trajectory_events as stored_events
from cloud_agent.storage._sql.trajectory import read_records, read_spans
from cloud_agent_shared.trajectory.events import reader
from cloud_agent_shared.trajectory.events.reader import EventReader
from cloud_agent_shared.trajectory.records import ATTEMPT, Open
from cloud_agent_shared.trajectory.spans import fold

pytestmark = [pytest.mark.dbtest, pytest.mark.asyncio]

TURNS = sorted((Path(__file__).parents[2] / "fixtures" / "trajectory_events").glob("*.json"))
NOON = datetime(2026, 12, 29, 12, tzinfo=UTC)


def _events(turn: dict[str, Any]) -> list[ReportedEvent]:
    return [
        ReportedEvent(
            event["event_type"],
            event["payload"],
            number,
            datetime.fromisoformat(event["at"]) if event["at"] else None,
        )
        for number, event in enumerate(turn["events"], start=1)
    ]


async def _fence(store, runtime: str = "claude-code") -> dict[str, int]:
    await create_job(store, runtime=runtime)
    claim = await claim_job(store, worker_id="w1", lease_ttl_seconds=600)
    return {"attempt_id": claim["attempt_id"], "lease_generation": claim["lease_generation"]}


async def _log(pool, attempt_id: int):
    async with pool.acquire() as conn:
        return await read_records(conn, attempt_id), await read_spans(conn, attempt_id)


@pytest.mark.parametrize("path", TURNS, ids=lambda path: path.stem)
@pytest.mark.parametrize("size", [1, 3, 100])
async def test_uploads_of_any_size_leave_the_log_of_the_whole_turn(
    job_store, job_pool, path, size
) -> None:
    """What a reader must know between two uploads is all in the spans that are stored."""
    turn = json.loads(path.read_text())
    # One without a time gets that of its storing, which is not known here.
    events = [event._replace(occurred_at=event.occurred_at or NOON) for event in _events(turn)]
    fence = await _fence(job_store)
    await job_pool.execute("UPDATE agent_jobs SET runtime = $1", turn["runtime"])

    for start in range(0, len(events), size):
        batch = events[start : start + size]
        # A host sends a batch again when the answer to it is lost.
        for _ in range(2):
            assert await job_store.attempt_commands.append_events(**fence, events=batch)

    whole = EventReader(turn["runtime"])
    for event in events:
        whole.read(event)
    log, spans = await _log(job_pool, fence["attempt_id"])
    assert [record for _, record in log] == whole.records
    assert spans == fold(log)


async def test_uploads_at_the_same_time_leave_one_whole_log(job_store, job_pool) -> None:
    """Each has the attempt's row to itself, so none misses what another wrote."""
    fence = await _fence(job_store)
    commands = job_store.attempt_commands
    window = {"measurement_id": "measured-1", "state": "collecting"}

    async def say(number: int) -> None:
        call = ReportedEvent("tool_use", {"name": "Bash", "id": str(number)}, 2 * number, NOON)
        text = ReportedEvent("message", {"text": f"{number}"}, 2 * number + 1, NOON)
        assert await commands.append_events(**fence, events=[call, text])

    async def measure(number: int) -> None:
        await commands.record_attempt_turn_summary(
            **fence,
            measurement_id="measured-1",
            report_seq=number,
            state="collecting",
            summary=window,
        )

    await asyncio.gather(*(write(no) for no in range(1, 13) for write in (say, measure)))

    log, spans = await _log(job_pool, fence["attempt_id"])
    assert [seq for seq, _ in log] == list(range(1, len(log) + 1))
    assert spans == fold(log)
    stored = await job_pool.fetch(
        "SELECT payload->>'text' AS text FROM agent_job_events WHERE event_type = 'message' "
        "ORDER BY seq"
    )
    texts = [span.no for span in spans.values() if span.kind == "text"]
    opened = {record.no: record for _, record in log if isinstance(record, Open)}
    assert [opened[no].output for no in texts] == [row["text"] for row in stored]
    assert len(texts) == 12
    assert spans[ATTEMPT].facts["member_window"] == window


async def test_an_event_that_cannot_be_read_is_kept_as_it_came(
    job_store, job_pool, monkeypatch
) -> None:
    fence = await _fence(job_store)

    def fail(*_: object) -> None:
        raise RuntimeError("no reading of this")

    monkeypatch.setitem(reader._READERS, "diff", fail)
    appended = await job_store.attempt_commands.append_events(
        **fence,
        events=[
            ReportedEvent("diff", {"text": "x"}, 1, NOON),
            ReportedEvent("message", {"text": "Done."}, 2, NOON),
        ],
    )

    assert appended is not None and len(appended.event_ids) == 2
    log, spans = await _log(job_pool, fence["attempt_id"])
    assert [span.name or span.kind for span in spans.values()] == [
        "attempt",
        "unread",
        "answer",
        "text",
    ]
    assert log[0][1].data == {"event_type": "diff", "payload": {"text": "x"}}


async def test_records_that_cannot_be_written_cost_the_turn_nothing(
    job_store, job_pool, monkeypatch
) -> None:
    """The attempt is left without a log, for one with a hole in it would look whole."""
    fence = await _fence(job_store)
    messages = [ReportedEvent("message", {"text": str(n)}, n, NOON) for n in (1, 2, 3)]
    await job_store.attempt_commands.append_events(**fence, events=messages[:1])

    async def fail(conn, *_: object) -> None:
        await conn.execute("SELECT 1 / 0")

    with monkeypatch.context() as broken:
        broken.setattr(stored_events, "append_records", fail)
        appended = await job_store.attempt_commands.append_events(**fence, events=messages[1:2])
    assert appended is not None and len(appended.event_ids) == 1
    await job_store.attempt_commands.append_events(**fence, events=messages[2:])

    assert await job_pool.fetchval("SELECT COUNT(*) FROM agent_job_events") == 3
    assert await job_pool.fetchval("SELECT COUNT(*) FROM agent_records") == 0
    assert await job_pool.fetchval("SELECT COUNT(*) FROM agent_spans") == 0


@pytest.mark.parametrize("missing", [1, 2])
async def test_a_log_that_lacks_an_event_is_not_kept(
    job_store, job_pool, monkeypatch, missing
) -> None:
    """While a release is replaced, the control plane before it can store some of a turn."""
    fence = await _fence(job_store)

    async def none(*_: object, **__: object) -> None:
        return None

    for number in (1, 2, 3):
        with monkeypatch.context() as earlier_release:
            if number == missing:
                earlier_release.setattr(events_sql, "record_events", none)
            message = ReportedEvent("message", {"text": str(number)}, number, NOON)
            await job_store.attempt_commands.append_events(**fence, events=[message])

    assert await job_pool.fetchval("SELECT COUNT(*) FROM agent_job_events") == 3
    assert await job_pool.fetchval("SELECT COUNT(*) FROM agent_records") == 0
    assert await job_pool.fetchval("SELECT COUNT(*) FROM agent_spans") == 0


async def test_a_turn_that_ends_none_of_its_calls_costs_later_uploads_nothing(
    job_store, job_pool, monkeypatch
) -> None:
    """A sandbox could open calls without end, and every upload reads all that are open."""
    monkeypatch.setattr(stored_events, "_MOST_KNOWN", 10)
    fence = await _fence(job_store)

    async def call(*numbers: int) -> int:
        calls = [
            ReportedEvent("tool_use", {"name": "Bash", "id": str(no)}, no, NOON) for no in numbers
        ]
        assert await job_store.attempt_commands.append_events(**fence, events=calls)
        return await job_pool.fetchval("SELECT COUNT(*) FROM agent_records")

    assert await call(*range(1, 11)) > 0
    assert await call(11) == 0
    assert await call(12) == 0

    # Once it is over nobody waits for its log.
    await job_pool.execute("UPDATE agent_attempts SET status = 'finished', finished_at = NOW()")
    done = await job_store.trajectory_conversion.convert(before=None, window=10, max_events=100)
    assert done.attempts == 1
    assert await job_pool.fetchval("SELECT COUNT(*) FROM agent_spans WHERE kind = 'tool'") == 12

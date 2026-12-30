"""The log of a turn whose host writes its records, and what they do to the conversation."""

from __future__ import annotations

import asyncio
import json
from datetime import UTC, datetime, timedelta
from functools import partial
from pathlib import Path
from typing import Any

import pytest
from tests.support.agent_jobs import claim_job, create_job, expire_attempt, give_back

from cloud_agent.context.context_timing import assemble_timing
from cloud_agent.domain.attempt_totals import session_statistics, thread_stats
from cloud_agent.domain.execution import ReportedEvent
from cloud_agent.domain.notices import sandbox_incident
from cloud_agent.domain.record_uploads import RecordUpload, read_records as read_uploaded
from cloud_agent.storage._sql import turn_log
from cloud_agent.storage._sql.trajectory import read_records, read_spans
from cloud_agent.storage._sql.trajectory_events import record_end
from cloud_agent_host.cli_events.stream_redaction import Row
from cloud_agent_host.turn_log import TurnLog
from cloud_agent_shared.trajectory.records import ATTEMPT, End, Grow, Note, Open, write_record
from cloud_agent_shared.trajectory.spans import fold

pytestmark = [pytest.mark.dbtest, pytest.mark.asyncio]

TURNS = sorted((Path(__file__).parents[2] / "fixtures" / "trajectory_events").glob("*.json"))
NOON = datetime(2026, 12, 29, 12, tzinfo=UTC)
#: What a message of the transcript says, without where it came from.
TOLD = "SELECT role, content, truncated, mid_turn FROM agent_thread_messages ORDER BY id"


async def _claimed(store, *, writes_records: bool = True) -> dict[str, Any]:
    await create_job(store)
    claim = await claim_job(
        store, worker_id="w1", lease_ttl_seconds=600, writes_records=writes_records
    )
    assert claim is not None
    return claim


def _fence(claim: dict[str, Any]) -> dict[str, int]:
    return {"attempt_id": claim["attempt_id"], "lease_generation": claim["lease_generation"]}


async def _send(store, claim, number: int, *records, **said) -> bool | None:
    return await store.attempt_commands.store_upload(
        **_fence(claim), upload=RecordUpload(number=number, records=records, **said)
    )


async def _log(pool, claim):
    async with pool.acquire() as conn:
        attempt_id = claim["attempt_id"]
        return await read_records(conn, attempt_id), await read_spans(conn, attempt_id)


def _text(no: int, said: str, **fields) -> Open:
    return Open(no=no, kind="text", at=NOON, state="done", output=said, **fields)


@pytest.mark.parametrize("path", TURNS, ids=lambda path: path.stem)
async def test_records_leave_what_the_events_they_say_the_same_as_left(
    job_store, job_pool, path
) -> None:
    """The log, its spans and the transcript, for a turn told by a host of either release."""
    turn = json.loads(path.read_text())
    events = [
        ReportedEvent(
            event["event_type"],
            event["payload"],
            number,
            datetime.fromisoformat(event["at"]) if event["at"] else NOON,
        )
        for number, event in enumerate(turn["events"], start=1)
    ]
    left = []
    for writes_records in (False, True):
        claim = await _claimed(job_store, writes_records=writes_records)
        await job_pool.execute("UPDATE agent_jobs SET runtime = $1", turn["runtime"])
        host = TurnLog(turn["runtime"])
        for number, event in enumerate(events, start=1):
            if writes_records:
                told = host.event(Row(event.event_type, event.payload, event.occurred_at))
                records, unread = read_uploaded(map(json.loads, told))
                assert not unread
                assert await _send(job_store, claim, number, *records) is False
            else:
                stored = await job_store.attempt_commands.append_events(
                    **_fence(claim), events=[event]
                )
                assert stored is not None
        log, spans = await _log(job_pool, claim)
        assert spans == fold(log)
        transcript = [tuple(row) for row in await job_pool.fetch(TOLD)]
        left.append((log, spans, transcript))
        await job_pool.execute("DELETE FROM agent_thread_messages")
        await give_back(job_store, claim)
        await job_pool.execute("UPDATE agent_jobs SET state = 'cancelled'")
    of_events, of_records = left
    assert of_records == of_events


@pytest.mark.parametrize("writes_records", [False, True], ids=["in events", "in records"])
async def test_the_start_of_the_sandbox_is_not_the_models_time(
    job_store, job_pool, writes_records
) -> None:
    """For a host of either release, and once more after an earlier control plane summed it up."""
    claim = await _claimed(job_store, writes_records=writes_records)
    host = TurnLog("claude-code")
    told = [
        ("lifecycle", {"phase": "started"}, 0),
        ("lifecycle", {"phase": "environment_prepared"}, 15),
        ("lifecycle", {"phase": "turn_started"}, 20),
        ("message", {"text": "Hello."}, 23),
        ("usage", {"output_tokens": 40}, 23),
        ("lifecycle", {"phase": "result"}, 24),
        ("lifecycle", {"phase": "shared_workspace_settled"}, 26),
    ]
    for number, (kind, payload, after) in enumerate(told, start=1):
        at = NOON + timedelta(seconds=after)
        if writes_records:
            records, _ = read_uploaded(map(json.loads, host.event(Row(kind, payload, at))))
            assert await _send(job_store, claim, number, *records) is False
        else:
            event = ReportedEvent(kind, payload, number, at)
            assert await job_store.attempt_commands.append_events(**_fence(claim), events=[event])
    async with job_pool.acquire() as conn, conn.transaction():
        await conn.execute("UPDATE agent_attempts SET status = 'finished', finished_at = NOW()")
        await record_end(conn, claim["attempt_id"])

    async def figures() -> tuple[float | None, ...]:
        attempts = await job_store.trajectories.turn(claim["id"])
        times = await job_store.conversation_contexts.times(claim["id"], user_id="user-1")
        admin = session_statistics(attempts)
        return (
            admin.model_seconds,
            admin.output_tokens_per_second,
            thread_stats([attempts]).output_tokens_per_second,
            assemble_timing(times).active_ms,
        )

    assert await figures() == (4, 10, 10, 4000)
    log = await _log(job_pool, claim)
    convert = partial(
        job_store.trajectory_conversion.convert, before=None, window=100, max_events=10_000
    )
    assert (await convert()).attempts == 0
    await job_pool.execute("UPDATE agent_attempts SET log_version = 3")
    await job_pool.execute("UPDATE agent_attempt_totals SET recorded_ms = 26000")
    assert (await figures())[0] == 26

    assert (await convert()).attempts == 1

    assert await figures() == (4, 10, 10, 4000)
    assert await _log(job_pool, claim) == log
    assert (await convert()).attempts == 0


async def test_an_upload_is_stored_once_however_often_it_comes(job_store, job_pool) -> None:
    claim = await _claimed(job_store)
    for _ in range(3):
        assert await _send(job_store, claim, 1, _text(1, "One.")) is False
    # Late, after the one that followed it.
    assert await _send(job_store, claim, 2, _text(2, "Two.")) is False
    assert await _send(job_store, claim, 1, _text(1, "One.")) is False

    log, _ = await _log(job_pool, claim)
    assert [record.no for _, record in log] == [1, 2]
    rows = await job_pool.fetch(
        "SELECT content, source_attempt_id, source_span, source_event_id "
        "FROM agent_thread_messages WHERE role = 'assistant' ORDER BY id"
    )
    attempt_id = claim["attempt_id"]
    assert [tuple(row) for row in rows] == [
        ("One.", attempt_id, 1, None),
        ("Two.", attempt_id, 2, None),
    ]


async def test_the_log_says_that_uploads_were_given_up(job_store, job_pool) -> None:
    claim = await _claimed(job_store)
    await _send(job_store, claim, 1, _text(1, "One."))
    await _send(job_store, claim, 4, _text(9, "Four."))

    log, spans = await _log(job_pool, claim)
    assert [record.no for _, record in log] == [1, -1, 9]
    assert (spans[-1].name, spans[-1].state) == ("records_lost", "failed")
    assert log[1][1].data == {"uploads": 2}


async def test_what_is_no_record_is_noted_and_the_others_are_stored(job_store, job_pool) -> None:
    claim = await _claimed(job_store)
    # The spans below 0 are the control plane's own.
    forged = write_record(Open(no=-1, kind="event", name="attempt_superseded"))
    values = [{"record": "guess", "no": 1}, forged, write_record(_text(1, "Read."))]
    records, unread = read_uploaded(values)

    await _send(job_store, claim, 1, *records, unread=unread)

    log, spans = await _log(job_pool, claim)
    assert [(span.no, span.name) for span in spans.values()] == [
        (ATTEMPT, None),
        (-1, "records_lost"),
        (1, None),
    ]
    assert log[0][1].data == {"unread": [values[0], forged]}


async def test_records_that_the_database_refuses_cost_the_turn_nothing(
    job_store, job_pool, monkeypatch
) -> None:
    claim = await _claimed(job_store)
    append = turn_log.append_records

    async def refuse(conn, attempt_id, records, **kwargs):
        if any(isinstance(record, Open) and record.kind == "text" for record in records):
            await conn.execute("SELECT 1 / 0")
        return await append(conn, attempt_id, records, **kwargs)

    monkeypatch.setattr(turn_log, "append_records", refuse)
    assert await _send(job_store, claim, 1, _text(1, "Lost.")) is False
    call = Open(no=2, kind="tool", name="Bash", at=NOON)
    assert await _send(job_store, claim, 2, call) is False

    log, spans = await _log(job_pool, claim)
    assert [span.name for span in spans.values()] == [None, "records_lost", "Bash"]
    assert log[0][1].data == {"records": 1}


async def test_a_record_that_the_log_refuses_costs_no_other_of_its_upload(
    job_store, job_pool, monkeypatch
) -> None:
    claim = await _claimed(job_store)
    append, tries = turn_log.append_records, 0

    async def refuse(conn, attempt_id, records, **kwargs):
        nonlocal tries
        tries += 1
        if any(getattr(record, "output", None) == refused for record in records):
            await conn.execute("SELECT 1 / 0")
        return await append(conn, attempt_id, records, **kwargs)

    monkeypatch.setattr(turn_log, "append_records", refuse)
    refused = "777"
    await _send(job_store, claim, 1, *(_text(no, str(no)) for no in range(1, 1001)))

    kept = [str(no) for no in range(1, 1001) if no != 777]
    log, _ = await _log(job_pool, claim)
    assert [record.output for _, record in log[:-1]] == kept
    assert (log[-1][1].name, log[-1][1].data) == ("records_lost", {"records": 1})
    assert [row["content"] for row in await job_pool.fetch(TOLD)][1:] == kept
    assert tries < 30


@pytest.mark.parametrize("notes", [True, False], ids=["notes are stored", "nothing is"])
async def test_a_fault_of_every_record_fails_no_turn_and_does_not_take_a_try_for_each(
    job_store, job_pool, monkeypatch, notes
) -> None:
    claim = await _claimed(job_store)
    append, tries = turn_log.append_records, 0

    async def refuse(conn, attempt_id, records, **kwargs):
        nonlocal tries
        tries += 1
        if notes and all(record.no < 0 for record in records):
            return await append(conn, attempt_id, records, **kwargs)
        raise KeyError("a fault of ours")

    monkeypatch.setattr(turn_log, "append_records", refuse)
    assert await _send(job_store, claim, 1, *(_text(no, "x") for no in range(1, 1001))) is False
    assert tries < 100
    assert await job_store.attempt_commands.transition(
        job_id=claim["id"], **_fence(claim), to_state="failed", uploads=2
    )
    log, _ = await _log(job_pool, claim)
    assert [lost.data for _, lost in log] == [{"records": 1000}, {"uploads": 1}][: 2 * notes]


@pytest.mark.parametrize(
    ("last", "told"), [(None, []), (2, []), (4, [{"uploads": 2}])], ids=["old host", "all", "end"]
)
async def test_the_end_of_a_turn_shows_that_its_last_uploads_never_came(
    job_store, job_pool, last, told
) -> None:
    claim = await _claimed(job_store)
    await _send(job_store, claim, 1, _text(1, "One."))
    await _send(job_store, claim, 2, _text(2, "Two."))
    assert await job_store.attempt_commands.transition(
        job_id=claim["id"], **_fence(claim), to_state="failed", uploads=last
    )
    log, _ = await _log(job_pool, claim)
    assert [record.data for _, record in log if record.no < 0] == told


async def test_an_upload_is_not_lost_to_a_database_that_has_no_time_now(
    job_store, job_pool, monkeypatch
) -> None:
    """The host sends it again, as it does whatever is not answered."""
    claim = await _claimed(job_store)

    async def wait(conn, *_: object, **__: object):
        await conn.execute("SET LOCAL statement_timeout = 1")
        await conn.execute("SELECT pg_sleep(5)")

    with monkeypatch.context() as slow:
        slow.setattr(turn_log, "append_records", wait)
        with pytest.raises(Exception, match="statement timeout"):
            await _send(job_store, claim, 1, _text(1, "Kept."))
    assert await job_pool.fetchval("SELECT uploads FROM agent_attempts") == 0

    await _send(job_store, claim, 1, _text(1, "Kept."))
    assert [record.output for _, record in (await _log(job_pool, claim))[0]] == ["Kept."]


async def test_only_a_host_that_claimed_a_turn_to_write_its_records_can(
    job_store, job_pool
) -> None:
    told_in_events = await _claimed(job_store, writes_records=False)
    assert await _send(job_store, told_in_events, 1, _text(1, "No.")) is None
    assert await job_pool.fetchval("SELECT COUNT(*) FROM agent_records") == 0


async def test_an_upload_after_the_lease_writes_nothing(job_store, job_pool) -> None:
    claim = await _claimed(job_store)
    await expire_attempt(job_pool, job_store, claim["attempt_id"])
    assert await _send(job_store, claim, 1, _text(1, "Late.")) is None
    assert await job_pool.fetchval("SELECT COUNT(*) FROM agent_records") == 0


async def test_an_answer_is_told_once_and_only_when_it_is_whole(job_store, job_pool) -> None:
    claim = await _claimed(job_store)
    after = NOON + timedelta(seconds=2)
    await _send(
        job_store,
        claim,
        1,
        Open(no=1, kind="text", at=NOON),
        Grow(no=1, text="Hel"),
        End(no=1, at=after, output="Hello."),
        # The first end counts.
        End(no=1, at=after, output="Hello again."),
        Note(no=1, facts={"status": "done"}),
        # Cut: its agent never told all of it.
        Open(no=2, kind="text", at=NOON),
        Grow(no=2, text="Half a sen"),
        End(no=2, at=after, state="stopped"),
        # Said by a subagent, by nobody, and not to the owner.
        Open(no=3, kind="tool", name="Task", at=NOON),
        _text(4, "For my caller.", agent=3, parent=3),
        _text(5, "  "),
        Open(no=6, kind="thinking", at=NOON, state="done", output="Hm."),
        _text(7, "Cut to size", facts={"output_truncated": True}),
    )

    told = "SELECT content, truncated FROM agent_thread_messages WHERE role = 'assistant'"
    assert [tuple(row) for row in await job_pool.fetch(f"{told} ORDER BY id")] == [
        ("Hello.", False),
        ("Cut to size", True),
    ]


async def test_what_a_host_knows_of_its_turn_is_acted_on_once(job_store, job_pool) -> None:
    claim = await _claimed(job_store)
    waits = "SELECT waiting_for_sign_in FROM agent_attempts"

    await _send(job_store, claim, 1, waiting_for_sign_in=True)
    assert await job_pool.fetchval(waits) is True
    await _send(job_store, claim, 2, waiting_for_sign_in=False)
    # A copy of the wait comes after the sign-in that ended it.
    await _send(job_store, claim, 1, waiting_for_sign_in=True)
    assert await job_pool.fetchval(waits) is False
    await _send(job_store, claim, 3, _text(1, "On I go."))
    assert await job_pool.fetchval(waits) is False


async def test_an_upload_answers_that_the_owner_asked_to_stop(job_store) -> None:
    claim = await _claimed(job_store)
    assert await _send(job_store, claim, 1) is False
    await job_store.attempt_commands.request_cancel(job_id=claim["id"])
    assert await _send(job_store, claim, 2) is True
    assert await _send(job_store, claim, 2) is True


async def test_the_control_planes_own_words_stand_beside_the_hosts(job_store, job_pool) -> None:
    claim = await _claimed(job_store)
    commands, fence = job_store.attempt_commands, _fence(claim)

    assert await commands.set_workspace_ready(**fence, ready=False)
    assert await job_pool.fetchval("SELECT terminal_ready FROM agent_attempts") is False
    await _send(job_store, claim, 1, Open(no=1, kind="event", name="checked_out", at=NOON))
    await job_store.sandbox_incidents.show_in_attempt(
        **fence, notice=sandbox_incident("out_of_memory")
    )
    assert await commands.set_workspace_ready(**fence, ready=True)
    assert await job_pool.fetchval("SELECT terminal_ready FROM agent_attempts") is True
    await give_back(job_store, claim)

    log, spans = await _log(job_pool, claim)
    assert [(span.no, span.name, span.state) for span in spans.values()] == [
        (ATTEMPT, None, "open"),
        (-1, "workspace_preparing", "done"),
        (1, "checked_out", "open"),
        (-2, "sandbox_incident", "done"),
        (-3, "attempt_aborted", "done"),
    ]
    assert spans == fold(log)
    said = {record.no: dict(record.data) for _, record in log if isinstance(record, Open)}
    assert said[-2] == {"incident": "out_of_memory"}
    assert said[-3] == {"reason": "credential_unavailable"}
    assert await job_pool.fetchval("SELECT COUNT(*) FROM agent_job_events") == 0


async def test_uploads_and_notices_at_the_same_time_leave_one_log(job_store, job_pool) -> None:
    claim = await _claimed(job_store)

    async def upload() -> None:
        for number in range(1, 13):
            assert await _send(job_store, claim, number, _text(number, str(number))) is False

    async def notice() -> None:
        await job_store.sandbox_incidents.show_in_attempt(
            **_fence(claim), notice=sandbox_incident("browser_crashed")
        )

    await asyncio.gather(upload(), *(notice() for _ in range(12)))

    log, spans = await _log(job_pool, claim)
    assert [seq for seq, _ in log] == list(range(1, 25))
    assert spans == fold(log)
    assert sorted(spans) == list(range(-12, 13))

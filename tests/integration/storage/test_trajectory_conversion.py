"""Logs made of what is stored of a turn that ended: the same as those written while it ran."""

from __future__ import annotations

import asyncio
import json
from datetime import UTC, datetime, timedelta
from typing import Any

import pytest
from tests.integration.storage.test_recorded_events import NOON, TURNS, _events, _fence, _log
from tests.support.agent_jobs import claim_job, create_job

from cloud_agent.domain.execution import ReportedEvent
from cloud_agent.domain.record_uploads import RecordUpload
from cloud_agent.schemas.resources import WorkerResourcesRequest
from cloud_agent.storage._sql import events as events_sql, trajectory
from cloud_agent.storage._sql.trajectory_events import record_end
from cloud_agent.storage.repositories import trajectory_conversion
from cloud_agent.storage.repositories.attempt_commands import reports
from cloud_agent_shared.trajectory.records import ATTEMPT, Open
from cloud_agent_shared.trajectory.spans import fold

pytestmark = [pytest.mark.dbtest, pytest.mark.asyncio]


def _call(place: int, call_id: str, **more: Any) -> dict[str, Any]:
    return {"call_seq": place, "tool_use_id": call_id, "tool_name": "Bash"} | more


def _process(place: int, calls: list[int], **more: Any) -> dict[str, Any]:
    known = {"uid": 1000, "pid": 40 + place, "tgid": 40 + place, "comm": "make"}
    return {"process_seq": place, "started_offset_ms": 0, "tool_call_seqs": calls} | known | more


def _report(
    calls: list[dict[str, Any]], processes: list[dict[str, Any]], **more: Any
) -> dict[str, Any]:
    for call in calls:
        call["process_count"] = sum(call["call_seq"] in p["tool_call_seqs"] for p in processes)
    said = {
        "sampler_version": "shared-member-v1",
        "process_observer": "kata-guest-ebpf-v1",
        "tool_calls": calls,
        "processes": processes,
    } | more
    return WorkerResourcesRequest.model_validate(said).model_dump()


async def _end(pool) -> None:
    async with pool.acquire() as conn, conn.transaction():
        ended = await conn.fetch(
            "UPDATE agent_attempts SET status = 'finished', finished_at = NOW() RETURNING id"
        )
        for attempt in ended:
            await record_end(conn, attempt["id"])


async def _settle(store):
    return await store.trajectory_conversion.convert(before=None, window=100, max_events=10_000)


async def _forget(pool) -> None:
    await pool.execute("DELETE FROM agent_spans")
    await pool.execute("DELETE FROM agent_records")


@pytest.mark.parametrize("path", TURNS, ids=lambda path: path.stem)
async def test_a_turn_read_afterwards_has_the_log_of_one_read_as_it_ran(
    job_store, job_pool, monkeypatch, path
) -> None:
    monkeypatch.setattr(trajectory_conversion, "_PAGE", 3)
    turn = json.loads(path.read_text())
    fence = await _fence(job_store)
    await job_pool.execute("UPDATE agent_jobs SET runtime = $1", turn["runtime"])
    commands = job_store.attempt_commands
    events = _events(turn)
    await commands.append_events(**fence, events=events)
    called = [e.payload["id"] for e in events if e.event_type == "tool_use" and "id" in e.payload]
    report = _report([_call(n, name) for n, name in enumerate(called, 1)], [_process(1, [])])
    assert await commands.record_attempt_resources(**fence, rollup=report)
    live = await _log(job_pool, fence["attempt_id"])
    await _end(job_pool)
    assert (await _settle(job_store)).attempts == 0, "nothing lacks"
    await _forget(job_pool)

    assert (await _settle(job_store)).attempts == 1

    log, spans = await _log(job_pool, fence["attempt_id"])
    assert [record for _, record in log] == [record for _, record in live[0]]
    assert spans == live[1] == fold(log)
    assert (await _settle(job_store)).attempts == 0


async def test_an_attempt_that_ended_before_totals_were_kept_gets_them(job_store, job_pool) -> None:
    fence = await _fence(job_store)
    await job_store.attempt_commands.append_events(
        **fence, events=[ReportedEvent("tool_use", {"name": "Bash", "id": "a"}, 1, NOON)]
    )
    await _end(job_pool)
    await job_pool.execute("DELETE FROM agent_attempt_totals")

    assert (await _settle(job_store)).attempts == 1

    assert await job_pool.fetchval("SELECT tool_calls FROM agent_attempt_totals") == 1
    assert (await _settle(job_store)).attempts == 0


async def test_a_log_of_an_earlier_release_is_made_again_and_stays_until_then(
    job_store, job_pool
) -> None:
    fence = await _fence(job_store)
    await job_store.attempt_commands.append_events(
        **fence, events=[ReportedEvent("tool_use", {"name": "Bash", "id": "a"}, 1, NOON)]
    )
    made = await _log(job_pool, fence["attempt_id"])
    await job_pool.execute("UPDATE agent_attempts SET log_version = 0")
    await job_pool.execute("UPDATE agent_spans SET name = 'as it was' WHERE kind = 'tool'")
    assert (await _settle(job_store)).attempts == 0, "it runs"
    await _end(job_pool)

    job_id = await job_pool.fetchval("SELECT id FROM agent_jobs")
    page = await job_store.trajectories.page(job_id=job_id, user_id="user-1", limit=10)
    assert (await _settle(job_store)).attempts == 1

    [until_then] = page.attempts
    assert [told.span.name for told in until_then.spans if told.span.kind == "tool"] == [
        "as it was"
    ]
    assert (await _log(job_pool, fence["attempt_id"]))[1] == made[1]
    assert (await _settle(job_store)).attempts == 0


async def test_a_log_that_a_host_wrote_is_never_made_again(job_store, job_pool) -> None:
    """It is the only copy, whatever else is stored of the turn."""
    await create_job(job_store)
    claim = await claim_job(job_store, worker_id="w1", lease_ttl_seconds=600, writes_records=True)
    said = Open(no=1, kind="text", at=NOON, state="done", output="Hello.")
    await job_store.attempt_commands.store_upload(
        attempt_id=claim["attempt_id"],
        lease_generation=claim["lease_generation"],
        upload=RecordUpload(number=1, records=(said,)),
    )
    await _end(job_pool)
    await job_pool.execute("DELETE FROM agent_attempt_totals")
    await job_pool.execute(
        "INSERT INTO agent_job_events (job_id, attempt_id, seq, event_type) VALUES ($1, $2, 1, 'x')",
        claim["id"],
        claim["attempt_id"],
    )
    written = await _log(job_pool, claim["attempt_id"])

    assert (await _settle(job_store)).attempts == 0
    assert await _log(job_pool, claim["attempt_id"]) == written


async def _written_by_hosts(job_store, job_pool, turns: int, texts: int) -> list[int]:
    """Turns that are over, whose hosts wrote their logs and whose sums an earlier release made."""
    attempts = []
    for _ in range(turns):
        await create_job(job_store)
        claim = await claim_job(
            job_store, worker_id="w1", lease_ttl_seconds=600, writes_records=True
        )
        said = [Open(no=no, kind="text", at=NOON, state="done") for no in range(1, texts + 1)]
        await job_store.attempt_commands.store_upload(
            attempt_id=claim["attempt_id"],
            lease_generation=claim["lease_generation"],
            upload=RecordUpload(number=1, records=tuple(said)),
        )
        attempts.append(claim["attempt_id"])
        await job_pool.execute("UPDATE agent_jobs SET state = 'cancelled'")
        await _end(job_pool)
    await job_pool.execute("UPDATE agent_attempts SET log_version = 3")
    return attempts


async def test_a_pass_stops_after_the_spans_it_may_sum_up_again(job_store, job_pool) -> None:
    await _written_by_hosts(job_store, job_pool, turns=4, texts=6)
    convert = job_store.trajectory_conversion.convert

    first = await convert(before=None, window=100, max_events=10)
    assert (first.attempts, first.events, first.settled) == (2, 14, False)
    second = await convert(before=None, window=100, max_events=10)
    assert (second.attempts, second.settled) == (2, True)
    assert (await convert(before=None, window=100, max_events=10)).events == 0


@pytest.mark.parametrize("by_its_host", [False, True], ids=["in events", "in records"])
async def test_a_turn_that_a_pass_was_cut_off_at_is_tried_again(
    job_store, job_pool, monkeypatch, by_its_host
) -> None:
    if by_its_host:
        await _written_by_hosts(job_store, job_pool, turns=1, texts=1)
    else:
        fence = await _fence(job_store)
        event = ReportedEvent("message", {"text": "Hi."}, 1, NOON)
        await job_store.attempt_commands.append_events(**fence, events=[event])
        await _end(job_pool)
        await job_pool.execute("UPDATE agent_attempts SET log_version = 3")

    async def slow(*_: object) -> None:
        await asyncio.sleep(60)

    async def cut_off() -> None:
        with monkeypatch.context() as slowed, pytest.raises(TimeoutError):
            slowed.setattr(trajectory_conversion, "keep_totals", slow)
            async with asyncio.timeout(0.5):
                await _settle(job_store)

    await cut_off()
    assert (await _settle(job_store)).attempts == 1

    # One that no pass can finish may not hold up those behind it for good.
    await job_pool.execute("UPDATE agent_attempts SET log_version = 3")
    for _ in range(3):
        await cut_off()
    left = await _settle(job_store)
    assert (left.attempts, left.settled) == (0, True)


async def test_a_long_turn_is_summed_up_once(job_store, job_pool, monkeypatch) -> None:
    monkeypatch.setattr(trajectory_conversion, "_PAGE", 1)
    fence = await _fence(job_store)
    calls = [
        ReportedEvent("tool_use", {"name": "Bash", "id": str(n)}, n, NOON) for n in range(1, 4)
    ]
    await job_store.attempt_commands.append_events(**fence, events=calls)
    await _end(job_pool)
    await _forget(job_pool)
    await job_pool.execute("DELETE FROM agent_attempt_totals")

    async def too_early(*_: object) -> None:
        raise AssertionError("summed up before its last record")

    monkeypatch.setattr(trajectory, "keep_totals", too_early)
    assert (await _settle(job_store)).attempts == 1

    assert await job_pool.fetchval("SELECT tool_calls FROM agent_attempt_totals") == 3


async def test_what_the_sandbox_measured_is_on_the_calls_and_processes(job_store, job_pool) -> None:
    fence = await _fence(job_store)
    commands = job_store.attempt_commands
    calls = [("tool_use", {"name": "Bash", "id": name}) for name in ("a", "b", "a")]
    results = [("tool_result", {"tool_use_id": name, "content": ""}) for name in ("a", "b", "a")]
    told = [event for pair in zip(calls, results, strict=True) for event in pair]
    await commands.append_events(
        **fence,
        events=[
            ReportedEvent(name, payload, number, NOON + timedelta(seconds=number))
            for number, (name, payload) in enumerate(told, start=1)
        ],
    )
    started = datetime(2026, 12, 29, 12, 0, 1, 250_000, tzinfo=UTC)
    exact = {"timing_source": "exact", "started_at": started, "duration_ms": 700}
    report = _report(
        [
            _call(1, "a", **exact, process_cpu_usec=5, process_io_read_bytes=0),
            _call(2, "b"),
            _call(3, "a"),
        ],
        [
            _process(
                1,
                [1],
                started_at=started,
                duration_ms=650,
                observed_exit=True,
                exit_code=2,
                executable="/usr/bin/make",
            ),
            _process(2, [2, 3]),
            _process(3, [], duration_ms=3),
        ],
    )

    assert await commands.record_attempt_resources(**fence, rollup=report)

    log, spans = await _log(job_pool, fence["attempt_id"])
    assert spans == fold(log)
    first, second, third = (span for span in spans.values() if span.kind == "tool")
    assert (first.started_at, first.duration_ms, first.clock) == (started, 700, "exact")
    assert (first.facts["cpu_usec"], first.facts["io_read_bytes"]) == (5, 0)
    assert "mem_peak_bytes" not in first.facts and first.facts["read_ms"] == 1000
    assert (second.clock, third.clock) == ("read", "read")
    alone, shared, uncalled = (span for span in spans.values() if span.kind == "process")
    assert (alone.parent, alone.state, alone.duration_ms) == (first.no, "done", 650)
    assert (alone.name, alone.facts["exit_code"], alone.facts["pid"]) == ("make", 2, 41)
    assert alone.facts["executable"] == "/usr/bin/make"
    assert (shared.parent, shared.facts["calls"]) == (ATTEMPT, [second.no, third.no])
    assert (shared.state, uncalled.state) == ("open", "done")
    assert uncalled.parent == ATTEMPT and "calls" not in uncalled.facts


@pytest.mark.parametrize(
    ("said", "used"),
    [
        ({"process_observation_complete": True}, {"cpu_usec": 5}),
        ({"process_events_lost": 3}, {"cpu_usec": 5, "process_resources_partial": True}),
        ({"tool_calls_truncated": True, "process_observation_complete": True}, {}),
    ],
    ids=["whole", "events lost", "calls cut"],
)
async def test_a_call_says_what_its_processes_used_only_as_far_as_that_is_known(
    job_store, job_pool, said, used
) -> None:
    fence = await _fence(job_store)
    commands = job_store.attempt_commands
    tool = ReportedEvent("tool_use", {"name": "Bash", "id": "a"}, 1, NOON)
    await commands.append_events(**fence, events=[tool])
    report = _report([_call(1, "a", process_cpu_usec=5)], [_process(1, [1])], **said)

    assert await commands.record_attempt_resources(**fence, rollup=report)

    log, spans = await _log(job_pool, fence["attempt_id"])
    [call] = [span for span in spans.values() if span.kind == "tool"]
    assert {name: held for name, held in call.facts.items() if name != "call_id"} == used
    note = next(record for _, record in log if record.no == call.no and record.data)
    assert ("process_cpu_usec" in note.data) is not bool(used)
    of_attempt = spans[ATTEMPT].facts
    assert of_attempt["process_observer"] == "kata-guest-ebpf-v1"
    assert of_attempt["process_observation_complete"] is bool(
        said.get("process_observation_complete")
    )
    assert of_attempt["process_events_lost"] == said.get("process_events_lost", 0)


async def test_a_reported_call_that_no_event_names_is_kept_with_the_attempt(
    job_store, job_pool
) -> None:
    fence = await _fence(job_store)
    commands = job_store.attempt_commands
    await commands.append_events(
        **fence, events=[ReportedEvent("message", {"text": "Hi."}, 1, NOON)]
    )
    report = _report([_call(1, "gone", started_at=NOON, duration_ms=4)], [])

    assert await commands.record_attempt_resources(**fence, rollup=report)

    log, _ = await _log(job_pool, fence["attempt_id"])
    [call] = log[-1][1].data["resources"]["unplaced_calls"]
    assert (call["tool_use_id"], call["duration_ms"]) == ("gone", 4)
    assert call["started_at"] == NOON.isoformat()


async def test_a_process_of_a_call_without_a_span_is_not_given_to_another(
    job_store, job_pool
) -> None:
    fence = await _fence(job_store)
    commands = job_store.attempt_commands
    tool = ReportedEvent("tool_use", {"name": "Bash", "id": "a"}, 1, NOON)
    await commands.append_events(**fence, events=[tool])
    report = _report([_call(1, "a"), _call(2, "gone")], [_process(1, [1, 2]), _process(2, [2])])

    assert await commands.record_attempt_resources(**fence, rollup=report)

    log, spans = await _log(job_pool, fence["attempt_id"])
    [call] = [span for span in spans.values() if span.kind == "tool"]
    shared, other = (record for _, record in log[-2:])
    assert (shared.parent, shared.facts["calls"]) == (ATTEMPT, [call.no])
    assert (other.parent, "calls" in other.facts) == (ATTEMPT, False)
    assert [r.data["tool_call_seqs"] for r in (shared, other)] == [[1, 2], [2]]


async def test_a_window_read_from_the_output_is_kept_beside_the_calls_own(
    job_store, job_pool
) -> None:
    fence = await _fence(job_store)
    commands = job_store.attempt_commands
    tool = ReportedEvent("tool_use", {"name": "Bash", "id": "a"}, 1, NOON)
    await commands.append_events(**fence, events=[tool])
    report = _report([_call(1, "a", started_at=NOON, duration_ms=40)], [])

    assert await commands.record_attempt_resources(**fence, rollup=report)

    log, spans = await _log(job_pool, fence["attempt_id"])
    said = log[-1][1].data
    assert (said["started_at"], said["duration_ms"]) == (NOON.isoformat(), 40)
    assert next(s for s in spans.values() if s.kind == "tool").clock == "read"


@pytest.mark.parametrize("told", ["report", "window"])
@pytest.mark.parametrize("missed", ["event", "report"])
async def test_what_an_earlier_release_stored_is_not_missing_in_the_end(
    job_store, job_pool, monkeypatch, told, missed
) -> None:
    """Two releases serve one attempt while the control plane is replaced."""
    fence = await _fence(job_store)
    commands = job_store.attempt_commands

    async def none(*_: object, **__: object) -> None:
        return None

    async def event(number: int) -> None:
        text = ReportedEvent("message", {"text": f"{number}."}, number, NOON)
        await commands.append_events(**fence, events=[text])

    async def tell() -> None:
        if told == "report":
            report = _report([], [_process(1, [])])
            assert await commands.record_attempt_resources(**fence, rollup=report)
        else:
            summary = {"measurement_id": "measured-1", "state": "final"}
            await commands.record_attempt_turn_summary(
                **fence, measurement_id="measured-1", report_seq=1, state="final", summary=summary
            )

    await event(1)
    with monkeypatch.context() as earlier:
        earlier.setattr(events_sql, "record_events", none)
        earlier.setattr(reports, "record_resources", none)
        earlier.setattr(reports, "record_member_window", none)
        await (event(2) if missed == "event" else tell())
    if missed == "event":
        await tell()
        await event(3)
    await _end(job_pool)

    assert (await _settle(job_store)).attempts == 1

    log, spans = await _log(job_pool, fence["attempt_id"])
    opened = [record for _, record in log if isinstance(record, Open)]
    texts = [record.output for record in opened if record.kind == "text"]
    assert texts == (["1.", "2.", "3."] if missed == "event" else ["1."])
    key = "resources" if told == "report" else "member_window"
    assert any(key in {**r.data, **r.facts} for _, r in log if r.no == ATTEMPT)
    assert spans == fold(log)


@pytest.mark.parametrize("begun", [False, True], ids=["alone", "after a window"])
async def test_a_report_that_only_an_earlier_release_saw_is_found_after_later_events(
    job_store, job_pool, monkeypatch, begun
) -> None:
    """No time says so: the later event's record is newer, and a window's row keeps its date."""
    fence = await _fence(job_store)
    commands = job_store.attempt_commands
    if begun:
        summary = {"measurement_id": "measured-1", "state": "final"}
        await commands.record_attempt_turn_summary(
            **fence, measurement_id="measured-1", report_seq=1, state="final", summary=summary
        )

    async def none(*_: object, **__: object) -> None:
        return None

    with monkeypatch.context() as earlier:
        earlier.setattr(reports, "record_resources", none)
        report = _report([], [_process(1, [])])
        assert await commands.record_attempt_resources(**fence, rollup=report)
    text = ReportedEvent("message", {"text": "Hi."}, 1, NOON)
    await commands.append_events(**fence, events=[text])
    await _end(job_pool)

    assert (await _settle(job_store)).attempts == 1

    _, spans = await _log(job_pool, fence["attempt_id"])
    assert "process" in [span.kind for span in spans.values()]
    assert (await _settle(job_store)).attempts == 0


async def test_a_report_before_any_event_begins_the_log(job_store, job_pool) -> None:
    fence = await _fence(job_store)
    commands = job_store.attempt_commands

    assert await commands.record_attempt_resources(**fence, rollup=_report([], [_process(1, [])]))
    await commands.append_events(
        **fence, events=[ReportedEvent("message", {"text": "Hi."}, 1, NOON)]
    )

    _, spans = await _log(job_pool, fence["attempt_id"])
    assert [span.kind for span in spans.values()] == ["attempt", "process", "answer", "text"]


async def test_of_two_reports_the_later_counts(job_store, job_pool) -> None:
    fence = await _fence(job_store)
    commands = job_store.attempt_commands
    tool = ReportedEvent("tool_use", {"name": "Bash", "id": "a"}, 1, NOON)
    await commands.append_events(**fence, events=[tool])

    for used in (5, 7):
        report = _report([_call(1, "a", process_cpu_usec=used)], [_process(1, [1])])
        assert await commands.record_attempt_resources(**fence, rollup=report)
    await _end(job_pool)
    await _settle(job_store)

    _, spans = await _log(job_pool, fence["attempt_id"])
    assert [span.kind for span in spans.values()].count("process") == 1
    assert next(s for s in spans.values() if s.kind == "tool").facts["cpu_usec"] == 7


async def test_what_one_member_of_a_shared_sandbox_used_is_kept(job_store, job_pool) -> None:
    fence = await _fence(job_store)
    commands = job_store.attempt_commands
    await commands.append_events(
        **fence, events=[ReportedEvent("message", {"text": "Hi."}, 1, NOON)]
    )
    for number, state in enumerate(("collecting", "final"), 1):
        assert (
            await commands.record_attempt_turn_summary(
                **fence,
                measurement_id="measured-1",
                report_seq=number,
                state=state,
                summary={"measurement_id": "measured-1", "state": state},
            )
            == "stored"
        )
    live, _ = await _log(job_pool, fence["attempt_id"])
    said = [
        record.facts["member_window"]["state"]
        for _, record in live
        if "member_window" in record.facts
    ]
    assert said == ["collecting", "final"]
    await _end(job_pool)
    await _forget(job_pool)

    await _settle(job_store)

    log, _ = await _log(job_pool, fence["attempt_id"])
    told = [record.facts for _, record in log if record.no == ATTEMPT and record.facts]
    assert told == [{"member_window": {"measurement_id": "measured-1", "state": "final"}}]


async def test_a_turn_from_before_events_had_times_has_those_of_its_storing(
    job_store, job_pool, monkeypatch
) -> None:
    fence = await _fence(job_store)

    async def none(*_: object, **__: object) -> None:
        return None

    with monkeypatch.context() as earlier_release:
        earlier_release.setattr(events_sql, "record_events", none)
        await job_store.attempt_commands.append_events(
            **fence, events=[ReportedEvent("message", {"text": "Hi."}, 1, None)]
        )
    assert (await _settle(job_store)).attempts == 0, "a running turn is left alone"
    await _end(job_pool)

    assert (await _settle(job_store)).attempts == 1

    _, spans = await _log(job_pool, fence["attempt_id"])
    text = next(span for span in spans.values() if span.kind == "text")
    stored = await job_pool.fetchval("SELECT created_at FROM agent_job_events")
    assert (text.started_at, text.clock) == (stored, "stored")


async def test_a_turn_that_another_process_converts_is_left_to_it(job_store, job_pool) -> None:
    fence = await _fence(job_store)
    await job_store.attempt_commands.append_events(
        **fence, events=[ReportedEvent("message", {"text": "Hi."}, 1, NOON)]
    )
    await _end(job_pool)
    await _forget(job_pool)

    async with job_pool.acquire() as other, other.transaction():
        await other.execute("SELECT 1 FROM agent_attempts FOR UPDATE")
        await _settle(job_store)
        assert await job_pool.fetchval("SELECT COUNT(*) FROM agent_records") == 0

    await _settle(job_store)
    assert await job_pool.fetchval("SELECT COUNT(*) FROM agent_records") > 0


async def test_a_turn_converted_since_it_was_found_is_not_converted_again(
    job_store, job_pool
) -> None:
    fence = await _fence(job_store)
    await job_store.attempt_commands.append_events(
        **fence, events=[ReportedEvent("message", {"text": "Hi."}, 1, NOON)]
    )
    await _end(job_pool)
    await _forget(job_pool)
    await _settle(job_store)
    async with job_pool.acquire() as conn:
        made = await conn.fetch("SELECT * FROM agent_records ORDER BY seq")

        await trajectory_conversion._convert(conn, fence["attempt_id"])

        assert await conn.fetch("SELECT * FROM agent_records ORDER BY seq") == made

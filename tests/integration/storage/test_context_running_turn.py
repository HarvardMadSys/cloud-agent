"""The Context view of a running turn: each read goes on from the last, and never from stale events."""

from __future__ import annotations

import asyncio
import json
from typing import Any

import pytest
from tests.support.context_queries import (
    OTHER,
    OWNER,
    claude as _claude,
    events as _events,
    thread as _thread,
)
from tests.support.runtime_lines import RUNTIME_IDS, closing_lines, opened_turn, well_formed_lines

from cloud_agent.storage._sql.context_reductions import KeptReductions
from cloud_agent.storage.assembly import Storage
from cloud_agent.storage.repositories import context_queries
from cloud_agent_shared.text_tokens import estimate_from_counts, split_counts

pytestmark = [pytest.mark.dbtest, pytest.mark.asyncio]

#: Records the scripts leave out and a profile reads: windows, compactions, steps and replays.
_ALSO_STORED: dict[str, list[tuple[str, dict[str, Any]]]] = {
    "codex": [
        ("usage", {"usage_id": "codex:t:900", "input_tokens": 800, "cache_read_tokens": 700}),
        ("usage", {"usage_id": "codex:t:900", "input_tokens": 800, "cache_read_tokens": 700}),
        (
            "raw",
            {
                "protocol": "codex-app-server",
                "notification": {"method": "turn/started", "params": {"turn": {"id": "turn-b"}}},
            },
        ),
        (
            "raw",
            {
                "protocol": "codex-app-server",
                "notification": {
                    "method": "item/completed",
                    "params": {
                        "turnId": "turn-b",
                        "item": {"id": "k1", "type": "contextCompaction"},
                    },
                },
            },
        ),
    ],
    "claude-code": [
        _claude("msg_unsized", 0),
        ("tool_use", {"id": "s1", "name": "Skill", "input": {"skill": "x"}}),
        ("lifecycle", {"phase": "context_injection", "text": "技能的内容 and more", "chars": 9}),
        # Not the window the script's own end reported, which a read in between has used.
        ("lifecycle", {"phase": "result", "context_windows": {"m": 1_000_000, "s": 32_000}}),
        ("lifecycle", {"phase": "init", "model": "m"}),
        _claude("msg_last", 41_000),
    ],
}
for _bridge in ("opencode", "kilo"):
    _ALSO_STORED[_bridge] = [
        (
            "raw",
            {"text": json.dumps({"type": kind, "properties": properties}, separators=(",", ":"))},
        )
        for kind, properties in (
            (
                "message.part.updated",
                {
                    "part": {
                        "id": "f1",
                        "type": "step-finish",
                        "tokens": {"input": 5, "output": 2, "cache": {"read": 900, "write": 1}},
                    }
                },
            ),
            ("message.part.updated", {"part": {"id": "z1", "type": "compaction", "auto": True}}),
            ("session.compacted", {"sessionID": "s"}),
        )
    ]


def _recorded(runtime_id: str, state_dir: str) -> list[tuple[str, dict[str, Any]]]:
    """What the runtime's real session makes of a scripted turn, and the records it leaves out."""
    process, turn = opened_turn(runtime_id, state_dir)
    lines = [*well_formed_lines(runtime_id), *closing_lines(runtime_id)]
    process.feed += [json.dumps(line) for line in lines]
    events = [event for line in turn.raw_lines() for event in turn.events_for_line(line)]
    return [
        *((event.event_type, event.payload) for event in events),
        *_ALSO_STORED.get(runtime_id, []),
    ]


async def _running(db, store, thread_id: str, rows: list, *, user_id: str = OWNER) -> str:
    """A conversation whose one turn runs and has recorded ``rows``; the turn's id."""
    [job_id] = await _thread(db, store, thread_id, user_id=user_id)
    await db.execute("UPDATE agent_jobs SET state = 'running' WHERE id = $1", job_id)
    await _set_status(db, job_id, "running")
    await _events(db, job_id, rows)
    return job_id


async def _set_status(db, job_id: str, status: str) -> None:
    await db.execute(
        "UPDATE agent_attempts SET status = $2,"
        " finished_at = CASE WHEN $2 <> 'running' THEN NOW() END WHERE job_id = $1",
        job_id,
        status,
    )


async def _target(db, job_id: str) -> dict[str, Any]:
    row = await db.fetchrow(
        "SELECT a.id AS attempt_id, a.job_id, max(e.seq) AS event_seq, TRUE AS running"
        " FROM agent_attempts a JOIN agent_job_events e ON e.attempt_id = a.id"
        " WHERE a.job_id = $1 GROUP BY a.id",
        job_id,
    )
    return dict(row)


async def _profile(store, job_id: str, user_id: str = OWNER) -> dict[str, Any]:
    result = await store.context_queries.thread_context(job_id=job_id, user_id=user_id)
    assert result is not None
    return result["attempts"][-1]["profile"]


async def _afresh(db, job_id: str) -> dict[str, Any]:
    """The profile a process that kept nothing derives; every stored one is set aside."""
    await db.execute("DELETE FROM agent_attempt_context_profiles")
    return await _profile(Storage(db), job_id)


@pytest.mark.parametrize(
    "text",
    [
        "",
        "plain ASCII\n\t",
        "上下文压缩",
        "half 半角 ｶﾅ mixed",
        "naïve café 🙂",
        "가나다 and \x7f\x01",
    ],
)
async def test_the_database_counts_characters_as_the_estimate_does(ledger_db, ledger_store, text):
    job_id = await _running(ledger_db, ledger_store, "athr_text", [("message", {"text": text})])
    counted = (await _profile(ledger_store, job_id))["content"]["categories"].get("assistant")
    if not text:
        assert counted is None
        return
    assert counted is not None
    assert counted["chars"] == len(text)
    assert counted["tokens"] == estimate_from_counts(*split_counts(text))


@pytest.fixture
def reads(monkeypatch) -> list[int]:
    """How many events each derived profile read."""
    counts: list[int] = []
    derive = context_queries._profile_attempt

    async def counted(*args):
        profile, read = await derive(*args)
        counts.append(read)
        return profile, read

    monkeypatch.setattr(context_queries, "_profile_attempt", counted)
    return counts


@pytest.mark.parametrize("runtime_id", RUNTIME_IDS)
async def test_a_profile_is_the_same_whichever_events_the_last_read_ended_at(
    ledger_db, ledger_store, tmp_path, monkeypatch, runtime_id
):
    rows = _recorded(runtime_id, str(tmp_path))
    target = await _target(ledger_db, await _running(ledger_db, ledger_store, "athr_cuts", rows))
    last = target["event_seq"]
    assert last == len(rows) > 5
    derive = context_queries._profile_attempt
    async with ledger_db.acquire() as conn:
        whole = [
            (await derive(conn, {**target, "event_seq": seq}, None))[0]
            for seq in range(1, last + 1)
        ]
        # Pages end inside every read too.
        monkeypatch.setattr(context_queries, "CONTEXT_EVENT_PAGE_SIZE", 7)
        polled = KeptReductions()
        for cut in range(1, last + 1):
            assert await derive(conn, {**target, "event_seq": cut}, polled) == (whole[cut - 1], 1)
            kept = KeptReductions()
            await derive(conn, {**target, "event_seq": cut}, kept)
            assert await derive(conn, target, kept) == (whole[-1], last - cut)


async def test_a_poll_reads_only_the_events_since_the_last(ledger_db, ledger_store, reads):
    job_id = await _running(ledger_db, ledger_store, "athr_run", [_claude("a", 1_000)] * 30)
    await _profile(ledger_store, job_id)
    await _events(ledger_db, job_id, [_claude("b", 2_000), _claude("c", 3_000)])
    polled = await _profile(ledger_store, job_id)
    await _events(ledger_db, job_id, [_claude("d", 4_000)])
    await _set_status(ledger_db, job_id, "finished")
    ended = await _profile(ledger_store, job_id)
    assert reads == [30, 2, 1]
    assert (polled["summary"]["main_requests"], ended["summary"]["main_requests"]) == (3, 4)
    # An attempt that ended gets no more events.
    assert ledger_store.context_queries._kept.size == 0
    assert ended == await _afresh(ledger_db, job_id)


@pytest.mark.parametrize("status", ["finished", "superseded"])
async def test_an_attempt_that_ends_without_another_event_is_not_kept(
    ledger_db, ledger_store, reads, status
):
    """A superseded attempt's turn still runs, in the attempt after it."""
    job_id = await _running(ledger_db, ledger_store, "athr_ends", [_claude("a", 1_000)] * 5)
    profile = await _profile(ledger_store, job_id)
    assert ledger_store.context_queries._kept.size > 0
    await _set_status(ledger_db, job_id, status)
    assert await _profile(ledger_store, job_id) == json.loads(json.dumps(profile, default=str))
    assert reads == [5]
    assert ledger_store.context_queries._kept.size == 0


async def test_a_reader_behind_the_kept_reduction_answers_for_its_own_events(
    ledger_db, ledger_store
):
    rows = [_claude(f"m{n}", 1_000 * n) for n in range(1, 9)]
    job_id = await _running(ledger_db, ledger_store, "athr_behind", rows)
    target = await _target(ledger_db, job_id)
    derive = context_queries._profile_attempt
    async with ledger_db.acquire() as conn:
        kept = KeptReductions()
        whole, _ = await derive(conn, target, kept)
        behind, _ = await derive(conn, {**target, "event_seq": 3}, kept)
        assert behind == (await derive(conn, {**target, "event_seq": 3}, None))[0] != whole
        assert (await derive(conn, target, kept))[0] == whole


@pytest.mark.parametrize(
    "change",
    [
        """UPDATE agent_job_events SET payload = '{"text": "short"}' WHERE seq = 1""",
        "DELETE FROM agent_job_events WHERE seq = 2",
        "DELETE FROM agent_job_events WHERE seq > 3",
        # Another event in the place of one that was read.
        """WITH gone AS (DELETE FROM agent_job_events WHERE seq = 4 RETURNING *)
           INSERT INTO agent_job_events (job_id, attempt_id, seq, event_type, payload)
           SELECT job_id, attempt_id, 40, event_type, payload FROM gone""",
    ],
    ids=["rewritten", "one removed", "the newest removed", "moved"],
)
async def test_events_that_changed_after_they_were_read_are_read_again(
    ledger_db, ledger_store, change
):
    rows = [
        ("message", {"text": "secret " * 50}),
        *(_claude(f"m{n}", 1_000 * n) for n in range(1, 6)),
    ]
    job_id = await _running(ledger_db, ledger_store, "athr_changed", rows)
    before = await _profile(ledger_store, job_id)
    await ledger_db.execute(change)
    await _events(ledger_db, job_id, [_claude("new", 9_000)])
    # What is stored is of the same events: only what this process kept is in question.
    await ledger_db.execute("DELETE FROM agent_attempt_context_profiles")
    after = await _profile(ledger_store, job_id)
    assert after != before
    assert after == await _afresh(ledger_db, job_id)


async def test_an_erased_attempt_and_another_owner_get_nothing(ledger_db, ledger_store):
    mine = await _running(ledger_db, ledger_store, "athr_mine", [_claude("a", 1_000)])
    theirs = await _running(
        ledger_db, ledger_store, "athr_theirs", [_claude("b", 77_000)], user_id=OTHER
    )
    assert (await _profile(ledger_store, theirs, OTHER))["summary"]["peak_prompt_tokens"] == 77_010
    assert (await _profile(ledger_store, mine))["summary"]["peak_prompt_tokens"] == 1_010
    queries = ledger_store.context_queries
    assert await queries.thread_context(job_id=theirs, user_id=OWNER) is None

    await ledger_db.execute("DELETE FROM agent_attempt_context_profiles")
    await ledger_db.execute("DELETE FROM agent_job_events WHERE job_id = $1", mine)
    result = await queries.thread_context(job_id=mine, user_id=OWNER)
    assert result is not None
    assert [attempt["profile"] for attempt in result["attempts"]] == [None]
    await ledger_db.execute("UPDATE agent_threads SET deleted_at = NOW() WHERE id = 'athr_mine'")
    assert await queries.thread_context(job_id=mine, user_id=OWNER) is None


async def test_two_readers_at_once_agree_and_leave_one_reduction(ledger_db, ledger_store, reads):
    job_id = await _running(ledger_db, ledger_store, "athr_two", [_claude("a", 1_000)] * 20)
    first, second = await asyncio.gather(*(_profile(ledger_store, job_id) for _ in range(2)))
    await _events(ledger_db, job_id, [_claude("b", 2_000)])
    reads.clear()  # One or two so far: a reader that finds the other's profile derives none.
    third, fourth = await asyncio.gather(*(_profile(ledger_store, job_id) for _ in range(2)))
    # The second reader may find what the first stored, and then reads nothing.
    assert set(reads) <= {0, 1, 21}
    assert first == second and third == fourth == await _afresh(ledger_db, job_id)


@pytest.mark.parametrize("failure", ["cancelled", "an error"])
async def test_a_read_that_stops_half_way_leaves_what_was_kept_before(
    ledger_db, ledger_store, monkeypatch, reads, failure
):
    monkeypatch.setattr(context_queries, "CONTEXT_EVENT_PAGE_SIZE", 5)
    job_id = await _running(ledger_db, ledger_store, "athr_half", [_claude("a", 1_000)] * 10)
    await _profile(ledger_store, job_id)
    await _events(ledger_db, job_id, [_claude(f"b{n}", 2_000 + n) for n in range(20)])

    fold, pages = context_queries.ContextReduction.fold, []

    def second_page_stops(self, rows):
        pages.append(len(rows))
        if len(pages) == 2:
            self.accumulator.add(dict(rows[0]) | {"payload": json.loads(rows[0]["payload"])})
            raise asyncio.CancelledError if failure == "cancelled" else ValueError("unreadable")
        fold(self, rows)

    with monkeypatch.context() as patched:
        patched.setattr(context_queries.ContextReduction, "fold", second_page_stops)
        with pytest.raises(asyncio.CancelledError if failure == "cancelled" else ValueError):
            await _profile(ledger_store, job_id)

    profile = await _profile(ledger_store, job_id)
    assert reads == [10, 20]
    assert profile == await _afresh(ledger_db, job_id)

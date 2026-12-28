"""The conversation's log without the answer pieces that a complete message replaced."""

from __future__ import annotations

import json
import random
from pathlib import Path
from typing import Any

import pytest
from tests.support.agent_jobs import claim_job, create_job
from tests.support.answer_pieces import Event, piece_of, random_attempt
from tests.support.follow_ups import append_follow_up

from cloud_agent.storage._sql import thread_event_pages
from cloud_agent.storage.assembly import Storage
from cloud_agent.storage.repositories import execution_queries
from cloud_agent.storage.repositories.execution_queries import PostgresExecutionQueries

pytestmark = [pytest.mark.dbtest, pytest.mark.asyncio]

_OWNER = "user-1"
_CASES = json.loads((Path(__file__).parents[2] / "fixtures/shown_thread_events.json").read_text())
_STATES = ["succeeded", "failed", "cancelled", "running"]


class _Thread:
    """A conversation of three turns with one attempt each, whose log a test writes."""

    def __init__(self, db: Any, turns: list[tuple[str, int]]) -> None:
        self.db = db
        self.turns = turns

    @classmethod
    async def create(cls, db: Any) -> _Thread:
        store = Storage(db)
        job = await create_job(store, user_id=_OWNER)
        turns = []
        while True:
            claim = await claim_job(store, worker_id="w", lease_ttl_seconds=60)
            assert claim is not None
            turns.append((claim["id"], claim["attempt_id"]))
            await store.attempt_commands.transition(
                job_id=claim["id"],
                attempt_id=claim["attempt_id"],
                lease_generation=claim["lease_generation"],
                from_states=("running",),
                to_state="failed",
            )
            if len(turns) == 3:
                break
            job = await append_follow_up(db, parent_job_id=job["id"], user_id=_OWNER, prompt="go")
        await db.execute("DELETE FROM agent_job_events")
        return cls(db, turns)

    async def write(self, *logs: tuple[str, list[Event]]) -> None:
        """Each turn's state and events, the last two turns' stored alternately."""
        await self.db.execute("DELETE FROM agent_job_events")
        rows = [
            [(*turn, seq, kind, payload) for seq, (kind, payload) in enumerate(events, 1)]
            for turn, (_state, events) in zip(self.turns, logs, strict=False)
        ]
        order = rows[0] + sorted((row for turn in rows[1:] for row in turn), key=lambda row: row[2])
        for turn, (state, _events) in zip(self.turns, logs, strict=False):
            await self.db.execute(
                "UPDATE agent_jobs SET state = $2, native_turn_no = turn_no WHERE id = $1",
                turn[0],
                state,
            )
        await self.db.executemany(
            "INSERT INTO agent_job_events (job_id, attempt_id, seq, event_type, payload, created_at)"
            " VALUES ($1, $2, $3, $4, $5::jsonb, now() + $6 * interval '1 second')",
            [(*row[:4], json.dumps(row[4]), n) for n, row in enumerate(order)],
        )

    async def whole(self) -> list[dict[str, Any]]:
        page = await PostgresExecutionQueries(self.db).list_thread_events_after(
            job_id=self.turns[0][0], user_id=_OWNER, limit=1000
        )
        assert page is not None and not page[1]
        return page[0]

    async def shown(self, after: int = 0, limit: int = 1000) -> list[dict[str, Any]]:
        """Every page after an event, read as the web app reads them."""
        events: list[dict[str, Any]] = []
        while True:
            page = await PostgresExecutionQueries(self.db).list_shown_thread_events_after(
                job_id=self.turns[-1][0], user_id=_OWNER, after_id=after, limit=limit
            )
            assert page is not None
            found, more, cursor = page
            assert len(found) <= limit
            events += found
            if not more:
                return events
            assert cursor > after
            after = cursor


async def test_only_the_pieces_a_message_replaced_are_left_out(db) -> None:
    """The web app's test draws the same cases with and without what is left out here."""
    thread = await _Thread.create(db)
    left_out = {}
    for case in _CASES:
        await thread.write((case["state"], case["events"]))
        sent = {event["seq"] for event in await thread.shown()}
        left_out[case["about"]] = [
            event["seq"] for event in await thread.whole() if event["seq"] not in sent
        ]
    assert left_out == {case["about"]: case["left_out"] for case in _CASES}


async def test_an_answer_completed_on_a_later_page_is_found(db, monkeypatch) -> None:
    monkeypatch.setattr(thread_event_pages, "SCAN_EVENTS", 3)
    thread = await _Thread.create(db)
    pieces: list[Event] = [("raw", {**piece_of("a"), "delta": str(n)}) for n in range(1, 10)]
    await thread.write(("succeeded", [*pieces, ("message", {"text": "all", "preview_id": "a"})]))
    # Each look at three events keeps what it cannot judge: its first piece and its last.
    assert [event["seq"] for event in await thread.shown()] == [1, 3, 4, 6, 7, 9, 10]


async def test_random_logs_lose_only_pieces_that_are_replaced(db, monkeypatch) -> None:
    thread = await _Thread.create(db)
    rnd = random.Random(7)
    dropped = 0
    for _ in range(40):
        states = [*rnd.choices(_STATES[:3], k=2), rnd.choice(_STATES)]
        await thread.write(*[(state, random_attempt(rnd)) for state in states])
        monkeypatch.setattr(thread_event_pages, "SCAN_EVENTS", rnd.choice([2, 5, 30, 1000]))
        monkeypatch.setattr(execution_queries, "MAX_SCANS", rnd.choice([1, 3, 10]))
        whole = await thread.whole()
        shown = await thread.shown(limit=rnd.choice([1, 4, 1000]))
        after = rnd.choice(whole)["id"] if whole else 0
        rest = await thread.shown(after)

        ids = {event["id"] for event in shown}
        assert shown == [event for event in whole if event["id"] in ids]
        assert {event["id"] for event in rest} <= {e["id"] for e in whole if e["id"] > after}
        ended = {
            turn[0] for turn, state in zip(thread.turns, states, strict=True) if state != "running"
        }
        for event in whole:
            if event["id"] in ids:
                continue
            dropped += 1
            payload = json.loads(event["payload_json"])
            assert payload["protocol"] == "reply-preview" and event["job_id"] in ended
            assert any(
                other["id"] > event["id"]
                and other["attempt_id"] == event["attempt_id"]
                and other["event_type"] == "message"
                and json.loads(other["payload_json"]).get("preview_id") == payload["preview_id"]
                for other in shown
            )
    assert dropped > 0

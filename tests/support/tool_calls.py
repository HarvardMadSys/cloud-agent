"""Conversations whose calls are in the log, for the tests of commands and file activity."""

from __future__ import annotations

from datetime import UTC, datetime, timedelta
from typing import TYPE_CHECKING, Any, NamedTuple

from tests.support.agent_jobs import create_job
from tests.support.attempt_ledger import seed_attempt
from tests.support.follow_ups import append_follow_up

from cloud_agent.domain.execution import ReportedEvent
from cloud_agent.storage._sql.trajectory import append_records
from cloud_agent_shared.trajectory.events.reader import EventReader
from cloud_agent_shared.trajectory.records import End, Open

if TYPE_CHECKING:
    from collections.abc import Iterable, Mapping

    from cloud_agent.storage.assembly import Storage
    from cloud_agent_shared.trajectory.records import Record, State

OWNER = "calls-owner"
OTHER = "calls-other"
NOON = datetime(2026, 12, 29, 12, tzinfo=UTC)


class Turn(NamedTuple):
    """A turn and its attempt."""

    job_id: str
    attempt_id: int


async def conversation(
    db: Any, store: Storage, *, runtime: str = "claude-code", turns: int = 1
) -> list[Turn]:
    """The turns of a new conversation of :data:`OWNER`, each with one finished attempt."""
    job = await create_job(store, user_id=OWNER)
    made = []
    for no in range(1, turns + 1):
        if no > 1:
            job = await append_follow_up(
                db, parent_job_id=job["id"], user_id=OWNER, prompt="and then?"
            )
            assert job is not None
        await db.execute("UPDATE agent_jobs SET runtime = $2 WHERE id = $1", job["id"], runtime)
        _, attempt_id = await seed_attempt(db, store, job=job, finished_at=NOON)
        made.append(Turn(job["id"], attempt_id))
    return made


class Calls:
    """The records of calls that follow each other."""

    def __init__(self) -> None:
        self.records: list[Record] = []
        self._no = 0
        self._at = NOON

    def add(
        self,
        name: str | None,
        given: Any = None,
        *,
        gave: Any = "ok",
        state: State = "done",
        ms: int = 1000,
        facts: Mapping[str, Any] | None = None,
        data: Mapping[str, Any] | None = None,
        agent: int | None = None,
    ) -> int:
        """Add a call of ``ms`` milliseconds, and answer its number."""
        self._no += 1
        self.records.append(
            Open(
                no=self._no,
                kind="tool",
                at=self._at,
                name=name,
                input=given,
                agent=agent,
                data=data or {},
            )
        )
        self._at += timedelta(milliseconds=ms)
        if state != "open":
            ending = End(no=self._no, at=self._at, state=state, output=gave, facts=facts or {})
            self.records.append(ending)
        return self._no


async def log(db: Any, turn: Turn, records: Iterable[Record]) -> None:
    """Store records of the turn's attempt."""
    async with db.acquire() as conn, conn.transaction():
        await append_records(conn, turn.attempt_id, list(records))


def records_of(runtime: str, events: Iterable[tuple[str, dict[str, Any]]]) -> list[Record]:
    """The records that the events of a host make, a second apart."""
    reader = EventReader(runtime)
    for no, (event_type, payload) in enumerate(events, start=1):
        reader.read(ReportedEvent(event_type, payload, no, NOON + timedelta(seconds=no)))
    return reader.records

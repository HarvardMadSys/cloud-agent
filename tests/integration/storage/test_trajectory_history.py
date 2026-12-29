"""A conversation read as its spans, and followed by its records: both add up to the stored logs."""

from __future__ import annotations

import json
import random
from dataclasses import replace
from datetime import UTC, datetime, timedelta
from typing import TYPE_CHECKING, Any

import pytest
from tests.support.agent_jobs import create_job
from tests.support.attempt_ledger import seed_attempt
from tests.support.follow_ups import append_follow_up
from tests.support.trajectory_reader import TrajectoryReader

from cloud_agent.api._trajectory_views import history_json, record_json
from cloud_agent.domain.trajectory import HistoryPlace, LogPlace
from cloud_agent.storage._sql.trajectory import append_records, read_records
from cloud_agent.storage.repositories import trajectories as repository
from cloud_agent_shared.trajectory.records import End, Grow, Note, Open, Window
from cloud_agent_shared.trajectory.spans import contents, fold

if TYPE_CHECKING:
    from cloud_agent.storage.assembly import Storage
    from cloud_agent_shared.trajectory.records import Record

pytestmark = [pytest.mark.dbtest, pytest.mark.asyncio]

NOON = datetime(2026, 12, 29, 12, tzinfo=UTC)
#: The owner of the turns that ``create_job`` makes.
OWNER = "user-1"
NOT_TOLD = ("process", "request")


async def _record(pool: Any, attempt_id: int, *records: Record) -> None:
    async with pool.acquire() as conn, conn.transaction():
        await append_records(conn, attempt_id, records)


async def _conversation(pool: Any, store: Storage, attempts: int) -> list[tuple[str, int]]:
    """A conversation with a turn for each attempt but the last two, which are of one."""
    job = await create_job(store)
    turns = []
    for number in range(attempts):
        again = number == attempts - 1 and number > 0
        if number and not again:
            await pool.execute("UPDATE agent_jobs SET state = 'failed' WHERE id = $1", job["id"])
            job = await _next_turn(pool, job)
        _, attempt_id = await seed_attempt(pool, store, job=job, attempt_no=2 if again else 1)
        turns.append((job["id"], attempt_id))
    return turns


async def _next_turn(pool: Any, job: dict[str, Any]) -> dict[str, Any]:
    return await append_follow_up(pool, parent_job_id=job["id"], user_id=OWNER, prompt="go")


async def _pages(
    store: Storage, job_id: str, reader: TrajectoryReader, limit: int, **more: Any
) -> HistoryPlace | None:
    """Read one page into ``reader`` and answer with the next place."""
    page = await store.trajectories.history(job_id=job_id, user_id=OWNER, limit=limit, **more)
    assert page is not None
    told = json.loads(history_json(page))
    assert sum(len(log["spans"]) for log in told["attempts"]) <= limit
    assert reader.page(told) == (None if page.next is None else str(page.next))
    return page.next


async def _follow(store: Storage, job_id: str, reader: TrajectoryReader, limit: int) -> None:
    """Read the turn's records after what ``reader`` has of its newest attempt."""
    newest = max(reader.attempts, default=0)
    place = LogPlace(newest, reader.attempts[newest].seq) if newest else LogPlace()
    while True:
        news = await store.trajectories.news(job_id=job_id, user_id=OWNER, after=place, limit=limit)
        assert news is not None
        for record in news.records:
            reader.record(json.loads(record_json(record)))
        assert news.through >= place
        place = news.through
        if not news.more:
            return


async def _expect(pool: Any, reader: TrajectoryReader, attempt_id: int) -> None:
    """What ``reader`` has of the attempt is what its log adds up to."""
    async with pool.acquire() as conn:
        log = await read_records(conn, attempt_id)
    told = contents(log)
    spans, said = {}, {}
    for no, span in fold(log).items():
        if span.kind in NOT_TOLD:
            continue
        spans[no] = replace(span, opened=0, ended=None)
        said[no] = told[no]
        ended = next((r for at, r in log if at == span.ended), None)
        if span.kind == "event" and getattr(ended, "output", None) is None:
            said[no] = replace(told[no], output=None)
    held = reader.attempts[attempt_id]
    assert held.spans == spans
    assert held.contents == said


def _any_record(chance: random.Random) -> Record:
    """A record about one of a few spans, which often does not fit what came before it."""
    no = chance.choice([-1, 1, 2, 3, 4, 5, 6])
    at = NOON + timedelta(milliseconds=chance.randrange(5000))
    facts = chance.choice([{}, {"exit_code": chance.randrange(3)}, {"status": "ok"}])
    data = chance.choice([{}, {"a": chance.randrange(9)}, {"b": [1, None], "c": "é\u2028\n"}])
    window = chance.choice([None, Window(at, chance.randrange(100))])
    kind = chance.choice(["tool", "text", "event", "thinking", "answer", "process", "request"])
    make: list[Record] = [
        Open(no=no, kind=kind, at=at, facts=facts, data=data, input={"x": [1.5, "\\"]}),
        Open(no=no, kind=kind, state="done", at=at, output={"a": [1, None, "é"]}, data=data),
        Grow(no=no, text=chance.choice(["piece", "\n\r", "界😀", ""]), reset=chance.random() < 0.2),
        Grow(no=no, at=at, text="and another"),
        End(no=no, at=at, state=chance.choice(["done", "failed"]), facts=facts, data=data),
        End(no=no, output=chance.choice(["whole", "", 0, False, {}])),
        Note(no=chance.choice([0, no]), at=at, window=window, facts=facts, data=data),
    ]
    return chance.choice(make)


@pytest.mark.parametrize("seed", range(25))
async def test_pages_and_the_records_after_them_add_up_to_the_logs(
    job_pool, job_store: Storage, seed: int
) -> None:
    """However the pages are cut, and whatever is stored while they are read."""
    chance = random.Random(seed)
    turns = await _conversation(job_pool, job_store, chance.randint(1, 4))
    job_id, running = turns[-1]
    for _, attempt_id in turns:
        records = [_any_record(chance) for _ in range(chance.choice([0, 3, 30]))]
        await _record(job_pool, attempt_id, *records)

    reader = TrajectoryReader()
    before: HistoryPlace | None = None
    while True:
        limit = chance.choice([1, 2, 5, 1000])
        before = await _pages(job_store, job_id, reader, limit, before=before)
        more = [_any_record(chance) for _ in range(chance.choice([0, 0, 1, 8]))]
        await _record(job_pool, running, *more)
        if chance.random() < 0.3 and (before is None or before.attempt_id < running):
            await _follow(job_store, job_id, reader, chance.choice([1, 3, 500]))
        if before is None:
            break
    await _follow(job_store, job_id, reader, chance.choice([1, 3, 500]))

    assert sorted(reader.attempts) == sorted(attempt_id for _, attempt_id in turns)
    for _, attempt_id in turns:
        await _expect(job_pool, reader, attempt_id)


async def test_a_reader_that_holds_the_older_turns_reads_only_the_newer_ones(
    job_pool, job_store: Storage
) -> None:
    turns = await _conversation(job_pool, job_store, 4)
    for _, attempt_id in turns:
        await _record(job_pool, attempt_id, Open(no=1, kind="text"))

    reader = TrajectoryReader()
    assert await _pages(job_store, turns[0][0], reader, 100, after=turns[1][1]) is None

    # Any turn of the conversation names it.
    assert sorted(reader.attempts) == [turns[2][1], turns[3][1]]


async def test_only_the_owner_reads_and_nobody_a_deleted_conversation(
    job_pool, job_store: Storage
) -> None:
    [(job_id, attempt_id)] = await _conversation(job_pool, job_store, 1)
    await _record(job_pool, attempt_id, Open(no=1, kind="text"))
    trajectories = job_store.trajectories

    other = {"job_id": job_id, "user_id": "user-2"}
    assert await trajectories.history(**other, limit=1) is None
    assert await trajectories.news(**other, after=LogPlace(), limit=1) is None
    # An attempt is read as one of its own turn only.
    asked: dict[str, Any] = {"attempt_id": attempt_id, "spans": None, "after": 0, "limit": 9}
    assert await trajectories.records(job_id="ajob_other", **asked) is None
    await job_pool.execute(
        "UPDATE agent_threads SET deleted_at = NOW() "
        "WHERE id = (SELECT thread_id FROM agent_jobs WHERE id = $1)",
        job_id,
    )
    mine = {"job_id": job_id, "user_id": OWNER}
    assert await trajectories.history(**mine, limit=1) is None
    assert await trajectories.news(**mine, after=LogPlace(), limit=1) is None


async def test_an_attempt_without_records_is_told_of_once(
    job_pool, job_store: Storage, monkeypatch
) -> None:
    """The page after it told of it again, without what its log had gained since."""
    monkeypatch.setattr(repository, "_ATTEMPTS_PER_PAGE", 2)
    turns = await _conversation(job_pool, job_store, 4)
    job_id = turns[-1][0]
    reader = TrajectoryReader()
    before: HistoryPlace | None = None
    told: list[list[int]] = []
    while not told or before is not None:
        page = await job_store.trajectories.history(
            job_id=job_id, user_id=OWNER, limit=9, before=before
        )
        assert page is not None
        told.append([log.attempt.id for log in page.attempts])
        reader.page(json.loads(history_json(page)))
        before = page.next
        for _, attempt_id in turns:
            await _record(job_pool, attempt_id, Open(no=len(told), kind="tool"))

    ids = [attempt_id for _, attempt_id in reversed(turns)]
    assert told == [ids[:2], ids[2:], []]
    assert [len(reader.attempts[attempt_id].spans) for attempt_id in ids] == [1, 1, 2, 2]


async def test_large_texts_end_a_page_before_its_limit(
    job_pool, job_store: Storage, monkeypatch
) -> None:
    monkeypatch.setattr(repository, "_PAGE_BYTES", 10_000)
    monkeypatch.setattr(repository, "_NEWS_BYTES", 10_000)
    [(job_id, attempt_id)] = await _conversation(job_pool, job_store, 1)
    calls = [
        Open(no=no, kind="tool", state="done", input="i" * 1500, output="o" * 1500)
        for no in range(1, 21)
    ]
    await _record(job_pool, attempt_id, *calls)

    reader, sizes, before = TrajectoryReader(), [], None
    while not sizes or before is not None:
        held = sum(len(attempt.spans) for attempt in reader.attempts.values())
        before = await _pages(job_store, job_id, reader, 1000, before=before)
        sizes.append(sum(len(attempt.spans) for attempt in reader.attempts.values()) - held)
    # The first has the attempt's own span too, and the last was full, so that more could follow.
    assert sizes == [5, 4, 4, 4, 4, 0]
    await _expect(job_pool, reader, attempt_id)

    news = await job_store.trajectories.news(
        job_id=job_id, user_id=OWNER, after=LogPlace(), limit=1000
    )
    assert news is not None
    assert (len(news.records), news.more) == (4, True)
    log = await job_store.trajectories.records(
        job_id=job_id, attempt_id=attempt_id, spans=None, after=0, limit=1000
    )
    assert log is not None
    assert (len(log.records), log.more) == (4, True)


async def test_whatever_a_log_holds_is_told_on_one_line(job_pool, job_store: Storage) -> None:
    """A line break would end the frame of a stream, and what follows it could pass for another."""
    [(job_id, attempt_id)] = await _conversation(job_pool, job_store, 1)
    characters = "".join(map(chr, [*range(1, 0xD800), *range(0xE000, 0x10000)]))
    text = f"{characters}😀\r\n\r\nevent: turn\ndata: {{}}\n\n"
    said = {"a\r\nb": text, "numbers": [2.50, 1e20, -0.0000001]}
    await _record(job_pool, attempt_id, Open(no=1, kind="tool", input=said), Note(no=1, data=said))

    page = await job_store.trajectories.history(job_id=job_id, user_id=OWNER, limit=9)
    news = await job_store.trajectories.news(
        job_id=job_id, user_id=OWNER, after=LogPlace(), limit=9
    )
    assert page is not None
    assert news is not None
    told = [history_json(page), *map(record_json, news.records)]
    assert not any({"\r", "\n"} & set(line) for line in told)
    [span] = json.loads(told[0])["attempts"][0]["spans"]
    assert span["input"] == span["data"] == said
    assert [json.loads(told[1])["input"], json.loads(told[2])["data"]] == [said, said]


async def test_a_text_that_grew_counts_for_the_size_of_a_page(
    job_pool, job_store: Storage, monkeypatch
) -> None:
    """A page of an answer's texts was twice its limit, for only their records have them."""
    monkeypatch.setattr(repository, "_PAGE_BYTES", 10_000)
    [(job_id, attempt_id)] = await _conversation(job_pool, job_store, 1)
    records: list[Record] = []
    for no in range(1, 21):
        records += [Open(no=no, kind="text"), *[Grow(no=no, text="界" * 100)] * 10, End(no=no)]
    await _record(job_pool, attempt_id, *records)

    page = await job_store.trajectories.history(job_id=job_id, user_id=OWNER, limit=1000)

    assert page is not None and page.next is not None
    assert [len(log.spans) for log in page.attempts] == [4]


async def test_a_text_that_was_replaced_is_not_read_again(job_pool, job_store: Storage) -> None:
    """Some runtimes send the whole text each time, and a page fetched every one of them."""
    [(job_id, attempt_id)] = await _conversation(job_pool, job_store, 1)
    snapshots = [Grow(no=1, text=str(place) * 100, reset=True) for place in range(9)]
    await _record(job_pool, attempt_id, Open(no=1, kind="tool"), *snapshots, Grow(no=1, text="."))

    rows = await job_pool.fetch(repository._GROWN_SQL, [attempt_id], [1], [1], [99])
    page = await job_store.trajectories.history(job_id=job_id, user_id=OWNER, limit=9)

    assert [json.loads(row["output"]) for row in rows] == ["8" * 100 + "."]
    assert page is not None
    assert page.attempts[0].spans[-1].output == rows[0]["output"]


async def test_what_only_admins_are_shown_is_not_told(job_pool, job_store: Storage) -> None:
    [(job_id, attempt_id)] = await _conversation(job_pool, job_store, 1)
    window = {"measurement_id": "measured-1"}
    await _record(job_pool, attempt_id, Note(no=0, facts={"member_window": window, "pid": 1}))

    page = await job_store.trajectories.history(job_id=job_id, user_id=OWNER, limit=9)
    news = await job_store.trajectories.news(
        job_id=job_id, user_id=OWNER, after=LogPlace(), limit=9
    )
    log = await job_store.trajectories.records(
        job_id=job_id, attempt_id=attempt_id, spans=[0], after=0, limit=9
    )
    assert page is not None
    assert news is not None
    assert log is not None
    for told in (history_json(page), *map(record_json, [*news.records, *log.records])):
        assert "measured-1" not in told
        assert '"pid"' in told


async def test_the_records_of_a_span_are_read_alone_and_whole(job_pool, job_store: Storage) -> None:
    """What a page and a stream leave out is here, such as the runtime's own lines."""
    [(job_id, attempt_id)] = await _conversation(job_pool, job_store, 1)
    await _record(
        job_pool,
        attempt_id,
        Open(no=1, kind="event", name="runtime_log"),
        Open(no=2, kind="text"),
        Grow(no=1, text="a line\n"),
        Grow(no=1, text="another\n"),
    )
    asked: dict[str, Any] = {"job_id": job_id, "attempt_id": attempt_id, "spans": [1]}

    first = await job_store.trajectories.records(**asked, after=0, limit=2)
    assert first is not None
    rest = await job_store.trajectories.records(**asked, after=first.records[-1].seq, limit=2)
    assert rest is not None

    assert [record.seq for record in [*first.records, *rest.records]] == [1, 3, 4]
    assert (first.more, rest.more) == (True, False)
    told = json.loads(record_json(rest.records[0], stored_at=True))
    assert told["text"] == "another\n"
    assert datetime.fromisoformat(told["stored_at"]).tzinfo is not None
    news = await job_store.trajectories.news(
        job_id=job_id, user_id=OWNER, after=LogPlace(), limit=9
    )
    assert news is not None
    assert [record.seq for record in news.records] == [1, 2]
    assert news.through == LogPlace(attempt_id, 4)


async def test_news_says_how_the_turn_and_its_attempts_stand(job_pool, job_store: Storage) -> None:
    [(job_id, attempt_id)] = await _conversation(job_pool, job_store, 1)

    async def _news() -> Any:
        return await job_store.trajectories.news(
            job_id=job_id, user_id=OWNER, after=LogPlace(), limit=9
        )

    first = await _news()
    assert (first.records, first.more, first.through) == ([], False, LogPlace())
    assert await _news() == first
    await job_pool.execute(
        "UPDATE agent_attempts SET waiting_for_sign_in = TRUE WHERE id = $1", attempt_id
    )
    await job_pool.execute(
        "UPDATE agent_jobs SET state = 'running', current_attempt_id = $2 WHERE id = $1",
        job_id,
        attempt_id,
    )
    waiting = (await _news()).turn
    assert (waiting.state, waiting.current_attempt_id) == ("running", attempt_id)
    assert waiting.waiting_for_sign_in is True
    await job_pool.execute(
        "UPDATE agent_attempts SET status = 'finished', finished_at = NOW() WHERE id = $1",
        attempt_id,
    )
    assert (await _news()).attempts != first.attempts


async def test_a_page_looks_up_the_notes_of_its_spans(job_pool) -> None:
    """It read the whole log of an attempt for each of its spans, 24 seconds for a long one."""
    async with job_pool.acquire() as conn, conn.transaction():
        # The tables here are small enough to be read whole.
        await conn.execute("SET LOCAL enable_seqscan = off")
        plan = await conn.fetch(
            f"EXPLAIN {repository._TOLD_SPANS_SQL}", [1], list(NOT_TOLD), 1, 0, 10, 1000
        )
    assert "idx_agent_records_notes" in "\n".join(row[0] for row in plan)

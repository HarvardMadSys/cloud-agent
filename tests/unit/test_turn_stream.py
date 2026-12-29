"""A turn's live stream: what it tells of the log, when it reads it, and when it ends.

The generator of the endpoint is driven directly, because the client that tests use for HTTP
collects the whole body first and so cannot see when a frame left.
"""

from __future__ import annotations

import asyncio
import json
from dataclasses import replace
from typing import Any

import pytest
from tests.support.observers import subscribers
from tests.support.storage import partial_storage
from tests.support.trajectories import NOON, attempt

from cloud_agent.api import _live_stream, turn_stream
from cloud_agent.domain.trajectory import LogPlace, OwnTurn, StoredRecord, TurnNews, TurnState
from cloud_agent.workers.change_wakes import NotifyOutbox, ProcessWakes
from cloud_agent.workers.job_event_signal import JobEventSignal
from cloud_agent.workers.stop_notice import STOP_NOTICE

JOB = "ajob_1"
OWNER = {"user_id": "u1"}
#: Well under the clocks a stream reads on, so that one which only waited for them is too late.
AT_ONCE_S = 0.5


class Turn:
    """One turn and its log. ``during_read`` runs once, after a read has looked."""

    def __init__(self) -> None:
        self.state = TurnState(
            state="running",
            current_attempt_id=7,
            waiting_for_sign_in=False,
            published_pr_url=None,
        )
        self.attempt = attempt(id=7, status="running", finished_at=None)
        self.log: list[StoredRecord] = []
        #: The records of the last read that the stream still holds.
        self.held: list[StoredRecord] = []
        self.reads = self.attempt_reads = 0
        self.during_read: Any = None

    def store(self, *texts: str, attempt_id: int = 7) -> None:
        for text in texts:
            self.log.append(
                StoredRecord(
                    attempt_id=attempt_id,
                    seq=sum(record.attempt_id == attempt_id for record in self.log) + 1,
                    no=1,
                    record="grow",
                    at=None,
                    stored_at=NOON,
                    value=json.dumps({"text": text}),
                )
            )

    def end(self, **known: Any) -> None:
        self.state = replace(self.state, state="succeeded", current_attempt_id=None, **known)
        self.attempt = attempt(id=7)

    async def owns_job(self, *, job_id: str, user_id: str) -> bool:
        return job_id == JOB and user_id == OWNER["user_id"]

    async def news(
        self, *, job_id: str, user_id: str, after: LogPlace, limit: int
    ) -> TurnNews | None:
        self.reads += 1
        if not await self.owns_job(job_id=job_id, user_id=user_id):
            return None
        place = [LogPlace(record.attempt_id, record.seq) for record in self.log]
        found = [new for new, at in zip(self.log, place, strict=True) if at > after][:limit]
        self.held = found
        news = TurnNews(
            records=found,
            through=LogPlace(found[-1].attempt_id, found[-1].seq) if found else after,
            more=len(found) == limit,
            turn=self.state,
            attempts=self.attempt.status,
        )
        if self.during_read is not None:
            hook, self.during_read = self.during_read, None
            hook()
        return news

    async def own_turn(self, job_id: str, *, user_id: str) -> OwnTurn:
        self.attempt_reads += 1
        return OwnTurn([self.attempt], model_connection_id=None, version="1")


class Request:
    async def is_disconnected(self) -> bool:
        return False


async def _open(turn: Turn, signal: JobEventSignal | None = None, **asked: Any) -> Any:
    response = await turn_stream.stream_turn_trajectory(
        job_id=JOB,
        request=Request(),  # type: ignore[arg-type]
        **{"last_event_id": None, "after": "0.0", "user": OWNER, "signal": signal} | asked,
        store=partial_storage(conversation_queries=turn, trajectories=turn),
    )
    return response.body_iterator


def _listening() -> JobEventSignal:
    signal = JobEventSignal()
    signal.reset(listening=True)
    return signal


async def _next(stream: Any, within: float = AT_ONCE_S) -> tuple[str, str | None, Any]:
    """The next event's name, its id and what it says."""
    frame = await asyncio.wait_for(anext(stream), within)
    assert frame.endswith("\n\n") and "\r" not in frame
    fields = dict(line.split(": ", 1) for line in frame[:-2].split("\n"))
    return fields["event"], fields.get("id"), json.loads(fields["data"])


async def _texts(stream: Any, count: int) -> list[str]:
    told = [await _next(stream) for _ in range(count)]
    assert {name for name, _, _ in told} <= {"record"}
    return [said["text"] for _, _, said in told]


async def _caught_up(turn: Turn, signal: JobEventSignal | None = None, **asked: Any) -> Any:
    """A stream that has said how the attempt and the turn stand, and waits."""
    stream = await _open(turn, signal, **asked)
    assert [(await _next(stream))[0] for _ in range(2)] == ["attempt", "turn"]
    return stream


async def _settle() -> None:
    """Let the stream reach its wait: nothing it awaits before then leaves the loop."""
    await asyncio.sleep(0.01)


@pytest.fixture(autouse=True)
def clocks_no_test_reaches(monkeypatch: pytest.MonkeyPatch) -> None:
    """So a frame on time proves a wake-up."""
    monkeypatch.setattr(_live_stream, "IDLE_READ_S", 30.0)
    monkeypatch.setattr(_live_stream, "KEEPALIVE_S", 60.0)


async def test_a_stream_says_how_the_attempt_stands_then_the_log_then_the_turn() -> None:
    turn = Turn()
    turn.store("one", "two\n\u2028界")
    stream = await _open(turn)

    name, place, said = await _next(stream)
    assert (name, place, said["attempt_id"], said["status"]) == ("attempt", None, 7, "running")
    assert await _next(stream) == (
        "record",
        "7.1",
        {"attempt_id": 7, "seq": 1, "no": 1, "record": "grow", "text": "one"},
    )
    assert (await _next(stream))[2]["text"] == "two\n\u2028界"
    assert await _next(stream) == (
        "turn",
        None,
        {
            "state": "running",
            "current_attempt_id": 7,
            "waiting_for_sign_in": False,
            "published_pr_url": None,
        },
    )
    await stream.aclose()


async def test_only_what_changed_is_said_again() -> None:
    turn, signal = Turn(), _listening()
    stream = await _caught_up(turn, signal)

    for text in ("one", "two"):
        turn.store(text)
        signal.notified(JOB)
        assert await _texts(stream, 1) == [text]
    turn.state = replace(turn.state, waiting_for_sign_in=True)
    signal.notified(JOB)
    name, _, said = await _next(stream)

    assert (name, said["waiting_for_sign_in"]) == ("turn", True)
    assert turn.attempt_reads == 1, "the attempt's times are read again only when it changed"
    await stream.aclose()


async def test_a_turn_that_ends_closes_its_stream_once_everything_was_said() -> None:
    turn, signal = Turn(), _listening()
    stream = await _caught_up(turn, signal)
    waiting = asyncio.create_task(_next(stream))
    await _settle()
    assert subscribers(signal, JOB) == 1

    turn.store("last words")
    turn.end(published_pr_url="https://example.test/pr/42")
    signal.notified(JOB)

    name, _, said = await waiting
    assert (name, said["status"], said["duration_ms"]) == ("attempt", "finished", 1_000)
    assert await _texts(stream, 1) == ["last words"]
    name, _, said = await _next(stream)
    assert (name, said["state"]) == ("turn", "succeeded")
    assert said["published_pr_url"] == "https://example.test/pr/42"
    with pytest.raises(StopAsyncIteration):
        await anext(stream)
    assert subscribers(signal, JOB) == 0


async def test_a_turn_that_ended_is_said_to_have_only_after_its_whole_log(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setattr(turn_stream, "_RECORDS_PER_PAGE", 3)
    turn = Turn()
    turn.store(*"abcdefg")
    turn.end()
    stream = await _open(turn)

    assert (await _next(stream))[0] == "attempt"
    assert await _texts(stream, 7) == list("abcdefg")
    assert (await _next(stream))[0] == "turn"
    assert await anext(stream, None) is None
    assert turn.reads == 3


@pytest.mark.parametrize(
    ("asked", "texts"),
    [
        ({"after": "7.1"}, ["two", "again"]),
        ({"last_event_id": "7.2", "after": "7.1"}, ["again"]),
        ({"last_event_id": "8.1"}, []),
        # What this server never sent is no place, and the other one counts.
        ({"last_event_id": "12", "after": "7.2"}, ["again"]),
        ({"last_event_id": "7.x"}, ["one", "two", "again"]),
        ({"last_event_id": f"{'9' * 5000}.1"}, ["one", "two", "again"]),
        ({"last_event_id": "\N{ARABIC-INDIC DIGIT SEVEN}.1"}, ["one", "two", "again"]),
        ({"after": f"{10**18 * 9}.9999999999"}, ["one", "two", "again"]),
    ],
)
async def test_a_stream_goes_on_after_the_last_record_its_client_has(
    asked: dict[str, str], texts: list[str]
) -> None:
    turn = Turn()
    turn.store("one", "two")
    turn.store("again", attempt_id=8)
    turn.end()
    stream = await _open(turn, **asked)

    assert (await _next(stream))[0] == "attempt"
    assert await _texts(stream, len(texts)) == texts
    assert (await _next(stream))[0] == "turn"


async def test_a_record_this_process_stored_wakes_the_stream_once_it_commits() -> None:
    turn, signal = Turn(), _listening()
    wakes = ProcessWakes(NotifyOutbox())
    wakes.serve(job_events=signal)
    stream = await _caught_up(turn, signal)
    waiting = asyncio.create_task(_texts(stream, 1))
    await _settle()

    turn.store("one")
    await wakes.committed(job_events=[JOB])

    assert await waiting == ["one"]
    await stream.aclose()


async def test_a_record_whose_wake_is_lost_arrives_all_the_same(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setattr(_live_stream, "IDLE_READ_S", 0.1)
    turn = Turn()
    stream = await _caught_up(turn, _listening())
    waiting = asyncio.create_task(_next(stream, within=5))
    await _settle()

    turn.store("nobody woke the stream for this")

    assert (await waiting)[1] == "7.1"
    await stream.aclose()


async def test_a_record_stored_during_a_read_is_not_left_for_the_clock() -> None:
    turn, signal = Turn(), _listening()

    def committed_meanwhile() -> None:
        turn.store("one")
        signal.notified(JOB)

    # The read has looked already; the record is told of before the stream begins to wait.
    turn.during_read = committed_meanwhile
    stream = await _caught_up(turn, signal)

    assert await _texts(stream, 1) == ["one"]
    await stream.aclose()


async def test_another_turns_records_cost_this_stream_nothing() -> None:
    turn, signal = Turn(), _listening()
    stream = await _caught_up(turn, signal)
    waiting = asyncio.create_task(anext(stream))
    await _settle()

    signal.notified("ajob_2")
    await _settle()

    assert turn.reads == 1
    # A client that goes away ends the stream while it waits, and its subscription with it.
    waiting.cancel()
    with pytest.raises(asyncio.CancelledError):
        await waiting
    assert subscribers(signal, JOB) == 0


async def test_a_listener_that_comes_back_makes_the_stream_read() -> None:
    turn, signal = Turn(), _listening()
    stream = await _caught_up(turn, signal)
    waiting = asyncio.create_task(_texts(stream, 1))
    await _settle()

    turn.store("told of while nothing listened")
    signal.reset(listening=True)

    assert await waiting == ["told of while nothing listened"]
    await stream.aclose()


@pytest.mark.parametrize("signal", [None, JobEventSignal()], ids=["no signal", "not listening"])
async def test_while_nothing_listens_the_stream_reads_on_a_short_clock(
    signal: JobEventSignal | None, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr(_live_stream, "POLL_INTERVAL_S", 0.01)
    turn = Turn()
    stream = await _caught_up(turn, signal)
    waiting = asyncio.create_task(_texts(stream, 1))
    await _settle()

    turn.store("nobody told of this")

    assert await waiting == ["nobody told of this"]
    await stream.aclose()


async def test_a_record_is_let_go_once_its_frame_is_made() -> None:
    turn = Turn()
    turn.store(*"abcd")
    stream = await _open(turn, _listening())
    await anext(stream)

    held = []
    for _ in range(4):
        await anext(stream)
        held.append(len(turn.held))

    assert held == [3, 2, 1, 0]
    await stream.aclose()


@pytest.mark.parametrize("ended", [False, True], ids=["running", "ended"])
async def test_a_client_that_stops_reading_holds_no_page_and_misses_nothing(
    monkeypatch: pytest.MonkeyPatch, ended: bool
) -> None:
    monkeypatch.setattr(_live_stream, "PAGE_HELD_S", 0.02)
    turn = Turn()
    turn.store(*"abcdef")
    if ended:
        turn.end()
    stream = await _open(turn, _listening())
    await anext(stream)
    texts = await _texts(stream, 2)
    assert len(turn.held) == 4

    await asyncio.sleep(0.1)
    assert turn.held == []

    texts += await _texts(stream, 4)
    assert texts == list("abcdef")
    assert (await _next(stream))[0] == "turn"
    await stream.aclose()


@pytest.mark.parametrize(("size", "count"), [(200, 500), (64 * 1024, 40)])
async def test_other_tasks_run_while_a_long_page_is_sent(size: int, count: int) -> None:
    turn = Turn()
    turn.store(*("x" * size for _ in range(count)))
    stream = await _open(turn)
    await anext(stream)
    sent = 0
    seen: list[int] = []

    async def another_task() -> None:
        seen.append(sent)

    task = asyncio.create_task(another_task())
    for _ in range(count):
        assert (await anext(stream)).startswith(f"id: 7.{sent + 1}\n")
        sent += 1
    await task
    await stream.aclose()

    # Nothing in these reads waits, so only the stream itself let the task run.
    assert seen[0] <= min(_live_stream.FRAMES_PER_BATCH, count - 1)


@pytest.mark.parametrize("signal", [None, _listening()], ids=["no signal", "listening"])
async def test_no_stream_outlives_what_an_owners_stream_may_take(
    signal: JobEventSignal | None, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Whether the owner may read is checked in full once for each connection."""
    monkeypatch.setattr(turn_stream, "OWNER_STREAM_MAX_S", 0.2)
    turn = Turn()
    turn.store("one")
    stream = await _open(turn, signal)

    async with asyncio.timeout(2):
        frames = [frame async for frame in stream]

    assert len(frames) == 3 and turn.state.state == "running"
    assert signal is None or subscribers(signal, JOB) == 0


async def test_a_stream_with_nothing_to_say_shows_that_it_lives(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setattr(_live_stream, "IDLE_READ_S", 0.05)
    monkeypatch.setattr(_live_stream, "KEEPALIVE_S", 0.04)
    turn = Turn()
    stream = await _caught_up(turn, _listening())

    assert await asyncio.wait_for(anext(stream), 1) == ": keepalive\n\n"
    assert turn.reads == 2
    await stream.aclose()


async def test_a_stream_ends_when_the_process_is_told_to_stop() -> None:
    """Without the turn's end, so that the page goes on over another connection."""
    turn, signal = Turn(), _listening()
    stream = await _caught_up(turn, signal)
    ending = asyncio.ensure_future(anext(stream, None))
    await _settle()

    STOP_NOTICE.give()

    assert await asyncio.wait_for(ending, AT_ONCE_S) is None
    assert subscribers(signal, JOB) == 0
    reads = turn.reads
    late = await _open(turn, signal)
    assert await asyncio.wait_for(anext(late, None), AT_ONCE_S) is None
    assert turn.reads == reads, "a stream opened after the notice reads nothing"

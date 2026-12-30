"""An owner's event stream waits for its job's notification instead of a clock.

The stream used to read Postgres every second. Now it reads when its job
notifies (an event stored, a state changed), when the listening connection
resets, or after ``_IDLE_READ_S`` as a backstop. What has to hold:

* an event stored while the stream waits reaches it at once, not at a timeout,
  whether its wake comes from this process's store or another's notification;
* one stored *during* a read is not left for the timeout either;
* one whose wake is lost still arrives, at the backstop;
* a job that ends closes its stream as soon as it says so;
* nothing listening means the old one-second clock, not a stalled stream;
* another job's notification costs this stream nothing;
* no stream outlives the owner-stream cap, however long its job runs, and each
  ends at the deadline drawn for it within the cap.

The endpoint's generator is driven directly: an HTTP client test transport
collects the whole body before returning, so it cannot see when a frame left.
Replay, ``Last-Event-ID`` and frame safety stay covered in
``tests/servers/test_agent_jobs_api.py``.
"""

from __future__ import annotations

import asyncio
import json
from datetime import UTC, datetime
from types import SimpleNamespace
from typing import Any

import pytest
from tests.support.observers import subscribers

from cloud_agent.api import _live_stream, threads
from cloud_agent.domain.execution import JobStreamState
from cloud_agent.workers.change_wakes import NotifyOutbox, ProcessWakes
from cloud_agent.workers.job_event_signal import JobEventSignal
from cloud_agent.workers.stop_notice import STOP_NOTICE
from cloud_agent_shared.event_payloads import MAX_EVENT_BATCH_EVENTS

JOB = "ajob_1"
OWNER = {"user_id": "u1"}
#: "At once": well under the one-second clock the stream used to read on, so a
#: stream that only polled would miss it.
AT_ONCE_S = 0.5


class Queries:
    """One job and its event log, counting reads; a hook runs inside a read."""

    def __init__(self) -> None:
        self.job: dict[str, Any] = {
            "id": JOB,
            "user_id": "u1",
            "state": "running",
            "published_pr_url": None,
        }
        self.events: list[dict[str, Any]] = []
        #: How many events the last read found, and the page it answered with.
        self.found = 0
        self.page: list[Any] = []
        self.reads = 0
        self.full_job_reads = 0
        self.state_reads = 0
        self.during_read: Any = None
        #: How many events fill a page: fewer than the stream asks for when they are large.
        self.page_limit = MAX_EVENT_BATCH_EVENTS

    def store(self, text: str) -> None:
        self.events.append(
            {
                "id": len(self.events) + 1,
                "attempt_id": 7,
                "seq": len(self.events) + 1,
                "event_type": "message",
                "payload_json": json.dumps({"text": text}),
                "created_at": datetime(2026, 10, 9, tzinfo=UTC),
            }
        )

    async def get_job(self, job_id: str) -> dict[str, Any] | None:
        self.full_job_reads += 1
        return dict(self.job) if job_id == JOB else None

    async def owns_job(self, *, job_id: str, user_id: str) -> bool:
        return job_id == JOB and self.job["user_id"] == user_id

    async def job_stream_page(
        self, *, job_id: str, user_id: str, after_id: int, limit: int
    ) -> tuple[list[Any], JobStreamState, bool] | None:
        """One wake-up's read: the next events and the job's state, together."""
        self.state_reads += 1
        if job_id != JOB or self.job["user_id"] != user_id:
            return None
        limit = min(limit, self.page_limit)
        events = await self.list_events_after(job_id=job_id, after_id=after_id, limit=limit)
        state = JobStreamState(self.job["state"], self.job["published_pr_url"])
        return events, state, len(events) == limit

    async def list_events_after(self, *, job_id: str, after_id: int, limit: int) -> list[Any]:
        self.reads += 1
        found = [event for event in self.events if event["id"] > after_id][:limit]
        self.found, self.page = len(found), found
        if self.during_read is not None:
            hook, self.during_read = self.during_read, None
            hook()
        return found


class Request:
    async def is_disconnected(self) -> bool:
        return False


async def _open(queries: Queries, signal: JobEventSignal | None) -> Any:
    response = await threads.stream_agent_job_events(
        job_id=JOB,
        request=Request(),  # type: ignore[arg-type]
        last_event_id=None,
        after=0,
        user=OWNER,
        store=SimpleNamespace(conversation_queries=queries, execution_queries=queries),
        signal=signal,
    )
    return response.body_iterator


async def _settle() -> None:
    """Let the stream reach its wait: nothing it awaits before then leaves the loop."""
    await asyncio.sleep(0.01)


@pytest.fixture
def idle_read_never(monkeypatch):
    """A backstop no test can reach, so a frame on time proves a wake-up."""
    monkeypatch.setattr(_live_stream, "IDLE_READ_S", 30.0)
    monkeypatch.setattr(_live_stream, "KEEPALIVE_S", 60.0)


def _listening() -> JobEventSignal:
    signal = JobEventSignal()
    signal.reset(listening=True)
    return signal


async def test_an_event_this_process_stored_wakes_the_stream_once_it_commits(idle_read_never):
    """The store tells the process's wakes after its commit; no notification is needed."""
    queries = Queries()
    signal = _listening()
    wakes = ProcessWakes(NotifyOutbox())
    wakes.serve(job_events=signal)
    stream = await _open(queries, signal)
    frame = asyncio.create_task(anext(stream))
    await _settle()
    assert not frame.done()

    queries.store("one")
    await wakes.committed(job_events=[JOB])

    assert "id: 1\nevent: message" in await asyncio.wait_for(frame, AT_ONCE_S)
    await stream.aclose()


async def test_an_event_whose_wake_is_lost_still_arrives_at_the_backstop(monkeypatch):
    """A lost wake costs the stream a wait of at most ``_IDLE_READ_S``, never the event."""
    monkeypatch.setattr(_live_stream, "IDLE_READ_S", 0.1)
    monkeypatch.setattr(_live_stream, "KEEPALIVE_S", 60.0)
    queries = Queries()
    stream = await _open(queries, _listening())
    frame = asyncio.create_task(anext(stream))
    await _settle()

    queries.store("nobody woke the stream for this")

    assert "id: 1\n" in await asyncio.wait_for(frame, 5)
    assert queries.reads >= 2, "found by a backstop read, not the first one"
    await stream.aclose()


async def test_an_event_stored_during_a_read_is_not_left_for_the_timeout(idle_read_never):
    queries = Queries()
    signal = _listening()

    def committed_meanwhile() -> None:
        queries.store("one")
        signal.notified(JOB)

    # The read has already looked; the event commits and notifies before the
    # stream begins to wait. The subscription holds the wake-up for it.
    queries.during_read = committed_meanwhile
    stream = await _open(queries, signal)

    assert "id: 1\nevent: message" in await asyncio.wait_for(anext(stream), AT_ONCE_S)
    await stream.aclose()


async def test_a_job_that_ends_closes_its_stream_when_it_says_so(idle_read_never):
    queries = Queries()
    signal = _listening()
    stream = await _open(queries, signal)
    frame = asyncio.create_task(anext(stream))
    await _settle()
    assert subscribers(signal, JOB) == 1

    queries.store("last words")
    queries.job["state"] = "succeeded"
    signal.notified(JOB)

    assert "event: message" in await asyncio.wait_for(frame, AT_ONCE_S)
    assert "event: job_finished" in await asyncio.wait_for(anext(stream), AT_ONCE_S)
    with pytest.raises(StopAsyncIteration):
        await anext(stream)
    assert subscribers(signal, JOB) == 0, "a finished stream leaves no subscription behind"


async def test_live_wakeups_reload_only_the_minimal_state_and_finish_with_the_current_url(
    idle_read_never,
):
    queries = Queries()
    signal = _listening()
    stream = await _open(queries, signal)
    for number in range(3):
        frame = asyncio.create_task(anext(stream))
        await _settle()
        queries.store(f"message {number}")
        signal.notified(JOB)
        assert "event: message" in await asyncio.wait_for(frame, AT_ONCE_S)
    finish = asyncio.create_task(anext(stream))
    await _settle()
    queries.job.update(state="succeeded", published_pr_url="https://example.test/pr/42")
    signal.notified(JOB)
    final = await asyncio.wait_for(finish, AT_ONCE_S)
    assert "event: job_finished" in final
    assert json.loads(final.split("data: ")[1]) == {
        "state": "succeeded",
        "published_pr_url": "https://example.test/pr/42",
        "last_event_id": 3,
    }
    assert queries.full_job_reads == 0, "neither admission nor a wakeup reads the full job"
    assert queries.state_reads > 1, "live wakeups still read current state"
    await stream.aclose()


async def test_another_jobs_notification_costs_this_stream_nothing(idle_read_never):
    queries = Queries()
    signal = _listening()
    stream = await _open(queries, signal)
    frame = asyncio.create_task(anext(stream))
    await _settle()

    signal.notified("ajob_2")
    await _settle()

    assert queries.reads == 1
    # A client that goes away cancels the stream mid-wait; its subscription
    # goes with it.
    frame.cancel()
    with pytest.raises(asyncio.CancelledError):
        await frame
    assert subscribers(signal, JOB) == 0


async def test_a_reset_listener_makes_every_stream_read_once(idle_read_never):
    """A notification sent while nothing listened is gone; the reset finds it."""
    queries = Queries()
    signal = _listening()
    stream = await _open(queries, signal)
    frame = asyncio.create_task(anext(stream))
    await _settle()

    queries.store("sent while the listener was down")
    signal.reset(listening=True)

    assert "id: 1\n" in await asyncio.wait_for(frame, AT_ONCE_S)
    await stream.aclose()


@pytest.mark.parametrize("signal", [None, JobEventSignal()], ids=["no signal", "not listening"])
async def test_with_nothing_listening_the_stream_reads_on_the_short_clock(
    signal, idle_read_never, monkeypatch
):
    monkeypatch.setattr(_live_stream, "POLL_INTERVAL_S", 0.01)
    queries = Queries()
    stream = await _open(queries, signal)
    frame = asyncio.create_task(anext(stream))
    await _settle()

    queries.store("nobody notified this")

    assert "id: 1\n" in await asyncio.wait_for(frame, 1)
    await stream.aclose()


async def test_a_backlog_longer_than_a_page_is_caught_up_without_waiting(
    idle_read_never, monkeypatch
):
    """A reconnect behind by more than a page reads on; it does not wait per page."""
    monkeypatch.setattr(threads, "_STREAM_PAGE_SIZE", 3)
    queries = Queries()
    for index in range(7):
        queries.store(f"event {index}")
    stream = await _open(queries, _listening())

    frames = [await asyncio.wait_for(anext(stream), AT_ONCE_S) for _ in range(7)]

    assert [frame.split("\n")[0] for frame in frames] == [f"id: {n}" for n in range(1, 8)]
    await stream.aclose()


async def test_a_page_that_ended_early_is_followed_by_the_next_at_once(idle_read_never):
    """Large events fill a page before it has the number of events the stream asked for."""
    queries = Queries()
    queries.page_limit = 2
    for index in range(5):
        queries.store(f"event {index}")
    stream = await _open(queries, _listening())

    async with asyncio.timeout(AT_ONCE_S):
        frames = [await anext(stream) for _ in range(5)]

    assert [frame.split("\n")[0] for frame in frames] == [f"id: {n}" for n in range(1, 6)]
    await stream.aclose()


async def test_a_stream_holds_no_more_events_than_one_upload_brings(idle_read_never):
    """What the client has not taken of a page waits in memory."""
    queries = Queries()
    for index in range(MAX_EVENT_BATCH_EVENTS + 1):
        queries.store(f"event {index}")
    stream = await _open(queries, _listening())

    assert (await anext(stream)).startswith("id: 1\n")

    assert queries.found == MAX_EVENT_BATCH_EVENTS
    await stream.aclose()


async def test_an_event_is_let_go_once_its_frame_is_made(idle_read_never):
    queries = Queries()
    for index in range(4):
        queries.store(f"event {index}")
    stream = await _open(queries, _listening())

    held = []
    for _ in range(4):
        await anext(stream)
        held.append(len(queries.page))

    assert held == [3, 2, 1, 0]
    await stream.aclose()


@pytest.mark.parametrize("state", ["running", "succeeded"])
async def test_a_client_that_stops_reading_holds_no_page_and_misses_nothing(
    idle_read_never, monkeypatch, state
):
    """The rest of the page is dropped, and read again once the client goes on."""
    monkeypatch.setattr(_live_stream, "PAGE_HELD_S", 0.02)
    queries = Queries()
    queries.job["state"] = state
    if state == "succeeded":
        # The first read finds one event; the finished job's drain reads the others.
        queries.during_read = lambda: [queries.store(f"event {index}") for index in range(1, 6)]
    for index in range(1 if state == "succeeded" else 6):
        queries.store(f"event {index}")
    stream = await _open(queries, _listening())
    frames = [await anext(stream) for _ in range(2)]
    assert len(queries.page) == 4

    await asyncio.sleep(0.1)
    assert queries.page == []

    async with asyncio.timeout(AT_ONCE_S):
        frames += [await anext(stream) for _ in range(4)]
    assert [frame.split("\n")[0] for frame in frames] == [f"id: {n}" for n in range(1, 7)]
    await stream.aclose()


@pytest.mark.parametrize("signal", [None, _listening()], ids=["no signal", "listening"])
async def test_a_running_jobs_stream_ends_at_the_cap_for_the_client_to_resume(
    signal, idle_read_never, monkeypatch
):
    """Admission is checked once per connection, so no connection outlives the cap.

    The job is still running: the stream ends without ``job_finished``, having
    sent each event with its id, and the client reconnects from the last one.
    That reconnect is admitted again.
    """
    monkeypatch.setattr(threads, "OWNER_STREAM_MAX_S", 0.2)
    queries = Queries()
    queries.store("before the cap")
    stream = await _open(queries, signal)

    async def drain() -> list[str]:
        return [frame async for frame in stream]

    frames = await asyncio.wait_for(drain(), 2)

    assert [frame.split("\n")[0] for frame in frames] == ["id: 1"]
    assert queries.job["state"] == "running"
    if signal is not None:
        assert subscribers(signal, JOB) == 0, "an ended stream leaves no subscription behind"


async def test_an_idle_stream_sends_a_keepalive_at_the_backstop(monkeypatch):
    monkeypatch.setattr(_live_stream, "IDLE_READ_S", 0.05)
    monkeypatch.setattr(_live_stream, "KEEPALIVE_S", 0.04)
    queries = Queries()
    stream = await _open(queries, _listening())

    assert await asyncio.wait_for(anext(stream), 1) == ": keepalive\n\n"
    assert queries.reads == 2, "one read, one backstop read, nothing in between"
    await stream.aclose()


async def test_a_stream_ends_when_the_process_is_told_to_stop(idle_read_never):
    """Without ``job_finished``, so the tab reads on from its cursor on another connection."""
    queries, signal = Queries(), _listening()
    queries.store("one")
    stream = await _open(queries, signal)
    assert "one" in await asyncio.wait_for(anext(stream), AT_ONCE_S)
    ending = asyncio.ensure_future(anext(stream, None))
    await _settle()

    STOP_NOTICE.give()

    assert await asyncio.wait_for(ending, AT_ONCE_S) is None
    assert subscribers(signal, JOB) == 0
    reads = queries.reads
    late = await _open(queries, signal)
    assert await asyncio.wait_for(anext(late, None), AT_ONCE_S) is None
    assert queries.reads == reads, "a stream opened after the notice reads nothing"

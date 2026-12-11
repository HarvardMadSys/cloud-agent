"""An owner's change stream: one connection per tab, pushed on change.

What has to hold:

* a tab is told ``hello`` only once its changes are being collected, so a list
  it reads after that misses nothing;
* a changed job or thread reaches it at once, with its revision and values;
* a thread's values are flat, so a tab can compare two of its pushes;
* the owner's tabs told of the same changes share one read of them; a tab told
  of other or newer changes, or opened meanwhile, reads its own and gets
  exactly its own; a tab that goes away leaves the read to the others; a
  shared read that fails is made once more, and ends every tab that waited on
  it only if that fails too;
* a job's changed usage reaches it with its value, from this process's store
  as from a notification; the queue and tool approvals as hints to read again;
* a row that is gone is reported as deleted, not silently skipped;
* another owner's change costs this stream nothing;
* a reset of the listening connection tells it to resynchronise, and whether
  pushes are flowing;
* where nothing pushes, the endpoint says so (404) and the tab polls;
* no stream outlives the owner-stream cap: the tab's reconnect is admitted
  again, and its ``hello`` has it read its lists. Each ends at the deadline
  drawn for it within the cap, so tabs that connected together do not all
  reconnect together.

The endpoint's generator is driven directly: an HTTP client test transport
collects the whole body before returning.
"""

from __future__ import annotations

import asyncio
import contextlib
import json
from datetime import UTC, datetime
from types import SimpleNamespace
from typing import Any
from unittest.mock import AsyncMock

import pytest
from fastapi import HTTPException
from tests.support.observers import running_reads, subscribers

from cloud_agent.api import changes
from cloud_agent.ports.change_wakes import OwnerChange
from cloud_agent.workers.change_wakes import NotifyOutbox, ProcessWakes
from cloud_agent.workers.owner_change_signal import OwnerChangeSignal

OWNER = "u1"
AT_ONCE_S = 0.5


class Queries:
    """The rows the owner holds, and the reads made of them."""

    def __init__(self) -> None:
        self.jobs: dict[str, dict[str, Any]] = {}
        self.threads: dict[str, dict[str, Any]] = {}
        self.reads: list[tuple[list[str], list[str]]] = []

    async def owner_changes(
        self, *, user_id: str, job_ids: list[str], thread_ids: list[str]
    ) -> dict[str, list[dict[str, Any]]]:
        assert user_id == OWNER
        self.reads.append((job_ids, thread_ids))
        return {
            "jobs": [self.jobs[i] for i in job_ids if i in self.jobs],
            "threads": [self.threads[i] for i in thread_ids if i in self.threads],
        }


class GatedQueries(Queries):
    """Reads that see the rows as they are when they start, and answer once let go."""

    def __init__(self) -> None:
        super().__init__()
        self.gates: list[asyncio.Event] = []
        self.error: Exception | None = None

    async def owner_changes(
        self, *, user_id: str, job_ids: list[str], thread_ids: list[str]
    ) -> dict[str, list[dict[str, Any]]]:
        rows = await super().owner_changes(user_id=user_id, job_ids=job_ids, thread_ids=thread_ids)
        seen = {kind: [dict(row) for row in found] for kind, found in rows.items()}
        gate = asyncio.Event()
        self.gates.append(gate)
        await gate.wait()
        if self.error is not None:
            raise self.error
        return seen

    def let_go(self) -> None:
        for gate in self.gates:
            gate.set()


def _job_row(job_id: str, revision: int) -> dict[str, Any]:
    return {
        "id": job_id,
        "thread_id": "athr_1",
        "revision": revision,
        "state": "running",
        "conversation_state": "running",
        "published_pr_url": None,
    }


def _thread_row(thread_id: str, revision: int) -> dict[str, Any]:
    return {
        "id": thread_id,
        "revision": revision,
        "goal_revision": 0,
        "title": "Fix the flaky test",
        "title_source": "generated",
        "pinned_at": None,
        "archived_at": None,
        "deleted_at": None,
        "updated_at": None,
    }


class Request:
    async def is_disconnected(self) -> bool:
        return False


def _notify(signal: OwnerChangeSignal, kind: str, row_id: str, user: str = OWNER) -> None:
    signal.notified(json.dumps({"user": user, "kind": kind, "id": row_id}))


def _parse(frame: str) -> tuple[str, dict[str, Any]]:
    event, data = frame.strip().split("\n")
    return event.removeprefix("event: "), json.loads(data.removeprefix("data: "))


async def _open(queries: Queries, signal: OwnerChangeSignal | None) -> Any:
    response = await changes.stream_owner_changes(
        request=Request(),  # type: ignore[arg-type]
        user={"user_id": OWNER},
        store=SimpleNamespace(conversation_queries=queries),
        signal=signal,
    )
    return response.body_iterator


def _listening() -> OwnerChangeSignal:
    signal = OwnerChangeSignal()
    signal.reset(listening=True)
    return signal


@pytest.fixture(autouse=True)
def no_keepalive(monkeypatch):
    monkeypatch.setattr(changes, "_KEEPALIVE_S", 30.0)


async def test_hello_comes_once_changes_are_collected_and_says_whether_pushes_flow():
    signal = _listening()
    stream = await _open(Queries(), signal)
    assert _parse(await asyncio.wait_for(anext(stream), AT_ONCE_S)) == ("hello", {"live": True})
    assert subscribers(signal, OWNER) == 1
    await stream.aclose()
    assert subscribers(signal, OWNER) == 0

    stream = await _open(Queries(), OwnerChangeSignal())
    assert _parse(await asyncio.wait_for(anext(stream), AT_ONCE_S)) == ("hello", {"live": False})
    await stream.aclose()


async def test_a_changed_job_and_thread_reach_the_tab_at_once_with_their_revisions():
    queries = Queries()
    queries.jobs["ajob_1"] = {
        "id": "ajob_1",
        "thread_id": "athr_1",
        "revision": 4,
        "state": "succeeded",
        "conversation_state": "idle",
        "published_pr_url": "https://example.test/pr/1",
    }
    queries.threads["athr_1"] = {
        "id": "athr_1",
        "revision": 7,
        "title": "Fix the flaky test",
        "title_source": "generated",
        "pinned_at": None,
        "archived_at": None,
        "deleted_at": None,
        "updated_at": datetime(2026, 10, 10, tzinfo=UTC),
        "goal_revision": 2,
    }
    signal = _listening()
    stream = await _open(queries, signal)
    await anext(stream)
    frame = asyncio.create_task(anext(stream))
    await asyncio.sleep(0.05)
    assert not frame.done() and queries.reads == [], "waiting reads nothing"

    _notify(signal, "job", "ajob_1")
    _notify(signal, "thread", "athr_1")

    assert _parse(await asyncio.wait_for(frame, AT_ONCE_S)) == (
        "thread",
        {
            "id": "athr_1",
            "revision": 7,
            "title": "Fix the flaky test",
            "title_source": "generated",
            "pinned_at": None,
            "archived_at": None,
            "deleted_at": None,
            "updated_at": "2026-10-10T00:00:00+00:00",
            "goal_revision": 2,
        },
    )
    assert _parse(await asyncio.wait_for(anext(stream), AT_ONCE_S)) == (
        "job",
        {
            "id": "ajob_1",
            "thread_id": "athr_1",
            "revision": 4,
            "state": "succeeded",
            "conversation_state": "idle",
            "published_pr_url": "https://example.test/pr/1",
        },
    )
    assert queries.reads == [(["ajob_1"], ["athr_1"])], "one read for both"
    await stream.aclose()


def test_a_conversation_is_pushed_as_flat_values():
    """A tab compares two pushes of a conversation field by field with ``===``.

    That compares a string, a number, a boolean or ``null`` whole, and anything
    else by identity: a nested value would differ in every push, and the tab
    would read for each stored answer again.
    """
    pushed = changes._thread(
        {
            "id": "athr_1",
            "revision": 7,
            "title": "Fix the flaky test",
            "title_source": "manual",
            "pinned_at": datetime(2026, 10, 9, tzinfo=UTC),
            "archived_at": datetime(2026, 10, 10, tzinfo=UTC),
            "deleted_at": None,
            "updated_at": datetime(2026, 10, 10, tzinfo=UTC),
            "goal_revision": 2,
        }
    )
    flat = (str, int, float, bool, type(None))
    assert [field for field, value in pushed.items() if type(value) not in flat] == []


async def test_usage_arrives_with_its_value_and_the_rest_as_hints(monkeypatch):
    """Usage is read once by the stream and sent; the others name what to read again."""
    usage = {"ledger": {"status": "available"}, "runtime": {"source": "runtime"}, "version": "v"}

    async def owner_usage(store: Any, *, job_id: str, user_id: str) -> Any:
        if job_id != "ajob_1":
            return None  # not this owner's, or gone
        return SimpleNamespace(model_dump=lambda **_: usage)

    read_usage = AsyncMock(side_effect=owner_usage)
    monkeypatch.setattr(changes, "job_usage_response", read_usage)
    queries = Queries()
    signal = _listening()
    stream = await _open(queries, signal)
    await anext(stream)

    _notify(signal, "usage", "ajob_1")
    _notify(signal, "usage", "ajob_gone")
    _notify(signal, "mcp", "ajob_1")
    _notify(signal, "queue", "athr_1")
    _notify(signal, "question", "athr_2")
    # Retired with the platform publisher: dropped like any kind it does not know.
    _notify(signal, "publication", "athr_1")
    _notify(signal, "something-new", "x")

    frames = [_parse(await asyncio.wait_for(anext(stream), AT_ONCE_S)) for _ in range(5)]
    assert frames == [
        ("usage", {"id": "ajob_1", "usage": usage}),
        ("usage", {"id": "ajob_gone"}),
        ("queue", {"id": "athr_1"}),
        ("mcp", {"id": "ajob_1"}),
        ("question", {"id": "athr_2"}),
    ]
    # Read as this owner, so another owner's job reads as nothing.
    assert [call.kwargs for call in read_usage.await_args_list] == [
        {"job_id": "ajob_1", "user_id": OWNER},
        {"job_id": "ajob_gone", "user_id": OWNER},
    ]
    assert queries.reads == [], "no row read for them"
    await stream.aclose()


async def test_usage_this_process_stored_reaches_the_tab_once_it_commits(monkeypatch):
    """A model call's usage is handed to the process's wakes after its upload commits."""
    usage = {"ledger": {"status": "available"}, "runtime": {"source": "runtime"}, "version": "v"}
    read_usage = AsyncMock(return_value=SimpleNamespace(model_dump=lambda **_: usage))
    monkeypatch.setattr(changes, "job_usage_response", read_usage)
    signal = _listening()
    wakes = ProcessWakes(NotifyOutbox())
    wakes.serve(owner_changes=signal)
    stream = await _open(Queries(), signal)
    await anext(stream)
    frame = asyncio.create_task(anext(stream))
    await asyncio.sleep(0.05)
    assert not frame.done()

    await wakes.committed(owner_changes=[OwnerChange(OWNER, "usage", "ajob_1")])

    assert _parse(await asyncio.wait_for(frame, AT_ONCE_S)) == (
        "usage",
        {"id": "ajob_1", "usage": usage},
    )
    assert [call.kwargs for call in read_usage.await_args_list] == [
        {"job_id": "ajob_1", "user_id": OWNER}
    ]
    await stream.aclose()


async def test_the_owners_tabs_share_one_usage_read_per_notification(monkeypatch):
    """Every tab is woken by the same notification, and one read answers them all."""
    release = asyncio.Event()
    usage = {"ledger": {"status": "available"}, "runtime": {"source": "runtime"}, "version": "v"}

    async def slow_usage(store: Any, *, job_id: str, user_id: str) -> Any:
        await release.wait()
        return SimpleNamespace(model_dump=lambda **_: usage)

    read_usage = AsyncMock(side_effect=slow_usage)
    monkeypatch.setattr(changes, "job_usage_response", read_usage)
    signal = _listening()
    tabs = [await _open(Queries(), signal) for _ in range(3)]
    for tab in tabs:
        await anext(tab)

    _notify(signal, "usage", "ajob_1")
    frames = [asyncio.create_task(anext(tab)) for tab in tabs]
    await asyncio.sleep(0.05)
    assert read_usage.call_count == 1, "the other tabs joined the first one's read"
    release.set()
    assert [_parse(await asyncio.wait_for(frame, AT_ONCE_S)) for frame in frames] == [
        ("usage", {"id": "ajob_1", "usage": usage})
    ] * 3
    assert running_reads(signal.reads) == 0
    for tab in tabs:
        await tab.aclose()


async def test_a_tab_told_of_a_newer_change_does_not_join_an_older_read(monkeypatch):
    """A read that started before a notification may not include what it reports."""
    releases: list[asyncio.Event] = []
    versions = iter(["v1", "v2"])

    async def slow_usage(store: Any, *, job_id: str, user_id: str) -> Any:
        version = next(versions)
        released = asyncio.Event()
        releases.append(released)
        await released.wait()
        return SimpleNamespace(model_dump=lambda **_: {"version": version})

    monkeypatch.setattr(changes, "job_usage_response", AsyncMock(side_effect=slow_usage))
    signal = _listening()
    early = await _open(Queries(), signal)
    late = await _open(Queries(), signal)
    await anext(early)
    await anext(late)

    _notify(signal, "usage", "ajob_1")
    first = asyncio.create_task(anext(early))
    await asyncio.sleep(0.05)
    # The second tab has not looked yet when a newer change of the same job
    # arrives: the read already under way may predate it.
    _notify(signal, "usage", "ajob_1")
    second = asyncio.create_task(anext(late))
    await asyncio.sleep(0.05)
    assert len(releases) == 2, "the tab told of the newer change made its own read"
    for released in releases:
        released.set()
    assert _parse(await asyncio.wait_for(first, AT_ONCE_S)) == (
        "usage",
        {"id": "ajob_1", "usage": {"version": "v1"}},
    )
    assert _parse(await asyncio.wait_for(second, AT_ONCE_S)) == (
        "usage",
        {"id": "ajob_1", "usage": {"version": "v2"}},
    )
    await early.aclose()
    await late.aclose()


async def test_a_tab_that_goes_away_leaves_the_shared_read_to_the_others(monkeypatch):
    release = asyncio.Event()

    async def slow_usage(store: Any, *, job_id: str, user_id: str) -> Any:
        await release.wait()
        return SimpleNamespace(model_dump=lambda **_: {"version": "v1"})

    monkeypatch.setattr(changes, "job_usage_response", AsyncMock(side_effect=slow_usage))
    signal = _listening()
    leaving = await _open(Queries(), signal)
    staying = await _open(Queries(), signal)
    await anext(leaving)
    await anext(staying)

    _notify(signal, "usage", "ajob_1")
    gone = asyncio.create_task(anext(leaving))
    kept = asyncio.create_task(anext(staying))
    await asyncio.sleep(0.05)
    gone.cancel()
    with pytest.raises(asyncio.CancelledError):
        await gone
    release.set()
    assert _parse(await asyncio.wait_for(kept, AT_ONCE_S)) == (
        "usage",
        {"id": "ajob_1", "usage": {"version": "v1"}},
    )
    await staying.aclose()


def _seen(frame: str) -> tuple[str, str, int]:
    event, data = _parse(frame)
    return event, data["id"], data["revision"]


async def _open_tabs(queries: Queries, signal: OwnerChangeSignal, count: int) -> list[Any]:
    tabs = [await _open(queries, signal) for _ in range(count)]
    for tab in tabs:
        assert _parse(await asyncio.wait_for(anext(tab), AT_ONCE_S))[0] == "hello"
    return tabs


async def _quiet(tab: Any) -> bool:
    """True when the tab has nothing more to send; it is closed after."""
    frame = asyncio.create_task(anext(tab))
    await asyncio.sleep(0.05)
    quiet = not frame.done()
    frame.cancel()
    with contextlib.suppress(asyncio.CancelledError):
        await frame
    return quiet


async def test_the_owners_tabs_share_one_read_of_the_same_changes():
    """Every tab is woken by the same notifications and takes the same changes."""
    queries = GatedQueries()
    queries.jobs["ajob_1"] = _job_row("ajob_1", 3)
    queries.threads["athr_1"] = _thread_row("athr_1", 5)
    signal = _listening()
    tabs = await _open_tabs(queries, signal, 3)

    _notify(signal, "job", "ajob_1")
    _notify(signal, "thread", "athr_1")
    firsts = [asyncio.create_task(anext(tab)) for tab in tabs]
    await asyncio.sleep(0.05)
    assert queries.reads == [(["ajob_1"], ["athr_1"])], "the other tabs joined the first read"
    queries.let_go()
    for tab, first in zip(tabs, firsts, strict=True):
        assert _seen(await asyncio.wait_for(first, AT_ONCE_S)) == ("thread", "athr_1", 5)
        assert _seen(await asyncio.wait_for(anext(tab), AT_ONCE_S)) == ("job", "ajob_1", 3)
        assert await _quiet(tab)
    assert running_reads(signal.reads) == 0


async def test_tabs_told_of_different_changes_each_read_and_get_exactly_their_own():
    """A tab that had not looked yet when a second change came takes both: its own read."""
    queries = GatedQueries()
    queries.jobs["ajob_1"] = _job_row("ajob_1", 3)
    queries.threads["athr_1"] = _thread_row("athr_1", 5)
    signal = _listening()
    waiting, behind = await _open_tabs(queries, signal, 2)

    _notify(signal, "job", "ajob_1")
    first = asyncio.create_task(anext(waiting))
    await asyncio.sleep(0.05)
    _notify(signal, "thread", "athr_1")
    late = asyncio.create_task(anext(behind))
    await asyncio.sleep(0.05)
    assert queries.reads == [(["ajob_1"], []), (["ajob_1"], ["athr_1"])]
    queries.let_go()
    assert _seen(await asyncio.wait_for(first, AT_ONCE_S)) == ("job", "ajob_1", 3)
    assert _seen(await asyncio.wait_for(late, AT_ONCE_S)) == ("thread", "athr_1", 5)
    assert _seen(await asyncio.wait_for(anext(behind), AT_ONCE_S)) == ("job", "ajob_1", 3)
    assert await _quiet(behind)

    # The first tab takes the conversation on its own, and reads it on its own.
    rest = asyncio.create_task(anext(waiting))
    await asyncio.sleep(0.05)
    assert queries.reads[2:] == [([], ["athr_1"])]
    queries.let_go()
    assert _seen(await asyncio.wait_for(rest, AT_ONCE_S)) == ("thread", "athr_1", 5)
    assert await _quiet(waiting)


async def test_a_tab_told_of_a_newer_change_of_the_same_rows_does_not_join_an_older_read():
    """The same rows, but the read under way may predate the change this tab was told of."""
    queries = GatedQueries()
    queries.jobs["ajob_1"] = _job_row("ajob_1", 3)
    signal = _listening()
    early, late = await _open_tabs(queries, signal, 2)

    _notify(signal, "job", "ajob_1")
    first = asyncio.create_task(anext(early))
    await asyncio.sleep(0.05)
    queries.jobs["ajob_1"] = _job_row("ajob_1", 4)
    _notify(signal, "job", "ajob_1")
    second = asyncio.create_task(anext(late))
    await asyncio.sleep(0.05)
    assert queries.reads == [(["ajob_1"], [])] * 2, "the late tab made its own read"
    queries.let_go()
    assert _seen(await asyncio.wait_for(first, AT_ONCE_S)) == ("job", "ajob_1", 3)
    assert _seen(await asyncio.wait_for(second, AT_ONCE_S)) == ("job", "ajob_1", 4)

    # Told of the newer change as well, the early tab is sent its value too.
    again = asyncio.create_task(anext(early))
    await asyncio.sleep(0.05)
    queries.let_go()
    assert _seen(await asyncio.wait_for(again, AT_ONCE_S)) == ("job", "ajob_1", 4)
    for tab in (early, late):
        assert await _quiet(tab)


async def test_a_tab_opened_meanwhile_reads_only_its_own_changes_and_the_others_join_it():
    queries = GatedQueries()
    queries.jobs["ajob_1"] = _job_row("ajob_1", 3)
    queries.threads["athr_1"] = _thread_row("athr_1", 5)
    signal = _listening()
    tabs = await _open_tabs(queries, signal, 2)
    _notify(signal, "job", "ajob_1")
    firsts = [asyncio.create_task(anext(tab)) for tab in tabs]
    await asyncio.sleep(0.05)

    # A tab opens while the others' read is under way; then the conversation changes.
    (opened,) = await _open_tabs(queries, signal, 1)
    _notify(signal, "thread", "athr_1")
    own = asyncio.create_task(anext(opened))
    await asyncio.sleep(0.05)
    assert queries.reads == [(["ajob_1"], []), ([], ["athr_1"])]
    queries.gates[0].set()
    for first in firsts:
        assert _seen(await asyncio.wait_for(first, AT_ONCE_S)) == ("job", "ajob_1", 3)
    seconds = [asyncio.create_task(anext(tab)) for tab in tabs]
    await asyncio.sleep(0.05)
    assert len(queries.reads) == 2, "the first two tabs joined the new tab's read"
    queries.gates[1].set()
    for frame in (own, *seconds):
        assert _seen(await asyncio.wait_for(frame, AT_ONCE_S)) == ("thread", "athr_1", 5)
    for tab in (opened, *tabs):
        assert await _quiet(tab), "the new tab is sent nothing of the job it was never told of"


async def test_a_tab_that_goes_away_leaves_the_shared_rows_read_to_the_others():
    queries = GatedQueries()
    queries.jobs["ajob_1"] = _job_row("ajob_1", 2)
    signal = _listening()
    leaving, staying = await _open_tabs(queries, signal, 2)
    _notify(signal, "job", "ajob_1")
    gone = asyncio.create_task(anext(leaving))
    await asyncio.sleep(0.05)
    kept = asyncio.create_task(anext(staying))
    await asyncio.sleep(0.05)
    assert len(queries.reads) == 1, "the staying tab joined the read the leaving tab started"

    gone.cancel()
    with pytest.raises(asyncio.CancelledError):
        await gone
    queries.let_go()
    assert _seen(await asyncio.wait_for(kept, AT_ONCE_S)) == ("job", "ajob_1", 2)
    assert len(queries.reads) == 1
    await staying.aclose()


async def test_a_shared_read_that_fails_once_is_made_once_more_for_every_tab():
    queries = GatedQueries()
    queries.jobs["ajob_1"] = _job_row("ajob_1", 2)
    signal = _listening()
    tabs = await _open_tabs(queries, signal, 3)
    _notify(signal, "job", "ajob_1")
    frames = [asyncio.create_task(anext(tab)) for tab in tabs]
    await asyncio.sleep(0.05)
    queries.error = ConnectionError("one connection went away")
    queries.let_go()
    await asyncio.sleep(0.05)
    assert len(queries.reads) == 2 and not any(frame.done() for frame in frames)

    queries.error = None
    queries.let_go()
    for frame in frames:
        assert _seen(await asyncio.wait_for(frame, AT_ONCE_S)) == ("job", "ajob_1", 2)
    assert len(queries.reads) == 2, "the tabs shared the read and the one made after it failed"
    assert subscribers(signal, OWNER) == 3, "no tab's stream ended"
    for tab in tabs:
        await tab.aclose()


async def test_a_shared_read_that_fails_twice_ends_every_tab_that_waited_on_it():
    queries = GatedQueries()
    signal = _listening()
    tabs = await _open_tabs(queries, signal, 3)
    _notify(signal, "job", "ajob_1")
    frames = [asyncio.create_task(anext(tab)) for tab in tabs]
    await asyncio.sleep(0.05)
    assert len(queries.reads) == 1
    queries.error = ConnectionError("the database went away")
    queries.let_go()
    await asyncio.sleep(0.05)
    assert len(queries.reads) == 2 and not any(frame.done() for frame in frames)
    queries.let_go()
    for frame in frames:
        with pytest.raises(ConnectionError):
            await asyncio.wait_for(frame, AT_ONCE_S)
    assert running_reads(signal.reads) == 0
    assert subscribers(signal, OWNER) == 0, "every tab's stream ended, and its reconnect reads"

    # The failure is not kept: the next notification is read afresh.
    queries.error = None
    queries.jobs["ajob_1"] = _job_row("ajob_1", 3)
    (tab,) = await _open_tabs(queries, signal, 1)
    _notify(signal, "job", "ajob_1")
    frame = asyncio.create_task(anext(tab))
    await asyncio.sleep(0.05)
    queries.let_go()
    assert _seen(await asyncio.wait_for(frame, AT_ONCE_S)) == ("job", "ajob_1", 3)
    assert len(queries.reads) == 3
    await tab.aclose()


async def test_a_row_that_is_gone_is_reported_as_deleted():
    signal = _listening()
    stream = await _open(Queries(), signal)
    await anext(stream)
    _notify(signal, "thread", "athr_gone")
    assert _parse(await asyncio.wait_for(anext(stream), AT_ONCE_S)) == (
        "thread",
        {"id": "athr_gone", "deleted": True},
    )
    await stream.aclose()


async def test_another_owners_change_costs_this_stream_nothing():
    queries = Queries()
    signal = _listening()
    stream = await _open(queries, signal)
    await anext(stream)
    frame = asyncio.create_task(anext(stream))
    await asyncio.sleep(0.05)

    _notify(signal, "job", "ajob_9", user="someone-else")
    signal.notified("not json")
    await asyncio.sleep(0.05)

    assert queries.reads == [] and not frame.done()
    frame.cancel()
    with pytest.raises(asyncio.CancelledError):
        await frame
    assert subscribers(signal, OWNER) == 0, "a closed tab leaves no subscription behind"


@pytest.mark.parametrize("listening", [True, False])
async def test_a_reset_listener_tells_the_tab_to_resynchronise(listening):
    signal = _listening()
    stream = await _open(Queries(), signal)
    await anext(stream)
    frame = asyncio.create_task(anext(stream))
    await asyncio.sleep(0.05)

    signal.reset(listening=listening)

    assert _parse(await asyncio.wait_for(frame, AT_ONCE_S)) == ("resync", {"live": listening})
    await stream.aclose()


async def test_an_idle_stream_sends_keepalives(monkeypatch):
    monkeypatch.setattr(changes, "_KEEPALIVE_S", 0.05)
    queries = Queries()
    stream = await _open(queries, _listening())
    await anext(stream)
    assert await asyncio.wait_for(anext(stream), AT_ONCE_S) == ": keepalive\n\n"
    assert queries.reads == []
    await stream.aclose()


async def test_a_stream_ends_at_the_cap_and_delivers_what_changed_before_it(monkeypatch):
    """Admission is checked once per connection, so no connection outlives the cap."""
    monkeypatch.setattr(changes, "OWNER_STREAM_MAX_S", 0.3)
    queries = Queries()
    signal = _listening()
    stream = await _open(queries, signal)
    assert _parse(await asyncio.wait_for(anext(stream), AT_ONCE_S))[0] == "hello"
    frame = asyncio.create_task(anext(stream))
    # One turn of the loop parks the stream in its wait. A timed sleep here
    # only spends the cap: a test that wakes from it late on a loaded runner
    # notifies after the stream has already ended.
    await asyncio.sleep(0)

    _notify(signal, "queue", "athr_1")

    assert _parse(await asyncio.wait_for(frame, AT_ONCE_S)) == ("queue", {"id": "athr_1"})

    async def drain() -> list[str]:
        return [rest async for rest in stream]

    assert await asyncio.wait_for(drain(), 2) == [], "it ends, with no keepalive first"
    assert subscribers(signal, OWNER) == 0, "an ended stream leaves no subscription behind"


async def test_a_stream_ends_at_the_deadline_drawn_within_its_cap(monkeypatch):
    """The stream asks for its own end within this module's cap, and keeps to it.

    The cap is left long, so only the drawn deadline can end the stream in time.
    """
    asked: list[float] = []

    def closes_at(opened_at: float, cap: float) -> float:
        asked.append(cap)
        return opened_at + 0.05

    monkeypatch.setattr(changes, "OWNER_STREAM_MAX_S", 123.0)
    monkeypatch.setattr(changes, "owner_stream_closes_at", closes_at)
    signal = _listening()
    stream = await _open(Queries(), signal)
    assert _parse(await asyncio.wait_for(anext(stream), AT_ONCE_S))[0] == "hello"

    async def drain() -> list[str]:
        return [rest async for rest in stream]

    assert await asyncio.wait_for(drain(), 2) == [], "it ends, with no keepalive first"
    assert asked == [123.0], "the deadline is drawn within this module's cap"
    assert subscribers(signal, OWNER) == 0


async def test_where_nothing_pushes_the_tab_is_told_to_poll():
    with pytest.raises(HTTPException) as refused:
        await _open(Queries(), None)
    assert refused.value.status_code == 404

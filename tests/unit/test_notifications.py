"""The one connection per process that listens for Postgres notifications, and sends them.

It serves every receiver on that single connection, hands each channel's
payload to its own receiver, and resets all of them when the connection opens
or is lost: a notification sent while nothing listened is gone, so whoever
waits must read once to find out. It also sends what the process's outbox
holds, at most once per window, and drops what comes back from its own
backend: this process woke those waiters when the change committed. The
trigger side is in the ``dbtest`` tier.
"""

from __future__ import annotations

import asyncio
from typing import Any

import asyncpg
import pytest
from tests.support.observers import held_notifications

from cloud_agent.workers import notifications
from cloud_agent.workers.change_wakes import NotifyOutbox
from cloud_agent.workers.job_event_signal import JobEventSignal
from cloud_agent.workers.notifications import listen
from cloud_agent.workers.work_signal import WorkSignal

#: The backend a fake connection talks to, and another session's.
OWN_PID = 1234
OTHER_PID = 4321


class FakeConnection:
    """The part of an asyncpg connection the listener uses."""

    def __init__(self, *, ping_hangs: bool = False, send_fails: bool = False) -> None:
        self.ping_hangs = ping_hangs
        self.send_fails = send_fails
        self.listeners: dict[str, Any] = {}
        self.on_termination: list[Any] = []
        self.closed = False
        self.terminated = False
        #: Each send, as the channels and payloads it notified, and when.
        self.sent: list[list[tuple[str, str]]] = []
        self.sent_at: list[float] = []

    def add_termination_listener(self, callback: Any) -> None:
        self.on_termination.append(callback)

    async def add_listener(self, channel: str, callback: Any) -> None:
        self.listeners[channel] = callback

    def get_server_pid(self) -> int:
        return OWN_PID

    async def fetchval(self, _query: str) -> int:
        if self.ping_hangs:
            await asyncio.sleep(60)
        return 1

    async def execute(self, query: str, channels: list[str], payloads: list[str]) -> str:
        assert "pg_notify" in query
        if self.send_fails:
            self.lose()
            raise ConnectionError("the connection went away mid-send")
        self.sent.append(list(zip(channels, payloads, strict=True)))
        self.sent_at.append(asyncio.get_running_loop().time())
        # Postgres hands a session that listens its own notifications too.
        for channel, payload in zip(channels, payloads, strict=True):
            if channel in self.listeners:
                self.listeners[channel](self, OWN_PID, channel, payload)
        return "SELECT 1"

    def is_closed(self) -> bool:
        return self.closed

    def terminate(self) -> None:
        self.terminated = True
        self.lose()

    def deliver(self, channel: str, payload: str = "") -> None:
        self.listeners[channel](self, OTHER_PID, channel, payload)

    def lose(self) -> None:
        self.closed = True
        for callback in self.on_termination:
            callback(self)


async def _eventually(predicate: Any) -> None:
    for _ in range(200):
        if predicate():
            return
        await asyncio.sleep(0.005)
    pytest.fail("the listener never got there")


class Database:
    """Every connection the listener opens; the first one's ping or send can fail."""

    def __init__(self) -> None:
        self.opened: list[FakeConnection] = []
        self.first_ping_hangs = False
        self.first_send_fails = False

    async def connect(self, dsn: str) -> FakeConnection:
        assert dsn == "postgresql://test-only"
        first = not self.opened
        connection = FakeConnection(
            ping_hangs=self.first_ping_hangs and first,
            send_fails=self.first_send_fails and first,
        )
        self.opened.append(connection)
        return connection


@pytest.fixture
def database(monkeypatch) -> Database:
    database = Database()
    monkeypatch.setattr(asyncpg, "connect", database.connect)
    monkeypatch.setattr(notifications, "_RECONNECT_S", 0.0)
    return database


def _listening(database: Database, index: int) -> bool:
    return len(database.opened) > index and set(database.opened[index].listeners) == {
        WorkSignal.channel,
        JobEventSignal.channel,
    }


async def test_one_connection_serves_every_channel_and_reconnects_after_a_loss(
    database, monkeypatch
):
    warnings: list[str] = []
    monkeypatch.setattr(notifications.logger, "warning", lambda event, **_k: warnings.append(event))
    work = WorkSignal()
    jobs = JobEventSignal()
    listener = asyncio.create_task(listen("postgresql://test-only", (work, jobs)))
    try:
        await _eventually(lambda: _listening(database, 0))
        first = database.opened[0]
        assert jobs.listening

        held = work.token
        parked = asyncio.create_task(work.wait(held, 30))
        await asyncio.sleep(0)
        first.deliver(WorkSignal.channel)
        assert await asyncio.wait_for(parked, 1) != held

        # A job's notification wakes the streams of that job and no other.
        with jobs.subscribe("ajob_1") as one, jobs.subscribe("ajob_2") as two:
            first.deliver(JobEventSignal.channel, "ajob_1")
            assert one.is_set() and not two.is_set()
            one.clear()

            # Whatever was notified while the connection was down is gone, so
            # the loss wakes everyone, and so does the next connection.
            held = work.token
            parked = asyncio.create_task(work.wait(held, 30))
            await asyncio.sleep(0)
            first.lose()
            assert await asyncio.wait_for(parked, 1) != held
            assert one.is_set() and two.is_set()
            await _eventually(lambda: _listening(database, 1))
            assert jobs.listening
        assert warnings == ["agent_notification_listener_failed"]
    finally:
        listener.cancel()
        with pytest.raises(asyncio.CancelledError):
            await listener
    assert database.opened[1].terminated, "a cancelled listener does not leave its connection open"


async def test_a_connection_that_stops_answering_is_replaced(database, monkeypatch):
    database.first_ping_hangs = True
    monkeypatch.setattr(notifications, "_PING_S", 0.01)
    monkeypatch.setattr(notifications, "_PING_TIMEOUT_S", 0.01)
    listener = asyncio.create_task(
        listen("postgresql://test-only", (WorkSignal(), JobEventSignal()))
    )
    try:
        await _eventually(lambda: len(database.opened) == 2)
        assert database.opened[0].terminated, "terminated, not closed: close would wait on it"
    finally:
        listener.cancel()
        with pytest.raises(asyncio.CancelledError):
            await listener


async def test_the_listening_connection_sends_the_outbox_and_drops_its_own_echo(database):
    """What this process sent was woken here when it committed: its echo wakes nobody.

    The same notification from another session's backend is delivered as ever.
    """
    jobs = JobEventSignal()
    outbox = NotifyOutbox()
    listener = asyncio.create_task(listen("postgresql://test-only", (jobs,), outbox))
    try:
        await _eventually(lambda: database.opened and jobs.listening)
        connection = database.opened[0]
        with jobs.subscribe("ajob_1") as woken:
            woken.clear()  # the reset on connecting
            outbox.add(JobEventSignal.channel, "ajob_1")
            await _eventually(lambda: connection.sent)
            assert connection.sent == [[(JobEventSignal.channel, "ajob_1")]]
            assert not woken.is_set(), "its own echo is not delivered"
            assert held_notifications(outbox) == 0

            connection.deliver(JobEventSignal.channel, "ajob_1")
            assert woken.is_set(), "another backend's notification still is"
    finally:
        listener.cancel()
        with pytest.raises(asyncio.CancelledError):
            await listener


async def test_changes_held_while_a_send_waits_out_its_window_go_in_one_send(database, monkeypatch):
    """At most one send per window, each carrying everything held since the last."""
    monkeypatch.setattr(NotifyOutbox, "WINDOW_S", 0.05)
    jobs = JobEventSignal()
    outbox = NotifyOutbox()
    listener = asyncio.create_task(listen("postgresql://test-only", (jobs,), outbox))
    try:
        await _eventually(lambda: database.opened and jobs.listening)
        connection = database.opened[0]
        outbox.add(JobEventSignal.channel, "ajob_1")
        await _eventually(lambda: connection.sent)
        # The first send went at once. What arrives after it is held, once
        # each, until the window since that send ends.
        for job_id in ("ajob_2", "ajob_3", "ajob_2"):
            outbox.add(JobEventSignal.channel, job_id)
        await _eventually(lambda: len(connection.sent) == 2)
        assert connection.sent[0] == [(JobEventSignal.channel, "ajob_1")]
        assert sorted(connection.sent[1]) == [
            (JobEventSignal.channel, "ajob_2"),
            (JobEventSignal.channel, "ajob_3"),
        ]
        gap = connection.sent_at[1] - connection.sent_at[0]
        assert gap >= NotifyOutbox.WINDOW_S * 0.9, "the second send waited out the window"
    finally:
        listener.cancel()
        with pytest.raises(asyncio.CancelledError):
            await listener


async def test_a_send_that_fails_is_sent_again_on_the_next_connection(database):
    database.first_send_fails = True
    jobs = JobEventSignal()
    outbox = NotifyOutbox()
    outbox.add(JobEventSignal.channel, "ajob_1")
    listener = asyncio.create_task(listen("postgresql://test-only", (jobs,), outbox))
    try:
        await _eventually(lambda: len(database.opened) == 2 and database.opened[1].sent)
        assert database.opened[0].sent == []
        assert database.opened[1].sent == [[(JobEventSignal.channel, "ajob_1")]]
    finally:
        listener.cancel()
        with pytest.raises(asyncio.CancelledError):
            await listener

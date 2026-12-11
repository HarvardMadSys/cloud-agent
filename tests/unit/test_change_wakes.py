"""Waking a process's streams the moment a change commits, and holding it for the others.

A writer tells :class:`ProcessWakes` what its transaction stored once it has
committed. What has to hold:

* this process's streams of that job, and the owner's change streams, are woken
  there and then, before anything is sent anywhere;
* the change is held in the outbox with the channel and payload the trigger
  used, so another process's receivers read it as they read a trigger's;
* the outbox holds each notification once, sends at most once per window, and
  holds again what a failed send may not have delivered;
* while nothing can be sent it holds a bounded number, and says once that it
  dropped some: their readers elsewhere read on their backstop clocks.

The listening connection that sends the outbox is tested in
``test_notifications.py``, and the whole path against Postgres in the
``dbtest`` tier (``tests/integration/storage/test_job_event_notify.py``).
"""

from __future__ import annotations

import json
import re
from pathlib import Path
from typing import Any

import pytest
from tests.support.change_wakes import RecordedWakes
from tests.support.observers import held_notifications

from cloud_agent.ports.change_wakes import (
    JOB_EVENTS_CHANNEL,
    OWNER_CHANGES_CHANNEL,
    OwnerChange,
)
from cloud_agent.storage._sql.events import OWNER_WAKE_AFTER_COMMIT, mirrors_answer
from cloud_agent.storage.repositories import attempt_commands
from cloud_agent.storage.repositories.attempt_commands import reports
from cloud_agent.workers import change_wakes
from cloud_agent.workers.change_wakes import NotifyOutbox, ProcessWakes
from cloud_agent.workers.job_event_signal import JobEventSignal
from cloud_agent.workers.owner_change_signal import OwnerChangeSignal

STORAGE = Path(__file__).resolve().parents[2] / "apps/backend/cloud_agent/storage"
#: The helpers that store an event inside their caller's transaction. They
#: cannot know when it commits, so they wake nobody.
EVENT_HELPERS = {"_sql/events.py", "_sql/event_batches.py"}
#: Every module whose transactions store job events, each waking the jobs it
#: wrote to once its transaction has committed, and the dbtest module that
#: shows it does (under ``tests/integration/storage/``).
EVENT_WRITERS = {
    "repositories/attempt_commands/reports.py": "test_job_event_notify.py",
    "repositories/attempt_commands/claims.py": "test_job_event_notify.py",
    "repositories/attempt_commands/reaper.py": "test_job_event_notify.py",
    "repositories/sandbox_incidents.py": "test_sandbox_incidents_store.py",
}
#: Every module that queues an environment run, announcing it once its
#: transaction has committed, and the dbtest module that shows it does.
ENVIRONMENT_RUN_WRITERS = {
    "repositories/environments/__init__.py": "test_environment_run_announcements.py",
    "repositories/environment_snapshots.py": "test_environment_run_announcements.py",
}


class Clock:
    """A monotonic clock the test moves by hand."""

    def __init__(self) -> None:
        self.now = 100.0

    def __call__(self) -> float:
        return self.now


async def test_a_committed_change_wakes_this_process_at_once_and_is_held_for_the_others():
    jobs, owners = JobEventSignal(), OwnerChangeSignal()
    outbox = NotifyOutbox()
    wakes = ProcessWakes(outbox)
    wakes.serve(job_events=jobs, owner_changes=owners)
    with (
        jobs.subscribe("ajob_1") as woken,
        jobs.subscribe("ajob_2") as other,
        owners.subscribe("u1") as tab,
    ):
        await wakes.committed(
            job_events=["ajob_1"], owner_changes=[OwnerChange("u1", "usage", "ajob_1")]
        )

        assert woken.is_set() and not other.is_set()
        assert tab.woken.is_set()
        assert tab.take().hints == {"usage": {"ajob_1"}}
    channels, payloads = outbox.take()
    assert channels == [JOB_EVENTS_CHANNEL, OWNER_CHANGES_CHANNEL]
    assert payloads[0] == "ajob_1"

    # Another process reads the held payload as it reads the owner trigger's.
    elsewhere = OwnerChangeSignal()
    with elsewhere.subscribe("u1") as their_tab:
        elsewhere.notified(payloads[1])
        assert their_tab.take().hints == {"usage": {"ajob_1"}}
    assert json.loads(payloads[1]) == {"user": "u1", "kind": "usage", "id": "ajob_1"}


async def test_a_process_that_serves_no_streams_only_holds_the_change():
    """A relay listener wakes nobody of its own; the other processes still hear it."""
    outbox = NotifyOutbox()
    await ProcessWakes(outbox).committed(
        job_events=["ajob_1"], owner_changes=[OwnerChange("u1", "usage", "ajob_1")]
    )
    assert held_notifications(outbox) == 2 and outbox.ready.is_set()


def test_the_outbox_holds_each_notification_once_until_it_is_taken():
    outbox = NotifyOutbox()
    for job_id in ("ajob_1", "ajob_2", "ajob_1"):
        outbox.add(JOB_EVENTS_CHANNEL, job_id)
    outbox.add(OWNER_CHANGES_CHANNEL, "ajob_1")
    assert held_notifications(outbox) == 3

    channels, payloads = outbox.take()
    assert list(zip(channels, payloads, strict=True)) == [
        (JOB_EVENTS_CHANNEL, "ajob_1"),
        (JOB_EVENTS_CHANNEL, "ajob_2"),
        (OWNER_CHANGES_CHANNEL, "ajob_1"),
    ]
    assert held_notifications(outbox) == 0 and not outbox.ready.is_set()


def test_the_next_send_waits_out_the_window_since_the_last():
    clock = Clock()
    outbox = NotifyOutbox(clock)
    assert outbox.delay() == 0.0, "the first send goes at once"
    outbox.add(JOB_EVENTS_CHANNEL, "ajob_1")
    outbox.take()

    clock.now += NotifyOutbox.WINDOW_S / 5
    assert abs(outbox.delay() - NotifyOutbox.WINDOW_S * 4 / 5) < 1e-9
    clock.now += NotifyOutbox.WINDOW_S
    assert outbox.delay() == 0.0, "a send a window after the last goes at once"


def test_a_send_that_failed_is_held_again():
    outbox = NotifyOutbox()
    outbox.add(JOB_EVENTS_CHANNEL, "ajob_1")
    channels, payloads = outbox.take()
    outbox.add(JOB_EVENTS_CHANNEL, "ajob_2")

    outbox.restore(channels, payloads)

    assert outbox.ready.is_set()
    assert sorted(zip(*outbox.take(), strict=True)) == [
        (JOB_EVENTS_CHANNEL, "ajob_1"),
        (JOB_EVENTS_CHANNEL, "ajob_2"),
    ]


def test_past_its_limit_the_outbox_drops_and_says_so_once(monkeypatch):
    warnings: list[str] = []
    monkeypatch.setattr(change_wakes.logger, "warning", lambda event, **_k: warnings.append(event))
    monkeypatch.setattr(NotifyOutbox, "LIMIT", 2)
    outbox = NotifyOutbox()
    for job_id in ("ajob_1", "ajob_2", "ajob_3", "ajob_4"):
        outbox.add(JOB_EVENTS_CHANNEL, job_id)

    assert outbox.take()[1] == ["ajob_1", "ajob_2"]
    assert warnings == ["agent_notify_outbox_full"]

    # A send went: the next time it fills up is a new report.
    for job_id in ("ajob_5", "ajob_6", "ajob_7"):
        outbox.add(JOB_EVENTS_CHANNEL, job_id)
    assert warnings == ["agent_notify_outbox_full"] * 2


def test_every_module_that_stores_job_events_wakes_their_streams():
    """No trigger tells a stream of a stored event any more: whoever stores it must.

    A new place that stores job events belongs in ``EVENT_WRITERS`` once it
    wakes their jobs after its commit, with a test that shows it does.
    """
    writers, inserts = set(), set()
    for path in STORAGE.rglob("*.py"):
        relative = path.relative_to(STORAGE).as_posix()
        text = path.read_text(encoding="utf-8")
        if "INSERT INTO agent_job_events" in text:
            inserts.add(relative)
        if relative not in EVENT_HELPERS and re.search(
            r"\b(insert_events?|append_attempt_events)\(", text
        ):
            writers.add(relative)
            assert "self._wakes.committed(" in text, f"{relative} stores events and wakes nobody"
    assert inserts == {"_sql/events.py"}, "an event row is written only by insert_event"
    assert writers == set(EVENT_WRITERS)


def test_every_module_that_queues_an_environment_run_announces_it():
    """Idle hosts claim one when it is announced, and otherwise once a minute.

    A new place that queues one belongs in ``ENVIRONMENT_RUN_WRITERS`` once it
    announces the run after its commit, with a test that shows it does.
    """
    writers = set()
    for path in STORAGE.rglob("*.py"):
        text = path.read_text(encoding="utf-8")
        if "INSERT INTO agent_environment_runs" in text:
            relative = path.relative_to(STORAGE).as_posix()
            writers.add(relative)
            assert "self._wakes.committed(environment_runs=" in text, f"{relative} announces none"
    assert writers == set(ENVIRONMENT_RUN_WRITERS)
    for module in set(ENVIRONMENT_RUN_WRITERS.values()):
        assert (STORAGE.parents[3] / "tests/integration/storage" / module).is_file()


class _JoblessConnection:
    """A connection whose append is fenced and stored, but whose job read finds no row."""

    def __init__(self) -> None:
        self.committed = False

    def transaction(self) -> _JoblessConnection:
        return self

    async def __aenter__(self) -> _JoblessConnection:
        return self

    async def __aexit__(self, exc_type: object, *_: object) -> None:
        self.committed = exc_type is None

    async def fetchrow(self, _sql: str, *_args: Any) -> None:
        return None


class _Pool:
    def __init__(self, connection: _JoblessConnection) -> None:
        self.connection = connection

    def acquire(self) -> _JoblessConnection:
        return self.connection


async def test_an_append_whose_job_cannot_be_read_is_refused_and_wakes_nobody(monkeypatch):
    """The job read names whom to wake; without it the upload rolls back, loudly.

    It cannot happen while the fence holds the attempt and its foreign key
    keeps the job, but an assertion would vanish under ``python -O`` and the
    upload would fail on the missing row only after committing.
    """

    async def stored(*_args: Any, **_kwargs: Any) -> list[int]:
        return [1]

    monkeypatch.setattr(reports, "append_attempt_events", stored)
    connection = _JoblessConnection()
    wakes = RecordedWakes()
    commands = attempt_commands.PostgresAttemptCommands(_Pool(connection), wakes)  # type: ignore[arg-type]

    with pytest.raises(RuntimeError, match="has no job"):
        await commands.append_events(
            attempt_id=7, lease_generation=1, events=(("message", {"text": "hi"}, None),)
        )
    assert not connection.committed
    assert wakes.job_events == [] and wakes.owner_changes == []


def test_the_trigger_function_reads_the_setting_the_mirror_makes():
    """``agent_notify_owner_change`` skips the row the mirror names.

    A different spelling brings the lock back.
    """
    schema = (
        Path(__file__).resolve().parents[2] / "apps/backend/migrations/versions/baseline/common.py"
    ).read_text(encoding="utf-8")
    assert f"current_setting('{OWNER_WAKE_AFTER_COMMIT}', true)" in schema


@pytest.mark.parametrize(
    ("event_type", "payload", "mirrored"),
    [
        ("message", {"text": "Found it."}, True),
        ("message", {"text": "  \n"}, False),
        ("message", {"text": "From the child.", "parent_tool_use_id": "toolu_1"}, False),
        ("message", {"text": "From the child.", "agent_thread_id": "agent_1"}, False),
        ("message", None, False),
        ("raw", {"text": "Found it."}, False),
    ],
)
def test_only_the_main_agents_answer_moves_its_conversation(event_type, payload, mirrored):
    """What the upload wakes the conversation's owner for, after its commit."""
    assert mirrors_answer(event_type, payload) is mirrored

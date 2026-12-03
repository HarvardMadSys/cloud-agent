"""Real Postgres checks that a host beat's per-group work costs fewer round trips.

A host beat lists every retained group its host holds. The due-stop check of
every running group is one statement, and must answer each group exactly as
checking it alone does. The fenced reconcile of a running group decides on the
member rows its first statement locks, rather than reading them again, and
writes no member that did not move; what it decides must not change.
"""

from __future__ import annotations

import asyncio
import contextlib
from typing import TYPE_CHECKING, Any

import pytest
from tests.support.admin_sandboxes import seed
from tests.support.agent_jobs import create_job as _create_job
from tests.support.attempt_ledger import seed_attempt as _seed_attempt
from tests.support.db import due_stop
from tests.support.host_heartbeats import (
    HOST,
    beat as _beat,
    enrolled as _enrolled,
    hot as _hot,
    member as _member,
    membership as _membership,
    observed as _observed,
    reported as _reported,
    retained_group as _retained,
)

from cloud_agent.storage.assembly import Storage

if TYPE_CHECKING:
    from collections.abc import AsyncIterator

pytestmark = [pytest.mark.dbtest, pytest.mark.asyncio]


async def _set(db, sandbox_id: str, assignments: str) -> None:
    async with db.acquire() as conn:
        await conn.execute(f"UPDATE agent_sandboxes SET {assignments} WHERE id = $1", sandbox_id)


async def _group(db, store, sandbox_id: str, *, activation: int = 1, **seeded: Any) -> dict:
    """A group as ``seed`` leaves it (running, its idle deadline long past), and its origin."""
    job = await seed(db, store, sandbox_id, **seeded)
    await _member(db, sandbox_id, job, activation_generation=activation)
    return job


def _listing(job: dict, sandbox_id: str, **changes: Any) -> dict[str, Any]:
    """The due-stop check's view of one listed group."""
    return {
        "thread_id": job["thread_id"],
        "sandbox_id": sandbox_id,
        "container_id": f"container-{sandbox_id}",
        "sandbox_generation": 1,
        **changes,
    }


async def _census(db, store) -> tuple[list[dict[str, Any]], list[tuple[str, int] | None]]:
    """A beat's listing that meets every outcome of the due-stop check.

    Returns the listing and, for each entry, the reason and activation
    generation of the stop fence it must answer, or ``None``.
    """
    idle = await _group(db, store, "asbx_idle", activation=4)
    later = await _group(db, store, "asbx_later")
    await _set(db, "asbx_later", "idle_deadline = NOW() + INTERVAL '1 hour'")
    awake = await _group(db, store, "asbx_awake")
    await _set(db, "asbx_awake", "idle_deadline = NULL")
    asked = await _group(db, store, "asbx_asked", activation=2, state="stopping")
    await _set(db, "asbx_asked", "stop_requested_at = NOW(), idle_deadline = NULL")
    orphan = await _group(db, store, "asbx_orphan", activation=5, state="stopping")
    await _set(db, "asbx_orphan", "idle_deadline = NULL")
    dirty = await _group(db, store, "asbx_dirty", state="stopped_dirty")
    lost = await _group(db, store, "asbx_lost", state="lost")
    unclaimed = await _group(db, store, "asbx_unclaimed", activation=0)
    operating = await _group(db, store, "asbx_operating")
    await _set(db, "asbx_operating", "active_operation_count = 1")
    stopped = await _group(db, store, "asbx_stopped", state="stopped")
    await _set(db, "asbx_stopped", "idle_deadline = NULL")
    elsewhere = await _group(db, store, "asbx_elsewhere", host="runner-two")
    all_lost = await seed(db, store, "asbx_all_lost")
    await _member(db, "asbx_all_lost", all_lost, context_status="lost")
    gone = await _create_job(store)
    await _member(db, "asbx_all_lost", gone, slot=1, native_state="lost")
    busy = await _group(db, store, "asbx_busy")
    turn = await _create_job(store)
    _, attempt = await _seed_attempt(db, store, job=turn)
    await _member(db, "asbx_busy", turn, slot=1, active_attempt_id=attempt)
    forked = await _group(db, store, "asbx_forked", activation=3)
    sibling = await _create_job(store)
    await _member(db, "asbx_forked", sibling, slot=1, activation_generation=9)

    entries: list[tuple[dict[str, Any], tuple[str, int] | None]] = [
        (_listing(idle, "asbx_idle"), ("idle", 4)),
        (_listing(later, "asbx_later"), None),
        (_listing(awake, "asbx_awake"), None),
        (_listing(asked, "asbx_asked"), ("idle", 2)),
        (_listing(orphan, "asbx_orphan"), ("orphaned_attempt", 0)),
        (_listing(dirty, "asbx_dirty"), ("lost", 1)),
        (_listing(lost, "asbx_lost"), ("lost", 1)),
        (_listing(all_lost, "asbx_all_lost"), ("lost", 1)),
        (_listing(unclaimed, "asbx_unclaimed"), ("orphaned_attempt", 0)),
        (_listing(operating, "asbx_operating"), None),
        (_listing(busy, "asbx_busy"), None),
        (_listing(stopped, "asbx_stopped"), None),
        (_listing(elsewhere, "asbx_elsewhere"), None),
        (_listing(forked, "asbx_forked"), ("idle", 3)),
        # The due group again, and listings its fence refuses.
        (_listing(idle, "asbx_idle"), ("idle", 4)),
        (_listing(idle, "asbx_idle", container_id="container-other"), None),
        (_listing(idle, "asbx_idle", sandbox_generation=2), None),
        (_listing(sibling, "asbx_idle"), None),
        (_listing(idle, "asbx_missing"), None),
    ]
    return [entry for entry, _ in entries], [outcome for _, outcome in entries]


async def test_one_statement_answers_every_listed_group_as_checking_it_alone_does(
    ledger_db, ledger_store
):
    listing, outcomes = await _census(ledger_db, ledger_store)

    batched = await ledger_store.sandbox.due_thread_sandbox_stops(host=HOST, observations=listing)
    alone = [await due_stop(ledger_store.sandbox)(host=HOST, **entry) for entry in listing]

    assert batched == alone
    assert [
        None if answer is None else (answer["reason"], answer["activation_generation"])
        for answer in batched
    ] == outcomes
    fences = {entry["sandbox_id"]: answer for entry, answer in zip(listing, batched, strict=True)}
    forked = fences["asbx_forked"]
    assert forked is not None
    assert sorted(forked["member_activation_generations"].values()) == [3, 9]
    for answer in batched:
        if answer is not None:
            assert answer["generation"] == 1
    assert await ledger_store.sandbox.due_thread_sandbox_stops(host=HOST, observations=[]) == []


async def test_a_beat_checks_every_running_groups_due_stop_in_one_call(
    ledger_db, ledger_store, monkeypatch
):
    await _enrolled(ledger_store)
    due = await _group(ledger_db, ledger_store, "asbx_due", activation=4)
    later = await _group(ledger_db, ledger_store, "asbx_not_yet")
    await _set(ledger_db, "asbx_not_yet", "idle_deadline = NOW() + INTERVAL '1 hour'")
    also_due = await _group(ledger_db, ledger_store, "asbx_due_too")
    resting = await _group(ledger_db, ledger_store, "asbx_resting", state="stopped")
    checked: list[dict[str, Any]] = []
    check = ledger_store.sandbox.due_thread_sandbox_stops

    async def recorded(**kwargs: Any) -> list[dict[str, Any] | None]:
        checked.append(kwargs)
        return await check(**kwargs)

    monkeypatch.setattr(ledger_store.sandbox, "due_thread_sandbox_stops", recorded)

    reply = await _beat(
        ledger_store,
        [
            _retained(due, "asbx_due", running=True, activation_generation=6),
            _retained(later, "asbx_not_yet", running=True),
            _retained(resting, "asbx_resting", running=False),
            _retained(also_due, "asbx_due_too", running=True),
        ],
    )

    assert [entry["sandbox_id"] for entry in checked[0]["observations"]] == [
        "asbx_due",
        "asbx_not_yet",
        "asbx_due_too",
    ]
    assert len(checked) == 1
    # Each stop is fenced to the activation the beat reported.
    assert [
        (stop.thread_id, stop.activation_generation) for stop in reply.retained_sandboxes_stop
    ] == [
        (due["thread_id"], 6),
        (also_due["thread_id"], 1),
    ]


class _Recorded:
    """The test's pool, recording the text of every statement sent through it."""

    def __init__(self, pool: Any) -> None:
        self._pool = pool
        self.statements: list[str] = []

    @contextlib.asynccontextmanager
    async def acquire(self) -> AsyncIterator[Any]:
        async with self._pool.acquire() as conn:
            conn.add_query_logger(self._record)
            try:
                yield conn
            finally:
                conn.remove_query_logger(self._record)

    def _record(self, record: Any) -> None:
        self.statements.append(record.query)

    def __getattr__(self, name: str) -> Any:
        return getattr(self._pool, name)


async def _reconcile_recorded(db, observation: dict[str, Any]) -> list[str]:
    """The statements one running group's fenced reconcile sends, in order."""
    pool = _Recorded(db)
    reconciled = await Storage(pool).sandbox.reconcile_thread_sandbox_observation(
        host=HOST, **observation
    )
    assert reconciled == "running"
    await asyncio.sleep(0)  # the loggers run on the loop
    return pool.statements


async def test_a_running_beat_reads_its_members_once_and_writes_none_that_stayed(
    ledger_db, ledger_store
):
    job = await seed(ledger_db, ledger_store, "asbx_steady")
    await _member(ledger_db, "asbx_steady", job, **_hot())
    sibling = await _create_job(ledger_store)
    await _member(ledger_db, "asbx_steady", sibling, slot=1, **_hot())
    observation = _observed(
        job,
        "asbx_steady",
        running=True,
        activity_active=False,
        idle_remaining_seconds=1200,
        terminal_count=0,
        members=[
            _reported(job["thread_id"], resident_state="live"),
            _reported(sibling["thread_id"], resident_state="live"),
        ],
    )
    before = {
        thread: (await _membership(ledger_db, thread))["version"]
        for thread in (job["thread_id"], sibling["thread_id"])
    }

    statements = await _reconcile_recorded(ledger_db, observation)

    # The lock is the one statement about members: it returns what the
    # reconcile decides on, and nothing the host reported moves a member.
    assert [text for text in statements if "agent_thread_sandbox_memberships" in text] == [
        statements[1]
    ]
    assert "FOR UPDATE" in statements[1]
    after = {thread: (await _membership(ledger_db, thread))["version"] for thread in before}
    assert after == before


async def test_a_running_beat_still_writes_the_members_that_moved(ledger_db, ledger_store):
    job = await seed(ledger_db, ledger_store, "asbx_moving")
    await _member(ledger_db, "asbx_moving", job, **_hot())
    lost = await _create_job(ledger_store)
    await _member(ledger_db, "asbx_moving", lost, slot=1, **_hot(native_state="lost"))

    statements = await _reconcile_recorded(
        ledger_db,
        _observed(
            job,
            "asbx_moving",
            running=True,
            members=[
                _reported(job["thread_id"], resident_state="live", process_generation=2),
                _reported(lost["thread_id"], resident_state="live"),
            ],
        ),
    )

    assert sum("UPDATE agent_thread_sandbox_memberships" in text for text in statements) == 1
    origin = await _membership(ledger_db, job["thread_id"])
    assert (origin["process_generation"], origin["resident_state"]) == (2, "live")
    # A lost member is marked so, whatever the host says of it.
    assert (await _membership(ledger_db, lost["thread_id"]))["resident_state"] == "lost"


async def test_a_running_members_turn_keeps_an_idle_beat_from_arming_the_deadline(
    ledger_db, ledger_store
):
    job = await seed(ledger_db, ledger_store, "asbx_turning")
    await _set(ledger_db, "asbx_turning", "idle_deadline = NULL")
    _, attempt = await _seed_attempt(ledger_db, ledger_store, job=job)
    await _member(ledger_db, "asbx_turning", job, active_attempt_id=attempt, **_hot())

    await _reconcile_recorded(
        ledger_db,
        _observed(
            job,
            "asbx_turning",
            running=True,
            activity_active=False,
            idle_remaining_seconds=0,
            members=[_reported(job["thread_id"], resident_state="live")],
        ),
    )

    async with ledger_db.acquire() as conn:
        group = await conn.fetchrow(
            "SELECT state, idle_deadline FROM agent_sandboxes WHERE id = 'asbx_turning'"
        )
    assert (group["state"], group["idle_deadline"]) == ("running", None)


async def test_a_running_group_whose_members_are_all_lost_is_stopped(ledger_db, ledger_store):
    job = await seed(ledger_db, ledger_store, "asbx_forlorn")
    await _set(ledger_db, "asbx_forlorn", "idle_deadline = NULL")
    await _member(ledger_db, "asbx_forlorn", job, context_status="lost", resident_state="lost")
    gone = await _create_job(ledger_store)
    await _member(
        ledger_db, "asbx_forlorn", gone, slot=1, native_state="lost", resident_state="lost"
    )

    assert await ledger_store.sandbox.reconcile_thread_sandbox_observations(
        host=HOST,
        observations=[
            _observed(job, "asbx_forlorn", running=True, activity_active=True, members=[])
        ],
    ) == ["stopping"]

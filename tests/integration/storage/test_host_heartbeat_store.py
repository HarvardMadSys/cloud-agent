"""Real Postgres checks for one host heartbeat over its whole retained census."""

from __future__ import annotations

import asyncio
import json
from datetime import UTC, datetime, timedelta
from typing import Any

import asyncpg
import pytest
import pytest_asyncio
from tests.support.admin_sandboxes import seed
from tests.support.agent_jobs import (
    create_job as _create_job,
    reserve_retained_chat as _reserve_retained_chat,
)
from tests.support.db import heartbeat_one, waiting_on as _waiting_on
from tests.support.host_heartbeats import (
    CREDENTIAL,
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
from tests.support.sandbox_checkpoints import checkpoint as _checkpoint

from cloud_agent.api import hosts
from cloud_agent.domain.host_pool import HEARTBEAT_INTERVAL_S
from cloud_agent.schemas.hosts import HostHeartbeatRequest
from cloud_agent.storage._sql.sandbox_observations import (
    IDLE_DEADLINE_DRIFT_S,
    IDLE_DEADLINE_EXACT_S,
    idle_deadline_sql,
)
from cloud_agent.storage.repositories.sandbox import observation_chunks
from cloud_agent_shared.sandbox_archive_settings import SandboxArchivePolicyError

pytestmark = [pytest.mark.dbtest, pytest.mark.asyncio]


async def _stopped_group(db, store, sandbox_id: str) -> dict:
    """A group already recorded as stopped, with its origin member released."""
    job = await seed(db, store, sandbox_id, state="stopped")
    async with db.acquire() as conn:
        await conn.execute(
            "UPDATE agent_sandboxes SET idle_deadline = NULL WHERE id = $1", sandbox_id
        )
    await _member(db, sandbox_id, job)
    return job


async def _versions(db, sandbox_id: str) -> tuple[str, dict[str, str]]:
    """The current version of the group's row and of each member's.

    Any write makes a new one, even of the same values; a lock does not.
    """
    async with db.acquire() as conn:
        group = await conn.fetchval(
            "SELECT xmin::text FROM agent_sandboxes WHERE id = $1", sandbox_id
        )
        members = await conn.fetch(
            "SELECT thread_id, xmin::text AS version FROM agent_thread_sandbox_memberships "
            "WHERE sandbox_id = $1",
            sandbox_id,
        )
    return group, {row["thread_id"]: row["version"] for row in members}


async def _group(db, sandbox_id: str) -> dict[str, Any]:
    async with db.acquire() as conn:
        row = await conn.fetchrow("SELECT * FROM agent_sandboxes WHERE id = $1", sandbox_id)
    assert row is not None
    return dict(row)


def _no_fenced_path(monkeypatch, store) -> None:
    """Fail the test if any observation takes the fenced, locking path."""

    async def fenced(**_kwargs: Any) -> str | None:
        raise AssertionError("an observation that changes nothing took the fenced path")

    monkeypatch.setattr(store.sandbox, "reconcile_thread_sandbox_observation", fenced)


async def test_a_stopped_group_already_recorded_takes_no_lock_and_writes_nothing(
    ledger_db, ledger_store, monkeypatch
):
    job = await _stopped_group(ledger_db, ledger_store, "asbx_quiet")
    lost = await _create_job(ledger_store)
    await _member(ledger_db, "asbx_quiet", lost, slot=1, native_state="lost", resident_state="lost")
    before = await _versions(ledger_db, "asbx_quiet")
    _no_fenced_path(monkeypatch, ledger_store)
    observed = _observed(
        job,
        "asbx_quiet",
        running=False,
        # A lost member stays lost whatever the host says of it.
        members=[_reported(job["thread_id"]), _reported(lost["thread_id"], process_generation=7)],
    )

    assert await ledger_store.sandbox.reconcile_thread_sandbox_observations(
        host=HOST, observations=[observed, observed]
    ) == [None, None]
    assert await _versions(ledger_db, "asbx_quiet") == before


@pytest.mark.parametrize(
    "changes",
    [
        {"host": "runner-two"},
        {"sandbox_generation": 2},
    ],
)
async def test_an_observation_its_fence_refuses_takes_no_lock(
    ledger_db, ledger_store, monkeypatch, changes
):
    job = await seed(ledger_db, ledger_store, "asbx_fenced")
    before = await _versions(ledger_db, "asbx_fenced")
    _no_fenced_path(monkeypatch, ledger_store)
    observed = {
        **_observed(job, "asbx_fenced", running=True),
        **{key: value for key, value in changes.items() if key != "host"},
    }

    assert await ledger_store.sandbox.reconcile_thread_sandbox_observations(
        host=changes.get("host", HOST), observations=[observed]
    ) == [None]
    assert await _versions(ledger_db, "asbx_fenced") == before


@pytest.mark.parametrize(
    ("arrange", "expected"),
    [
        # A stop an administrator asked for, which the container answered.
        (
            "UPDATE agent_sandboxes SET state = 'stopping', stop_requested_at = NOW() "
            "WHERE id = $1",
            {"state": "stopped", "stop_requested_at": None},
        ),
        (
            "UPDATE agent_sandboxes SET terminal_count = 0, terminal_count_observed_at = NOW() "
            "WHERE id = $1",
            {"terminal_count": None, "terminal_count_observed_at": None},
        ),
        (
            "UPDATE agent_sandboxes SET resource_snapshot = '{}'::jsonb, "
            "resource_sampled_at = NOW(), resource_received_at = NOW() WHERE id = $1",
            {"resource_snapshot": None, "resource_sampled_at": None, "resource_received_at": None},
        ),
        (
            "UPDATE agent_sandboxes SET container_id = NULL WHERE id = $1",
            {"container_id": "container-asbx_drift"},
        ),
    ],
)
async def test_a_group_the_database_changed_is_reconciled(
    ledger_db, ledger_store, arrange, expected
):
    job = await _stopped_group(ledger_db, ledger_store, "asbx_drift")
    async with ledger_db.acquire() as conn:
        await conn.execute(arrange, "asbx_drift")
    before = await _versions(ledger_db, "asbx_drift")

    await ledger_store.sandbox.reconcile_thread_sandbox_observations(
        host=HOST, observations=[_observed(job, "asbx_drift", running=False)]
    )

    group = await _group(ledger_db, "asbx_drift")
    assert {column: group[column] for column in expected} == expected
    assert group["state"] == "stopped"
    assert group["idle_deadline"] is None and group["stop_requested_at"] is None
    assert (await _versions(ledger_db, "asbx_drift"))[0] != before[0]


@pytest.mark.parametrize(
    ("stored", "reported", "expected"),
    [
        # A member a stop left marked live, or the host saw restart again.
        ({"resident_state": "live"}, {}, (1, "stopped")),
        ({}, {"process_generation": 2}, (2, "stopped")),
    ],
)
async def test_a_member_the_beat_changes_is_reconciled(
    ledger_db, ledger_store, stored, reported, expected
):
    job = await seed(ledger_db, ledger_store, "asbx_member", state="stopped")
    async with ledger_db.acquire() as conn:
        await conn.execute(
            "UPDATE agent_sandboxes SET idle_deadline = NULL WHERE id = 'asbx_member'"
        )
    await _member(ledger_db, "asbx_member", job, **stored)

    await ledger_store.sandbox.reconcile_thread_sandbox_observations(
        host=HOST,
        observations=[
            _observed(
                job, "asbx_member", running=False, members=[_reported(job["thread_id"], **reported)]
            )
        ],
    )

    member = await _membership(ledger_db, job["thread_id"])
    assert (member["process_generation"], member["resident_state"]) == expected


@pytest.mark.parametrize(
    ("statement", "invalid_update", "kept"),
    [
        (
            "RECORD_TERMINAL_COUNTS_SQL",
            "UPDATE agent_sandboxes SET terminal_count = -1 "
            "WHERE id = ANY($1::text[]) AND $2::integer[] IS NOT NULL",
            "terminal_count",
        ),
        (
            "CLEAR_RESOURCE_SAMPLE_SQL",
            "UPDATE agent_sandboxes SET resource_snapshot = '[]'::jsonb WHERE id = ANY($1::text[])",
            "resource_snapshot",
        ),
    ],
)
async def test_a_measurement_the_database_refuses_to_clear_does_not_undo_the_stop(
    ledger_db, ledger_store, monkeypatch, statement, invalid_update, kept
):
    """Clearing each of a stopped container's measurements runs in its own savepoint."""
    job = await seed(ledger_db, ledger_store, "asbx_measured")
    async with ledger_db.acquire() as conn:
        await conn.execute(
            "UPDATE agent_sandboxes SET terminal_count = 0, terminal_count_observed_at = NOW(), "
            "resource_snapshot = '{}'::jsonb, resource_sampled_at = NOW(), "
            "resource_received_at = NOW() WHERE id = 'asbx_measured'"
        )

    monkeypatch.setattr(observation_chunks, statement, invalid_update)

    assert await ledger_store.sandbox.reconcile_thread_sandbox_observations(
        host=HOST, observations=[_observed(job, "asbx_measured", running=False)]
    ) == ["stopped"]
    group = await _group(ledger_db, "asbx_measured")
    assert group["state"] == "stopped" and group["idle_deadline"] is None
    assert group[kept] is not None
    cleared = {"terminal_count", "resource_snapshot"} - {kept}
    assert all(group[column] is None for column in cleared)


async def test_a_group_listed_twice_is_read_again_after_its_first_write(ledger_db, ledger_store):
    """The second sighting of a group cannot be judged on the read the first one changed."""
    job = await _stopped_group(ledger_db, ledger_store, "asbx_twice")

    assert await ledger_store.sandbox.reconcile_thread_sandbox_observations(
        host=HOST,
        observations=[
            _observed(
                job,
                "asbx_twice",
                running=True,
                activity_active=False,
                idle_remaining_seconds=600,
                terminal_count=1,
            ),
            _observed(job, "asbx_twice", running=False),
        ],
    ) == ["running", None]
    group = await _group(ledger_db, "asbx_twice")
    # Running, its deadline not yet passed, so the stop is not recorded; but
    # the census of the container the second sighting says is stopped is gone.
    assert group["state"] == "running"
    assert group["terminal_count"] is None and group["terminal_count_observed_at"] is None


async def test_every_running_observation_refreshes_the_terminal_census(ledger_db, ledger_store):
    """An administrator's stop needs a census newer than 90 seconds, on every beat."""
    job = await seed(ledger_db, ledger_store, "asbx_busy")
    await _member(ledger_db, "asbx_busy", job, **_hot())
    observed = _observed(job, "asbx_busy", running=True, terminal_count=0)
    await ledger_store.sandbox.reconcile_thread_sandbox_observations(
        host=HOST, observations=[observed]
    )
    first = await _group(ledger_db, "asbx_busy")
    _, members = await _versions(ledger_db, "asbx_busy")

    assert await ledger_store.sandbox.reconcile_thread_sandbox_observations(
        host=HOST, observations=[observed]
    ) == ["running"]

    second = await _group(ledger_db, "asbx_busy")
    assert second["terminal_count"] == 0
    assert second["terminal_count_observed_at"] > first["terminal_count_observed_at"]
    assert second["updated_at"] == first["updated_at"]
    assert second["idle_deadline"] is None
    assert (await _versions(ledger_db, "asbx_busy"))[1] == members
    detail = await ledger_store.admin_sandboxes.detail("asbx_busy")
    assert detail is not None
    assert (
        await ledger_store.sandbox.request_admin_stop(
            sandbox_id="asbx_busy",
            generation=1,
            container_id="container-asbx_busy",
            last_activity_at=detail.sandbox.last_activity_at,
            actor_id="admin:operator",
            admin_ip="127.0.0.1",
        )
        == "accepted"
    )


async def _updates(db) -> dict[str, tuple[int, int]]:
    """Updates so far of the group and marker tables, and how many of them were HOT.

    A session reports what it counted by itself at most once a second, so every
    pooled session is made to report first. These are the committed counts: the
    view of the current transaction's counts also counts the session's earlier
    transactions that it has not reported yet.
    """
    sessions = [await db.acquire() for _ in range(db.get_max_size())]
    try:
        for session in sessions:
            await session.fetchval("SELECT pg_stat_force_next_flush()")
        rows = await sessions[0].fetch(
            "SELECT relname, n_tup_upd, n_tup_hot_upd FROM pg_stat_user_tables "
            "WHERE relname IN ('agent_sandboxes', 'agent_admin_sandbox_changes')"
        )
    finally:
        for session in sessions:
            await db.release(session)
    return {row["relname"]: (row["n_tup_upd"], row["n_tup_hot_upd"]) for row in rows}


#: A container reading, as a host sends one.
_SAMPLE = {
    "sample_id": "sample-1",
    "sample_age_ms": 40.0,
    "cpu_cores": 0.02,
    "cpu_window_seconds": 30.0,
    "memory_bytes": 512 * 1024 * 1024,
}


async def _idle_group(db, store, sandbox_id: str, *, due_in: float | None) -> dict:
    """A running group with a live member, its idle deadline ``due_in`` seconds away."""
    job = await seed(db, store, sandbox_id)
    await _member(db, sandbox_id, job, resident_state="live")
    async with db.acquire() as conn:
        await conn.execute(
            "UPDATE agent_sandboxes "
            "SET idle_deadline = clock_timestamp() + make_interval(secs => $2) WHERE id = $1",
            sandbox_id,
            due_in,
        )
    return job


def _idle(job: dict, sandbox_id: str, remaining: float, **changes: Any) -> dict[str, Any]:
    """The group as an idle beat reports it, ``remaining`` seconds from idling out."""
    return _observed(
        job,
        sandbox_id,
        running=True,
        activity_active=False,
        idle_remaining_seconds=remaining,
        **changes,
    )


async def test_an_idle_beat_that_barely_moves_a_distant_deadline_writes_nothing(
    ledger_db, ledger_store
):
    """A second earlier, fifteen minutes out, is the beat's latency rather than a change."""
    job = await _idle_group(ledger_db, ledger_store, "asbx_steady", due_in=900)
    before = await _versions(ledger_db, "asbx_steady")
    deadline = (await _group(ledger_db, "asbx_steady"))["idle_deadline"]

    assert await ledger_store.sandbox.reconcile_thread_sandbox_observations(
        host=HOST, observations=[_idle(job, "asbx_steady", 899)]
    ) == ["running"]

    assert await _versions(ledger_db, "asbx_steady") == before
    assert (await _group(ledger_db, "asbx_steady"))["idle_deadline"] == deadline


@pytest.mark.parametrize(
    ("due_in", "remaining"),
    [
        # Later, however little: activity re-armed it, and a stored deadline is
        # never earlier than the last one the host reported.
        pytest.param(900, 900.5, id="later"),
        pytest.param(900, 897, id="earlier-by-more-than-the-drift"),
        # Near due, every beat writes the deadline it reports.
        pytest.param(45, 44, id="near-due"),
        pytest.param(None, 900, id="none-stored"),
    ],
)
async def test_an_idle_beat_writes_the_deadline_it_reports_where_that_moves_it(
    ledger_db, ledger_store, due_in, remaining
):
    job = await _idle_group(ledger_db, ledger_store, "asbx_moved", due_in=due_in)
    before = await _versions(ledger_db, "asbx_moved")
    async with ledger_db.acquire() as conn:
        earliest = await conn.fetchval("SELECT clock_timestamp()")

    await ledger_store.sandbox.reconcile_thread_sandbox_observations(
        host=HOST, observations=[_idle(job, "asbx_moved", remaining)]
    )

    async with ledger_db.acquire() as conn:
        latest = await conn.fetchval("SELECT clock_timestamp()")
    deadline = (await _group(ledger_db, "asbx_moved"))["idle_deadline"]
    left = timedelta(seconds=remaining)
    assert earliest + left <= deadline <= latest + left
    assert (await _versions(ledger_db, "asbx_moved"))[0] != before[0]


@pytest.mark.usefixtures("new_table_files")
async def test_an_idle_beat_that_keeps_its_deadline_writes_the_group_in_place(
    ledger_db, ledger_store
):
    """The census and the sample are the beat's writes to the group, both HOT."""
    job = await _idle_group(ledger_db, ledger_store, "asbx_hot", due_in=900)
    before = await _updates(ledger_db)

    await ledger_store.sandbox.reconcile_thread_sandbox_observations(
        host=HOST,
        observations=[_idle(job, "asbx_hot", 899, terminal_count=0, resource_usage=_SAMPLE)],
    )

    after = await _updates(ledger_db)
    assert {
        table: (count - before[table][0], hot - before[table][1])
        for table, (count, hot) in after.items()
    } == {"agent_sandboxes": (2, 2), "agent_admin_sandbox_changes": (1, 0)}
    group = await _group(ledger_db, "asbx_hot")
    assert group["terminal_count"] == 0 and group["resource_snapshot"] is not None


async def test_a_beat_that_reports_its_deadline_passed_gets_the_stop_as_before(
    ledger_db, ledger_store
):
    """Near due, a beat writes the deadline it reports, so the stop comes on that beat."""
    await _enrolled(ledger_store)
    job = await _idle_group(ledger_db, ledger_store, "asbx_due", due_in=1.5)

    answer = await _beat(
        ledger_store,
        [_retained(job, "asbx_due", running=True, activity_active=False, idle_remaining_seconds=0)],
    )

    assert [(stop.thread_id, stop.reason) for stop in answer.retained_sandboxes_stop] == [
        (job["thread_id"], "idle")
    ]


async def test_a_kept_deadline_decides_every_idle_stop_as_the_reported_one_would(ledger_db):
    """Around every edge of the rule, a stop is due when it was."""
    now = datetime(2026, 11, 29, 12, tzinfo=UTC)
    drift, exact = IDLE_DEADLINE_DRIFT_S, IDLE_DEADLINE_EXACT_S
    kept = 0
    async with ledger_db.acquire() as conn:
        for due_in in (-5.0, 0.0, 30.0, exact - 0.1, exact, exact + 0.1, 900.0):
            for moved in (-drift - 0.1, -drift, -drift + 0.1, -1.0, -0.001, 0.0, 0.001, 1.0):
                if due_in + moved < 0:
                    continue  # a host reports no less than nothing left
                reported, left = await conn.fetchrow(
                    "SELECT beat.now + make_interval(secs => $2), "
                    f"{idle_deadline_sql('idle_deadline', '$2')} "
                    "FROM (SELECT $1::timestamptz AS idle_deadline) AS g, "
                    "(SELECT $3::timestamptz AS now) AS beat",
                    now + timedelta(seconds=due_in),
                    due_in + moved,
                    now,
                )
                case = (due_in, moved)
                kept += left != reported
                assert reported <= left <= reported + timedelta(seconds=drift), case
                for after in (0.0, HEARTBEAT_INTERVAL_S, exact - drift):
                    at = now + timedelta(seconds=after)
                    assert (left <= at) == (reported <= at), (*case, after)
                for after in (exact - drift + 0.1, exact + 1):
                    at = now + timedelta(seconds=after)
                    assert reported <= at or not left <= at, (*case, after)
    assert kept


async def test_a_container_observed_running_leaves_the_archive_and_a_stopped_one_does_not(
    ledger_db, ledger_store
):
    job = await _stopped_group(ledger_db, ledger_store, "asbx_archived")
    async with ledger_db.acquire() as conn:
        await conn.execute(
            "UPDATE agent_sandboxes SET archived_at = NOW() WHERE id = 'asbx_archived'"
        )
    before = await _versions(ledger_db, "asbx_archived")

    await ledger_store.sandbox.reconcile_thread_sandbox_observations(
        host=HOST, observations=[_observed(job, "asbx_archived", running=False)]
    )
    assert await _versions(ledger_db, "asbx_archived") == before
    assert (await _group(ledger_db, "asbx_archived"))["archived_at"] is not None

    assert await ledger_store.sandbox.reconcile_thread_sandbox_observations(
        host=HOST, observations=[_observed(job, "asbx_archived", running=True)]
    ) == ["running"]
    group = await _group(ledger_db, "asbx_archived")
    assert group["archived_at"] is None
    assert group["state"] == "running"


async def test_a_group_the_host_did_not_list_is_left_alone(ledger_db, ledger_store):
    """Absence is not deletion, nor a stop: the omitted group is not even read."""
    listed = await _stopped_group(ledger_db, ledger_store, "asbx_listed")
    await seed(ledger_db, ledger_store, "asbx_omitted")
    omitted = await _versions(ledger_db, "asbx_omitted")

    await ledger_store.sandbox.reconcile_thread_sandbox_observations(
        host=HOST, observations=[_observed(listed, "asbx_listed", running=True)]
    )
    assert (
        await ledger_store.sandbox.reconcile_thread_sandbox_observations(host=HOST, observations=[])
        == []
    )

    assert await _versions(ledger_db, "asbx_omitted") == omitted
    group = await _group(ledger_db, "asbx_omitted")
    assert group["state"] == "running" and group["deletion_state"] == "none"


async def test_reported_members_are_written_together_and_only_where_they_change(
    ledger_db, ledger_store
):
    origin = await seed(ledger_db, ledger_store, "asbx_members")
    moved, steady, lost, stranger = [await _create_job(ledger_store) for _ in range(4)]
    await _member(ledger_db, "asbx_members", origin, slot=0, **_hot())
    await _member(ledger_db, "asbx_members", moved, slot=1, **_hot())
    await _member(ledger_db, "asbx_members", steady, slot=2, **_hot(process_generation=3))
    await _member(
        ledger_db,
        "asbx_members",
        lost,
        slot=3,
        **_hot(native_state="lost", resident_state="lost", process_generation=2),
    )
    _, before = await _versions(ledger_db, "asbx_members")

    await ledger_store.sandbox.reconcile_thread_sandbox_observations(
        host=HOST,
        observations=[
            _observed(
                origin,
                "asbx_members",
                running=True,
                members=[
                    _reported(origin["thread_id"], resident_state="live"),
                    # Reported twice: the last report is the one applied.
                    _reported(
                        moved["thread_id"], resident_state="restarting", process_generation=4
                    ),
                    _reported(moved["thread_id"], resident_state="live", process_generation=5),
                    # An older process cannot move a member back.
                    _reported(steady["thread_id"], resident_state="starting", process_generation=2),
                    _reported(lost["thread_id"], resident_state="live", process_generation=9),
                    # Not a member of this group: no row to write.
                    _reported(stranger["thread_id"], resident_state="live", process_generation=9),
                ],
            )
        ],
    )

    rows = {
        job["thread_id"]: await _membership(ledger_db, job["thread_id"])
        for job in (origin, moved, steady, lost)
    }
    assert (
        rows[moved["thread_id"]]["process_generation"],
        rows[moved["thread_id"]]["resident_state"],
    ) == (5, "live")
    assert rows[moved["thread_id"]]["version"] != before[moved["thread_id"]]
    for job, expected in ((origin, (1, "live")), (steady, (3, "live")), (lost, (2, "lost"))):
        row = rows[job["thread_id"]]
        assert (row["process_generation"], row["resident_state"]) == expected
        assert row["version"] == before[job["thread_id"]]
    async with ledger_db.acquire() as conn:
        assert not await conn.fetchval(
            "SELECT EXISTS (SELECT 1 FROM agent_thread_sandbox_memberships WHERE thread_id = $1)",
            stranger["thread_id"],
        )


async def test_a_changed_observation_still_takes_members_before_their_group(
    ledger_db, ledger_store
):
    """Membership, then group: the order every writer of both keeps."""
    job = await _stopped_group(ledger_db, ledger_store, "asbx_locks")
    async with ledger_db.acquire() as conn:
        await conn.execute(
            "UPDATE agent_sandboxes SET stop_requested_at = NOW() WHERE id = 'asbx_locks'"
        )
    async with ledger_db.acquire() as holder:
        transaction = holder.transaction()
        await transaction.start()
        reconciliation: asyncio.Task[Any] | None = None
        try:
            pid = await holder.fetchval("SELECT pg_backend_pid()")
            await holder.execute(
                "SELECT 1 FROM agent_thread_sandbox_memberships WHERE thread_id = $1 FOR UPDATE",
                job["thread_id"],
            )
            reconciliation = asyncio.create_task(
                ledger_store.sandbox.reconcile_thread_sandbox_observations(
                    host=HOST, observations=[_observed(job, "asbx_locks", running=False)]
                )
            )
            await _waiting_on(ledger_db, pid)
            # It waits on the membership without holding the group.
            await holder.execute(
                "SELECT 1 FROM agent_sandboxes WHERE id = 'asbx_locks' FOR UPDATE NOWAIT"
            )
        finally:
            await transaction.rollback()
    assert reconciliation is not None
    assert await asyncio.wait_for(reconciliation, timeout=30) == [None]
    group = await _group(ledger_db, "asbx_locks")
    assert group["state"] == "stopped" and group["idle_deadline"] is None
    assert group["stop_requested_at"] is None


async def test_live_residencies_are_extended_together(ledger_db, ledger_store):
    origin = await seed(ledger_db, ledger_store, "asbx_live")
    sibling, expired, rotated = [await _create_job(ledger_store) for _ in range(3)]
    elsewhere = await seed(ledger_db, ledger_store, "asbx_elsewhere", host="runner-two")
    await _member(ledger_db, "asbx_live", origin, slot=0, **_hot())
    await _member(ledger_db, "asbx_live", sibling, slot=1, **_hot())
    await _member(ledger_db, "asbx_live", expired, slot=2, **_hot(lease_s=-1))
    await _member(ledger_db, "asbx_live", rotated, slot=3, **_hot(residency_generation=2))
    await _member(ledger_db, "asbx_elsewhere", elsewhere, **_hot())
    before = {
        job["thread_id"]: await _membership(ledger_db, job["thread_id"])
        for job in (expired, rotated, elsewhere)
    }

    extended = await ledger_store.residency.heartbeat_residencies(
        residencies=[
            (origin["thread_id"], 1),
            (sibling["thread_id"], 1),
            (expired["thread_id"], 1),
            (rotated["thread_id"], 1),
            (elsewhere["thread_id"], 1),
            (origin["thread_id"], 1),
        ],
        ttl_seconds=1800,
        host=HOST,
    )

    assert extended == {(origin["thread_id"], 1), (sibling["thread_id"], 1)}
    soon = datetime.now(UTC) + timedelta(seconds=1700)
    for job in (origin, sibling):
        assert (await _membership(ledger_db, job["thread_id"]))["residency_lease_expires_at"] > soon
    for thread_id, row in before.items():
        assert (await _membership(ledger_db, thread_id))["version"] == row["version"]


async def test_residency_beats_lock_their_members_in_thread_order(ledger_db, ledger_store):
    origin = await seed(ledger_db, ledger_store, "asbx_order")
    other = await _create_job(ledger_store)
    first, second = sorted((origin, other), key=lambda job: job["thread_id"])
    # The later thread's row is written first, so a scan in table order meets it first.
    await _member(ledger_db, "asbx_order", second, slot=1, **_hot())
    await _member(ledger_db, "asbx_order", first, slot=0, **_hot())
    async with ledger_db.acquire() as holder:
        transaction = holder.transaction()
        await transaction.start()
        beat: asyncio.Task[Any] | None = None
        try:
            pid = await holder.fetchval("SELECT pg_backend_pid()")
            await holder.execute(
                "SELECT 1 FROM agent_thread_sandbox_memberships WHERE thread_id = $1 FOR UPDATE",
                first["thread_id"],
            )
            beat = asyncio.create_task(
                ledger_store.residency.heartbeat_residencies(
                    residencies=[(second["thread_id"], 1), (first["thread_id"], 1)],
                    ttl_seconds=1800,
                    host=HOST,
                )
            )
            await _waiting_on(ledger_db, pid)
            # It waits on the first thread without holding the second.
            await holder.execute(
                "SELECT 1 FROM agent_thread_sandbox_memberships WHERE thread_id = $1 "
                "FOR UPDATE NOWAIT",
                second["thread_id"],
            )
        finally:
            await transaction.rollback()
    assert beat is not None
    assert set(await asyncio.wait_for(beat, timeout=30)) == {
        (first["thread_id"], 1),
        (second["thread_id"], 1),
    }


async def _running_attempt(db, job: dict[str, Any]) -> int:
    async with db.acquire() as conn:
        return await conn.fetchval(
            """
            INSERT INTO agent_attempts (
                job_id, thread_id, attempt_no, lease_owner, lease_generation, lease_expires_at
            ) VALUES ($1, $2, 1, 'worker', 1, NOW() + INTERVAL '1 hour') RETURNING id
            """,
            job["id"],
            job["thread_id"],
        )


async def _fork_under_way(db, store, sandbox_id: str, source: dict[str, Any]) -> str:
    target = await _create_job(store)
    async with db.acquire() as conn:
        return await conn.fetchval(
            """
            INSERT INTO agent_session_forks (
                id, user_id, idempotency_key, sandbox_id, sandbox_generation, container_id,
                runtime_id, source_thread_id, source_job_id, source_native_session_id,
                source_activation_generation, target_thread_id
            ) VALUES ('fork-1', $1, 'key', $2, 1, 'container', 'claude-code', $3, $4, 'native',
                      1, $5) RETURNING id
            """,
            source["user_id"],
            sandbox_id,
            source["thread_id"],
            source["id"],
            target["thread_id"],
        )


async def test_a_beat_closes_an_archived_chat_once_no_turn_or_fork_uses_it(ledger_db, ledger_store):
    """Its agent's process goes, and with it the commands it left in the background."""
    await _enrolled(ledger_store)
    chat = await seed(ledger_db, ledger_store, "asbx_live")
    thread_id = chat["thread_id"]
    await _member(ledger_db, "asbx_live", chat, native_session_id="native", **_hot())
    retained = [_retained(chat, "asbx_live", running=True, terminal_count=0)]
    turn = await _running_attempt(ledger_db, chat)
    fork = await _fork_under_way(ledger_db, ledger_store, "asbx_live", chat)

    async def lost(*, attempt: int | None = None, fork: str | None = None) -> list[str]:
        async with ledger_db.acquire() as conn:
            await conn.execute(
                "UPDATE agent_thread_sandbox_memberships "
                "SET active_attempt_id = $2, fork_operation_id = $3 WHERE thread_id = $1",
                thread_id,
                attempt,
                fork,
            )
        reply = await _beat(ledger_store, retained)
        return [residency.thread_id for residency in reply.residencies_lost]

    async def archive(archived: bool) -> None:
        await ledger_store.conversation_commands.set_sessions_archived(
            thread_ids=[thread_id], user_id=chat["user_id"], archived=archived
        )

    assert await lost() == []
    await archive(True)
    assert await lost(attempt=turn) == []
    assert await lost(fork=fork) == []
    # Restored before a beat, the process goes on.
    await archive(False)
    assert await lost() == []
    await archive(True)
    assert await lost() == [thread_id]

    # Restored after it, the next turn is offered no process: the host may still be closing this
    # one, and names it until it has.
    await archive(False)
    assert await lost() == [thread_id]
    member = await _membership(ledger_db, thread_id)
    assert (member["residency_status"], member["residency_generation"]) == ("none", 2)
    assert member["resident_state"] == "restarting"


async def test_a_settlement_sent_again_after_its_chat_was_archived_is_answered(
    ledger_db, ledger_store
):
    """A beat can end the residency between a settlement whose answer was lost and its retry."""
    job, claim, sandbox = await _reserve_retained_chat(ledger_store)
    thread_id, generation = job["thread_id"], sandbox["residency_generation"]
    fence = {
        "thread_id": thread_id,
        "attempt_id": claim["attempt_id"],
        "lease_generation": claim["lease_generation"],
        "sandbox_generation": sandbox["generation"],
        "activation_generation": sandbox["activation_generation"],
    }
    assert await ledger_store.sandbox.mark_thread_sandbox_running(
        **fence, container_id="container-archived", context_status="new"
    )
    assert await ledger_store.sandbox.admit_thread_sandbox_turn(
        **fence, residency_generation=generation, job_id=job["id"]
    )

    async def settle(residency_generation: int) -> dict[str, Any] | None:
        return await ledger_store.sandbox.settle_thread_sandbox(
            **fence,
            residency_generation=residency_generation,
            job_id=job["id"],
            context_status="new",
            native_session_id="native",
            idle_timeout_seconds=1800,
        )

    first = await settle(generation)
    assert first is not None
    async with ledger_db.acquire() as conn:
        await conn.execute("UPDATE agent_threads SET archived_at = NOW() WHERE id = $1", thread_id)
    assert not await heartbeat_one(
        ledger_store.residency, thread_id=thread_id, generation=generation
    )

    again = await settle(generation)
    assert again is not None
    assert again["residency_generation"] == generation + 1
    assert again["native_session_id"] == first["native_session_id"]
    assert await settle(generation + 2) is None
    # Any later residency is a successor's, and the old settlement stays stale.
    async with ledger_db.acquire() as conn:
        await conn.execute(
            "UPDATE agent_thread_sandbox_memberships SET residency_status = 'hot' "
            "WHERE thread_id = $1",
            thread_id,
        )
    assert await settle(generation) is None


async def test_only_a_residency_still_open_is_offered_for_release(ledger_db, ledger_store):
    origin = await _stopped_group(ledger_db, ledger_store, "asbx_release")
    held, rotated = [await _create_job(ledger_store) for _ in range(2)]
    await _member(ledger_db, "asbx_release", held, slot=1, **_hot(resident_state="stopped"))
    await _member(ledger_db, "asbx_release", rotated, slot=2, **_hot(residency_generation=2))

    assert await ledger_store.residency.open_shared_residencies(
        residencies=[
            ("asbx_release", origin["thread_id"], 1),  # released
            ("asbx_release", held["thread_id"], 1),
            ("asbx_release", rotated["thread_id"], 1),  # a later generation holds it
            ("asbx_elsewhere", held["thread_id"], 1),  # not its group
        ]
    ) == {("asbx_release", held["thread_id"], 1)}
    assert await ledger_store.residency.open_shared_residencies(residencies=[]) == set()


async def test_a_repeated_beat_rewrites_only_the_running_group(ledger_db, ledger_store):
    await _enrolled(ledger_store)
    quiet = await _stopped_group(ledger_db, ledger_store, "asbx_quiet")
    busy = await seed(ledger_db, ledger_store, "asbx_busy")
    await _member(ledger_db, "asbx_busy", busy, **_hot())
    retained = [
        _retained(quiet, "asbx_quiet", running=False, checkpoint=_checkpoint("asbx_quiet")),
        _retained(
            busy,
            "asbx_busy",
            running=True,
            activity_active=False,
            idle_remaining_seconds=600,
            terminal_count=0,
        ),
    ]
    assert (await _beat(ledger_store, retained)).residencies_lost == []
    quiet_before = await _versions(ledger_db, "asbx_quiet")
    busy_before = await _versions(ledger_db, "asbx_busy")
    async with ledger_db.acquire() as conn:
        events = await conn.fetchval("SELECT COUNT(*) FROM agent_sandbox_events")

    reply = await _beat(ledger_store, retained)

    assert reply.residencies_lost == []
    assert await _versions(ledger_db, "asbx_quiet") == quiet_before
    busy_after = await _versions(ledger_db, "asbx_busy")
    # The census and the idle deadline, and the residency's lease.
    assert busy_after[0] != busy_before[0]
    assert busy_after[1][busy["thread_id"]] != busy_before[1][busy["thread_id"]]
    async with ledger_db.acquire() as conn:
        assert await conn.fetchval("SELECT COUNT(*) FROM agent_sandbox_events") == events


@pytest.mark.parametrize(
    ("column", "stored", "error"),
    [
        ("sandbox_archive_settings", '{"enabled": true}', SandboxArchivePolicyError),
        # Nothing keeps the version selection an object, as the schema keeps
        # the global settings and the agent updates.
        ("runtime_versions", "[1]", TypeError),
    ],
)
async def test_a_policy_that_does_not_decode_fails_only_the_answer(
    ledger_db, ledger_store, column: str, stored: str, error: type[Exception]
):
    """The beat reads the policy in its own write, and that read must not fail it."""
    await _enrolled(ledger_store)
    job = await _stopped_group(ledger_db, ledger_store, "asbx_policy")
    async with ledger_db.acquire() as conn:
        await conn.execute(
            "UPDATE agent_sandboxes SET state = 'running', "
            "idle_deadline = NOW() - INTERVAL '1 minute' WHERE id = 'asbx_policy'"
        )
        await conn.execute(f"UPDATE agent_runner_policy SET {column} = $1::jsonb", stored)

    with pytest.raises(error):
        await _beat(ledger_store, [_retained(job, "asbx_policy", running=False)])

    # The idle deadline that passed while the host still listed it running.
    group = await _group(ledger_db, "asbx_policy")
    assert group["state"] == "stopped" and group["idle_deadline"] is None
    assert group["stop_requested_at"] is None


async def test_an_archive_policy_that_does_not_decode_still_lets_the_beat_switch_an_update(
    ledger_db, ledger_store
):
    """The agent update a beat completes switches before the archive policy fails the answer."""
    await _enrolled(ledger_store)
    update = {
        "version": "2.1.300",
        "before": "2026-10-15T00:00:00Z",
        "nonce": "4f1c0d2e9b8a4c6d8e0f1a2b3c4d5e6f",
        "previous_version": None,
        "activated_at": None,
    }
    async with ledger_db.acquire() as conn:
        await conn.execute(
            "UPDATE agent_runner_policy SET sandbox_archive_settings = $1::jsonb, "
            "runtime_upgrades = $2::jsonb",
            json.dumps({"enabled": True}),
            json.dumps({"claude-code": update}),
        )

    with pytest.raises(SandboxArchivePolicyError):
        await _beat(ledger_store, [], runtime_versions_available={"claude-code": ["2.1.300"]})

    async with ledger_db.acquire() as conn:
        policy = await conn.fetchrow(
            "SELECT runtime_versions, runtime_upgrades FROM agent_runner_policy"
        )
    assert json.loads(policy["runtime_versions"]) == {"claude-code": "2.1.300"}
    assert json.loads(policy["runtime_upgrades"])["claude-code"]["activated_at"]


async def _stored_receipts(db) -> list[dict[str, Any]]:
    async with db.acquire() as conn:
        rows = await conn.fetch("SELECT * FROM agent_sandbox_checkpoints ORDER BY id")
    return [dict(row) for row in rows]


async def test_an_answer_holds_only_the_receipts_recorded_from_its_own_host(
    ledger_db, ledger_store, monkeypatch
):
    """A beat's answer names each receipt it carried that is recorded from that host."""
    await _enrolled(ledger_store)
    await ledger_store.host_pool.register_host(
        host="runner-two", credential_hash="runner-two-hash", capabilities=[], slots_total=4
    )
    job = await _stopped_group(ledger_db, ledger_store, "asbx_held")
    recorded: list[str] = []
    record = ledger_store.sandbox.record_sandbox_checkpoint

    async def counted(**kwargs: Any) -> bool:
        recorded.append(kwargs["checkpoint"]["checkpoint_id"])
        return await record(**kwargs)

    monkeypatch.setattr(ledger_store.sandbox, "record_sandbox_checkpoint", counted)
    receipt = _checkpoint("asbx_held", checkpoint_id="4" * 32)
    group = _retained(job, "asbx_held", running=False, checkpoint=receipt)

    assert (await _beat(ledger_store, [group])).checkpoints_held == ["4" * 32]
    assert (await _beat(ledger_store, [group])).checkpoints_held == ["4" * 32]
    assert recorded == ["4" * 32]
    receipts = await _stored_receipts(ledger_db)
    versions = await _versions(ledger_db, "asbx_held")
    assert [(row["id"], row["host"]) for row in receipts] == [("4" * 32, HOST)]

    foreign = await hosts.heartbeat_host(
        HostHeartbeatRequest.model_validate({"retained_sandboxes": [group]}),
        host={"host": "runner-two", "credential_hash": "runner-two-hash"},
        store=ledger_store,
    )
    assert foreign.checkpoints_held == []
    assert await _stored_receipts(ledger_db) == receipts

    left_out = await _beat(ledger_store, [{**group, "checkpoint": None}])
    assert left_out.checkpoints_held == []
    assert await _stored_receipts(ledger_db) == receipts
    assert await _versions(ledger_db, "asbx_held") == versions

    later = _checkpoint("asbx_held", checkpoint_id="5" * 32)
    await _beat(ledger_store, [{**group, "checkpoint": later}])
    assert recorded == ["4" * 32, "5" * 32]
    assert await ledger_store.sandbox.recorded_sandbox_checkpoints(
        checkpoint_ids=["4" * 32, "5" * 32, "6" * 32]
    ) == {"4" * 32: HOST, "5" * 32: HOST}


async def test_a_beat_releases_only_the_residencies_still_open(
    ledger_db, ledger_store, monkeypatch
):
    await _enrolled(ledger_store)
    origin = await _stopped_group(ledger_db, ledger_store, "asbx_release")
    held = await _create_job(ledger_store)
    await _member(ledger_db, "asbx_release", held, slot=1, **_hot(resident_state="stopped"))
    released: list[str] = []
    release = ledger_store.residency.release_shared_residency_if_quiescent

    async def counted(**kwargs: Any) -> bool:
        released.append(kwargs["thread_id"])
        return await release(**kwargs)

    monkeypatch.setattr(ledger_store.residency, "release_shared_residency_if_quiescent", counted)
    retained = [
        _retained(
            origin,
            "asbx_release",
            running=False,
            members=[_reported(origin["thread_id"]), _reported(held["thread_id"])],
        )
    ]

    for _ in range(2):
        assert (await _beat(ledger_store, retained)).residencies_lost == []

    assert released == [held["thread_id"]]
    assert (await _membership(ledger_db, held["thread_id"]))["residency_status"] == "none"


@pytest_asyncio.fixture
async def refused_lease_extension(ledger_db):
    """Make the database refuse every residency lease extension, then stop."""
    async with ledger_db.acquire() as conn:
        await conn.execute(
            """
            CREATE FUNCTION test_refuse_lease_extension() RETURNS trigger AS $$
            BEGIN
                RAISE EXCEPTION 'lease extension refused';
            END;
            $$ LANGUAGE plpgsql
            """
        )
        await conn.execute(
            """
            CREATE TRIGGER test_refuse_lease_extension
            BEFORE UPDATE OF residency_lease_expires_at ON agent_thread_sandbox_memberships
            FOR EACH ROW EXECUTE FUNCTION test_refuse_lease_extension()
            """
        )
    try:
        yield
    finally:
        async with ledger_db.acquire() as conn:
            await conn.execute(
                "DROP TRIGGER IF EXISTS test_refuse_lease_extension "
                "ON agent_thread_sandbox_memberships"
            )
            await conn.execute("DROP FUNCTION IF EXISTS test_refuse_lease_extension()")


async def test_a_database_failure_is_raised_and_never_answered_as_a_lost_residency(
    ledger_db, ledger_store, refused_lease_extension
):
    """The host tears a sandbox down when told its residency is lost."""
    await _enrolled(ledger_store)
    job = await seed(ledger_db, ledger_store, "asbx_live")
    await _member(ledger_db, "asbx_live", job, **_hot())
    before = await _membership(ledger_db, job["thread_id"])

    with pytest.raises(asyncpg.exceptions.RaiseError, match="lease extension refused"):
        await _beat(ledger_store, [_retained(job, "asbx_live", running=True, terminal_count=0)])

    after = await _membership(ledger_db, job["thread_id"])
    assert after["residency_lease_expires_at"] == before["residency_lease_expires_at"]
    assert after["residency_status"] == "hot"


async def test_a_residency_beat_picked_as_a_deadlock_victim_is_tried_again(ledger_db, ledger_store):
    await _enrolled(ledger_store)
    job = await seed(ledger_db, ledger_store, "asbx_live")
    await _member(ledger_db, "asbx_live", job, **_hot())
    before = await _membership(ledger_db, job["thread_id"])
    async with ledger_db.acquire() as conn:
        # A sequence, unlike a row, keeps its count when the victim rolls back.
        await conn.execute("CREATE SEQUENCE test_beat_deadlocks")
        await conn.execute(
            """
            CREATE FUNCTION test_first_beat_deadlocks() RETURNS trigger AS $$
            BEGIN
                IF nextval('test_beat_deadlocks') = 1 THEN
                    RAISE EXCEPTION 'deadlock detected' USING ERRCODE = 'deadlock_detected';
                END IF;
                RETURN NEW;
            END;
            $$ LANGUAGE plpgsql
            """
        )
        await conn.execute(
            """
            CREATE TRIGGER test_first_beat_deadlocks
            BEFORE UPDATE OF residency_lease_expires_at ON agent_thread_sandbox_memberships
            FOR EACH ROW EXECUTE FUNCTION test_first_beat_deadlocks()
            """
        )
    try:
        reply = await _beat(
            ledger_store, [_retained(job, "asbx_live", running=True, terminal_count=0)]
        )
    finally:
        async with ledger_db.acquire() as conn:
            await conn.execute(
                "DROP TRIGGER IF EXISTS test_first_beat_deadlocks "
                "ON agent_thread_sandbox_memberships"
            )
            await conn.execute("DROP FUNCTION IF EXISTS test_first_beat_deadlocks()")
            await conn.execute("DROP SEQUENCE IF EXISTS test_beat_deadlocks")

    assert reply.residencies_lost == []
    after = await _membership(ledger_db, job["thread_id"])
    assert after["residency_lease_expires_at"] > before["residency_lease_expires_at"]


async def test_a_beat_with_no_census_touches_no_group(ledger_db, ledger_store):
    """A beat whose sandbox manager could not be read lists nothing; that deletes nothing."""
    await _enrolled(ledger_store)
    await _stopped_group(ledger_db, ledger_store, "asbx_quiet")
    await seed(ledger_db, ledger_store, "asbx_busy")
    before = {
        sandbox_id: await _versions(ledger_db, sandbox_id)
        for sandbox_id in ("asbx_quiet", "asbx_busy")
    }

    for body in ({}, {"retained_sandboxes": []}):
        await hosts.heartbeat_host(
            HostHeartbeatRequest.model_validate(body),
            host={"host": HOST, "credential_hash": CREDENTIAL},
            store=ledger_store,
        )

    assert {sandbox_id: await _versions(ledger_db, sandbox_id) for sandbox_id in before} == before

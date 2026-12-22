"""What each request to stop a sandbox group checks, in what order, and records.

An administrator, the sweep of deleted chats and the sweep of hosts moving out
ask for the same stop. Each case here runs against all three where they agree,
and against one where only it has the check.
"""

import asyncio
import json

import pytest
from tests.support.admin_sandboxes import member, seed
from tests.support.db import wait_for_lock_wait

pytestmark = [pytest.mark.dbtest, pytest.mark.asyncio]

SANDBOX = "asbx_stop"
KINDS = ["admin", "deleted_sessions", "move_out"]
SWEEPS = ["deleted_sessions", "move_out"]


async def change(db, assignments):
    async with db.acquire() as conn:
        await conn.execute(f"UPDATE agent_sandboxes SET {assignments} WHERE id = $1", SANDBOX)


async def set_eligible(db, kind, eligible):
    """Make the group one that the sweep of this kind stops, or no longer does."""
    async with db.acquire() as conn:
        if kind == "deleted_sessions":
            await conn.execute(
                "UPDATE agent_threads SET deleted_at = CASE WHEN $1 THEN NOW() END", eligible
            )
        elif kind == "move_out" and eligible:
            await conn.execute(
                "INSERT INTO agent_runner_hosts (host, status) VALUES ('runner-one', 'online')"
            )
            await conn.execute(
                "INSERT INTO agent_compute_allocations (id, name, provider_id, mode) "
                "VALUES ('leaving', 'leaving', 'cloudlab', 'provision')"
            )
            await conn.execute(
                "INSERT INTO agent_host_admission_holds "
                "(host, allocation_id, purpose, source_id, scope) "
                "VALUES ('runner-one', 'leaving', 'move_out', 'leaving', 'all_claims')"
            )
        elif kind == "move_out":
            await conn.execute("DELETE FROM agent_host_admission_holds")


async def ready(db, store, kind):
    """A quiet running group with one chat, which a request of this kind stops."""
    job = await seed(db, store, SANDBOX)
    await member(db, SANDBOX, job, 0)
    await change(db, "terminal_count = 0, terminal_count_observed_at = NOW()")
    await set_eligible(db, kind, True)
    return job


async def request(db, store, kind, **overrides):
    async with db.acquire() as conn:
        last_activity_at = await conn.fetchval(
            "SELECT last_activity_at FROM agent_sandboxes WHERE id = $1", SANDBOX
        )
    fence = {
        "sandbox_id": SANDBOX,
        "generation": 1,
        "container_id": f"container-{SANDBOX}",
        "actor_id": "who-asked",
    }
    if kind == "admin":
        fence |= {"last_activity_at": last_activity_at, "admin_ip": "127.0.0.1"}
        return await store.sandbox.request_admin_stop(**(fence | overrides))
    method = getattr(store.sandbox, f"request_{kind}_stop")
    return await method(**(fence | overrides))


async def events(db):
    async with db.acquire() as conn:
        rows = await conn.fetch(
            "SELECT event_type, source, actor_id, from_state, to_state, generation, details "
            "FROM agent_sandbox_events WHERE event_type LIKE '%stop_requested' ORDER BY id"
        )
    return [(*tuple(row)[:-1], json.loads(row["details"])) for row in rows]


async def group(db):
    async with db.acquire() as conn:
        return dict(await conn.fetchrow("SELECT * FROM agent_sandboxes WHERE id = $1", SANDBOX))


@pytest.mark.parametrize(
    ("kind", "event"),
    [
        ("admin", ("admin_stop_requested", "admin", {"container_present": True})),
        ("deleted_sessions", ("deleted_sessions_stop_requested", "system", {})),
        ("move_out", ("move_out_stop_requested", "system", {})),
    ],
)
async def test_a_stop_is_marked_and_recorded_once(ledger_db, ledger_store, kind, event):
    job = await ready(ledger_db, ledger_store, kind)
    assert await request(ledger_db, ledger_store, kind) == "accepted"
    stopping = await group(ledger_db)
    assert stopping["state"] == "stopping"
    assert stopping["stop_requested_at"] is not None and stopping["idle_deadline"] is None

    # Asked again before the host confirmed: accepted, with nothing written.
    assert await request(ledger_db, ledger_store, kind) == "accepted"
    assert await group(ledger_db) == stopping
    event_type, source, details = event
    assert await events(ledger_db) == [
        (event_type, source, "who-asked", "running", "stopping", 1, details)
    ]
    async with ledger_db.acquire() as conn:
        audits = await conn.fetch(
            "SELECT action, actor_id, admin_ip, target_user_id, details FROM agent_admin_audit_log"
        )
    if kind != "admin":
        assert audits == []
        return
    [audit] = audits
    assert tuple(audit)[:-1] == ("agent.sandbox.stop", "who-asked", "127.0.0.1", job["user_id"])
    assert json.loads(audit["details"]) == {
        "sandbox_id": SANDBOX,
        "host": "runner-one",
        "generation": 1,
        "container_id": f"container-{SANDBOX}",
    }


@pytest.mark.parametrize("kind", KINDS)
@pytest.mark.parametrize(
    ("assignments", "overrides", "refusal"),
    [
        (None, {"sandbox_id": "asbx_unknown"}, "not_found"),
        (None, {"generation": 2}, "stale"),
        (None, {"container_id": "replacement"}, "stale"),
        ("container_id = NULL", {}, "stale"),
        ("state = 'stopped'", {}, "not_running"),
        # A stop the runner began itself carries no request.
        ("state = 'stopping'", {}, "not_running"),
        ("active_operation_count = 1", {}, "busy"),
        # The first check that fails names the refusal.
        ("state = 'stopping', stop_requested_at = NOW()", {"generation": 2}, "stale"),
        ("state = 'stopped', active_operation_count = 1", {}, "not_running"),
        ("active_operation_count = 1, terminal_count = 1", {}, "busy"),
    ],
)
async def test_a_refused_stop_changes_nothing(
    ledger_db, ledger_store, kind, assignments, overrides, refusal
):
    await ready(ledger_db, ledger_store, kind)
    if assignments:
        await change(ledger_db, assignments)
    before = await group(ledger_db)
    assert await request(ledger_db, ledger_store, kind, **overrides) == refusal
    assert await group(ledger_db) == before
    assert await events(ledger_db) == []


@pytest.mark.parametrize("kind", KINDS)
async def test_a_running_turn_refuses_the_stop(ledger_db, ledger_store, kind):
    job = await ready(ledger_db, ledger_store, kind)
    async with ledger_db.acquire() as conn:
        await conn.execute("UPDATE agent_jobs SET state = 'running' WHERE id = $1", job["id"])
    assert await request(ledger_db, ledger_store, kind) == "busy"
    assert (await group(ledger_db))["state"] == "running"


@pytest.mark.parametrize("kind", SWEEPS)
async def test_a_sweep_leaves_a_group_it_no_longer_covers(ledger_db, ledger_store, kind):
    """Even one already stopping: that check comes before the repeated request's."""
    await ready(ledger_db, ledger_store, kind)
    await set_eligible(ledger_db, kind, False)
    assert await request(ledger_db, ledger_store, kind) == "stale"
    await change(ledger_db, "state = 'stopping', stop_requested_at = NOW()")
    assert await request(ledger_db, ledger_store, kind) == "stale"


@pytest.mark.parametrize(
    ("kind", "deletion_state", "answer"),
    [
        # Only the sweep of deleted chats leaves alone a group whose deletion failed.
        ("deleted_sessions", "failed", "stale"),
        ("move_out", "failed", "accepted"),
        ("admin", "failed", "accepted"),
        ("deleted_sessions", "pending", "stale"),
        ("move_out", "pending", "stale"),
        ("admin", "pending", "accepted"),
    ],
)
async def test_each_stop_reads_a_deletion_its_own_way(
    ledger_db, ledger_store, kind, deletion_state, answer
):
    await ready(ledger_db, ledger_store, kind)
    await change(ledger_db, f"deletion_state = '{deletion_state}'")
    assert await request(ledger_db, ledger_store, kind) == answer


@pytest.mark.parametrize("kind", SWEEPS)
async def test_only_an_administrators_stop_reads_the_terminal_count(ledger_db, ledger_store, kind):
    """The host refuses a sweep's stop while a terminal is open there."""
    await ready(ledger_db, ledger_store, kind)
    await change(ledger_db, "terminal_count = 1, terminal_count_observed_at = NULL")
    assert await request(ledger_db, ledger_store, kind) == "accepted"


async def test_activity_since_the_review_outranks_a_stop_already_requested(ledger_db, ledger_store):
    await ready(ledger_db, ledger_store, "admin")
    reviewed = (await group(ledger_db))["last_activity_at"]
    await change(
        ledger_db, "state = 'stopping', stop_requested_at = NOW(), last_activity_at = NOW()"
    )
    assert await request(ledger_db, ledger_store, "admin", last_activity_at=reviewed) == "stale"
    assert await request(ledger_db, ledger_store, "admin") == "accepted"


@pytest.mark.parametrize("kind", KINDS)
async def test_a_stop_takes_the_memberships_before_the_group(ledger_db, ledger_store, kind):
    """While it waits for a membership, the group row is still free."""
    await ready(ledger_db, ledger_store, kind)
    async with ledger_db.acquire() as holder:
        async with holder.transaction():
            await holder.execute("SELECT 1 FROM agent_thread_sandbox_memberships FOR UPDATE")
            stop = asyncio.create_task(request(ledger_db, ledger_store, kind))
            await wait_for_lock_wait(ledger_db, "FROM agent_thread_sandbox_memberships")
            await holder.execute("SELECT 1 FROM agent_sandboxes FOR UPDATE NOWAIT")
        assert await stop == "accepted"

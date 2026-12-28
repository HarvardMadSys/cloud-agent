"""Real Postgres checks for running retained groups and current occupancy."""

import json
from datetime import timedelta

import asyncpg
import pytest
from tests.support.admin_sandboxes import archive_request, member, observation, seed
from tests.support.agent_jobs import (
    claim_job as _claim,
    create_job as _create_job,
    reserve_shared_chat as _reserve_shared_chat,
    shared_claim_attestation as _shared_claim_attestation,
)
from tests.support.attempt_ledger import seed_attempt as _seed_attempt
from tests.support.db import due_stop
from tests.support.follow_ups import append_follow_up
from tests.support.usage import END, START
from tests.unit.test_sandbox_resource_protocol import sample

from cloud_agent.domain.cursors import decode_cursor
from cloud_agent.schemas.admin_sandboxes import (
    SANDBOX_TRAJECTORY_MEMBER_LIMIT,
    SandboxCursor,
    SandboxTrajectoryCursor,
    sandbox_cursor_scope,
    sandbox_trajectory_cursor_scope,
)
from cloud_agent.storage.repositories.admin.sandboxes import PostgresAdminSandboxQueries
from cloud_agent.storage.repositories.sandbox import observation_chunks

pytestmark = [pytest.mark.dbtest, pytest.mark.asyncio]


async def listing(db, *, cursor=None, limit=100):
    return await PostgresAdminSandboxQueries(db).list_sandboxes(
        cursor=cursor, limit=limit, state="running"
    )


async def stop_request(db, store, sandbox_id, **overrides):
    """Stop precisely the metadata an administrator has just reviewed."""
    detail = await store.admin_sandboxes.detail(sandbox_id)
    assert detail is not None
    async with db.acquire() as conn:
        await conn.execute(
            "UPDATE agent_sandboxes SET terminal_count = 0, terminal_count_observed_at = NOW() "
            "WHERE id = $1 AND terminal_count IS NULL",
            sandbox_id,
        )
    return await store.sandbox.request_admin_stop(
        **(
            {
                "sandbox_id": sandbox_id,
                "generation": detail.sandbox.generation,
                "container_id": detail.sandbox.container_id,
                "last_activity_at": detail.sandbox.last_activity_at,
                "actor_id": "admin:operator",
                "admin_ip": "127.0.0.1",
            }
            | overrides
        )
    )


async def test_inventory_removal_is_reversible_audited_and_preserves_native_state(
    ledger_db, ledger_store
):
    origin = await seed(ledger_db, ledger_store, "asbx_remove", state="stopped")
    await member(ledger_db, "asbx_remove", origin, 0)
    before = await ledger_store.sandbox.thread_sandbox(thread_id=origin["thread_id"])
    assert before is not None
    assert await archive_request(ledger_store, "asbx_remove") == "accepted"
    assert await archive_request(ledger_store, "asbx_remove") == "accepted"
    hidden = await ledger_store.admin_sandboxes.list_sandboxes(cursor=None, limit=100, state="all")
    assert hidden.sandboxes == [] and hidden.total_count == 0
    visible = await ledger_store.admin_sandboxes.list_sandboxes(
        cursor=None, limit=100, state="all", include_archived=True
    )
    assert visible.total_count == 1 and visible.sandboxes[0].archived_at is not None
    removed = await ledger_store.sandbox.thread_sandbox(thread_id=origin["thread_id"])
    assert removed is not None
    for field in ("container_id", "native_session_id", "state", "generation", "resident_slot_id"):
        assert removed[field] == before[field]
    assert await archive_request(ledger_store, "asbx_remove", archived=False) == "accepted"
    assert await archive_request(ledger_store, "asbx_remove", archived=False) == "accepted"
    restored = await ledger_store.admin_sandboxes.list_sandboxes(
        cursor=None, limit=100, state="stopped"
    )
    assert restored.total_count == 1 and restored.sandboxes[0].archived_at is None
    async with ledger_db.acquire() as conn:
        logs = await conn.fetch("SELECT * FROM agent_admin_audit_log ORDER BY id")
        assert await conn.fetchval("SELECT COUNT(*) FROM agent_jobs WHERE id=$1", origin["id"]) == 1
    assert [row["action"] for row in logs] == ["agent.sandbox.archive", "agent.sandbox.restore"]
    assert all(row["actor_id"] == "admin:operator" for row in logs)
    assert all(row["target_user_id"] == origin["user_id"] for row in logs)
    assert all("stale_host_removal" not in json.loads(row["details"]) for row in logs)


@pytest.mark.parametrize(
    ("state", "host_observation"),
    [
        ("running", "missing"),
        ("running", "offline"),
        ("running", "no_heartbeat"),
        ("stopped", "offline"),
    ],
)
async def test_stale_host_removal_only_changes_audited_inventory_visibility(
    ledger_db, ledger_store, state, host_observation
):
    origin = await seed(ledger_db, ledger_store, "asbx_stale_host", state=state)
    await member(ledger_db, "asbx_stale_host", origin, 0)
    async with ledger_db.acquire() as conn:
        if host_observation != "missing":
            await conn.execute(
                """
                INSERT INTO agent_runner_hosts (host, status, last_heartbeat_at)
                VALUES ('runner-one', 'offline', CASE WHEN $1
                    THEN clock_timestamp() - INTERVAL '2 minutes' END)
                """,
                host_observation == "offline",
            )
        group_before = dict(
            await conn.fetchrow("SELECT * FROM agent_sandboxes WHERE id='asbx_stale_host'")
        )
        members_before = await conn.fetch(
            "SELECT * FROM agent_thread_sandbox_memberships WHERE sandbox_id='asbx_stale_host'"
        )
        job_before = await conn.fetchrow("SELECT * FROM agent_jobs WHERE id=$1", origin["id"])

    assert (
        await archive_request(ledger_store, "asbx_stale_host", allow_stale_host=True) == "accepted"
    )
    hidden = await ledger_store.admin_sandboxes.list_sandboxes(cursor=None, limit=100, state="all")
    assert hidden.sandboxes == [] and hidden.total_count == 0
    included = await ledger_store.admin_sandboxes.list_sandboxes(
        cursor=None, limit=100, state="all", include_archived=True
    )
    assert included.total_count == 1 and included.sandboxes[0].state == state

    async with ledger_db.acquire() as conn:
        group_after = dict(
            await conn.fetchrow("SELECT * FROM agent_sandboxes WHERE id='asbx_stale_host'")
        )
        assert (
            await conn.fetch(
                "SELECT * FROM agent_thread_sandbox_memberships WHERE sandbox_id='asbx_stale_host'"
            )
            == members_before
        )
        assert (
            await conn.fetchrow("SELECT * FROM agent_jobs WHERE id=$1", origin["id"]) == job_before
        )
        audit = await conn.fetchval(
            "SELECT details FROM agent_admin_audit_log WHERE action='agent.sandbox.archive'"
        )
        trajectory = await conn.fetchval(
            "SELECT details FROM agent_sandbox_events "
            "WHERE sandbox_id='asbx_stale_host' AND event_type='admin_inventory_archived'"
        )
    assert group_after.pop("archived_at") is not None
    assert group_before.pop("archived_at") is None
    group_before.pop("updated_at")
    group_after.pop("updated_at")
    assert group_after == group_before
    assert json.loads(audit)["stale_host_removal"] is True
    assert json.loads(trajectory)["stale_host_removal"] is True
    assert await archive_request(ledger_store, "asbx_stale_host", archived=False) == "accepted"


@pytest.mark.parametrize(("heartbeat_age", "result"), [(89, "host_online"), (91, "accepted")])
async def test_stale_host_removal_rechecks_heartbeat_freshness_in_storage(
    ledger_db, ledger_store, heartbeat_age, result
):
    await seed(ledger_db, ledger_store, "asbx_heartbeat")
    # An offline status does not establish staleness: the actual heartbeat is
    # the authority, including observations immediately around the 90s cutoff.
    async with ledger_db.acquire() as conn:
        await conn.execute(
            """
            INSERT INTO agent_runner_hosts (host, status, last_heartbeat_at)
            VALUES ('runner-one', 'offline', clock_timestamp() - make_interval(secs => $1))
            """,
            heartbeat_age,
        )
    assert await archive_request(ledger_store, "asbx_heartbeat", allow_stale_host=True) == result
    detail = await ledger_store.admin_sandboxes.detail("asbx_heartbeat")
    assert detail is not None
    assert (detail.sandbox.archived_at is not None) == (result == "accepted")


async def test_stale_host_removal_refuses_a_host_that_heartbeats_after_review(
    ledger_db, ledger_store
):
    await seed(ledger_db, ledger_store, "asbx_host_returned")
    async with ledger_db.acquire() as conn:
        await conn.execute(
            """
            INSERT INTO agent_runner_hosts (host, status, last_heartbeat_at)
            VALUES ('runner-one', 'offline', clock_timestamp() - INTERVAL '2 minutes')
            """
        )
    reviewed = await ledger_store.admin_sandboxes.detail("asbx_host_returned")
    assert reviewed is not None
    async with ledger_db.acquire() as conn:
        await conn.execute(
            "UPDATE agent_runner_hosts SET last_heartbeat_at=clock_timestamp(), status='online' "
            "WHERE host='runner-one'"
        )
    assert (
        await ledger_store.sandbox.set_admin_archived(
            sandbox_id=reviewed.sandbox.id,
            generation=reviewed.sandbox.generation,
            container_id=reviewed.sandbox.container_id,
            last_activity_at=reviewed.sandbox.last_activity_at,
            archived=True,
            actor_id="admin:operator",
            admin_ip="127.0.0.1",
            allow_stale_host=True,
        )
        == "host_online"
    )
    async with ledger_db.acquire() as conn:
        assert (
            await conn.fetchval(
                "SELECT archived_at FROM agent_sandboxes WHERE id='asbx_host_returned'"
            )
            is None
        )
        assert await conn.fetchval("SELECT COUNT(*) FROM agent_admin_audit_log") == 0


@pytest.mark.parametrize(
    "change",
    [
        "active_operation_count=1",
        "deletion_state='pending'",
    ],
)
async def test_stale_host_removal_keeps_operation_and_deletion_fences(
    ledger_db, ledger_store, change
):
    await seed(ledger_db, ledger_store, "asbx_stale_busy")
    async with ledger_db.acquire() as conn:
        await conn.execute(f"UPDATE agent_sandboxes SET {change} WHERE id='asbx_stale_busy'")
    assert await archive_request(ledger_store, "asbx_stale_busy", allow_stale_host=True) == "busy"
    async with ledger_db.acquire() as conn:
        assert (
            await conn.fetchval(
                "SELECT archived_at FROM agent_sandboxes WHERE id='asbx_stale_busy'"
            )
            is None
        )
        assert await conn.fetchval("SELECT COUNT(*) FROM agent_admin_audit_log") == 0


async def test_stale_host_removal_keeps_claimed_job_and_active_membership_fences(
    ledger_db, ledger_store
):
    origin = await seed(ledger_db, ledger_store, "asbx_stale_claimed")
    await member(ledger_db, "asbx_stale_claimed", origin, 0)
    _, attempt_id = await _seed_attempt(ledger_db, ledger_store, job=origin)
    async with ledger_db.acquire() as conn:
        await conn.execute("UPDATE agent_jobs SET state='running' WHERE id=$1", origin["id"])
    assert (
        await archive_request(ledger_store, "asbx_stale_claimed", allow_stale_host=True) == "busy"
    )
    async with ledger_db.acquire() as conn:
        await conn.execute("UPDATE agent_jobs SET state='queued' WHERE id=$1", origin["id"])
        await conn.execute(
            "UPDATE agent_thread_sandbox_memberships SET active_attempt_id=$1 "
            "WHERE sandbox_id='asbx_stale_claimed'",
            attempt_id,
        )
    assert (
        await archive_request(ledger_store, "asbx_stale_claimed", allow_stale_host=True) == "busy"
    )
    async with ledger_db.acquire() as conn:
        assert await conn.fetchval("SELECT COUNT(*) FROM agent_admin_audit_log") == 0


async def test_removed_inventory_pagination_and_counts_use_same_visibility(ledger_db, ledger_store):
    for sandbox_id in ("asbx_a", "asbx_b", "asbx_c"):
        await seed(ledger_db, ledger_store, sandbox_id, state="stopped")
    assert await archive_request(ledger_store, "asbx_a") == "accepted"
    default = await ledger_store.admin_sandboxes.list_sandboxes(cursor=None, limit=1, state="all")
    assert default.total_count == 2 and default.sandboxes[0].id == "asbx_b"
    included = await ledger_store.admin_sandboxes.list_sandboxes(
        cursor=None, limit=1, state="all", include_archived=True
    )
    assert included.total_count == 3 and included.sandboxes[0].id == "asbx_a"
    cursor = decode_cursor(included.next_cursor, SandboxCursor, sandbox_cursor_scope("all", True))
    continuation = await ledger_store.admin_sandboxes.list_sandboxes(
        cursor=cursor, limit=100, state="all", include_archived=True
    )
    assert [row.id for row in continuation.sandboxes] == ["asbx_b", "asbx_c"]


@pytest.mark.parametrize(
    ("change", "reason"),
    [
        ("state = 'running'", "not_stopped"),
        ("active_operation_count = 1", "busy"),
    ],
)
async def test_inventory_removal_refuses_live_or_busy_groups(
    ledger_db, ledger_store, change, reason
):
    await seed(ledger_db, ledger_store, "asbx_refuse", state="stopped")
    async with ledger_db.acquire() as conn:
        await conn.execute(f"UPDATE agent_sandboxes SET {change} WHERE id='asbx_refuse'")
    assert await archive_request(ledger_store, "asbx_refuse") == reason
    async with ledger_db.acquire() as conn:
        assert await conn.fetchval("SELECT COUNT(*) FROM agent_admin_audit_log") == 0


async def test_inventory_removal_refuses_claimed_work_before_member_reservation(
    ledger_db, ledger_store
):
    origin = await seed(ledger_db, ledger_store, "asbx_claimed", state="stopped")
    await member(ledger_db, "asbx_claimed", origin, 0)
    await _seed_attempt(ledger_db, ledger_store, job=origin)
    async with ledger_db.acquire() as conn:
        await conn.execute("UPDATE agent_jobs SET state='running' WHERE id=$1", origin["id"])
    assert await archive_request(ledger_store, "asbx_claimed") == "busy"


@pytest.mark.parametrize(
    ("archived", "fence"),
    [
        (False, {"generation": 2}),
        (True, {"container_id": None}),
        (False, {"last_activity_at": START}),
    ],
)
async def test_inventory_controls_reject_stale_review(ledger_db, ledger_store, archived, fence):
    await seed(ledger_db, ledger_store, "asbx_stale", state="stopped")
    assert await archive_request(ledger_store, "asbx_stale", archived=archived, **fence) == "stale"
    async with ledger_db.acquire() as conn:
        assert await conn.fetchval("SELECT COUNT(*) FROM agent_admin_audit_log") == 0


@pytest.mark.parametrize(("archived", "allow_stale_host"), [(False, False), (True, True)])
async def test_inventory_visibility_changes_even_when_its_audit_fails(
    ledger_db, ledger_store, archived, allow_stale_host
):
    """Recording never fails the action: visibility changes and the miss is counted."""
    await seed(
        ledger_db, ledger_store, "asbx_audit", state="running" if allow_stale_host else "stopped"
    )
    if not archived:
        assert (
            await archive_request(ledger_store, "asbx_audit", allow_stale_host=allow_stale_host)
            == "accepted"
        )
    action = "agent.sandbox.archive" if archived else "agent.sandbox.restore"
    async with ledger_db.acquire() as conn:
        await conn.execute(
            f"ALTER TABLE agent_admin_audit_log ADD CONSTRAINT reject_archive_test "
            f"CHECK (action <> '{action}')"
        )
    try:
        assert (
            await archive_request(
                ledger_store, "asbx_audit", archived=archived, allow_stale_host=allow_stale_host
            )
            == "accepted"
        )
        detail = await ledger_store.admin_sandboxes.detail("asbx_audit")
        assert detail is not None and (detail.sandbox.archived_at is not None) == archived
        async with ledger_db.acquire() as conn:
            assert (
                await conn.fetchval("SELECT action FROM agent_admin_audit_write_failures") == action
            )
    finally:
        async with ledger_db.acquire() as conn:
            await conn.execute(
                "ALTER TABLE agent_admin_audit_log DROP CONSTRAINT reject_archive_test"
            )


@pytest.mark.parametrize(("state", "allow_stale_host"), [("stopped", False), ("running", True)])
async def test_only_fenced_running_observation_restores_removed_group(
    ledger_db, ledger_store, state, allow_stale_host
):
    origin = await seed(ledger_db, ledger_store, "asbx_resumed", state=state)
    await member(ledger_db, "asbx_resumed", origin, 0)
    assert (
        await archive_request(ledger_store, "asbx_resumed", allow_stale_host=allow_stale_host)
        == "accepted"
    )
    observation = {
        "thread_id": origin["thread_id"],
        "host": "runner-one",
        "sandbox_id": "asbx_resumed",
        "container_id": "container-asbx_resumed",
        "sandbox_generation": 1,
    }
    for changed in ({"host": "other-host"}, {"sandbox_generation": 2}, {"container_id": "other"}):
        assert (
            await ledger_store.sandbox.reconcile_thread_sandbox_observation(
                **(observation | changed), running=True
            )
            is None
        )
    assert await ledger_store.sandbox.reconcile_thread_sandbox_observation(
        **observation, running=False
    ) == ("stopped" if state == "running" else None)
    detail = await ledger_store.admin_sandboxes.detail("asbx_resumed")
    assert detail is not None and detail.sandbox.archived_at is not None
    assert (
        await ledger_store.sandbox.reconcile_thread_sandbox_observation(**observation, running=True)
        == "running"
    )
    detail = await ledger_store.admin_sandboxes.detail("asbx_resumed")
    assert detail is not None and detail.sandbox.archived_at is None
    assert [row.id for row in (await listing(ledger_db)).sandboxes] == ["asbx_resumed"]


async def test_all_states_and_detail_include_safe_current_members(ledger_db, ledger_store):
    origin = await seed(ledger_db, ledger_store, "asbx_stopped", state="stopped")
    await seed(ledger_db, ledger_store, "asbx_lost", state="lost")
    await member(ledger_db, "asbx_stopped", origin, 0)
    page = await ledger_store.admin_sandboxes.list_sandboxes(cursor=None, limit=1, state="all")
    assert page.total_count == 2 and page.next_cursor is not None
    only_stopped = await ledger_store.admin_sandboxes.list_sandboxes(
        cursor=None, limit=100, state="stopped"
    )
    assert [row.id for row in only_stopped.sandboxes] == ["asbx_stopped"]
    detail = await ledger_store.admin_sandboxes.detail("asbx_stopped")
    assert detail is not None and detail.sandbox.state == "stopped"
    assert detail.members[0].thread_id == origin["thread_id"]
    assert "PRIVATE" not in detail.model_dump_json()
    assert await ledger_store.admin_sandboxes.detail("missing") is None


async def test_every_reader_shows_one_group_alike(ledger_db, ledger_store):
    """The list, its live inventory, the detail and the trajectory, on a filled row."""
    origin = await seed(ledger_db, ledger_store, "asbx_alike")
    historical = await _create_job(ledger_store, user_id=origin["user_id"], repo=origin["repo"])
    await member(ledger_db, "asbx_alike", origin, 0)
    await member(ledger_db, "asbx_alike", historical, None)
    await ledger_store.sandbox.reconcile_thread_sandbox_observation(
        **observation(origin, "asbx_alike"), resource_usage=sample(), terminal_count=2
    )
    async with ledger_db.acquire() as conn:
        await conn.execute(
            "INSERT INTO agent_runner_hosts (host, status, last_heartbeat_at) "
            "VALUES ('runner-one', 'online', NOW())"
        )
        await conn.execute(
            "UPDATE agent_threads SET title = 'Shown title', title_source = 'manual' WHERE id = $1",
            origin["thread_id"],
        )
        await conn.execute(
            """
            UPDATE agent_sandboxes
            SET stop_requested_at = NOW(), archived_at = NOW(), disk_limit_mib = 4096,
                active_operation_count = 3, deletion_state = 'failed',
                deletion_request_id = 'request-1', deletion_requested_at = NOW(),
                deletion_archive_key = 'archive.tar', deletion_archive_version_id = 'version-1',
                deletion_sha256 = $1, deletion_size_bytes = 4096, deletion_error = 'refused',
                deletion_retry_exhausted_at = NOW(), deleted_at = NOW()
            """,
            "a" * 64,
        )
        await conn.execute(
            "INSERT INTO agent_sandbox_events (sandbox_id, generation, event_type, source, details) "
            "VALUES ('asbx_alike', 1, 'incident.oom', 'host', '{}')"
        )

    queries = ledger_store.admin_sandboxes
    detail = await queries.detail("asbx_alike")
    trajectory = await queries.trajectory("asbx_alike", cursor=None, limit=10)
    listed = await queries.list_sandboxes(cursor=None, limit=10, state="all", include_archived=True)
    live = await queries.inventory.read(cursor=None, state="all", include_archived=True, limit=10)
    assert detail is not None and trajectory is not None

    def shown(sandbox):
        values = sandbox.model_dump()
        # Aged against each read's own clock.
        assert values["resource_usage"].pop("age_seconds") >= 0
        # Only a sandbox without a container is waited for.
        assert values.pop("awaited") is None
        # Its chat works in a repository, so in no project.
        assert values.pop("project_name") is None
        return values

    expected = shown(detail.sandbox)
    unset = {name for name, value in expected.items() if value is None}
    assert unset == {"last_incident", "last_incident_at"}
    assert expected["title"] == "Shown title" and expected["host_status"] == "online"
    assert expected["member_count"] == 1 and expected["terminal_count"] == 2
    assert shown(trajectory.sandbox) == expected and trajectory.member_history_count == 2
    assert [shown(sandbox) for sandbox in live.sandboxes] == [expected]
    # The list alone names the newest incident.
    [row] = [shown(sandbox) for sandbox in listed.sandboxes]
    assert row.pop("last_incident") == "oom" and row.pop("last_incident_at") is not None
    assert row == {name: value for name, value in expected.items() if name not in unset}


async def test_trajectory_pages_stably_with_member_history_and_retained_tombstones(
    ledger_db, ledger_store
):
    origin = await seed(ledger_db, ledger_store, "asbx_trajectory")
    historical = await _create_job(ledger_store, user_id=origin["user_id"], repo=origin["repo"])
    await member(ledger_db, "asbx_trajectory", origin, 0)
    await member(ledger_db, "asbx_trajectory", historical, None)
    async with ledger_db.acquire() as conn:
        await conn.execute("UPDATE agent_sandboxes SET state='stopping' WHERE id='asbx_trajectory'")
        await conn.execute("UPDATE agent_sandboxes SET state='stopped' WHERE id='asbx_trajectory'")

    first = await ledger_store.admin_sandboxes.trajectory("asbx_trajectory", cursor=None, limit=2)
    assert first is not None and len(first.events) == 2
    assert [event.id for event in first.events] == sorted(
        [event.id for event in first.events], reverse=True
    )
    assert first.next_cursor is not None
    assert first.member_history_count == 2
    assert first.member_history_truncated is False
    assert first.members[0].thread_id == origin["thread_id"]
    assert {item.thread_id for item in first.members} == {
        origin["thread_id"],
        historical["thread_id"],
    }
    assert any(item.resident_slot_id is None for item in first.members)
    cursor = decode_cursor(
        first.next_cursor,
        SandboxTrajectoryCursor,
        sandbox_trajectory_cursor_scope("asbx_trajectory"),
    )
    assert cursor is not None

    # Archive creates newer events, but continuation remains fixed to the
    # snapshot selected by the first page.
    assert await archive_request(ledger_store, "asbx_trajectory") == "accepted"
    second = await ledger_store.admin_sandboxes.trajectory(
        "asbx_trajectory", cursor=cursor, limit=100
    )
    assert second is not None
    assert all(event.id <= cursor.snapshot_id for event in second.events)
    assert not ({event.id for event in first.events} & {event.id for event in second.events})

    archived = await ledger_store.admin_sandboxes.trajectory(
        "asbx_trajectory", cursor=None, limit=100
    )
    assert archived is not None and archived.sandbox.archived_at is not None
    assert any(event.event_type == "admin_inventory_archived" for event in archived.events)
    async with ledger_db.acquire() as conn:
        await conn.execute(
            """
            UPDATE agent_sandboxes
            SET state='lost', deletion_state='deleted', deleted_at=NOW(),
                deletion_archive_key='s3://sandbox-archive-bucket/trajectory.tar',
                deletion_sha256=$1, deletion_size_bytes=4096
            WHERE id='asbx_trajectory'
            """,
            "a" * 64,
        )
    inventory = await ledger_store.admin_sandboxes.list_sandboxes(
        cursor=None, limit=100, state="all"
    )
    assert "asbx_trajectory" not in {sandbox.id for sandbox in inventory.sandboxes}
    tombstone = await ledger_store.admin_sandboxes.trajectory(
        "asbx_trajectory", cursor=None, limit=100
    )
    assert tombstone is not None
    assert tombstone.sandbox.archived_at is not None
    assert tombstone.sandbox.deleted_at is not None
    assert tombstone.sandbox.deletion_state == "deleted"
    assert {item.thread_id for item in tombstone.members} == {
        origin["thread_id"],
        historical["thread_id"],
    }
    assert "deletion_state_changed" in {event.event_type for event in tombstone.events}
    assert "PRIVATE" not in tombstone.model_dump_json()


async def test_trajectory_bounds_member_history_and_keeps_origin_first(ledger_db, ledger_store):
    origin = await seed(ledger_db, ledger_store, "asbx_many_members")
    await member(ledger_db, "asbx_many_members", origin, 0)
    historical_thread_ids = [
        f"athr_historical_{index:03d}" for index in range(SANDBOX_TRAJECTORY_MEMBER_LIMIT)
    ]
    async with ledger_db.acquire() as conn:
        await conn.executemany(
            """
            INSERT INTO agent_threads (id, user_id, repo, title, execution_profile)
            VALUES ($1, $2, $3, $4, $5)
            """,
            [
                (
                    thread_id,
                    origin["user_id"],
                    origin["repo"],
                    f"Historical {index}",
                    origin["execution_profile"],
                )
                for index, thread_id in enumerate(historical_thread_ids)
            ],
        )
        await conn.executemany(
            """
            INSERT INTO agent_thread_sandbox_memberships
                (thread_id, user_id, sandbox_id, created_at, updated_at)
            VALUES ($1, $2, 'asbx_many_members', $3, $3)
            """,
            [(thread_id, origin["user_id"], START) for thread_id in historical_thread_ids],
        )

    trajectory = await ledger_store.admin_sandboxes.trajectory(
        "asbx_many_members", cursor=None, limit=100
    )

    assert trajectory is not None
    assert trajectory.member_history_count == SANDBOX_TRAJECTORY_MEMBER_LIMIT + 1
    assert trajectory.member_history_truncated is True
    assert len(trajectory.members) == SANDBOX_TRAJECTORY_MEMBER_LIMIT
    assert trajectory.members[0].thread_id == origin["thread_id"]


async def test_admin_stop_survives_running_heartbeats_and_clears_on_confirmation(
    ledger_db, ledger_store
):
    origin = await seed(ledger_db, ledger_store, "asbx_stop")
    await member(ledger_db, "asbx_stop", origin, 0)
    assert await stop_request(ledger_db, ledger_store, "asbx_stop") == "accepted"
    assert await stop_request(ledger_db, ledger_store, "asbx_stop") == "accepted"
    assert not await ledger_store.sandbox.thread_workspace_ready(thread_id=origin["thread_id"])
    observed = {
        "thread_id": origin["thread_id"],
        "host": "runner-one",
        "sandbox_id": "asbx_stop",
        "container_id": "container-asbx_stop",
        "sandbox_generation": 1,
    }
    for _ in range(2):
        assert (
            await ledger_store.sandbox.reconcile_thread_sandbox_observation(
                **observed,
                running=True,
                activity_active=False,
                idle_remaining_seconds=1800,
                terminal_count=0,
            )
            == "stopping"
        )
        command = await due_stop(ledger_store.sandbox)(**observed)
        assert command is not None and command["reason"] == "orphaned_attempt"
        assert command["member_activation_generations"] == {origin["thread_id"]: 0}
    detail = await ledger_store.admin_sandboxes.detail("asbx_stop")
    assert detail is not None and detail.sandbox.stop_requested_at is not None
    assert (
        await ledger_store.sandbox.reconcile_thread_sandbox_observation(
            **observed,
            running=False,
            terminal_count=0,
        )
        == "stopped"
    )
    detail = await ledger_store.admin_sandboxes.detail("asbx_stop")
    assert detail is not None and detail.sandbox.stop_requested_at is None
    assert await ledger_store.sandbox.thread_workspace_ready(thread_id=origin["thread_id"])
    async with ledger_db.acquire() as conn:
        logs = await conn.fetch(
            "SELECT * FROM agent_admin_audit_log WHERE action = 'agent.sandbox.stop'"
        )
    assert len(logs) == 1
    assert logs[0]["actor_id"] == "admin:operator"
    assert logs[0]["target_user_id"] == origin["user_id"]


@pytest.mark.parametrize(
    ("change", "reason"),
    [
        ("active_operation_count = 1", "busy"),
        ("terminal_count = 1", "terminals_open"),
        ("terminal_count_observed_at = NOW() - INTERVAL '2 minutes'", "activity_unknown"),
        ("state = 'stopped'", "not_running"),
    ],
)
async def test_stop_refuses_busy_or_unobservable_groups(ledger_db, ledger_store, change, reason):
    await seed(ledger_db, ledger_store, "asbx_refuse")
    async with ledger_db.acquire() as conn:
        await conn.execute(
            "UPDATE agent_sandboxes SET terminal_count=0, terminal_count_observed_at=NOW()"
        )
        await conn.execute(f"UPDATE agent_sandboxes SET {change} WHERE id='asbx_refuse'")
    assert await stop_request(ledger_db, ledger_store, "asbx_refuse") == reason
    async with ledger_db.acquire() as conn:
        assert await conn.fetchval("SELECT COUNT(*) FROM agent_admin_audit_log") == 0


@pytest.mark.parametrize(
    "fence", [{"generation": 2}, {"container_id": "replacement"}, {"last_activity_at": START}]
)
async def test_stop_rejects_stale_review(ledger_db, ledger_store, fence):
    await seed(ledger_db, ledger_store, "asbx_stale")
    assert await stop_request(ledger_db, ledger_store, "asbx_stale", **fence) == "stale"


async def test_a_stop_is_requested_even_when_its_audit_fails(ledger_db, ledger_store):
    """Recording never fails the action: the stop is requested and the miss is counted."""
    await seed(ledger_db, ledger_store, "asbx_audit")
    async with ledger_db.acquire() as conn:
        await conn.execute(
            "ALTER TABLE agent_admin_audit_log ADD CONSTRAINT reject_stop_test "
            "CHECK (action <> 'agent.sandbox.stop')"
        )
    try:
        assert await stop_request(ledger_db, ledger_store, "asbx_audit") == "accepted"
        detail = await ledger_store.admin_sandboxes.detail("asbx_audit")
        assert detail is not None and detail.sandbox.state == "stopping"
        assert detail.sandbox.stop_requested_at is not None
        async with ledger_db.acquire() as conn:
            assert (
                await conn.fetchval("SELECT action FROM agent_admin_audit_write_failures")
                == "agent.sandbox.stop"
            )
    finally:
        async with ledger_db.acquire() as conn:
            await conn.execute("ALTER TABLE agent_admin_audit_log DROP CONSTRAINT reject_stop_test")


@pytest.mark.parametrize("archived", [False, True])
async def test_stop_fences_claims_until_confirmation_then_allows_native_resume(
    ledger_db, ledger_store, archived
):
    job, claim, sandbox = await _reserve_shared_chat(ledger_store)
    fence = {
        "thread_id": job["thread_id"],
        "attempt_id": claim["attempt_id"],
        "lease_generation": claim["lease_generation"],
        "sandbox_generation": sandbox["generation"],
        "activation_generation": sandbox["activation_generation"],
    }
    assert await ledger_store.sandbox.mark_thread_sandbox_running(
        **fence, container_id="container-controlled", context_status="new"
    )
    assert await stop_request(ledger_db, ledger_store, sandbox["sandbox_id"]) == "busy"
    assert await ledger_store.sandbox.admit_thread_sandbox_turn(
        **fence, residency_generation=sandbox["residency_generation"], job_id=job["id"]
    )
    assert await ledger_store.sandbox.settle_thread_sandbox(
        **fence,
        residency_generation=sandbox["residency_generation"],
        job_id=job["id"],
        context_status="live",
        native_session_id="native-control",
        idle_timeout_seconds=1800,
        base_sha=job["base_sha"],
    )
    assert await ledger_store.attempt_commands.transition(
        job_id=job["id"],
        attempt_id=claim["attempt_id"],
        lease_generation=claim["lease_generation"],
        from_states=("running",),
        to_state="succeeded",
    )
    follow_up = await append_follow_up(
        ledger_db,
        parent_job_id=job["id"],
        user_id=job["user_id"],
        prompt="Resume after the administrator stop",
    )
    assert follow_up is not None
    assert await stop_request(ledger_db, ledger_store, sandbox["sandbox_id"]) == "accepted"
    claim_options = {
        "worker_id": "admin-control",
        "lease_ttl_seconds": 60,
        "host": "shared-runner",
        "host_credential_hash": "test-credential-hash",
        "claim_attestation": _shared_claim_attestation(),
    }
    assert await _claim(ledger_store, **claim_options) is None
    assert (
        await ledger_store.sandbox.reconcile_thread_sandbox_observation(
            thread_id=job["thread_id"],
            host="shared-runner",
            sandbox_id=sandbox["sandbox_id"],
            container_id="container-controlled",
            sandbox_generation=sandbox["generation"],
            running=False,
            terminal_count=0,
        )
        == "stopped"
    )
    if archived:
        assert await archive_request(ledger_store, sandbox["sandbox_id"]) == "accepted"
    resumed = await _claim(ledger_store, **claim_options)
    assert resumed is not None and resumed["id"] == follow_up["id"]
    # Claim has committed before reservation: the membership still has no
    # active_attempt_id, but it is already too late to accept a stop.
    async with ledger_db.acquire() as conn:
        await conn.execute(
            "UPDATE agent_sandboxes SET state='running' WHERE id=$1", sandbox["sandbox_id"]
        )
    assert await stop_request(ledger_db, ledger_store, sandbox["sandbox_id"]) == "busy"
    reserve = {
        key: sandbox[key]
        for key in (
            "sandbox_id",
            "container_name",
            "runtime_id",
            "runtime_version",
            "sandbox_image_digest",
            "execution_profile",
            "host",
        )
    }
    reserved = await ledger_store.sandbox.reserve_thread_sandbox(
        **reserve,
        thread_id=job["thread_id"],
        attempt_id=resumed["attempt_id"],
        lease_generation=resumed["lease_generation"],
    )
    assert (
        reserved is not None
        and reserved["activation_generation"] > sandbox["activation_generation"]
    )
    detail = await ledger_store.admin_sandboxes.detail(sandbox["sandbox_id"])
    assert detail is not None and detail.sandbox.archived_at is None
    assert reserved["native_session_id"] == "native-control"


async def test_running_idle_groups_include_all_owners_and_missing_hosts(ledger_db, ledger_store):
    idle = await seed(
        ledger_db, ledger_store, "asbx_idle", host="forgotten-host", user_id="owner-one"
    )
    busy = await seed(ledger_db, ledger_store, "asbx_busy", host="known-host", user_id="owner-two")
    _, attempt = await _seed_attempt(ledger_db, ledger_store, job=busy)
    await member(ledger_db, "asbx_idle", idle, 0)
    await member(ledger_db, "asbx_busy", busy, 0, attempt=attempt)
    async with ledger_db.acquire() as conn:
        await conn.execute(
            "UPDATE agent_jobs SET state = 'succeeded', native_turn_no = turn_no WHERE id = $1",
            idle["id"],
        )
        await conn.execute(
            "UPDATE agent_sandboxes SET container_id = NULL, runtime_version = NULL WHERE id = 'asbx_idle'"
        )
        await conn.execute(
            """INSERT INTO agent_runner_hosts
               (host, first_seen_at, last_seen_at, last_heartbeat_at, status)
               VALUES ('known-host', $1, $2, $2, 'offline')""",
            START,
            END,
        )
    page = await ledger_store.admin_sandboxes.list_sandboxes(
        cursor=None, limit=100, state="running"
    )
    assert page.total_count == 2
    assert {row.user_id for row in page.sandboxes} == {"owner-one", "owner-two"}
    by_id = {row.id: row for row in page.sandboxes}
    assert by_id["asbx_idle"].active_attempt_count == 0
    assert by_id["asbx_idle"].container_id is None
    assert by_id["asbx_idle"].runtime_version is None
    assert by_id["asbx_idle"].host_last_heartbeat_at is None
    assert by_id["asbx_busy"].active_attempt_count == 1
    assert by_id["asbx_busy"].host_last_heartbeat_at == END
    assert by_id["asbx_busy"].created_at == START
    assert by_id["asbx_busy"].last_activity_at == by_id["asbx_busy"].updated_at == END
    assert by_id["asbx_busy"].idle_deadline == END + timedelta(minutes=30)
    assert by_id["asbx_busy"].repo == busy["repo"]
    assert by_id["asbx_busy"].memory_limit == "8g"
    assert by_id["asbx_busy"].cpu_limit == "4"
    assert page.observed_at.tzinfo is not None
    assert "PRIVATE" not in page.model_dump_json()


@pytest.mark.parametrize("container_state", ["running", "stopped"])
async def test_follow_up_reservation_keeps_running_container_visible(
    ledger_db, ledger_store, container_state
):
    """Member startup preserves a live group without claiming a stopped one is running."""
    job, claim, sandbox = await _reserve_shared_chat(ledger_store)
    fence = {
        "thread_id": job["thread_id"],
        "attempt_id": claim["attempt_id"],
        "lease_generation": claim["lease_generation"],
        "sandbox_generation": sandbox["generation"],
        "activation_generation": sandbox["activation_generation"],
    }
    assert await ledger_store.sandbox.mark_thread_sandbox_running(
        **fence, container_id="container-retained-inventory", context_status="new"
    )
    assert await ledger_store.sandbox.admit_thread_sandbox_turn(
        **fence, residency_generation=sandbox["residency_generation"], job_id=job["id"]
    )
    settled = await ledger_store.sandbox.settle_thread_sandbox(
        **fence,
        residency_generation=sandbox["residency_generation"],
        job_id=job["id"],
        context_status="live",
        native_session_id="retained-inventory-session",
        idle_timeout_seconds=1800,
        base_sha=job["base_sha"],
    )
    assert settled is not None and settled["idle_deadline"] is not None
    assert await ledger_store.attempt_commands.transition(
        job_id=job["id"],
        attempt_id=claim["attempt_id"],
        lease_generation=claim["lease_generation"],
        from_states=("running",),
        to_state="succeeded",
    )
    if container_state == "stopped":
        async with ledger_db.acquire() as conn:
            await conn.execute(
                "UPDATE agent_sandboxes SET state = 'stopped', idle_deadline = NULL WHERE id = $1",
                sandbox["sandbox_id"],
            )
    follow_up = await append_follow_up(
        ledger_db,
        parent_job_id=job["id"],
        user_id=job["user_id"],
        prompt="Continue in the retained container",
    )
    assert follow_up is not None and follow_up.get("error") is None
    activated = await _claim(
        ledger_store,
        worker_id="inventory-follow-up",
        lease_ttl_seconds=60,
        host="shared-runner",
        host_credential_hash="test-credential-hash",
        claim_attestation=_shared_claim_attestation(),
    )
    assert activated is not None and activated["id"] == follow_up["id"]
    reserve = {
        "thread_id": job["thread_id"],
        "attempt_id": activated["attempt_id"],
        "lease_generation": activated["lease_generation"],
        "host": sandbox["host"],
        "sandbox_id": sandbox["sandbox_id"],
        "container_name": sandbox["container_name"],
        "runtime_id": sandbox["runtime_id"],
        "runtime_version": sandbox["runtime_version"],
        "sandbox_image_digest": sandbox["sandbox_image_digest"],
        "execution_profile": sandbox["execution_profile"],
    }
    reserved = await ledger_store.sandbox.reserve_thread_sandbox(**reserve)
    assert reserved is not None
    assert reserved["state"] == ("running" if container_state == "running" else "starting")
    assert reserved["container_id"] == "container-retained-inventory"
    assert reserved["idle_deadline"] is None
    assert reserved["active_attempt_id"] == activated["attempt_id"]
    assert reserved["activation_generation"] > sandbox["activation_generation"]
    repeated = await ledger_store.sandbox.reserve_thread_sandbox(**reserve)
    assert repeated is not None
    assert repeated["activation_generation"] == reserved["activation_generation"]
    page = await ledger_store.admin_sandboxes.list_sandboxes(
        cursor=None, limit=100, state="running"
    )
    assert page.total_count == (1 if container_state == "running" else 0)
    if container_state == "running":
        assert [row.id for row in page.sandboxes] == [sandbox["sandbox_id"]]
        assert page.sandboxes[0].active_attempt_count == 1
    else:
        assert page.sandboxes == []


async def test_forks_share_one_row_and_counts_use_current_reserved_slots(ledger_db, ledger_store):
    origin = await seed(ledger_db, ledger_store, "asbx_group")
    fork = await _create_job(ledger_store)
    historical = await _create_job(ledger_store)
    _, origin_attempt = await _seed_attempt(ledger_db, ledger_store, job=origin)
    _, fork_attempt = await _seed_attempt(ledger_db, ledger_store, job=fork)
    await member(ledger_db, "asbx_group", origin, 0, attempt=origin_attempt)
    await member(ledger_db, "asbx_group", fork, 1, attempt=fork_attempt, fork_from=origin)
    await member(ledger_db, "asbx_group", historical, None, fork_from=origin)
    async with ledger_db.acquire() as conn:
        await conn.execute(
            """UPDATE agent_thread_sandbox_memberships
               SET native_state = 'lost', resident_state = 'lost' WHERE thread_id = $1""",
            historical["thread_id"],
        )
    page = await listing(ledger_db)
    assert len(page.sandboxes) == page.total_count == 1
    row = page.sandboxes[0]
    assert row.origin_thread_id == origin["thread_id"]
    assert row.member_count == 2  # Reserved slots count even while a member starts.
    assert row.active_attempt_count == 2
    async with ledger_db.acquire() as conn:
        await conn.execute(
            "UPDATE agent_thread_sandbox_memberships SET active_attempt_id = NULL WHERE thread_id = $1",
            fork["thread_id"],
        )
    row = (await listing(ledger_db)).sandboxes[0]
    assert row.member_count == 2
    assert row.active_attempt_count == 1


async def test_id_pagination_is_complete_without_duplicate_groups(ledger_db, ledger_store):
    for sandbox_id in ["asbx_c", "asbx_a", "asbx_b"]:
        await seed(ledger_db, ledger_store, sandbox_id)
    # Groups in any other state are neither listed nor counted.
    for state in ["provisioning", "starting", "stopping", "stopped", "lost"]:
        await seed(ledger_db, ledger_store, f"asbx_{state}", state=state)
    seen = []
    cursor = None
    while True:
        page = await listing(ledger_db, cursor=cursor, limit=1)
        assert page.total_count == 3
        assert len(page.sandboxes) == 1
        seen.extend(row.id for row in page.sandboxes)
        if page.next_cursor is None:
            break
        cursor = decode_cursor(page.next_cursor, SandboxCursor, sandbox_cursor_scope("running"))
        assert cursor.after_id == seen[-1]
    assert seen == ["asbx_a", "asbx_b", "asbx_c"]
    exhausted = await listing(
        ledger_db, cursor=SandboxCursor(scope=sandbox_cursor_scope("running"), after_id="asbx_z")
    )
    assert exhausted.sandboxes == []
    assert exhausted.total_count == 3
    assert exhausted.next_cursor is None


@pytest.mark.parametrize("source", ["generated", "fallback"])
async def test_titles_require_safe_provenance_and_are_bounded(ledger_db, ledger_store, source):
    job = await seed(ledger_db, ledger_store, "asbx_title")
    title = "Approved title " + "x" * 500 if source in ["generated", "manual"] else "PRIVATE title"
    async with ledger_db.acquire() as conn:
        await conn.execute(
            "UPDATE agent_threads SET title = $2, title_source = $3 WHERE id = $1",
            job["thread_id"],
            title,
            source,
        )
    page = await listing(ledger_db)
    assert page.sandboxes[0].title == (title[:160] if source in ["generated", "manual"] else None)
    assert "PRIVATE" not in page.model_dump_json()


async def stored_resources(db, sandbox_id="asbx_resources"):
    async with db.acquire() as conn:
        row = await conn.fetchrow(
            """SELECT resource_snapshot, resource_sampled_at, resource_received_at,
                      terminal_count, terminal_count_observed_at
               FROM agent_sandboxes WHERE id = $1""",
            sandbox_id,
        )
    result = dict(row)
    if isinstance(result["resource_snapshot"], str):
        result["resource_snapshot"] = json.loads(result["resource_snapshot"])
    return result


@pytest.mark.parametrize("count", [0, 4096])
async def test_direct_terminal_observation_accepts_observed_count_bounds(
    ledger_db, ledger_store, count
):
    await seed(ledger_db, ledger_store, "asbx_resources")
    assert await ledger_store.sandbox.record_terminal_observation(
        sandbox_id="asbx_resources",
        host="runner-one",
        generation=1,
        container_id="container-asbx_resources",
        terminal_count=count,
    )
    row = await stored_resources(ledger_db)
    assert row["terminal_count"] == count
    assert row["terminal_count_observed_at"] is not None
    assert row["resource_snapshot"] is None


@pytest.mark.parametrize("count", [True, -1, 4097, "1"])
async def test_direct_terminal_observation_rejects_invalid_counts_without_writes(
    ledger_db, ledger_store, count
):
    await seed(ledger_db, ledger_store, "asbx_resources")
    previous = await stored_resources(ledger_db)
    with pytest.raises(ValueError, match="Invalid terminal count"):
        await ledger_store.sandbox.record_terminal_observation(
            sandbox_id="asbx_resources",
            host="runner-one",
            generation=1,
            container_id="container-asbx_resources",
            terminal_count=count,
        )
    assert await stored_resources(ledger_db) == previous


@pytest.mark.parametrize(
    ("bad_fence", "state"),
    [
        ({"sandbox_id": "asbx_missing"}, "running"),
        ({"host": "different-host"}, "running"),
        ({"generation": 2}, "running"),
        ({"container_id": "different-container"}, "running"),
        ({}, "stopped"),
    ],
)
async def test_direct_terminal_observation_requires_exact_running_container(
    ledger_db, ledger_store, bad_fence, state
):
    job = await seed(ledger_db, ledger_store, "asbx_resources")
    await ledger_store.sandbox.reconcile_thread_sandbox_observation(
        **observation(job), terminal_count=2
    )
    async with ledger_db.acquire() as conn:
        await conn.execute(
            "UPDATE agent_sandboxes SET state = $1 WHERE id = 'asbx_resources'", state
        )
    previous = await stored_resources(ledger_db)
    assert not await ledger_store.sandbox.record_terminal_observation(
        **(
            {
                "sandbox_id": "asbx_resources",
                "host": "runner-one",
                "generation": 1,
                "container_id": "container-asbx_resources",
                "terminal_count": 0,
            }
            | bad_fence
        )
    )
    assert await stored_resources(ledger_db) == previous


async def test_container_resources_include_source_age_and_current_group_stats(
    ledger_db, ledger_store
):
    job = await seed(ledger_db, ledger_store, "asbx_resources")
    await member(ledger_db, "asbx_resources", job, 0)
    measured = sample(sample_age_ms=12345.0)
    async with ledger_db.acquire() as conn:
        await conn.execute(
            """UPDATE agent_sandboxes
               SET resident_slot_capacity = 16, active_operation_count = 2
               WHERE id = 'asbx_resources'"""
        )
    assert (
        await ledger_store.sandbox.reconcile_thread_sandbox_observation(
            **observation(job), resource_usage=measured, terminal_count=3
        )
        == "running"
    )
    raw = await stored_resources(ledger_db)
    assert raw["resource_snapshot"] == measured
    assert raw["resource_received_at"] - raw["resource_sampled_at"] == timedelta(milliseconds=12345)
    page = await listing(ledger_db)
    row = page.sandboxes[0]
    usage = row.resource_usage
    assert usage is not None
    assert usage.sample_id == measured["sample_id"]
    assert usage.source == "docker-stats"
    assert usage.scope == "container"
    assert usage.sampled_at == raw["resource_sampled_at"]
    assert usage.received_at == raw["resource_received_at"]
    assert usage.age_seconds == pytest.approx(
        (page.observed_at - raw["resource_sampled_at"]).total_seconds()
    )
    assert usage.stale is False
    assert usage.cpu_cores == 1.25
    assert usage.cpu_window_seconds == 2.0
    assert usage.memory_bytes == 512 * 1024**2
    assert usage.memory_limit_bytes == 4 * 1024**3
    assert usage.pids == 12
    assert usage.io_read_bytes_per_second == 10.0
    assert usage.net_tx_bytes == 4000
    assert row.member_count == 1
    assert row.resident_slot_capacity == 16
    assert row.active_operation_count == 2
    assert row.terminal_count == 3
    assert row.terminal_count_observed_at == raw["terminal_count_observed_at"]
    assert "sample_age_ms" not in usage.model_dump()
    assert "resource_snapshot" not in page.model_dump_json()
    assert "PRIVATE" not in page.model_dump_json()


async def test_duplicate_and_older_samples_cannot_freshen_or_replace_resources(
    ledger_db, ledger_store
):
    job = await seed(ledger_db, ledger_store, "asbx_resources")
    measured = sample(sample_age_ms=10000.0)
    await ledger_store.sandbox.reconcile_thread_sandbox_observation(
        **observation(job), resource_usage=measured
    )
    first = await stored_resources(ledger_db)
    await ledger_store.sandbox.reconcile_thread_sandbox_observation(
        **observation(job), resource_usage=sample(sample_age_ms=0.0, memory_bytes=1)
    )
    assert await stored_resources(ledger_db) == first
    await ledger_store.sandbox.reconcile_thread_sandbox_observation(
        **observation(job),
        resource_usage=sample(sample_id="older-sample", sample_age_ms=100000.0, memory_bytes=2),
    )
    assert await stored_resources(ledger_db) == first
    newer = sample(sample_id="newer-sample", sample_age_ms=0.0, memory_bytes=3)
    await ledger_store.sandbox.reconcile_thread_sandbox_observation(
        **observation(job), resource_usage=newer
    )
    replaced = await stored_resources(ledger_db)
    assert replaced["resource_snapshot"] == newer
    assert replaced["resource_sampled_at"] > first["resource_sampled_at"]
    assert replaced["resource_received_at"] > first["resource_received_at"]


@pytest.mark.parametrize(
    "bad_fence",
    [
        {"host": "different-host"},
        {"thread_id": "athr_wrong-origin"},
        {"sandbox_id": "asbx_missing"},
        {"sandbox_generation": 2},
        {"container_id": "different-container"},
    ],
)
async def test_resource_writes_obey_every_sandbox_identity_fence(
    ledger_db, ledger_store, bad_fence
):
    job = await seed(ledger_db, ledger_store, "asbx_resources")
    await ledger_store.sandbox.reconcile_thread_sandbox_observation(
        **observation(job), resource_usage=sample(), terminal_count=1
    )
    previous = await stored_resources(ledger_db)
    assert (
        await ledger_store.sandbox.reconcile_thread_sandbox_observation(
            **observation(job, **bad_fence),
            resource_usage=sample(sample_id="forged-sample", memory_bytes=999),
            terminal_count=99,
        )
        is None
    )
    assert await stored_resources(ledger_db) == previous


@pytest.mark.parametrize("invalid", [None, sample(memory_bytes=-1)])
async def test_missing_or_bad_resource_samples_preserve_age_and_clear_unknown_terminal_count(
    ledger_db, ledger_store, invalid
):
    job = await seed(ledger_db, ledger_store, "asbx_resources")
    await ledger_store.sandbox.reconcile_thread_sandbox_observation(
        **observation(job), resource_usage=sample(sample_age_ms=120000.0), terminal_count=2
    )
    previous = await stored_resources(ledger_db)
    assert (
        await ledger_store.sandbox.reconcile_thread_sandbox_observation(
            **observation(job), resource_usage=invalid
        )
        == "running"
    )
    current = await stored_resources(ledger_db)
    for field in ("resource_snapshot", "resource_sampled_at", "resource_received_at"):
        assert current[field] == previous[field]
    assert current["terminal_count"] is None
    assert current["terminal_count_observed_at"] is None
    row = (await listing(ledger_db)).sandboxes[0]
    assert row.resource_usage is not None
    assert row.resource_usage.stale is True
    assert row.resource_usage.age_seconds >= 120
    assert row.terminal_count is None


async def test_stopped_observation_clears_previous_container_measurements(ledger_db, ledger_store):
    job = await seed(ledger_db, ledger_store, "asbx_resources")
    await ledger_store.sandbox.reconcile_thread_sandbox_observation(
        **observation(job), resource_usage=sample(), terminal_count=2
    )
    assert (
        await ledger_store.sandbox.reconcile_thread_sandbox_observation(
            **observation(job, running=False),
            resource_usage=sample(sample_id="late-stopped-sample"),
            terminal_count=2,
        )
        == "stopped"
    )
    row = await stored_resources(ledger_db)
    assert row["resource_snapshot"] is None
    assert row["resource_sampled_at"] is None
    assert row["resource_received_at"] is None
    assert row["terminal_count"] is None
    assert row["terminal_count_observed_at"] is None
    assert (await listing(ledger_db)).sandboxes == []
    await ledger_store.sandbox.reconcile_thread_sandbox_observation(**observation(job))
    assert (await listing(ledger_db)).sandboxes[0].resource_usage is None


@pytest.mark.parametrize(
    "corrupt",
    [
        {"credential": "PRIVATE token"},
        sample(pids=-1),
    ],
)
async def test_corrupt_persisted_resources_do_not_break_or_leak_through_inventory(
    ledger_db, ledger_store, corrupt
):
    await seed(ledger_db, ledger_store, "asbx_resources")
    await seed(ledger_db, ledger_store, "asbx_other")
    async with ledger_db.acquire() as conn:
        await conn.execute(
            """UPDATE agent_sandboxes SET resource_snapshot = $1::jsonb,
                      resource_sampled_at = NOW(), resource_received_at = NOW()
               WHERE id = 'asbx_resources'""",
            json.dumps(corrupt),
        )
    page = await listing(ledger_db)
    assert page.total_count == 2
    assert len(page.sandboxes) == 2
    assert all(row.resource_usage is None for row in page.sandboxes)
    assert "PRIVATE" not in page.model_dump_json()


async def test_database_rejects_non_object_resource_snapshots(ledger_db, ledger_store):
    await seed(ledger_db, ledger_store, "asbx_resources")
    async with ledger_db.acquire() as conn:
        with pytest.raises(asyncpg.CheckViolationError):
            await conn.execute(
                "UPDATE agent_sandboxes SET resource_snapshot = $1::jsonb WHERE id = $2",
                json.dumps("PRIVATE malformed snapshot"),
                "asbx_resources",
            )
    assert (await listing(ledger_db)).sandboxes[0].resource_usage is None


async def test_valid_measurement_repairs_corrupt_snapshot_without_sample_identity(
    ledger_db, ledger_store
):
    job = await seed(ledger_db, ledger_store, "asbx_resources")
    async with ledger_db.acquire() as conn:
        await conn.execute(
            """UPDATE agent_sandboxes SET resource_snapshot = $1::jsonb,
                      resource_sampled_at = NOW() - INTERVAL '1 minute',
                      resource_received_at = NOW() - INTERVAL '1 minute'
               WHERE id = 'asbx_resources'""",
            json.dumps({"credential": "PRIVATE token"}),
        )
    assert (await listing(ledger_db)).sandboxes[0].resource_usage is None
    await ledger_store.sandbox.reconcile_thread_sandbox_observation(
        **observation(job), resource_usage=sample(sample_age_ms=0.0)
    )
    row = (await listing(ledger_db)).sandboxes[0]
    assert row.resource_usage is not None
    assert row.resource_usage.sample_id == "resource-sample-1"
    assert (await stored_resources(ledger_db))["resource_snapshot"] == sample(sample_age_ms=0.0)
    assert "PRIVATE" not in row.model_dump_json()


@pytest.mark.parametrize("statement", ["RECORD_TERMINAL_COUNTS_SQL", "CLEAR_RESOURCE_SAMPLE_SQL"])
async def test_observation_database_failures_do_not_roll_back_container_lifecycle(
    ledger_db, ledger_store, monkeypatch, statement
):
    job = await seed(ledger_db, ledger_store, "asbx_resources")
    await ledger_store.sandbox.reconcile_thread_sandbox_observation(
        **observation(job), resource_usage=sample(), terminal_count=1
    )
    # Not a refused row: the statement itself fails.
    monkeypatch.setattr(observation_chunks, statement, "SELECT 1 FROM agent_no_such_table")
    assert (
        await ledger_store.sandbox.reconcile_thread_sandbox_observation(
            **observation(job, running=False)
        )
        == "stopped"
    )
    async with ledger_db.acquire() as conn:
        assert (
            await conn.fetchval("SELECT state FROM agent_sandboxes WHERE id = 'asbx_resources'")
            == "stopped"
        )


@pytest.mark.parametrize(
    ("previous_count", "observed_count", "stop_result"),
    [(None, 0, "accepted"), (0, 1, "terminals_open")],
)
async def test_resource_sql_failure_preserves_fresh_terminal_stop_safety(
    ledger_db, ledger_store, previous_count, observed_count, stop_result
):
    job = await seed(ledger_db, ledger_store, "asbx_resources")
    await ledger_store.sandbox.reconcile_thread_sandbox_observation(
        **observation(job), resource_usage=sample(), terminal_count=previous_count
    )
    previous = await stored_resources(ledger_db)
    detail = await ledger_store.admin_sandboxes.detail("asbx_resources")
    assert detail is not None
    request = {
        "sandbox_id": detail.sandbox.id,
        "generation": detail.sandbox.generation,
        "container_id": detail.sandbox.container_id,
        "last_activity_at": detail.sandbox.last_activity_at,
        "actor_id": "admin:operator",
        "admin_ip": "127.0.0.1",
    }
    if previous_count is None:
        assert await ledger_store.sandbox.request_admin_stop(**request) == "activity_unknown"
    async with ledger_db.acquire() as conn:
        await conn.execute(
            "ALTER TABLE agent_sandboxes ADD CONSTRAINT test_reject_resource_sample "
            "CHECK (resource_snapshot->>'sample_id' IS DISTINCT FROM 'unavailable-sample')"
        )
    try:
        assert (
            await ledger_store.sandbox.reconcile_thread_sandbox_observation(
                **observation(job),
                resource_usage=sample(sample_id="unavailable-sample", sample_age_ms=0.0),
                terminal_count=observed_count,
            )
            == "running"
        )
        current = await stored_resources(ledger_db)
        for field in ("resource_snapshot", "resource_sampled_at", "resource_received_at"):
            assert current[field] == previous[field]
        assert current["terminal_count"] == observed_count
        assert current["terminal_count_observed_at"] is not None
        if previous["terminal_count_observed_at"] is not None:
            assert current["terminal_count_observed_at"] > previous["terminal_count_observed_at"]
        assert await ledger_store.sandbox.request_admin_stop(**request) == stop_result
    finally:
        async with ledger_db.acquire() as conn:
            await conn.execute(
                "ALTER TABLE agent_sandboxes DROP CONSTRAINT test_reject_resource_sample"
            )


async def test_nullable_resource_measurements_remain_unknown_in_admin_inventory(
    ledger_db, ledger_store
):
    job = await seed(ledger_db, ledger_store, "asbx_resources")
    await ledger_store.sandbox.reconcile_thread_sandbox_observation(
        **observation(job),
        resource_usage=sample(
            cpu_cores=None, memory_limit_bytes=None, net_rx_bytes_per_second=None
        ),
        terminal_count=0,
    )
    row = (await listing(ledger_db)).sandboxes[0]
    assert row.terminal_count == 0
    assert row.resource_usage is not None
    assert row.resource_usage.cpu_cores is None
    assert row.resource_usage.memory_limit_bytes is None
    assert row.resource_usage.net_rx_bytes_per_second is None


async def test_every_projection_names_the_host_as_the_servers_page_does(ledger_db, ledger_store):
    named = await seed(ledger_db, ledger_store, "asbx_named", host="gpu-box-kata")
    await seed(ledger_db, ledger_store, "asbx_unlabelled", host="bare-runner")
    await seed(ledger_db, ledger_store, "asbx_unregistered", host="forgotten-host")
    await member(ledger_db, "asbx_named", named, 0)
    async with ledger_db.acquire() as conn:
        await conn.execute(
            """INSERT INTO agent_runner_hosts (host, labels, first_seen_at, last_seen_at)
               VALUES ('gpu-box-kata', '{"physical_host": "  gpu-box  "}'::jsonb, NOW(), NOW()),
                      ('bare-runner', '{}'::jsonb, NOW(), NOW())"""
        )
    queries = ledger_store.admin_sandboxes
    expected = {
        "asbx_named": ("gpu-box-kata", "gpu-box"),
        "asbx_unlabelled": ("bare-runner", "bare-runner"),
        "asbx_unregistered": ("forgotten-host", "forgotten-host"),
    }
    running = await queries.list_sandboxes(cursor=None, limit=100, state="running")
    every = await queries.list_sandboxes(cursor=None, limit=100, state="all")
    inventory = await queries.inventory.read(
        cursor=None, state="running", include_archived=False, limit=100
    )
    for page in (running.sandboxes, every.sandboxes, inventory.sandboxes):
        assert {row.id: (row.host, row.physical_host) for row in page} == expected
    detail = await queries.detail("asbx_named")
    trajectory = await queries.trajectory("asbx_named", cursor=None, limit=10)
    assert detail is not None and trajectory is not None
    for sandbox in (detail.sandbox, trajectory.sandbox):
        assert (sandbox.host, sandbox.physical_host) == expected["asbx_named"]

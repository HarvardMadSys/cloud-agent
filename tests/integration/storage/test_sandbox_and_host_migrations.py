"""Tests of the revisions that change sandbox groups, residency and hosts.

Each section holds the tests written for one revision, or for two or three that
change the same thing, under a heading that names them. The sections are in
revision order.
"""

from __future__ import annotations

import json
from typing import TYPE_CHECKING, Any
from uuid import uuid4

import asyncpg
import pytest
from alembic.config import Config
from alembic.script import ScriptDirectory
from tests.support.agent_jobs import (
    reserve_retained_chat as _reserve_retained_chat,
    reserve_shared_chat as _reserve_shared_chat,
)
from tests.support.db import db_config, reset_agent_tables
from tests.support.host_pool import enrol as _enrol, resident_chat as _resident_chat
from tests.support.migrations import REPO, apply_migrations, downgrade_to

from cloud_agent.domain.host_pool import hash_secret
from cloud_agent.storage.assembly import Storage

if TYPE_CHECKING:
    from cloud_agent.storage.repositories.host_pool import PostgresHostPoolRepository

pytestmark = [pytest.mark.dbtest, pytest.mark.asyncio]

# Each test keeps the fixtures it was written against. The storage conftest
# says what each one sets up.


# ── Shared by more than one revision's tests ──────────────────────────


async def _columns(conn, table: str) -> set[str]:
    rows = await conn.fetch(
        "SELECT column_name FROM information_schema.columns WHERE table_name = $1", table
    )
    return {row["column_name"] for row in rows}


# ── 0026_fork_helper_version ──────────────────────────────────────────
# Retained groups record historical Fork support across the image-label change.

_FORK_HELPER_BEFORE = "0025_github_user_tokens"
_FORK_HELPER_THIS = "0026_fork_helper_version"


async def _groups(conn) -> list[dict]:
    return [dict(row) for row in await conn.fetch("SELECT * FROM agent_sandboxes ORDER BY id")]


async def test_an_existing_group_records_its_at_anchor_helper_and_nothing_else_changes(
    upgrade_store,
):
    """Both sides of #351 required the same historical-Fork implementation."""
    await _reserve_shared_chat(upgrade_store)
    config = db_config()
    downgrade_to(config, _FORK_HELPER_BEFORE)
    conn = await asyncpg.connect(**config)
    try:
        before = await _groups(conn)
    finally:
        await conn.close()
    assert before

    apply_migrations(config, _FORK_HELPER_THIS)
    conn = await asyncpg.connect(**config)
    try:
        assert await _groups(conn) == [{**row, "fork_helper_version": "2"} for row in before]
        # An image without the label is recorded as null, never as "".
        with pytest.raises(asyncpg.CheckViolationError):
            await conn.execute("UPDATE agent_sandboxes SET fork_helper_version = ''")
    finally:
        await conn.close()

    downgrade_to(config, _FORK_HELPER_BEFORE)
    conn = await asyncpg.connect(**config)
    try:
        assert await _groups(conn) == before
    finally:
        await conn.close()
    apply_migrations(config)


async def test_a_group_copied_from_an_old_chain_database_stays_unrecorded(upgrade_store):
    """Converted groups may predate historical Fork; other groups can be backfilled."""
    _job, _claim, archived = await _reserve_shared_chat(upgrade_store)
    _other_job, _other_claim, current = await _reserve_retained_chat(upgrade_store)
    config = db_config()
    downgrade_to(config, _FORK_HELPER_BEFORE)
    conn = await asyncpg.connect(**config)
    try:
        # What a conversion of an old-chain database left behind: the old
        # schema renamed, holding the rows it copied into the new one.
        await conn.execute("CREATE SCHEMA legacy_archive")
        await conn.execute("CREATE TABLE legacy_archive.agent_sandboxes (id TEXT PRIMARY KEY)")
        await conn.execute(
            "INSERT INTO legacy_archive.agent_sandboxes (id) VALUES ($1)",
            archived["sandbox_id"],
        )
    finally:
        await conn.close()
    try:
        apply_migrations(config, _FORK_HELPER_THIS)
        conn = await asyncpg.connect(**config)
        try:
            assert (
                await conn.fetchval(
                    "SELECT fork_helper_version FROM agent_sandboxes WHERE id = $1",
                    archived["sandbox_id"],
                )
                is None
            )
            assert (
                await conn.fetchval(
                    "SELECT fork_helper_version FROM agent_sandboxes WHERE id = $1",
                    current["sandbox_id"],
                )
                == "2"
            )
        finally:
            await conn.close()
    finally:
        conn = await asyncpg.connect(**config)
        try:
            await conn.execute("DROP SCHEMA IF EXISTS legacy_archive CASCADE")
        finally:
            await conn.close()
    apply_migrations(config)


# ── 0028_host_settings ────────────────────────────────────────────────
# Existing hosts and policy gain empty admin settings, and lose them cleanly on downgrade.

_HOST_SETTINGS_BEFORE = "0027_compute_resources"
_HOST_SETTINGS_THIS = "0028_host_settings"


async def test_existing_rows_start_with_no_admin_values_and_no_report(upgrade_store):
    """Every host keeps reading its .env until an admin sets something."""
    await upgrade_store.host_pool.register_host(host="runner-a", credential_hash=hash_secret("a"))
    config = db_config()
    downgrade_to(config, _HOST_SETTINGS_BEFORE)
    conn = await asyncpg.connect(**config)
    try:
        assert "settings_desired" not in await _columns(conn, "agent_runner_hosts")
        assert "host_settings" not in await _columns(conn, "agent_runner_policy")
    finally:
        await conn.close()

    apply_migrations(config, _HOST_SETTINGS_THIS)
    conn = await asyncpg.connect(**config)
    try:
        row = await conn.fetchrow(
            "SELECT settings_desired::text AS desired, settings_applied, settings_local "
            "FROM agent_runner_hosts WHERE host = 'runner-a'"
        )
        assert (row["desired"], row["settings_applied"], row["settings_local"]) == (
            "{}",
            None,
            None,
        )
        assert await conn.fetchval("SELECT host_settings::text FROM agent_runner_policy") == "{}"
    finally:
        await conn.close()

    downgrade_to(config, _HOST_SETTINGS_BEFORE)
    conn = await asyncpg.connect(**config)
    try:
        host_columns = await _columns(conn, "agent_runner_hosts")
        assert not {"settings_desired", "settings_applied", "settings_local"} & host_columns
        assert "host_settings" not in await _columns(conn, "agent_runner_policy")
        host = await conn.fetchval("SELECT host FROM agent_runner_hosts WHERE host = 'runner-a'")
        assert host == "runner-a"
    finally:
        await conn.close()
    apply_migrations(config)


# ── 0033_compute_node_rotation ────────────────────────────────────────
# The rotation schema arrives empty and leaves without touching compute inventory.

_COMPUTE_NODE_ROTATION_BEFORE = "0032_push_usage_and_workers"
_COMPUTE_NODE_ROTATION_THIS = "0033_compute_node_rotation"


async def _tables(conn) -> set[str]:
    rows = await conn.fetch("SELECT table_name FROM information_schema.tables")
    return {row["table_name"] for row in rows}


async def _allocation_columns(conn) -> set[str]:
    rows = await conn.fetch(
        "SELECT column_name FROM information_schema.columns "
        "WHERE table_name = 'agent_compute_allocations'"
    )
    return {row["column_name"] for row in rows}


async def _hold_check(conn) -> str:
    return await conn.fetchval(
        "SELECT pg_get_constraintdef(oid) FROM pg_constraint "
        "WHERE conname = 'agent_host_admission_holds_purpose_check'"
    )


async def test_rotation_schema_round_trips(upgrade_store):
    config = db_config()
    downgrade_to(config, _COMPUTE_NODE_ROTATION_BEFORE)
    conn = await asyncpg.connect(**config)
    try:
        assert "agent_compute_node_registrations" not in await _tables(conn)
        assert "slot_host" not in await _allocation_columns(conn)
        assert "rotation" not in await _hold_check(conn)
    finally:
        await conn.close()

    apply_migrations(config, _COMPUTE_NODE_ROTATION_THIS)
    conn = await asyncpg.connect(**config)
    try:
        assert await conn.fetchval("SELECT count(*) FROM agent_compute_node_registrations") == 0
        assert {"slot_host", "slot_namespace", "predecessor_id"} <= await _allocation_columns(conn)
        assert "rotation" in await _hold_check(conn)
    finally:
        await conn.close()

    downgrade_to(config, _COMPUTE_NODE_ROTATION_BEFORE)
    conn = await asyncpg.connect(**config)
    try:
        tables = await _tables(conn)
        assert "agent_compute_node_registrations" not in tables
        assert "agent_compute_allocations" in tables
        assert not {"slot_host", "slot_namespace", "predecessor_id"} & await _allocation_columns(
            conn
        )
        assert "rotation" not in await _hold_check(conn)
    finally:
        await conn.close()
    apply_migrations(config)


# ── 0042_sandbox_archive_settings ─────────────────────────────────────
# Existing deployments gain a disabled archive policy and no false host report.

_SANDBOX_ARCHIVE_SETTINGS_BEFORE = "0041_sandbox_disk_limit"
_SANDBOX_ARCHIVE_SETTINGS_THIS = "0042_sandbox_archive_settings"


async def test_archive_policy_upgrade_defaults_disabled_and_downgrades_cleanly(upgrade_store):
    await upgrade_store.host_pool.register_host(host="runner-a", credential_hash=hash_secret("a"))
    config = db_config()
    downgrade_to(config, _SANDBOX_ARCHIVE_SETTINGS_BEFORE)
    conn = await asyncpg.connect(**config)
    try:
        assert "sandbox_archive_settings" not in await _columns(conn, "agent_runner_policy")
        assert "sandbox_archive_settings_applied_revision" not in await _columns(
            conn, "agent_runner_hosts"
        )
    finally:
        await conn.close()

    apply_migrations(config, _SANDBOX_ARCHIVE_SETTINGS_THIS)
    conn = await asyncpg.connect(**config)
    try:
        policy = await conn.fetchrow(
            """
            SELECT sandbox_archive_settings::text AS sandbox_archive_settings,
                   sandbox_archive_revision,
                   sandbox_archive_updated_at
            FROM agent_runner_policy WHERE id
            """
        )
        assert json.loads(policy["sandbox_archive_settings"])["enabled"] is False
        assert policy["sandbox_archive_revision"] == 0
        assert policy["sandbox_archive_updated_at"] is not None
        assert (
            await conn.fetchval(
                "SELECT sandbox_archive_settings_applied_revision "
                "FROM agent_runner_hosts WHERE host = 'runner-a'"
            )
            is None
        )
        with pytest.raises(asyncpg.CheckViolationError):
            await conn.execute(
                "UPDATE agent_runner_policy SET sandbox_archive_revision = -1 WHERE id"
            )
        with pytest.raises(asyncpg.CheckViolationError):
            await conn.execute(
                "UPDATE agent_runner_policy SET sandbox_archive_settings = '[]'::jsonb WHERE id"
            )
        with pytest.raises(asyncpg.CheckViolationError):
            await conn.execute(
                "UPDATE agent_runner_hosts "
                "SET sandbox_archive_settings_applied_revision = -1 WHERE host = 'runner-a'"
            )
    finally:
        await conn.close()

    downgrade_to(config, _SANDBOX_ARCHIVE_SETTINGS_BEFORE)
    conn = await asyncpg.connect(**config)
    try:
        assert "sandbox_archive_settings" not in await _columns(conn, "agent_runner_policy")
        assert "sandbox_archive_settings_applied_revision" not in await _columns(
            conn, "agent_runner_hosts"
        )
        assert (
            await conn.fetchval("SELECT host FROM agent_runner_hosts WHERE host = 'runner-a'")
            == "runner-a"
        )
    finally:
        await conn.close()
    apply_migrations(config)


# ── 0051_host_drain_fence_epoch ───────────────────────────────────────
# The V2 drain epoch upgrades and downgrades the published V1 fence safely.

_HOST_DRAIN_FENCE_EPOCH_BEFORE = "0051_web_search_admission"
_HOST_DRAIN_FENCE_EPOCH_THIS = "0051_host_drain_fence_epoch"


async def _host_drain_fence_epoch_columns(conn) -> set[str]:
    rows = await conn.fetch(
        "SELECT column_name FROM information_schema.columns WHERE table_name = 'agent_runner_hosts'"
    )
    return {row["column_name"] for row in rows}


async def test_epoch_upgrade_backfills_guards_and_restores_exact_v1(upgrade_store):
    config = db_config()
    downgrade_to(config, _HOST_DRAIN_FENCE_EPOCH_BEFORE)
    conn = await asyncpg.connect(**config)
    try:
        assert "drain_fence_epoch" not in await _host_drain_fence_epoch_columns(conn)
        await conn.executemany(
            "INSERT INTO agent_runner_hosts (host, status, credential_hash) "
            "VALUES ($1, 'online', $2)",
            [("runner-a", "cred-a"), ("runner-b", "cred-b")],
        )
    finally:
        await conn.close()

    apply_migrations(config, _HOST_DRAIN_FENCE_EPOCH_THIS)
    conn = await asyncpg.connect(**config)
    try:
        rows = await conn.fetch(
            "SELECT host, drain_fence_epoch FROM agent_runner_hosts ORDER BY host"
        )
        assert all(row["drain_fence_epoch"] is not None for row in rows)
        assert rows[0]["drain_fence_epoch"] != rows[1]["drain_fence_epoch"]

        initial_epoch = rows[0]["drain_fence_epoch"]
        chosen_epoch = uuid4()
        preserved_epoch = await conn.fetchval(
            "UPDATE agent_runner_hosts SET drain_fence_epoch=$2::uuid "
            "WHERE host=$1 RETURNING drain_fence_epoch",
            "runner-a",
            chosen_epoch,
        )
        assert preserved_epoch == initial_epoch

        credential_epoch = await conn.fetchval(
            "UPDATE agent_runner_hosts "
            "SET credential_hash='replacement', drain_fence_epoch=$2::uuid "
            "WHERE host=$1 RETURNING drain_fence_epoch",
            "runner-a",
            chosen_epoch,
        )
        assert credential_epoch not in (initial_epoch, chosen_epoch)

        receipt_token = uuid4()
        receipt_epoch = await conn.fetchval(
            """
            UPDATE agent_runner_hosts
            SET drain_fence_token=$2::uuid,
                drain_fence_status_before='online',
                drain_fence_active=FALSE
            WHERE host=$1
            RETURNING drain_fence_epoch
            """,
            "runner-a",
            receipt_token,
        )
        offline_epoch = await conn.fetchval(
            "UPDATE agent_runner_hosts SET status='offline' WHERE host=$1 "
            "RETURNING drain_fence_epoch",
            "runner-a",
        )
        assert offline_epoch != receipt_epoch

        active_token = uuid4()
        await conn.execute(
            """
            UPDATE agent_runner_hosts
            SET status='draining',
                drain_fence_token=$2::uuid,
                drain_fence_status_before='online',
                drain_fence_active=TRUE
            WHERE host=$1
            """,
            "runner-b",
            active_token,
        )
        with pytest.raises(asyncpg.CheckViolationError):
            await conn.execute("DELETE FROM agent_runner_hosts WHERE host=$1", "runner-b")
        await conn.execute(
            "UPDATE agent_runner_hosts SET status='online', drain_fence_active=FALSE WHERE host=$1",
            "runner-b",
        )

        await conn.execute(
            "INSERT INTO agent_runner_hosts (host, status) VALUES ('runner-c', 'online')"
        )
        default_epoch = await conn.fetchval(
            "SELECT drain_fence_epoch FROM agent_runner_hosts WHERE host='runner-c'"
        )
        assert default_epoch is not None
        assert default_epoch not in {row["drain_fence_epoch"] for row in rows}

        function_sql = await conn.fetchval(
            "SELECT pg_get_functiondef('agent_rotate_host_drain_fence_epoch()'::regprocedure)"
        )
        assert "compute_node_id IS DISTINCT FROM OLD.compute_node_id" in function_sql
    finally:
        await conn.close()

    downgrade_to(config, _HOST_DRAIN_FENCE_EPOCH_BEFORE)
    conn = await asyncpg.connect(**config)
    try:
        assert "drain_fence_epoch" not in await _host_drain_fence_epoch_columns(conn)
        receipt = await conn.fetchrow(
            "SELECT status, drain_fence_token, drain_fence_status_before, "
            "drain_fence_active FROM agent_runner_hosts WHERE host='runner-a'"
        )
        assert dict(receipt) == {
            "status": "offline",
            "drain_fence_token": None,
            "drain_fence_status_before": None,
            "drain_fence_active": False,
        }
        with pytest.raises(asyncpg.CheckViolationError):
            await conn.execute(
                """
                UPDATE agent_runner_hosts
                SET drain_fence_token=$2::uuid,
                    drain_fence_status_before='online',
                    drain_fence_active=FALSE
                WHERE host=$1
                """,
                "runner-a",
                uuid4(),
            )
        assert (
            await conn.fetchval("SELECT to_regprocedure('agent_rotate_host_drain_fence_epoch()')")
            is None
        )
        assert (
            await conn.fetchval(
                "SELECT to_regprocedure('agent_guard_active_host_drain_fence_delete()')"
            )
            is None
        )
    finally:
        await conn.close()
    apply_migrations(config)


# ── 0057_admin_sandbox_trajectory ─────────────────────────────────────
# The sandbox trajectory migration makes its event ledger append-only.

_BRANCH_POINT = "0045_admin_sandbox_deletion"
_ADMIN_SANDBOX_TRAJECTORY_BEFORE = "0056_cloudlab_autoscaling"
_ADMIN_SANDBOX_TRAJECTORY_THIS = "0057_admin_sandbox_trajectory"
_COMMITTED_HEADS = (
    pytest.param("0046_admin_sandbox_trajectory", True, id="trajectory-head"),
    pytest.param("0056_cloudlab_autoscaling", False, id="mainline-head"),
)


def _migration_head() -> str:
    """Return the sole repository head from an Alembic configuration."""
    config = Config(toml_file=str(REPO / "pyproject.toml"))
    head = ScriptDirectory.from_config(config).get_current_head()
    assert head is not None
    return head


async def test_sandbox_events_reject_every_destructive_table_mutation(job_pool, job_store):
    """UPDATE, DELETE, and statement-level TRUNCATE all preserve the ledger."""
    _, _, sandbox = await _reserve_shared_chat(job_store)

    async with job_pool.acquire() as conn:
        event_id = await conn.fetchval(
            "SELECT id FROM agent_sandbox_events WHERE sandbox_id = $1 ORDER BY id LIMIT 1",
            sandbox["sandbox_id"],
        )
        assert event_id is not None
        original_count = await conn.fetchval("SELECT COUNT(*) FROM agent_sandbox_events")

        statements = (
            ("UPDATE agent_sandbox_events SET event_type = 'rewritten' WHERE id = $1", event_id),
            ("DELETE FROM agent_sandbox_events WHERE id = $1", event_id),
            ("TRUNCATE TABLE agent_sandbox_events",),
            ("TRUNCATE TABLE agent_sandboxes CASCADE",),
        )
        for statement, *arguments in statements:
            with pytest.raises(asyncpg.RaiseError, match="agent_sandbox_events is append-only"):
                async with conn.transaction():
                    await conn.execute(statement, *arguments)

        assert await conn.fetchval("SELECT COUNT(*) FROM agent_sandbox_events") == original_count
        assert (
            await conn.fetchval(
                "SELECT event_type FROM agent_sandbox_events WHERE id = $1", event_id
            )
            != "rewritten"
        )


@pytest.mark.parametrize(("prior_head", "events_present"), _COMMITTED_HEADS)
async def test_merge_upgrades_from_each_committed_prior_head(job_pool, prior_head, events_present):
    """A deployment stamped on either committed branch reaches the sole head."""
    config = db_config()
    expected_head = _migration_head()
    try:
        downgrade_to(config, _BRANCH_POINT)
        apply_migrations(config, prior_head)
        async with job_pool.acquire() as conn:
            versions = {
                row["version_num"]
                for row in await conn.fetch("SELECT version_num FROM alembic_version")
            }
            event_table = await conn.fetchval("SELECT to_regclass('agent_sandbox_events')")
        assert versions == {prior_head}
        assert (event_table is not None) is events_present

        apply_migrations(config)
        async with job_pool.acquire() as conn:
            versions = {
                row["version_num"]
                for row in await conn.fetch("SELECT version_num FROM alembic_version")
            }
            triggers = {
                row["tgname"]
                for row in await conn.fetch(
                    """
                    SELECT trigger.tgname
                    FROM pg_trigger AS trigger
                    WHERE trigger.tgrelid = 'agent_sandbox_events'::regclass
                      AND NOT trigger.tgisinternal
                    """
                )
            }
        assert versions == {expected_head}
        assert triggers == {
            "trg_agent_sandbox_events_append_only",
            "trg_agent_sandbox_events_no_truncate",
        }
    finally:
        apply_migrations(config)


async def test_merge_downgrade_preserves_historical_branch_and_reupgrades(job_pool):
    """Unmerging drops only the new guard; the committed trajectory survives."""
    config = db_config()
    try:
        downgrade_to(config, _ADMIN_SANDBOX_TRAJECTORY_BEFORE)
        async with job_pool.acquire() as conn:
            versions = {
                row["version_num"]
                for row in await conn.fetch("SELECT version_num FROM alembic_version")
            }
            event_table = await conn.fetchval("SELECT to_regclass('agent_sandbox_events')")
            reject_function = await conn.fetchval(
                "SELECT to_regprocedure('agent_reject_sandbox_event_mutation()')"
            )
            record_function = await conn.fetchval(
                "SELECT to_regprocedure('agent_record_sandbox_lifecycle_event()')"
            )
            triggers = {
                row["tgname"]
                for row in await conn.fetch(
                    """
                    SELECT trigger.tgname
                    FROM pg_trigger AS trigger
                    WHERE trigger.tgrelid = 'agent_sandbox_events'::regclass
                      AND NOT trigger.tgisinternal
                    """
                )
            }
        assert versions == {
            "0046_admin_sandbox_trajectory",
            "0056_cloudlab_autoscaling",
        }
        assert event_table is not None
        assert reject_function is not None
        assert record_function is not None
        assert triggers == {"trg_agent_sandbox_events_append_only"}

        apply_migrations(config, _ADMIN_SANDBOX_TRAJECTORY_THIS)
        async with job_pool.acquire() as conn:
            versions = {
                row["version_num"]
                for row in await conn.fetch("SELECT version_num FROM alembic_version")
            }
            triggers = {
                row["tgname"]
                for row in await conn.fetch(
                    """
                    SELECT trigger.tgname
                    FROM pg_trigger AS trigger
                    WHERE trigger.tgrelid = 'agent_sandbox_events'::regclass
                      AND NOT trigger.tgisinternal
                    """
                )
            }
        assert versions == {_ADMIN_SANDBOX_TRAJECTORY_THIS}
        assert triggers == {
            "trg_agent_sandbox_events_append_only",
            "trg_agent_sandbox_events_no_truncate",
        }
    finally:
        apply_migrations(config)


# ── 0062_native_session_locator ───────────────────────────────────────
# Blank native-session locators are repaired and rejected durably.

_PREVIOUS = "0061_mcp_catalog_sync_fence"


async def test_migration_repairs_blank_locator_state_and_enforces_invariant(
    job_pool,
    job_store,
) -> None:
    config = db_config()
    # The current repository reads columns introduced after this migration.
    # Seed at head, then downgrade before injecting the historical bad locator.
    job, _, _ = await _reserve_retained_chat(job_store)
    downgrade_to(config, _PREVIOUS)
    try:
        async with job_pool.acquire() as conn:
            await conn.execute(
                """
                UPDATE agent_thread_sandbox_memberships
                SET native_session_id = E' \t\r\n ', resident_state = 'restarting'
                WHERE thread_id = $1
                """,
                job["thread_id"],
            )

        apply_migrations(config)

        async with job_pool.acquire() as conn:
            repaired = await conn.fetchrow(
                """
                SELECT native_session_id, resident_state
                FROM agent_thread_sandbox_memberships
                WHERE thread_id = $1
                """,
                job["thread_id"],
            )
            constraint = await conn.fetchrow(
                """
                SELECT convalidated
                FROM pg_constraint
                WHERE conname = 'ck_agent_memberships_native_session_locator'
                """
            )
            assert repaired is not None
            assert dict(repaired) == {
                "native_session_id": None,
                "resident_state": "stopped",
            }
            assert constraint is not None and constraint["convalidated"] is True
            with pytest.raises(asyncpg.CheckViolationError):
                await conn.execute(
                    """
                    UPDATE agent_thread_sandbox_memberships
                    SET native_session_id = E'\t\n'
                    WHERE thread_id = $1
                    """,
                    job["thread_id"],
                )

        downgrade_to(config, _PREVIOUS)
        async with job_pool.acquire() as conn:
            await conn.execute(
                """
                UPDATE agent_thread_sandbox_memberships
                SET native_session_id = E'\t\n', native_state = 'lost',
                    context_status = 'lost', resident_state = 'restarting'
                WHERE thread_id = $1
                """,
                job["thread_id"],
            )

        apply_migrations(config)
        async with job_pool.acquire() as conn:
            assert (
                await conn.fetchval(
                    """
                    SELECT resident_state
                    FROM agent_thread_sandbox_memberships
                    WHERE thread_id = $1
                    """,
                    job["thread_id"],
                )
                == "lost"
            )

        downgrade_to(config, _PREVIOUS)
        async with job_pool.acquire() as conn:
            await conn.execute(
                """
                UPDATE agent_thread_sandbox_memberships
                SET native_session_id = E'\t\n'
                WHERE thread_id = $1
                """,
                job["thread_id"],
            )
            assert (
                await conn.fetchval(
                    """
                    SELECT native_session_id
                    FROM agent_thread_sandbox_memberships
                    WHERE thread_id = $1
                    """,
                    job["thread_id"],
                )
                == "\t\n"
            )
    finally:
        apply_migrations(config)
        async with job_pool.acquire() as conn:
            await reset_agent_tables(conn)


# ── 0124_hot_lease_renewals ───────────────────────────────────────────
# ``0124_hot_lease_renewals``: lease renewals update their rows in place.
#
# A running attempt renews its lease about every 30 seconds, and a host renews
# each hot residency it holds on every heartbeat. Each renewal changed the key of
# a partial index on its table, so PostgreSQL could never update the row in place
# (a HOT update): every renewal wrote a new entry into the table's indexes. The
# revision indexes the live sets by keys no renewal changes and leaves room on
# each page for the new version.
#
# The renewals here are the ones the repositories send, counted in the table's
# own statistics. The reaper plans are those of the statements the repositories
# send, captured on the wire.

_HOT_LEASE_RENEWALS_BEFORE = "0123_mcp_history_tool_counts"
_HOT_LEASE_RENEWALS_THIS = "0124_hot_lease_renewals"
_TABLES = ("agent_attempts", "agent_thread_sandbox_memberships")
#: The expiry index each renewal's write had to maintain: its table, and how
#: its definition ends.
_EXPIRY_INDEXES = {
    "idx_agent_attempts_expiry": (
        "agent_attempts",
        "USING btree (lease_expires_at) WHERE (status = 'running'::text)",
    ),
    "idx_agent_memberships_hot_residency": (
        "agent_thread_sandbox_memberships",
        "USING btree (residency_lease_expires_at) WHERE (residency_status = 'hot'::text)",
    ),
}
#: The live-set index that replaces each one, keyed by a column no renewal sets.
_LIVE_INDEXES = {
    "idx_agent_attempts_running": (
        "agent_attempts",
        "USING btree (id) WHERE (status = 'running'::text)",
    ),
    "idx_agent_memberships_hot": (
        "agent_thread_sandbox_memberships",
        "USING btree (thread_id) WHERE (residency_status = 'hot'::text)",
    ),
}
#: The plan check's history: conversations, the live ones among them, and the
#: live residencies already past their lease.
_CONVERSATIONS = 6000
_LIVE = 150
_EXPIRED = 20
_REAP_PAGE = 10


async def _index(pool: asyncpg.Pool, name: str) -> asyncpg.Record | None:
    """Whether the index exists, its table, whether it is valid, and what it covers."""
    async with pool.acquire() as conn:
        return await conn.fetchrow(
            "SELECT i.indrelid::regclass::text AS table_name, i.indisvalid, "
            "pg_get_indexdef(i.indexrelid) AS definition "
            "FROM pg_index i WHERE i.indexrelid = to_regclass($1)",
            name,
        )


async def _storage_parameters(pool: asyncpg.Pool) -> dict[str, list[str] | None]:
    async with pool.acquire() as conn:
        rows = await conn.fetch(
            "SELECT relname, reloptions FROM pg_class WHERE oid = ANY($1::text[]::regclass[])",
            list(_TABLES),
        )
    return {row["relname"]: row["reloptions"] for row in rows}


async def _assert_indexes(pool: asyncpg.Pool, present: dict, absent: dict) -> None:
    for name, (table, ending) in present.items():
        index = await _index(pool, name)
        assert index is not None and index["indisvalid"] is True, name
        assert index["table_name"] == table
        assert index["definition"].endswith(ending), index["definition"]
    for name in absent:
        assert await _index(pool, name) is None, name


async def _flushed_updates(*pools: asyncpg.Pool) -> dict[str, tuple[int, int]]:
    """Each lease table's (updates, HOT updates), after every connection's counts.

    A connection hands its counts to the shared statistics when it flushes
    them, which is otherwise up to a second after it goes idle. Forced, the
    flush happens before ``pg_stat_force_next_flush()`` returns.
    """
    for each_pool in pools:
        held = [await each_pool.acquire() for _ in range(each_pool.get_size())]
        try:
            for conn in held:
                await conn.execute("SELECT pg_stat_force_next_flush()")
        finally:
            for conn in held:
                await each_pool.release(conn)
    async with pools[0].acquire() as conn:
        rows = await conn.fetch(
            "SELECT relname, n_tup_upd, n_tup_hot_upd FROM pg_stat_user_tables "
            "WHERE relname = ANY($1::text[])",
            list(_TABLES),
        )
    return {row["relname"]: (row["n_tup_upd"], row["n_tup_hot_upd"]) for row in rows}


async def test_lease_renewals_update_their_rows_in_place(
    host_pool_db, host_pool_store: Storage, hosts: PostgresHostPoolRepository
):
    """Three renewals of each lease are three updates of its row, all in place.

    Before this revision none was: each renewal changed an indexed expiry.
    The renewals run on a connection of their own, so the counts are theirs.
    """
    await _enrol(host_pool_store, "runner-a", hosts=hosts)
    job, claim, _sandbox = await _resident_chat(host_pool_store, "runner-a", hosts)
    residency = await host_pool_store.residency.establish_residency(
        thread_id=job["thread_id"],
        attempt_id=claim["attempt_id"],
        lease_generation=claim["lease_generation"],
        host="runner-a",
        runtime_id="claude-code",
        runtime_version=None,
        ttl_seconds=60,
    )
    assert residency is not None
    renewing = await asyncpg.create_pool(**db_config(), min_size=1, max_size=1)
    try:
        beats = Storage(renewing)
        before = await _flushed_updates(renewing, host_pool_db)
        for _ in range(3):
            beat = await beats.attempt_commands.heartbeat(
                attempt_id=claim["attempt_id"],
                lease_generation=claim["lease_generation"],
                lease_ttl_seconds=60,
            )
            assert beat["ok"] is True
            held = (job["thread_id"], residency["generation"])
            extended = await beats.residency.heartbeat_residencies(
                residencies=[held], ttl_seconds=60, host="runner-a"
            )
            assert held in extended
        after = await _flushed_updates(renewing, host_pool_db)
    finally:
        await renewing.close()
    for table in _TABLES:
        updates = after[table][0] - before[table][0]
        in_place = after[table][1] - before[table][1]
        assert (updates, in_place) == (3, 3), table


async def test_the_live_set_indexes_replace_the_expiry_indexes_and_back(host_pool_db):
    """Upgrade swaps the indexes and sets the fillfactor; downgrade undoes both."""
    config = db_config()
    try:
        downgrade_to(config, _HOT_LEASE_RENEWALS_BEFORE)
        await _assert_indexes(host_pool_db, present=_EXPIRY_INDEXES, absent=_LIVE_INDEXES)
        previous = {
            name: (await _index(host_pool_db, name))["definition"] for name in _EXPIRY_INDEXES
        }
        assert await _storage_parameters(host_pool_db) == dict.fromkeys(_TABLES)

        apply_migrations(config, _HOT_LEASE_RENEWALS_THIS)
        await _assert_indexes(host_pool_db, present=_LIVE_INDEXES, absent=_EXPIRY_INDEXES)
        assert await _storage_parameters(host_pool_db) == {
            table: ["fillfactor=85"] for table in _TABLES
        }

        downgrade_to(config, _HOT_LEASE_RENEWALS_BEFORE)
        await _assert_indexes(host_pool_db, present=_EXPIRY_INDEXES, absent=_LIVE_INDEXES)
        assert {
            name: (await _index(host_pool_db, name))["definition"] for name in _EXPIRY_INDEXES
        } == (previous)
        assert await _storage_parameters(host_pool_db) == dict.fromkeys(_TABLES)
    finally:
        apply_migrations(config)


async def test_an_interrupted_build_is_replaced(host_pool_db, host_pool_store: Storage, hosts):
    """A failed concurrent build leaves an invalid index; the upgrade rebuilds it.

    ``IF NOT EXISTS`` would keep the broken one, which the planner never uses,
    and the expiry index would be dropped with nothing serving its readers.
    """
    await _enrol(host_pool_store, "runner-a", hosts=hosts, slots_total=2)
    for _ in range(2):
        await _resident_chat(host_pool_store, "runner-a", hosts)
    config = db_config()
    try:
        downgrade_to(config, _HOT_LEASE_RENEWALS_BEFORE)
        # Two attempts on one host and two memberships of one owner fail a
        # unique build part-way, which is how an interrupted CONCURRENTLY
        # build leaves its index.
        async with host_pool_db.acquire() as conn:
            for name, column in (
                ("idx_agent_attempts_running", "agent_attempts (host_id)"),
                ("idx_agent_memberships_hot", "agent_thread_sandbox_memberships (user_id)"),
            ):
                with pytest.raises(asyncpg.UniqueViolationError):
                    await conn.execute(f"CREATE UNIQUE INDEX CONCURRENTLY {name} ON {column}")
                leftover = await _index(host_pool_db, name)
                assert leftover is not None and leftover["indisvalid"] is False, name

        apply_migrations(config, _HOT_LEASE_RENEWALS_THIS)

        await _assert_indexes(host_pool_db, present=_LIVE_INDEXES, absent=_EXPIRY_INDEXES)
    finally:
        apply_migrations(config)


async def _seed(pool: asyncpg.Pool) -> None:
    """A history of one-turn conversations, the first ``_LIVE`` of them live.

    A live one's attempt is running under an unexpired lease, and its member
    holds a hot residency on ``runner-a``; the first ``_EXPIRED`` of those
    residencies are past their lease.
    """
    async with pool.acquire() as conn:
        await conn.execute(
            """
            INSERT INTO agent_threads
                (id, user_id, repo, title, title_source, execution_profile)
            SELECT 'athr_lease_' || g, 'user-lease', 'example-org/example-repo',
                   'lease', 'fallback', 'trusted-v1'
            FROM generate_series(1, $1) g
            """,
            _CONVERSATIONS,
        )
        await conn.execute(
            """
            INSERT INTO agent_jobs
                (id, thread_id, user_id, turn_no, task_prompt, runtime, model, state,
                 native_turn_no)
            SELECT 'ajob_lease_' || g, 'athr_lease_' || g, 'user-lease', 1, 'p',
                   'claude-code', 'glm-5.1',
                   CASE WHEN g <= $2 THEN 'running' ELSE 'succeeded' END,
                   CASE WHEN g <= $2 THEN NULL ELSE 1 END
            FROM generate_series(1, $1) g
            """,
            _CONVERSATIONS,
            _LIVE,
        )
        await conn.execute(
            """
            INSERT INTO agent_attempts
                (job_id, thread_id, attempt_no, lease_owner, lease_generation,
                 lease_expires_at, status, finished_at)
            SELECT 'ajob_lease_' || g, 'athr_lease_' || g, 1, 'runner', 1,
                   CASE WHEN g <= $2 THEN NOW() + interval '1 hour' ELSE NOW() END,
                   CASE WHEN g <= $2 THEN 'running' ELSE 'finished' END,
                   CASE WHEN g <= $2 THEN NULL ELSE NOW() END
            FROM generate_series(1, $1) g
            ORDER BY g
            """,
            _CONVERSATIONS,
            _LIVE,
        )
        await conn.execute(
            """
            INSERT INTO agent_sandboxes
                (id, user_id, origin_thread_id, host, container_name, runtime_id,
                 execution_profile, state)
            SELECT 'asbx_lease_' || g, 'user-lease', 'athr_lease_' || g, 'runner-a',
                   'lease-' || g, 'claude-code', 'trusted-v1',
                   CASE WHEN g <= $2 THEN 'running' ELSE 'stopped' END
            FROM generate_series(1, $1) g
            """,
            _CONVERSATIONS,
            _LIVE,
        )
        await conn.execute(
            """
            INSERT INTO agent_thread_sandbox_memberships
                (thread_id, user_id, sandbox_id, residency_generation, residency_status,
                 residency_lease_expires_at)
            SELECT 'athr_lease_' || g, 'user-lease', 'asbx_lease_' || g, 1,
                   CASE WHEN g <= $2 THEN 'hot' ELSE 'none' END,
                   CASE WHEN g <= $3 THEN NOW() - interval '1 minute'
                        WHEN g <= $2 THEN NOW() + interval '1 hour'
                        ELSE NOW() - interval '1 day' END
            FROM generate_series(1, $1) g
            """,
            _CONVERSATIONS,
            _LIVE,
            _EXPIRED,
        )
        for table in ("agent_attempts", "agent_sandboxes", "agent_thread_sandbox_memberships"):
            await conn.execute(f"ANALYZE {table}")


def _plan_nodes(node: dict[str, Any]) -> list[dict[str, Any]]:
    """Every node of one ``EXPLAIN (FORMAT JSON)`` plan, subplans included."""
    return [node, *(item for child in node.get("Plans", []) for item in _plan_nodes(child))]


async def _plan(pool: asyncpg.Pool, statement: Any) -> list[dict[str, Any]]:
    """The executed plan of one captured statement, in a transaction rolled back."""
    async with pool.acquire() as conn:
        transaction = conn.transaction()
        await transaction.start()
        try:
            plan = await conn.fetchval(
                f"EXPLAIN (ANALYZE, FORMAT JSON) {statement.query}", *statement.args
            )
        finally:
            await transaction.rollback()
    return _plan_nodes(json.loads(plan)[0]["Plan"])


def _rows_read(nodes: list[dict[str, Any]], table: str) -> int:
    """Rows the plan's scans read from ``table``, kept or filtered out, across all loops."""
    return sum(
        (
            node["Actual Rows"]
            + node.get("Rows Removed by Filter", 0)
            + node.get("Rows Removed by Index Recheck", 0)
        )
        * node["Actual Loops"]
        for node in nodes
        if node.get("Relation Name") == table and node["Node Type"] != "ModifyTable"
    )


async def test_the_reapers_read_the_live_sets_and_only_the_reaped_groups(host_pool_db):
    """The lapsed-lease reapers read the live leases, not the history.

    The residency reaper locks its page from the memberships alone and reads
    the group of each row on it. Joined to the groups before the page was cut,
    as it was while an index kept the hot set in expiry order, the planner
    reads every group: it assumes a third of the hot set has lapsed, since it
    cannot estimate a comparison with ``clock_timestamp()``.
    """
    await _seed(host_pool_db)
    captured: list[Any] = []

    async def capture_queries(conn: asyncpg.Connection) -> None:
        conn.add_query_logger(captured.append)

    reading = await asyncpg.create_pool(**db_config(), min_size=1, max_size=1, init=capture_queries)
    try:
        reaping = Storage(reading)
        assert await reaping.attempt_commands.reap_expired(max_attempts=3) == []
        lapsed = await reaping.residency.reap_expired_residencies(limit=_REAP_PAGE)
    finally:
        await reading.close()
    expired = {f"athr_lease_{g}" for g in range(1, _EXPIRED + 1)}
    assert len(lapsed) == _REAP_PAGE
    assert {row["thread_id"] for row in lapsed} <= expired
    assert {row["host"] for row in lapsed} == {"runner-a"}

    (scan,) = [item for item in captured if "lease_expires_at < clock_timestamp()" in item.query]
    attempts = await _plan(host_pool_db, scan)
    assert _rows_read(attempts, "agent_attempts") <= _LIVE
    assert "idx_agent_attempts_running" in {node.get("Index Name") for node in attempts}

    (reap,) = [item for item in captured if "WITH expired AS" in item.query]
    residencies = await _plan(host_pool_db, reap)
    assert _rows_read(residencies, "agent_sandboxes") <= _REAP_PAGE


# ── 0125_admin_sandbox_marker_guard ───────────────────────────────────
# ``0125_admin_sandbox_marker_guard`` against a real database.
#
# Only the body of ``agent_mark_admin_sandbox_change`` changes: a transaction
# that writes a sandbox group several times marks it changed once. A downgrade
# puts back revision 0097's body, which writes the marker on every write.

_ADMIN_SANDBOX_MARKER_GUARD_BEFORE = "0124_hot_lease_renewals"
_ADMIN_SANDBOX_MARKER_GUARD_THIS = "0125_admin_sandbox_marker_guard"


async def _marker_versions(pool: asyncpg.Pool) -> tuple[str, str]:
    """The group's marker version after each of two writes in one transaction."""
    versions = []
    async with pool.acquire() as conn, conn.transaction():
        for limit in ("10g", "11g"):
            await conn.execute(
                "UPDATE agent_sandboxes SET memory_limit = $1 WHERE id = 'sandbox-marker'", limit
            )
            versions.append(
                await conn.fetchval(
                    "SELECT ctid::text FROM agent_admin_sandbox_changes "
                    "WHERE kind = 'sandbox' AND entity_id = 'sandbox-marker'"
                )
            )
    first, second = versions
    return first, second


@pytest.mark.asyncio
async def test_a_group_is_marked_once_a_transaction_and_on_every_write_after_a_downgrade(job_pool):
    config = db_config()
    async with job_pool.acquire() as conn:
        await conn.execute(
            "INSERT INTO agent_threads (id, user_id, repo, title, execution_profile) "
            "VALUES ('thread-marker', 'owner', 'org/repo', 'Public title', 'trusted-v1')"
        )
        await conn.execute(
            "INSERT INTO agent_sandboxes (id, user_id, origin_thread_id, host, container_name, "
            "runtime_id, execution_profile, state) VALUES ('sandbox-marker', 'owner', "
            "'thread-marker', 'host-one', 'container-marker', 'codex', 'trusted-v1', 'running')"
        )
    try:
        first, second = await _marker_versions(job_pool)
        assert second == first

        downgrade_to(config, _ADMIN_SANDBOX_MARKER_GUARD_BEFORE)
        first, second = await _marker_versions(job_pool)
        assert second != first

        apply_migrations(config, _ADMIN_SANDBOX_MARKER_GUARD_THIS)
        first, second = await _marker_versions(job_pool)
        assert second == first
    finally:
        apply_migrations(config)


# ── 0134_finish_late_settings_import ──────────────────────────────────
# ``0134_finish_late_settings_import`` against a real database.
#
# A host whose first import was complete before the runner lease became a host
# setting, and that has not reported since, is settled as its next report would
# have been: one whose stored report carries the lease imports it now, under the
# import's rules, and one whose report predates the lease imports again from
# its next complete report. ``settings_late_imported`` stays for a later revision
# to drop. Running the revision again changes nothing. The downgrade keeps what
# it settled and records every completed first import as having offered the
# lease, so the earlier release imports no lease late.

_LATE_SETTINGS_IMPORT_BEFORE = "0133_drop_background_wakeups"
_LATE_SETTINGS_IMPORT_THIS = "0134_finish_late_settings_import"
_PREFIX = "late-import-"
#: A runner report from before the lease was a host setting.
_OLD_REPORT = {"agent_timeout_s": 7200, "source_import_max_mib": 1024}


async def _add(
    conn: asyncpg.Connection,
    name: str,
    *,
    local: dict[str, Any],
    imported: bool = True,
    offered: tuple[str, ...] = (),
    desired: dict[str, Any] | None = None,
    excluded: tuple[str, ...] = (),
) -> None:
    await conn.execute(
        """
        INSERT INTO agent_runner_hosts (host, settings_local, settings_desired,
            settings_imported, settings_late_imported, settings_import_excluded)
        VALUES ($1, $2::jsonb, $3::jsonb, $4, $5::text[], $6::text[])
        """,
        _PREFIX + name,
        json.dumps(local),
        json.dumps(desired or {}),
        imported,
        list(offered),
        list(excluded),
    )


async def _hosts(pool: asyncpg.Pool) -> dict[str, tuple[dict[str, Any], bool]]:
    async with pool.acquire() as conn:
        rows = await conn.fetch(
            "SELECT host, settings_desired::text AS desired, settings_imported "
            "FROM agent_runner_hosts WHERE host LIKE $1",
            _PREFIX + "%",
        )
    return {
        row["host"].removeprefix(_PREFIX): (json.loads(row["desired"]), row["settings_imported"])
        for row in rows
    }


async def _offered(pool: asyncpg.Pool) -> dict[str, list[str]]:
    async with pool.acquire() as conn:
        rows = await conn.fetch(
            "SELECT host, settings_late_imported FROM agent_runner_hosts WHERE host LIKE $1",
            _PREFIX + "%",
        )
    return {row["host"].removeprefix(_PREFIX): list(row["settings_late_imported"]) for row in rows}


async def _late_settings_import_column_stands(pool: asyncpg.Pool) -> bool:
    async with pool.acquire() as conn:
        return await conn.fetchval(
            "SELECT EXISTS (SELECT 1 FROM information_schema.columns "
            "WHERE table_name = 'agent_runner_hosts' AND column_name = 'settings_late_imported')"
        )


async def _clean_up(pool: asyncpg.Pool) -> None:
    async with pool.acquire() as conn:
        await conn.execute("DELETE FROM agent_runner_hosts WHERE host LIKE $1", _PREFIX + "%")


async def test_each_host_never_offered_the_lease_is_settled(job_pool) -> None:
    config = db_config()
    downgrade_to(config, _LATE_SETTINGS_IMPORT_BEFORE)
    try:
        assert await _late_settings_import_column_stands(job_pool)
        async with job_pool.acquire() as conn:
            reported = {**_OLD_REPORT, "lease_ttl_s": 300}
            await _add(conn, "reported", local=reported, desired={"agent_timeout_s": 7200})
            await _add(conn, "reported-float", local={**_OLD_REPORT, "lease_ttl_s": 300.0})
            await _add(conn, "reported-default", local={**_OLD_REPORT, "lease_ttl_s": 120})
            await _add(conn, "reported-out-of-range", local={**_OLD_REPORT, "lease_ttl_s": 30})
            await _add(conn, "reported-reset", local=reported, excluded=("lease_ttl_s",))
            await _add(conn, "reported-set", local=reported, desired={"lease_ttl_s": 600})
            await _add(conn, "offered", local=reported, offered=("lease_ttl_s",))
            await _add(conn, "silent", local=_OLD_REPORT, desired={"agent_timeout_s": 7200})
            await _add(conn, "never-imported", local=_OLD_REPORT, imported=False)

        apply_migrations(config, _LATE_SETTINGS_IMPORT_THIS)

        assert await _late_settings_import_column_stands(job_pool)
        assert await _hosts(job_pool) == {
            "reported": ({"agent_timeout_s": 7200, "lease_ttl_s": 300}, True),
            "reported-float": ({"lease_ttl_s": 300}, True),
            "reported-default": ({}, True),
            "reported-out-of-range": ({}, True),
            "reported-reset": ({}, True),
            "reported-set": ({"lease_ttl_s": 600}, True),
            "offered": ({}, True),
            # Its next complete report imports again, the lease included.
            "silent": ({"agent_timeout_s": 7200}, False),
            "never-imported": ({}, False),
        }
    finally:
        apply_migrations(config)
        await _clean_up(job_pool)


async def test_a_lease_set_for_every_server_is_not_imported(job_pool) -> None:
    config = db_config()
    async with job_pool.acquire() as conn:
        before = await conn.fetchval("SELECT host_settings::text FROM agent_runner_policy WHERE id")
    downgrade_to(config, _LATE_SETTINGS_IMPORT_BEFORE)
    try:
        async with job_pool.acquire() as conn:
            await conn.execute(
                "INSERT INTO agent_runner_policy (id, host_settings) "
                "VALUES (TRUE, '{\"lease_ttl_s\": 180}'::jsonb) "
                "ON CONFLICT (id) DO UPDATE SET host_settings = EXCLUDED.host_settings"
            )
            await _add(conn, "reported", local={**_OLD_REPORT, "lease_ttl_s": 300})
        apply_migrations(config, _LATE_SETTINGS_IMPORT_THIS)
        assert await _hosts(job_pool) == {"reported": ({}, True)}
    finally:
        apply_migrations(config)
        await _clean_up(job_pool)
        async with job_pool.acquire() as conn:
            await conn.execute(
                "UPDATE agent_runner_policy SET host_settings = $1::jsonb WHERE id",
                before or "{}",
            )


async def test_the_downgrade_records_completed_imports_and_a_rerun_changes_nothing(
    job_pool,
) -> None:
    config = db_config()
    downgrade_to(config, _LATE_SETTINGS_IMPORT_BEFORE)
    try:
        async with job_pool.acquire() as conn:
            await _add(conn, "reported", local={**_OLD_REPORT, "lease_ttl_s": 300})
            await _add(conn, "silent", local=_OLD_REPORT)
        apply_migrations(config, _LATE_SETTINGS_IMPORT_THIS)
        settled = await _hosts(job_pool)
        assert settled == {
            "reported": ({"lease_ttl_s": 300}, True),
            "silent": ({}, False),
        }

        downgrade_to(config, _LATE_SETTINGS_IMPORT_BEFORE)
        assert await _hosts(job_pool) == settled
        # The earlier release must not import a lease late for a host whose
        # first import completed, so the downgrade records it as offered.
        assert await _offered(job_pool) == {"reported": ["lease_ttl_s"], "silent": []}

        apply_migrations(config, _LATE_SETTINGS_IMPORT_THIS)
        assert await _hosts(job_pool) == settled
    finally:
        apply_migrations(config)
        await _clean_up(job_pool)


# ── 0136_drop_sandbox_snapshot_state ──────────────────────────────────
# ``0136_drop_sandbox_snapshot_state`` against a real database.
#
# The column goes, with what the lifecycle recorder kept of it; a group's other
# transitions are recorded as before, and events already recorded stay. The
# downgrade puts the column back, every group ``quiescent``, and records its
# changes again.

_SANDBOX_SNAPSHOT_STATE_BEFORE = "0135_drop_attempt_grant"
_SANDBOX_SNAPSHOT_STATE_THIS = "0136_drop_sandbox_snapshot_state"


async def _sandbox_snapshot_state_column_stands(pool: asyncpg.Pool) -> bool:
    async with pool.acquire() as conn:
        return await conn.fetchval(
            "SELECT EXISTS (SELECT 1 FROM information_schema.columns "
            "WHERE table_name = 'agent_sandboxes' AND column_name = 'snapshot_state')"
        )


async def _events(pool: asyncpg.Pool, sandbox_id: str) -> list[dict[str, Any]]:
    async with pool.acquire() as conn:
        rows = await conn.fetch(
            "SELECT event_type, from_state, to_state, details::text AS details "
            "FROM agent_sandbox_events WHERE sandbox_id = $1 ORDER BY id",
            sandbox_id,
        )
    return [{**dict(row), "details": json.loads(row["details"])} for row in rows]


async def test_the_column_goes_and_the_other_transitions_are_still_recorded(
    job_store, job_pool
) -> None:
    config = db_config()
    _job, _claim, sandbox = await _reserve_shared_chat(job_store)
    sandbox_id = sandbox["sandbox_id"]
    # A group created at head: its creation no longer names the column.
    (created, *_rest) = await _events(job_pool, sandbox_id)
    assert created["event_type"] == "created"
    assert set(created["details"]) == {"container_present", "inventory_archived", "deletion_state"}
    downgrade_to(config, _SANDBOX_SNAPSHOT_STATE_BEFORE)
    try:
        assert await _sandbox_snapshot_state_column_stands(job_pool)
        async with job_pool.acquire() as conn:
            # As the removed publisher left a group: mid-capture, for good.
            await conn.execute(
                "UPDATE agent_sandboxes SET snapshot_state = 'pending' WHERE id = $1", sandbox_id
            )
        recorded = await _events(job_pool, sandbox_id)
        assert recorded[-1]["event_type"] == "snapshot_state_changed"

        apply_migrations(config, _SANDBOX_SNAPSHOT_STATE_THIS)

        assert not await _sandbox_snapshot_state_column_stands(job_pool)
        # What was recorded stays.
        assert await _events(job_pool, sandbox_id) == recorded
        async with job_pool.acquire() as conn:
            await conn.execute(
                "UPDATE agent_sandboxes SET state = 'stopping' WHERE id = $1", sandbox_id
            )
        changed = (await _events(job_pool, sandbox_id))[len(recorded) :]
        assert [(row["event_type"], row["to_state"]) for row in changed] == [
            ("state_changed", "stopping")
        ]
    finally:
        apply_migrations(config)


async def test_a_downgrade_puts_the_column_back_quiescent_and_records_it_again(
    job_store, job_pool
) -> None:
    config = db_config()
    _job, _claim, sandbox = await _reserve_shared_chat(job_store)
    sandbox_id = sandbox["sandbox_id"]
    assert not await _sandbox_snapshot_state_column_stands(job_pool)
    downgrade_to(config, _SANDBOX_SNAPSHOT_STATE_BEFORE)
    try:
        async with job_pool.acquire() as conn:
            assert (
                await conn.fetchval(
                    "SELECT snapshot_state FROM agent_sandboxes WHERE id = $1", sandbox_id
                )
                == "quiescent"
            )
            await conn.execute(
                "UPDATE agent_sandboxes SET snapshot_state = 'dirty' WHERE id = $1", sandbox_id
            )
        last = (await _events(job_pool, sandbox_id))[-1]
        assert (last["event_type"], last["from_state"], last["to_state"]) == (
            "snapshot_state_changed",
            "quiescent",
            "dirty",
        )
        apply_migrations(config, _SANDBOX_SNAPSHOT_STATE_THIS)
        assert not await _sandbox_snapshot_state_column_stands(job_pool)
    finally:
        apply_migrations(config)

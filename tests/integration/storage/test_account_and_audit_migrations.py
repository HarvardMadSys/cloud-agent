"""Tests of the revisions that change accounts and the admin audit trail.

Each section holds the tests written for one revision, or for two or three that
change the same thing, under a heading that names them. The sections are in
revision order.
"""

from __future__ import annotations

import json
from datetime import UTC, datetime, timedelta
from typing import Any

import asyncpg
import pytest
from tests.integration.storage import test_agent_job_store
from tests.integration.storage.test_agent_job_store import _create_job, pool as pool
from tests.integration.storage.test_schema_upgrade import store as store
from tests.support.db import db_config
from tests.support.local_accounts import LOCAL_SECRET, make_account
from tests.support.migrations import apply_migrations, downgrade_to

from cloud_agent.accounts import config as account_config

pytestmark = [pytest.mark.dbtest, pytest.mark.asyncio]

# Each test keeps the fixtures it was written against. Two of them are called
# ``store`` where they are defined, and pytest names a fixture after the name
# it is bound to here: ``store`` is test_schema_upgrade's, which puts the
# database back at head after each test; and ``job_store`` is
# test_agent_job_store's, over its ``pool``.
job_store = test_agent_job_store.store


# ── 0013_personal_skills ──────────────────────────────────────────────
# Personal skills upgrade and rollback preserve pre-existing job data.


async def test_personal_skills_upgrade_and_rollback_preserve_existing_jobs(store):
    await _create_job(store)
    config = db_config()
    downgrade_to(config, "0012_host_concurrency")
    conn = await asyncpg.connect(**config)
    try:
        before = [dict(row) for row in await conn.fetch("SELECT * FROM agent_jobs ORDER BY id")]
    finally:
        await conn.close()

    apply_migrations(config, "0013_personal_skills")
    conn = await asyncpg.connect(**config)
    try:
        after = [dict(row) for row in await conn.fetch("SELECT * FROM agent_jobs ORDER BY id")]
        assert after == [{**row, "skills": None} for row in before]
        skill_id = await conn.fetchval(
            "INSERT INTO agent_skills (user_id, name, description, instructions, source) "
            "VALUES ('user-1', 'Review', 'Review changes', 'Read the diff.', 'created') "
            "RETURNING id"
        )
        assert skill_id is not None
        # Snapshot and library data are the only data removed by rollback.
        await conn.execute(
            'UPDATE agent_jobs SET skills = \'[{"instructions":"Read the diff."}]\'::jsonb'
        )
    finally:
        await conn.close()

    downgrade_to(config, "0012_host_concurrency")
    conn = await asyncpg.connect(**config)
    try:
        restored = [dict(row) for row in await conn.fetch("SELECT * FROM agent_jobs ORDER BY id")]
        assert restored == before
        assert await conn.fetchval("SELECT to_regclass('agent_skills')") is None
    finally:
        await conn.close()


# ── 0024_github_accounts ──────────────────────────────────────────────
# The GitHub account revision: a new table beside the grants, and nothing else.

_GITHUB_ACCOUNTS_BEFORE = "0023_pending_messages"
_GITHUB_ACCOUNTS_THIS = "0024_github_accounts"


async def _grants(conn) -> list[dict]:
    return [dict(row) for row in await conn.fetch("SELECT * FROM agent_repo_grants ORDER BY id")]


async def test_the_revision_adds_the_account_table_and_leaves_grants_as_they_were(store):
    config = db_config()
    conn = await asyncpg.connect(**config)
    try:
        # A grant from before this revision: no account row to go with it.
        await conn.execute(
            "INSERT INTO agent_repo_grants (user_id, installation_id, account_login) "
            "VALUES ('user-owner', 7, 'acme')"
        )
    finally:
        await conn.close()
    downgrade_to(config, _GITHUB_ACCOUNTS_BEFORE)
    conn = await asyncpg.connect(**config)
    try:
        assert await conn.fetchval("SELECT to_regclass('agent_github_accounts')") is None
        grants = await _grants(conn)
    finally:
        await conn.close()

    apply_migrations(config, _GITHUB_ACCOUNTS_THIS)
    conn = await asyncpg.connect(**config)
    try:
        # A connection made before this revision is still exactly what it was:
        # grants, and no account, which the service reads as connected.
        assert grants and await _grants(conn) == grants
        assert await conn.fetchval("SELECT count(*) FROM agent_github_accounts") == 0
        with pytest.raises(asyncpg.CheckViolationError):
            await conn.execute(
                "INSERT INTO agent_github_accounts (user_id, github_user_id, login) "
                "VALUES ('user-owner', 1, '')"
            )
        await conn.execute(
            "INSERT INTO agent_github_accounts (user_id, github_user_id, login) "
            "VALUES ('user-owner', 1, 'octocat')"
        )
        with pytest.raises(asyncpg.UniqueViolationError):
            await conn.execute(
                "INSERT INTO agent_github_accounts (user_id, github_user_id, login) "
                "VALUES ('user-owner', 2, 'hubot')"
            )
    finally:
        await conn.close()

    downgrade_to(config, _GITHUB_ACCOUNTS_BEFORE)
    conn = await asyncpg.connect(**config)
    try:
        assert await conn.fetchval("SELECT to_regclass('agent_github_accounts')") is None
        assert await _grants(conn) == grants
    finally:
        await conn.close()
    apply_migrations(config)


# ── 0025_github_user_tokens ───────────────────────────────────────────
# The user-token revision: columns added to the account row, nothing else touched.

_GITHUB_USER_TOKENS_BEFORE = "0024_github_accounts"
_GITHUB_USER_TOKENS_THIS = "0025_github_user_tokens"


async def _rows(conn, table: str, order: str) -> list[dict]:
    return [dict(row) for row in await conn.fetch(f"SELECT * FROM {table} ORDER BY {order}")]


async def test_an_existing_connection_comes_through_with_no_token(store):
    """Connections from before this revision have to be made again — and nothing else."""
    await store.source_control.connect_github_account(
        user_id="user-owner",
        github_user_id=583231,
        login="octocat",
        installations=[{"installation_id": 7, "account_login": "acme"}],
    )
    config = db_config()
    downgrade_to(config, _GITHUB_USER_TOKENS_BEFORE)
    conn = await asyncpg.connect(**config)
    try:
        accounts = await _rows(conn, "agent_github_accounts", "user_id")
        grants = await _rows(conn, "agent_repo_grants", "id")
    finally:
        await conn.close()

    apply_migrations(config, _GITHUB_USER_TOKENS_THIS)
    conn = await asyncpg.connect(**config)
    try:
        assert await _rows(conn, "agent_github_accounts", "user_id") == [
            {
                **row,
                "access_token_ciphertext": None,
                "access_expires_at": None,
                "refresh_token_ciphertext": None,
                "refresh_expires_at": None,
                "refresh_generation": 0,
                "refresh_lease_expires_at": None,
            }
            for row in accounts
        ]
        assert grants and await _rows(conn, "agent_repo_grants", "id") == grants
        # A refresh token with no access token is not a state anything writes.
        with pytest.raises(asyncpg.CheckViolationError):
            await conn.execute(
                "UPDATE agent_github_accounts SET refresh_token_ciphertext = 'ct' "
                "WHERE user_id = 'user-owner'"
            )
    finally:
        await conn.close()

    downgrade_to(config, _GITHUB_USER_TOKENS_BEFORE)
    conn = await asyncpg.connect(**config)
    try:
        assert await _rows(conn, "agent_github_accounts", "user_id") == accounts
        assert await _rows(conn, "agent_repo_grants", "id") == grants
    finally:
        await conn.close()
    apply_migrations(config)


# ── 0047_user_memory and 0052_memory_overrides ────────────────────────
# User-memory schema upgrades preserve source data and round-trip safely.


async def test_user_memory_upgrade_defaults_constraints_and_round_trip_preserve_sources(
    job_store, pool
):
    job = await _create_job(job_store, user_id="alice", task_prompt="I prefer readable API tests.")
    config = db_config()
    try:
        downgrade_to(config, "0046_job_claim_retry")
        # Compare the source tables in the historical schema under test;
        # later migrations may add columns that this rollback removes.
        async with pool.acquire() as conn:
            sources = {
                table: [dict(row) for row in await conn.fetch(f"SELECT * FROM {table} ORDER BY id")]
                for table in ("agent_jobs", "agent_threads", "agent_thread_messages")
            }
        for _ in range(2):
            apply_migrations(config, "0047_user_memory")
            async with pool.acquire() as conn:
                versions = {
                    row["version_num"]
                    for row in await conn.fetch("SELECT version_num FROM alembic_version")
                }
                assert versions == {
                    "0046_admin_sandbox_trajectory",
                    "0047_user_memory",
                }
                assert await conn.fetchval("SELECT COUNT(*) FROM agent_user_memories") == 0
                row = await conn.fetchrow(
                    "INSERT INTO agent_user_memories (user_id, portrait) "
                    "VALUES ('alice', '{\"summary\":\"Existing source remains.\"}'::jsonb) RETURNING *"
                )
                assert row["enabled"] is True
                assert json.loads(row["portrait"]) == {"summary": "Existing source remains."}
                assert json.loads(row["memories"]) == json.loads(row["suggestions"]) == []
                assert row["activity_digest"] == ""
                assert row["cleared_message_id"] == row["revision"] == 0
                assert row["cleared_at"] is None
                assert row["created_at"] == row["updated_at"]
                # Onboarding may initialize memory before the owner's first job.
                await conn.execute(
                    "INSERT INTO agent_user_memories (user_id, portrait) VALUES ('bob', '{}'::jsonb)"
                )
                for column in ("revision", "cleared_message_id"):
                    with pytest.raises(asyncpg.CheckViolationError):
                        async with conn.transaction():
                            await conn.execute(
                                f"UPDATE agent_user_memories SET {column} = -1 WHERE user_id = 'alice'"
                            )
                with pytest.raises(asyncpg.UniqueViolationError):
                    async with conn.transaction():
                        await conn.execute(
                            "INSERT INTO agent_user_memories (user_id, portrait) "
                            "VALUES ('alice', '{}'::jsonb)"
                        )
                assert await conn.fetchval("SELECT COUNT(*) FROM agent_user_memories") == 2
                assert await conn.fetchval(
                    "SELECT task_prompt FROM agent_jobs WHERE id = $1", job["id"]
                ) == ("I prefer readable API tests.")
            downgrade_to(config, "0046_job_claim_retry")
            async with pool.acquire() as conn:
                assert await conn.fetchval("SELECT to_regclass('agent_user_memories')") is None
                for table, original in sources.items():
                    assert [
                        dict(row) for row in await conn.fetch(f"SELECT * FROM {table} ORDER BY id")
                    ] == original
    finally:
        apply_migrations(config)


async def test_memory_overrides_migration_preserves_reset_fence_and_source_history(job_store, pool):
    job = await _create_job(job_store, user_id="alice", task_prompt="I prefer readable API tests.")
    config = db_config()
    try:
        downgrade_to(config, "0049_host_drain_fence")
        async with pool.acquire() as conn:
            await conn.execute(
                "INSERT INTO agent_user_memories (user_id, portrait, activity_digest, revision, "
                "cleared_message_id, cleared_at) VALUES ('alice', '{}'::jsonb, 'old-digest', 7, 10, NOW())"
            )
            before = dict(
                await conn.fetchrow("SELECT * FROM agent_user_memories WHERE user_id = 'alice'")
            )
        # 0071 drops the table; stop where the overrides migration left it.
        apply_migrations(config, "0052_memory_overrides")
        async with pool.acquire() as conn:
            row = await conn.fetchrow("SELECT * FROM agent_user_memories WHERE user_id = 'alice'")
            assert json.loads(row["overrides"]) == []
            assert row["activity_digest"] == ""
            assert row["revision"] == before["revision"]
            assert row["cleared_message_id"] == before["cleared_message_id"]
            assert row["cleared_at"] == before["cleared_at"]
            assert (
                await conn.fetchval("SELECT task_prompt FROM agent_jobs WHERE id = $1", job["id"])
                == "I prefer readable API tests."
            )
        downgrade_to(config, "0049_host_drain_fence")
        async with pool.acquire() as conn:
            row = await conn.fetchrow("SELECT * FROM agent_user_memories WHERE user_id = 'alice'")
            assert "overrides" not in dict(row)
            assert row["cleared_at"] == before["cleared_at"]
    finally:
        apply_migrations(config)


# ── 0050_user_memory_edits ────────────────────────────────────────────
# User-memory edits upgrade over existing profiles and round-trip safely.

_USER_MEMORY_EDITS_BEFORE = "0049_host_drain_fence"
_USER_MEMORY_EDITS_THIS = "0050_user_memory_edits"
_TRAJECTORY_HEAD = "0046_admin_sandbox_trajectory"
_PRESERVED_TABLES = {
    "agent_jobs": "id",
    "agent_threads": "id",
    "agent_thread_messages": "id",
    "agent_user_memories": "user_id",
}


async def test_user_memory_edits_upgrade_constraints_and_round_trip_preserve_sources(
    job_store, pool
):
    """Edits are owner scoped; rollback removes them without changing source data."""
    job = await _create_job(job_store, user_id="alice", task_prompt="I prefer readable API tests.")
    config = db_config()
    try:
        downgrade_to(config, _USER_MEMORY_EDITS_BEFORE)
        async with pool.acquire() as conn:
            versions = await conn.fetch("SELECT version_num FROM alembic_version")
            assert {row["version_num"] for row in versions} == {
                _TRAJECTORY_HEAD,
                _USER_MEMORY_EDITS_BEFORE,
            }
            await conn.execute(
                "INSERT INTO agent_user_memories "
                "(user_id, portrait, memories, suggestions, activity_digest, revision) "
                "VALUES ('alice', $1::jsonb, $2::jsonb, $3::jsonb, 'existing-digest', 3), "
                "('bob', '{}'::jsonb, '[]'::jsonb, '[]'::jsonb, '', 0)",
                json.dumps({"summary": "Prefers readable API tests."}),
                json.dumps([{"id": "shared-memory", "text": "Keep assertions precise."}]),
                json.dumps([{"text": "Add migration coverage."}]),
            )
            originals = {
                table: [
                    dict(row) for row in await conn.fetch(f"SELECT * FROM {table} ORDER BY {key}")
                ]
                for table, key in _PRESERVED_TABLES.items()
            }

        for _ in range(2):
            apply_migrations(config, _USER_MEMORY_EDITS_THIS)
            async with pool.acquire() as conn:
                versions = await conn.fetch("SELECT version_num FROM alembic_version")
                assert {row["version_num"] for row in versions} == {
                    _TRAJECTORY_HEAD,
                    _USER_MEMORY_EDITS_THIS,
                }
                assert await conn.fetchval("SELECT COUNT(*) FROM agent_user_memory_edits") == 0
                for table, key in _PRESERVED_TABLES.items():
                    assert [
                        dict(row)
                        for row in await conn.fetch(f"SELECT * FROM {table} ORDER BY {key}")
                    ] == originals[table]

                row = await conn.fetchrow(
                    "INSERT INTO agent_user_memory_edits "
                    "(user_id, memory_id, source_job_id, content) "
                    "VALUES ('alice', 'shared-memory', $1, 'Keep API assertions readable.') "
                    "RETURNING *",
                    job["id"],
                )
                assert row["source_job_id"] == job["id"]
                assert row["content"] == "Keep API assertions readable."
                assert row["created_at"] is not None
                assert row["created_at"] == row["updated_at"]
                # The source job ID is a snapshot, not a dependency on a retained job.
                await conn.execute(
                    "INSERT INTO agent_user_memory_edits "
                    "(user_id, memory_id, source_job_id, content) "
                    "VALUES ('bob', 'shared-memory', 'deleted-source-job', '界')"
                )
                tombstone = await conn.fetchrow(
                    "INSERT INTO agent_user_memory_edits (user_id, memory_id, source_job_id) "
                    "VALUES ('alice', 'deleted-memory', $1) RETURNING *",
                    job["id"],
                )
                assert tombstone["content"] is None
                assert tombstone["created_at"] == tombstone["updated_at"]
                with pytest.raises(asyncpg.UniqueViolationError):
                    async with conn.transaction():
                        await conn.execute(
                            "INSERT INTO agent_user_memory_edits "
                            "(user_id, memory_id, source_job_id, content) "
                            "VALUES ('alice', 'shared-memory', $1, 'Duplicate edit.')",
                            job["id"],
                        )
                with pytest.raises(asyncpg.ForeignKeyViolationError):
                    async with conn.transaction():
                        await conn.execute(
                            "INSERT INTO agent_user_memory_edits "
                            "(user_id, memory_id, source_job_id, content) "
                            "VALUES ('missing-owner', 'shared-memory', $1, 'Missing owner.')",
                            job["id"],
                        )
                for column in ("user_id", "memory_id", "source_job_id"):
                    with pytest.raises(asyncpg.NotNullViolationError):
                        async with conn.transaction():
                            await conn.execute(
                                f"UPDATE agent_user_memory_edits SET {column} = NULL "
                                "WHERE user_id = 'alice' AND memory_id = 'shared-memory'"
                            )
                for invalid_content in ("", "界" * 501):
                    with pytest.raises(asyncpg.CheckViolationError):
                        async with conn.transaction():
                            await conn.execute(
                                "UPDATE agent_user_memory_edits SET content = $1 "
                                "WHERE user_id = 'alice' AND memory_id = 'shared-memory'",
                                invalid_content,
                            )
                assert await conn.fetchval(
                    "UPDATE agent_user_memory_edits SET content = $1 "
                    "WHERE user_id = 'alice' AND memory_id = 'shared-memory' RETURNING content",
                    "界" * 500,
                ) == ("界" * 500)

                await conn.execute(
                    "INSERT INTO agent_user_memories (user_id, portrait) "
                    "VALUES ('cascade-owner', '{}'::jsonb)"
                )
                await conn.execute(
                    "INSERT INTO agent_user_memory_edits "
                    "(user_id, memory_id, source_job_id, content) "
                    "VALUES ('cascade-owner', 'shared-memory', $1, 'Cascade with owner.')",
                    job["id"],
                )
                await conn.execute(
                    "DELETE FROM agent_user_memories WHERE user_id = 'cascade-owner'"
                )
                assert (
                    await conn.fetchval(
                        "SELECT COUNT(*) FROM agent_user_memory_edits WHERE user_id = 'cascade-owner'"
                    )
                    == 0
                )
                assert await conn.fetchval("SELECT COUNT(*) FROM agent_user_memory_edits") == 3

            downgrade_to(config, _USER_MEMORY_EDITS_BEFORE)
            async with pool.acquire() as conn:
                versions = await conn.fetch("SELECT version_num FROM alembic_version")
                assert {row["version_num"] for row in versions} == {
                    _TRAJECTORY_HEAD,
                    _USER_MEMORY_EDITS_BEFORE,
                }
                assert await conn.fetchval("SELECT to_regclass('agent_user_memory_edits')") is None
                for table, key in _PRESERVED_TABLES.items():
                    assert [
                        dict(row)
                        for row in await conn.fetch(f"SELECT * FROM {table} ORDER BY {key}")
                    ] == originals[table]
    finally:
        apply_migrations(config)


# ── 0059_counter_constraints ──────────────────────────────────────────
# Durable authority counters remain nonnegative after the merged migration chain.


async def test_authority_counters_reject_negative_values(pool, job_store) -> None:
    """GitLab refresh generations cannot move below their origin."""
    async with pool.acquire() as conn:
        connection_id = await conn.fetchval(
            """
            INSERT INTO agent_gitlab_connections (
                user_id, external_user_id, username, access_token_ciphertext,
                refresh_token_ciphertext, expires_at
            )
            VALUES ($1, 1, 'counter-constraints', 'access', 'refresh', $2)
            RETURNING id
            """,
            "counter-constraints-owner",
            datetime.now(UTC) + timedelta(hours=1),
        )

        with pytest.raises(asyncpg.CheckViolationError):
            await conn.execute(
                "UPDATE agent_gitlab_connections SET refresh_generation = -1 WHERE id = $1",
                connection_id,
            )


# ── 0114_admin_audit_attribution ──────────────────────────────────────
# Revision 0114: the trail's existing rows gain their attribution, and lose only reads.
#
# Rows are written in the shape every earlier release wrote them, under the
# previous revision, then the revision runs. It must drop the polling reads and
# connection checks and nothing else of an administrator's, classify every
# actor, type every target, name the accounts, and turn the sandbox deletion
# worker's per-step rows into one final result against each request.

_ADMIN_AUDIT_ATTRIBUTION_BEFORE = "0113_sandbox_incidents"
_ADMIN_AUDIT_ATTRIBUTION_THIS = "0114_admin_audit_attribution"
_WORKER = "sandbox-deletion-worker"


@pytest.fixture
def _secret(monkeypatch):
    monkeypatch.setenv(account_config.ENV_LOCAL_SESSION_SECRET, LOCAL_SECRET)
    account_config._derived.cache_clear()


async def _legacy(conn, action: str, actor: str, target: str | None, details, success=True) -> None:
    await conn.execute(
        "INSERT INTO agent_admin_audit_log (action, actor_id, admin_ip, target_user_id, details, success) "
        "VALUES ($1, $2, '203.0.113.9', $3, $4::jsonb, $5)",
        action,
        actor,
        target,
        json.dumps(details) if details is not None else None,
        success,
    )


def _deletion(sandbox: str, request: str) -> dict[str, str]:
    return {"sandbox_id": sandbox, "request_id": request, "host": "h"}


async def _seed(conn, admin: str, alice: str) -> None:
    await conn.execute("DELETE FROM agent_admin_audit_log")
    await _legacy(conn, "agent.compute.servers.list", f"admin:{admin}", None, None)
    await _legacy(
        conn, "agent.compute.connection.validate", f"admin:{admin}", None, {"connection_id": "c"}
    )
    await _legacy(conn, "agent.local_account.approve", f"admin:{admin}", alice, {"version": 2})
    await _legacy(conn, "agent.local_account.signup", "anonymous", alice, {"method": "email"})
    await _legacy(conn, "agent.runner_host.drain", "admin-token", None, {"host": "rtx"})
    await _legacy(conn, "agent.runner_host.set_active", "admin-token", None, {"new_host": "rtx2"})
    await _legacy(
        conn, "agent.profiling.start", f"admin:{admin}", None, {"outcome": "refused"}, False
    )
    await _legacy(
        conn, "agent.compute.server.add", f"admin:{admin}", None, {"operation_id": "op-1"}
    )
    await _legacy(conn, "agent.something.retired", "codex-ops-stale-cleanup", None, None)
    # Completed: requested, archived, completed.
    await _legacy(
        conn, "agent.sandbox.delete.requested", f"admin:{admin}", alice, _deletion("s1", "r1")
    )
    await _legacy(conn, "agent.sandbox.delete.archived", _WORKER, alice, _deletion("s1", "r1"))
    await _legacy(conn, "agent.sandbox.delete.completed", _WORKER, alice, _deletion("s1", "r1"))
    # Ran out of retries.
    await _legacy(
        conn, "agent.sandbox.delete.requested", f"admin:{admin}", alice, _deletion("s2", "r2")
    )
    await _legacy(conn, "agent.sandbox.delete.failed", _WORKER, alice, _deletion("s2", "r2"), False)
    await _legacy(
        conn, "agent.sandbox.delete.retry_exhausted", _WORKER, alice, _deletion("s2", "r2")
    )
    # Ran out, then an administrator resumed it: the request failed, the
    # resumption is still running.
    await _legacy(
        conn, "agent.sandbox.delete.requested", f"admin:{admin}", alice, _deletion("s3", "r3")
    )
    await _legacy(
        conn, "agent.sandbox.delete.retry_exhausted", _WORKER, alice, _deletion("s3", "r3")
    )
    await _legacy(
        conn, "agent.sandbox.delete.retry_resumed", f"admin:{admin}", alice, _deletion("s3", "r3")
    )
    # Discarded.
    await _legacy(
        conn, "agent.sandbox.delete.requested", f"admin:{admin}", alice, _deletion("s4", "r4")
    )
    await _legacy(
        conn,
        "agent.sandbox.delete.discarded",
        _WORKER,
        alice,
        _deletion("s4", "r4") | {"host_reclaimed": True},
    )
    # Stopped, resumed, then completed: each row has its own result.
    await _legacy(
        conn, "agent.sandbox.delete.requested", f"admin:{admin}", alice, _deletion("s5", "r5")
    )
    await _legacy(conn, "agent.sandbox.delete.failed", _WORKER, alice, _deletion("s5", "r5"), False)
    await _legacy(
        conn, "agent.sandbox.delete.retry_resumed", f"admin:{admin}", alice, _deletion("s5", "r5")
    )
    await _legacy(
        conn,
        "agent.sandbox.delete.completed",
        _WORKER,
        alice,
        _deletion("s5", "r5") | {"archive_key": "s3://b/k"},
    )
    # A worker row no request names stays.
    await _legacy(conn, "agent.sandbox.delete.completed", _WORKER, alice, _deletion("s9", "r9"))


async def _results(conn) -> dict[tuple[str, str], tuple[str, dict]]:
    """Each request or resumption's final result, by (action suffix, request)."""
    return {
        (row["action"].rsplit(".", 1)[1], row["request_id"]): (
            row["outcome"],
            json.loads(row["details"]),
        )
        for row in await conn.fetch(
            "SELECT l.action, l.correlation_id AS request_id, r.outcome, r.details "
            "FROM agent_admin_audit_outcomes r JOIN agent_admin_audit_log l ON l.id = r.event_id"
        )
    }


@pytest.mark.usefixtures("_secret")
async def test_existing_rows_gain_attribution_and_worker_steps_become_results(store) -> None:
    admin = await make_account(store, "juncheng@example.edu", admission="approved", admin=True)
    alice = await make_account(store, "alice@example.edu", admission="approved")
    config = db_config()
    downgrade_to(config, _ADMIN_AUDIT_ATTRIBUTION_BEFORE)
    conn = await asyncpg.connect(**config)
    try:
        await _seed(conn, admin, alice)
    finally:
        await conn.close()

    apply_migrations(config, _ADMIN_AUDIT_ATTRIBUTION_THIS)
    conn = await asyncpg.connect(**config)
    try:
        rows = {
            (row["action"], row["details"] and json.loads(row["details"]).get("request_id")): row
            for row in await conn.fetch("SELECT * FROM agent_admin_audit_log ORDER BY id")
        }
        results = await _results(conn)
    finally:
        await conn.close()

    actions = [action for action, _ in rows]
    assert "agent.compute.servers.list" not in actions
    assert "agent.compute.connection.validate" not in actions
    # Only the unmatched worker row is left of the worker's.
    assert [key for key, row in rows.items() if row["actor_id"] == _WORKER] == [
        ("agent.sandbox.delete.completed", "r9")
    ]
    assert results == {
        ("requested", "r1"): ("applied", {}),
        ("requested", "r2"): ("failed", {}),
        ("requested", "r3"): ("failed", {}),
        ("requested", "r4"): ("applied", {"host_reclaimed": True}),
        ("requested", "r5"): ("failed", {}),
        ("retry_resumed", "r5"): ("applied", {"archive_key": "s3://b/k"}),
    }

    approve = rows[("agent.local_account.approve", None)]
    assert approve["actor_type"] == "admin"
    assert approve["actor_label"] == "juncheng@example.edu"
    assert (approve["target_type"], approve["target_id"]) == ("account", alice)
    assert approve["subject_label"] == approve["target_label"] == "alice@example.edu"
    assert approve["outcome"] == "applied"

    signup = rows[("agent.local_account.signup", None)]
    assert (signup["actor_type"], signup["actor_label"]) == ("anonymous", None)

    drain = rows[("agent.runner_host.drain", None)]
    assert (drain["actor_type"], drain["target_type"], drain["target_id"]) == (
        "break_glass",
        "host",
        "rtx",
    )
    assert rows[("agent.runner_host.set_active", None)]["target_id"] == "rtx2"
    assert rows[("agent.profiling.start", None)]["outcome"] == "refused"

    add = rows[("agent.compute.server.add", None)]
    assert (add["target_type"], add["outcome"], add["correlation_id"]) == (
        "compute_operation",
        "requested",
        "op-1",
    )
    retired = rows[("agent.something.retired", None)]
    assert (retired["actor_type"], retired["target_type"]) == ("service", "unknown")

    delete = rows[("agent.sandbox.delete.requested", "r1")]
    assert (delete["target_type"], delete["target_id"], delete["outcome"]) == (
        "sandbox",
        "s1",
        "requested",
    )
    assert delete["subject_label"] == "alice@example.edu"


@pytest.mark.usefixtures("_secret")
async def test_the_downgrade_drops_the_attribution_and_keeps_the_rows(store) -> None:
    config = db_config()
    conn = await asyncpg.connect(**config)
    try:
        await conn.execute("DELETE FROM agent_admin_audit_outcomes")
        await conn.execute("DELETE FROM agent_admin_audit_log")
    finally:
        await conn.close()
    downgrade_to(config, _ADMIN_AUDIT_ATTRIBUTION_THIS)
    conn = await asyncpg.connect(**config)
    try:
        await _legacy(conn, "agent.runner_host.drain", "admin-token", None, {"host": "rtx"})
    finally:
        await conn.close()
    downgrade_to(config, _ADMIN_AUDIT_ATTRIBUTION_BEFORE)
    conn = await asyncpg.connect(**config)
    try:
        columns = {
            row["column_name"]
            for row in await conn.fetch(
                "SELECT column_name FROM information_schema.columns "
                "WHERE table_name = 'agent_admin_audit_log'"
            )
        }
        assert not {"actor_type", "target_type", "outcome", "correlation_id"} & columns
        assert await conn.fetchval("SELECT to_regclass('agent_admin_audit_outcomes')") is None
        assert await conn.fetchval("SELECT count(*) FROM agent_admin_audit_log") == 1
    finally:
        await conn.close()
    apply_migrations(config)


# ── 0119_drop_account_provisioning ────────────────────────────────────
# ``0119_drop_account_provisioning`` against a real database.
#
# It drops the two provisioning tables and takes the four provisioning settings
# out of the stored document, the secret among them, leaving every other
# setting as it was. A downgrade puts the tables back empty.

_ACCOUNT_PROVISIONING_WITHDRAWAL_BEFORE = "0118_operator_model_connections"
_TABLES = ("agent_account_provisioning", "agent_account_provisioning_activation")
_WITHDRAWN = {
    "accounts.inference_provisioning_enabled": True,
    "accounts.inference_provisioning_api_url": "https://inference.example",
    "accounts.inference_provisioning_web_url": "https://inference.example",
    "accounts.inference_provisioning_dispatch_token": {"ciphertext": "sealed"},
}
_KEPT = {"log_level": "INFO"}


async def _present(pool: asyncpg.Pool) -> set[str]:
    async with pool.acquire() as conn:
        rows = await conn.fetch(
            "SELECT tablename FROM pg_tables WHERE tablename = ANY($1::text[])", list(_TABLES)
        )
    return {row["tablename"] for row in rows}


async def _settings(pool: asyncpg.Pool) -> tuple[int, dict] | None:
    async with pool.acquire() as conn:
        row = await conn.fetchrow('SELECT revision, "values" FROM agent_settings WHERE id')
    return None if row is None else (int(row["revision"]), json.loads(row["values"]))


async def _store(pool: asyncpg.Pool, saved: tuple[int, dict] | None) -> None:
    async with pool.acquire() as conn:
        await conn.execute("DELETE FROM agent_settings")
        if saved is not None:
            await conn.execute(
                'INSERT INTO agent_settings (id, revision, "values") VALUES (TRUE, $1, $2::jsonb)',
                saved[0],
                json.dumps(saved[1]),
            )


@pytest.mark.asyncio
async def test_the_tables_and_the_stored_settings_go_and_nothing_else_does(pool) -> None:
    config = db_config()
    assert await _present(pool) == set()
    before = await _settings(pool)
    try:
        downgrade_to(config, _ACCOUNT_PROVISIONING_WITHDRAWAL_BEFORE)
        assert await _present(pool) == set(_TABLES)
        async with pool.acquire() as conn:
            await conn.execute(
                "INSERT INTO agent_account_provisioning (account_id, state) VALUES ('u1', 'invited')"
            )
        await _store(pool, (7, {**_KEPT, **_WITHDRAWN}))

        apply_migrations(config, "head")

        assert await _present(pool) == set()
        # A new revision, so a running process adopts the document without them.
        assert await _settings(pool) == (8, _KEPT)

        # A document that never held them is left exactly as it was.
        downgrade_to(config, _ACCOUNT_PROVISIONING_WITHDRAWAL_BEFORE)
        await _store(pool, (3, _KEPT))
        apply_migrations(config, "head")
        assert await _settings(pool) == (3, _KEPT)
    finally:
        apply_migrations(config, "head")
        await _store(pool, before)


@pytest.mark.asyncio
async def test_a_downgrade_puts_the_tables_back_empty(pool) -> None:
    config = db_config()
    try:
        downgrade_to(config, _ACCOUNT_PROVISIONING_WITHDRAWAL_BEFORE)
        assert await _present(pool) == set(_TABLES)
        async with pool.acquire() as conn:
            assert await conn.fetchval("SELECT count(*) FROM agent_account_provisioning") == 0
            # The shape the release that wrote them expects.
            with pytest.raises(asyncpg.CheckViolationError):
                await conn.execute(
                    "INSERT INTO agent_account_provisioning (account_id, state) "
                    "VALUES ('u1', 'unknown')"
                )
    finally:
        apply_migrations(config, "head")
    assert await _present(pool) == set()


# ── 0126_drop_audit_rollout_trigger ───────────────────────────────────
# ``0126_drop_audit_rollout_trigger`` against a real database.
#
# The trigger and its function go. A row the trigger left without attribution
# gets the one ``0114`` gave an undeclared action, a row with its own keeps it,
# and the three columns become ``NOT NULL``. The downgrade makes them nullable
# again and brings the trigger back as ``0114`` made it, so the upgrade runs
# again from there.

#: The revision before the one that added the trigger: upgrading from it adds it again.
_BEFORE_TRIGGER = "0113_sandbox_incidents"
_AUDIT_ROLLOUT_TRIGGER_BEFORE = "0125_admin_sandbox_marker_guard"
_AUDIT_ROLLOUT_TRIGGER_THIS = "0126_drop_audit_rollout_trigger"
_TRIGGER = "agent_admin_audit_attribute_legacy"
_COLUMNS = ("target_type", "target_id", "outcome")


async def _trigger_and_function(conn: asyncpg.Connection) -> tuple[bool, bool]:
    trigger = await conn.fetchval(
        "SELECT EXISTS (SELECT 1 FROM pg_trigger WHERE tgname = $1)", _TRIGGER
    )
    function = await conn.fetchval(f"SELECT to_regprocedure('{_TRIGGER}()') IS NOT NULL")
    return trigger, function


async def _definitions(conn: asyncpg.Connection) -> tuple[str | None, str | None]:
    """The trigger's and the function's definitions, as Postgres prints them."""
    trigger = await conn.fetchval(
        "SELECT pg_get_triggerdef(oid) FROM pg_trigger WHERE tgname = $1", _TRIGGER
    )
    function = await conn.fetchval(
        "SELECT pg_get_functiondef(to_regprocedure($1))", f"{_TRIGGER}()"
    )
    return trigger, function


async def _nullable(conn: asyncpg.Connection) -> dict[str, bool]:
    rows = await conn.fetch(
        "SELECT column_name, is_nullable FROM information_schema.columns "
        "WHERE table_name = 'agent_admin_audit_log' AND column_name = ANY($1::text[])",
        list(_COLUMNS),
    )
    return {row["column_name"]: row["is_nullable"] == "YES" for row in rows}


async def _insert(
    conn: asyncpg.Connection,
    action: str,
    *,
    subject: str | None = None,
    details: dict[str, Any] | None = None,
    success: bool = True,
    attribution: tuple[str, str, str] | None = None,
) -> None:
    target_type, target_id, outcome = attribution or (None, None, None)
    await conn.execute(
        "INSERT INTO agent_admin_audit_log (action, actor_id, admin_ip, target_user_id, "
        "details, success, target_type, target_id, outcome) "
        "VALUES ($1, 'admin-token', '203.0.113.9', $2, $3::jsonb, $4, $5, $6, $7)",
        action,
        subject,
        None if details is None else json.dumps(details),
        success,
        target_type,
        target_id,
        outcome,
    )


async def test_the_trigger_goes_and_what_it_left_is_attributed(store) -> None:
    config = db_config()
    downgrade_to(config, _AUDIT_ROLLOUT_TRIGGER_BEFORE)
    try:
        conn = await asyncpg.connect(**config)
        try:
            assert await _trigger_and_function(conn) == (True, True)
            await conn.execute("DELETE FROM agent_admin_audit_log")
            # The rows a failing trigger let through: written with it out of the way.
            await conn.execute(f"ALTER TABLE agent_admin_audit_log DISABLE TRIGGER {_TRIGGER}")
            await _insert(conn, "agent.runner_host.drain", details={"host": "rtx"})
            await _insert(conn, "agent.local_account.approve", subject="acct-7", success=False)
            await _insert(
                conn, "agent.profiling.start", details={"outcome": "refused"}, success=False
            )
            await _insert(
                conn,
                "agent.runner_host.undrain",
                details={"host": "rtx"},
                attribution=("host", "rtx", "applied"),
            )
            await conn.execute(f"ALTER TABLE agent_admin_audit_log ENABLE TRIGGER {_TRIGGER}")
        finally:
            await conn.close()

        apply_migrations(config, _AUDIT_ROLLOUT_TRIGGER_THIS)

        conn = await asyncpg.connect(**config)
        try:
            assert await _trigger_and_function(conn) == (False, False)
            rows = {
                row["action"]: (row["target_type"], row["target_id"], row["outcome"])
                for row in await conn.fetch(
                    "SELECT action, target_type, target_id, outcome FROM agent_admin_audit_log"
                )
            }
            assert await _nullable(conn) == dict.fromkeys(_COLUMNS, False)
            with pytest.raises(asyncpg.NotNullViolationError):
                await _insert(conn, "agent.runner_host.drain", details={"host": "rtx"})
        finally:
            await conn.close()
        assert rows == {
            "agent.runner_host.drain": ("unknown", "unknown", "applied"),
            "agent.local_account.approve": ("unknown", "acct-7", "failed"),
            "agent.profiling.start": ("unknown", "unknown", "refused"),
            "agent.runner_host.undrain": ("host", "rtx", "applied"),
        }
    finally:
        apply_migrations(config)


async def test_the_downgrade_allows_nulls_again_and_brings_the_trigger_back(store) -> None:
    config = db_config()
    # The trigger and its function as 0114 makes them, for the downgrade to match.
    downgrade_to(config, _BEFORE_TRIGGER)
    apply_migrations(config, _AUDIT_ROLLOUT_TRIGGER_BEFORE)
    try:
        conn = await asyncpg.connect(**config)
        try:
            made = await _definitions(conn)
        finally:
            await conn.close()
        assert all(made)
        apply_migrations(config, _AUDIT_ROLLOUT_TRIGGER_THIS)

        downgrade_to(config, _AUDIT_ROLLOUT_TRIGGER_BEFORE)

        conn = await asyncpg.connect(**config)
        try:
            assert await _definitions(conn) == made
            assert await _nullable(conn) == dict.fromkeys(_COLUMNS, True)
            await conn.execute("DELETE FROM agent_admin_audit_log")
            # It attributes a row written without attribution, from 0114's frozen table.
            await _insert(conn, "agent.runner_host.drain", details={"host": "rtx"})
            row = await conn.fetchrow(
                "SELECT target_type, target_id, outcome FROM agent_admin_audit_log"
            )
            assert row is not None
            assert tuple(row) == ("host", "rtx", "applied")
        finally:
            await conn.close()

        # The upgrade finds what it drops.
        apply_migrations(config, _AUDIT_ROLLOUT_TRIGGER_THIS)

        conn = await asyncpg.connect(**config)
        try:
            assert await _trigger_and_function(conn) == (False, False)
            assert await _nullable(conn) == dict.fromkeys(_COLUMNS, False)
        finally:
            await conn.close()
    finally:
        apply_migrations(config)

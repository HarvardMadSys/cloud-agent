"""``0132_drop_retired_schema`` against a real database.

It settles the two kinds of row only an earlier release produced, drops the
schema of the retired publisher, Gateway grants and ledger, user-run MCP
connectors and three unread tables, and changes nothing else. The downgrade
puts every object back as the chain left it, empty.
"""

from __future__ import annotations

from typing import TYPE_CHECKING, Any

import pytest
from tests.integration.storage.test_agent_job_store import pool as pool
from tests.integration.storage.test_schema_upgrade import _db_config
from tests.support.migrations import apply_migrations, downgrade_to

if TYPE_CHECKING:
    import asyncpg

pytestmark = pytest.mark.dbtest

_BEFORE = "0131_thread_stats_resume_state"
_THIS = "0132_drop_retired_schema"
_USER = "user-retired-schema"

_DROPPED_TABLES = (
    "agent_sandbox_snapshots",
    "agent_snapshot_jobs",
    "agent_attempt_ledger",
    "agent_pr_archive_checks",
    "agent_user_model_preferences",
    "agent_mcp_catalog_cache",
    "agent_mcp_legacy_bindings",
    "agent_mcp_connector_connections",
    "agent_mcp_connectors",
)
_DROPPED_COLUMNS = (
    ("agent_attempts", "grant_id"),
    ("agent_jobs", "published_commit_sha"),
    ("agent_mcp_connections", "connector_id"),
    ("agent_session_forks", "previous_source_grant_id"),
    ("agent_session_forks", "previous_target_grant_id"),
    ("agent_thread_sandbox_memberships", "residency_grant_id"),
    ("agent_thread_sandbox_memberships", "residency_binding_id"),
)
_DROPPED_FUNCTIONS = (
    "agent_notify_publication_changed",
    "agent_notify_background_snapshot_state",
    "agent_wake_background_from_trigger",
    "agent_notify_background",
    "agent_notify_usage_changed",
)
#: Every table whose columns, constraints, indexes or triggers the revision
#: changes, for the catalog the downgrade must restore.
_TOUCHED_TABLES = (
    *_DROPPED_TABLES,
    "agent_attempts",
    "agent_jobs",
    "agent_mcp_connections",
    "agent_sandboxes",
    "agent_session_forks",
    "agent_thread_sandbox_memberships",
)


async def _thread(conn: asyncpg.Connection, name: str, *, goal: bool = False) -> str:
    thread_id = f"athr_retired_{name}"
    await conn.execute(
        "INSERT INTO agent_threads (id, user_id, repo, title, title_source, execution_profile, "
        "goal_id, goal_objective, goal_state) "
        "VALUES ($1, $2, 'owner/repo', 'Retired', 'fallback', 'trusted-v1', $3, $4, $5)",
        thread_id,
        _USER,
        f"agoal_retired_{name}" if goal else None,
        "ship the export" if goal else None,
        "active" if goal else None,
    )
    return thread_id


async def _job(
    conn: asyncpg.Connection,
    thread_id: str,
    turn_no: int,
    state: str,
    *,
    parent_job_id: str | None = None,
) -> str:
    job_id = f"{thread_id.replace('athr_', 'ajob_')}_{turn_no}"
    await conn.execute(
        "INSERT INTO agent_jobs (id, thread_id, turn_no, user_id, task_prompt, runtime, model, "
        "state, parent_job_id, native_turn_no) "
        "VALUES ($1, $2, $3, $4, 'go', 'codex', 'm', $5, $6, $7)",
        job_id,
        thread_id,
        turn_no,
        _USER,
        state,
        parent_job_id,
        turn_no if state == "succeeded" else None,
    )
    return job_id


async def _snapshot(conn: asyncpg.Connection, name: str, *, purpose: str) -> str:
    """A ready snapshot whose run had ``purpose``, as an earlier release saved a test's."""
    binding_id = f"bind-retired-{name}"
    run_id = f"run-retired-{name}"
    snapshot_id = (name.encode().hex() + "0" * 32)[:32]
    await conn.execute(
        "INSERT INTO agent_environment_bindings (id, user_id) VALUES ($1, $2)", binding_id, _USER
    )
    await conn.execute(
        "INSERT INTO agent_environment_runs (id, user_id, repo, base_sha, binding_id, purpose) "
        "VALUES ($1, $2, 'owner/repo', $3, $4, $5)",
        run_id,
        _USER,
        "a" * 40,
        binding_id,
        purpose,
    )
    await conn.execute(
        """
        INSERT INTO agent_environment_snapshots
            (id, user_id, environment_id, revision, setup_fingerprint, state, run_id,
             object_key, sha256, size_bytes, base_image, source_sha, ready_at)
        VALUES ($1, $2, 'env-retired', 1, $3, 'ready', $4,
                'objects/retired', $5, 1, 'image', $6, NOW())
        """,
        snapshot_id,
        _USER,
        "f" * 64,
        run_id,
        "e" * 64,
        "a" * 40,
    )
    return snapshot_id


async def _store_as_before(pool: asyncpg.Pool) -> dict[str, str]:
    """The rows only an earlier release produced, and their neighbours that stay."""
    async with pool.acquire() as conn:
        stranded = await _thread(conn, "stranded", goal=True)
        parent = await _job(conn, stranded, 1, "succeeded")
        queued = await _job(conn, stranded, 2, "queued", parent_job_id=parent)
        failed_first = await _thread(conn, "failed_first", goal=True)
        failed_parent = await _job(conn, failed_first, 1, "failed")
        retry = await _job(conn, failed_first, 2, "queued", parent_job_id=failed_parent)
        return {
            "stranded": stranded,
            "queued": queued,
            "failed_first": failed_first,
            "retry": retry,
            "saved_by_test": await _snapshot(conn, "test", purpose="test"),
            "prebuilt": await _snapshot(conn, "prebuild", purpose="prebuild"),
        }


async def _clean_up(pool: asyncpg.Pool) -> None:
    async with pool.acquire() as conn:
        await conn.execute("DELETE FROM agent_environment_snapshots WHERE user_id = $1", _USER)
        await conn.execute("DELETE FROM agent_environment_runs WHERE user_id = $1", _USER)
        await conn.execute("DELETE FROM agent_environment_bindings WHERE user_id = $1", _USER)
        await conn.execute("DELETE FROM agent_jobs WHERE user_id = $1", _USER)
        await conn.execute("DELETE FROM agent_threads WHERE user_id = $1", _USER)


async def _catalog(conn: asyncpg.Connection) -> dict[str, set[Any]]:
    """What the revision changes, as Postgres describes it, independent of order."""
    tables = list(_TOUCHED_TABLES)
    columns = await conn.fetch(
        "SELECT table_name, column_name, data_type, is_nullable, column_default "
        "FROM information_schema.columns WHERE table_schema = 'public' AND table_name = ANY($1)",
        tables,
    )
    constraints = await conn.fetch(
        "SELECT conrelid::regclass::text AS owner, conname, pg_get_constraintdef(oid) AS definition "
        "FROM pg_constraint WHERE conrelid::regclass::text = ANY($1)",
        tables,
    )
    indexes = await conn.fetch(
        "SELECT indexname, indexdef FROM pg_indexes "
        "WHERE schemaname = 'public' AND tablename = ANY($1)",
        tables,
    )
    triggers = await conn.fetch(
        "SELECT tgname, pg_get_triggerdef(oid) AS definition FROM pg_trigger "
        "WHERE NOT tgisinternal AND tgrelid::regclass::text = ANY($1)",
        tables,
    )
    functions = await conn.fetch(
        "SELECT proname, pg_get_function_arguments(oid) AS arguments, "
        "regexp_replace(btrim(prosrc), '\\s+', ' ', 'g') AS body "
        "FROM pg_proc WHERE proname = ANY($1)",
        list(_DROPPED_FUNCTIONS),
    )
    return {
        "columns": {tuple(row) for row in columns},
        "constraints": {tuple(row) for row in constraints},
        "indexes": {tuple(row) for row in indexes},
        "triggers": {tuple(row) for row in triggers},
        "functions": {tuple(row) for row in functions},
    }


@pytest.mark.asyncio
async def test_the_retired_rows_are_settled_and_the_retired_schema_is_gone(pool) -> None:
    config = _db_config()
    downgrade_to(config, _BEFORE)
    try:
        stored = await _store_as_before(pool)

        apply_migrations(config, _THIS)

        async with pool.acquire() as conn:
            queued = await conn.fetchrow(
                "SELECT state, detail FROM agent_jobs WHERE id = $1", stored["queued"]
            )
            assert dict(queued) == {
                "state": "failed",
                "detail": "not run because its parent predates retained-session continuity",
            }
            goal = await conn.fetchrow(
                "SELECT goal_state, goal_pause_reason FROM agent_threads WHERE id = $1",
                stored["stranded"],
            )
            assert dict(goal) == {"goal_state": "paused", "goal_pause_reason": "context_lost"}
            # A follow-up of a turn that did not succeed is claimable: it stays.
            assert (
                await conn.fetchval("SELECT state FROM agent_jobs WHERE id = $1", stored["retry"])
                == "queued"
            )
            assert (
                await conn.fetchval(
                    "SELECT goal_state FROM agent_threads WHERE id = $1", stored["failed_first"]
                )
                == "active"
            )
            snapshots = {
                row["id"]: (row["state"], row["detail"])
                for row in await conn.fetch(
                    "SELECT id, state, detail FROM agent_environment_snapshots WHERE user_id = $1",
                    _USER,
                )
            }
            assert snapshots == {
                stored["saved_by_test"]: ("deleting", "Saved by an environment test"),
                stored["prebuilt"]: ("ready", None),
            }

            for table in _DROPPED_TABLES:
                assert await conn.fetchval("SELECT to_regclass($1)", table) is None, table
            for table, column in _DROPPED_COLUMNS:
                assert not await conn.fetchval(
                    "SELECT EXISTS (SELECT 1 FROM information_schema.columns "
                    "WHERE table_schema = 'public' AND table_name = $1 AND column_name = $2)",
                    table,
                    column,
                ), (table, column)
            assert (
                await conn.fetch(
                    "SELECT proname FROM pg_proc WHERE proname = ANY($1)",
                    list(_DROPPED_FUNCTIONS),
                )
                == []
            )
            # Nothing is left that notifies the channel no process listens on.
            assert (
                await conn.fetch(
                    "SELECT proname FROM pg_proc p JOIN pg_namespace n ON n.oid = p.pronamespace "
                    "WHERE n.nspname = 'public' AND p.prosrc LIKE '%agent_background_work%'"
                )
                == []
            )
    finally:
        apply_migrations(config)
        await _clean_up(pool)


@pytest.mark.asyncio
async def test_the_downgrade_restores_what_the_chain_left(pool) -> None:
    config = _db_config()
    downgrade_to(config, _BEFORE)
    try:
        async with pool.acquire() as conn:
            before = await _catalog(conn)
        assert len(before["functions"]) == len(_DROPPED_FUNCTIONS)

        apply_migrations(config, _THIS)
        downgrade_to(config, _BEFORE)

        async with pool.acquire() as conn:
            assert await _catalog(conn) == before
    finally:
        apply_migrations(config)


@pytest.mark.asyncio
async def test_a_downgrade_leaves_the_settled_rows_settled(pool) -> None:
    config = _db_config()
    downgrade_to(config, _BEFORE)
    try:
        stored = await _store_as_before(pool)
        apply_migrations(config, _THIS)

        downgrade_to(config, _BEFORE)

        async with pool.acquire() as conn:
            assert (
                await conn.fetchval("SELECT state FROM agent_jobs WHERE id = $1", stored["queued"])
                == "failed"
            )
            assert (
                await conn.fetchval(
                    "SELECT state FROM agent_environment_snapshots WHERE id = $1",
                    stored["saved_by_test"],
                )
                == "deleting"
            )
    finally:
        apply_migrations(config)
        await _clean_up(pool)

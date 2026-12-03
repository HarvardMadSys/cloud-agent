"""Tests of the revisions that change MCP connections and provided models.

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
from tests.support.db import db_config, reset_agent_tables
from tests.support.mcp_connectors import insert_connector
from tests.support.migrations import apply_migrations, downgrade_to

from cloud_agent.schemas.admin_observability import RunFilters
from cloud_agent.storage.assembly import Storage
from cloud_agent.storage.repositories.admin.runs import PostgresAdminRunQueries

pytestmark = [pytest.mark.dbtest, pytest.mark.asyncio]


# ── Shared by more than one revision's tests ──────────────────────────

_OWNER = "user-owner"


# ── 0058_mcp_connector_invariant ──────────────────────────────────────
# The MCP connector route and reverse authorization stay singular and aligned.

_MCP_CONNECTOR_INVARIANT_BEFORE = "0057_admin_sandbox_trajectory"
_MCP_CONNECTOR_INVARIANT_THIS = "0058_mcp_connector_invariant"
_OTHER = "user-other"
_PRESERVED_AUTHORIZED_AT = datetime(2001, 2, 3, 4, 5, 6, tzinfo=UTC)


async def _local_connection(
    pool: asyncpg.Pool,
    *,
    label: str,
    connector_id: int | None = None,
) -> dict:
    """Create one connector-routed connection as that release's repository did.

    Its route and the connector's authorization were written together; the
    repository no longer writes either, so the rows are inserted directly.
    """
    async with pool.acquire() as conn, conn.transaction():
        row = await conn.fetchrow(
            """
            INSERT INTO agent_mcp_connections
                (user_id, label, transport, location, launch_spec, auth_kind, auth_config,
                 connector_id)
            VALUES ($1, $2, 'stdio', 'user-connector', $3::jsonb, 'none', '{}'::jsonb, $4)
            RETURNING id
            """,
            _OWNER,
            label,
            '{"command": "mcp-server", "args": [], "env": {}, "mounts": []}',
            connector_id,
        )
        if connector_id is not None:
            await conn.execute(
                "INSERT INTO agent_mcp_connector_connections (connector_id, connection_id) "
                "VALUES ($1, $2)",
                connector_id,
                row["id"],
            )
    return dict(row)


async def _remote_connection(store: Storage, *, label: str) -> dict:
    """Create one remote connection before corrupting its connector route."""
    return await store.mcp.create_mcp_connection(
        user_id=_OWNER,
        label=label,
        transport="streamable-http",
        location="remote",
        url=f"https://{label.lower().replace(' ', '-')}.example.com/mcp",
        launch_spec=None,
        auth_kind="none",
        auth_config={},
    )


@pytest.mark.asyncio
async def test_migration_repairs_routes_and_preserves_only_the_canonical_pair(job_pool) -> None:
    """0058 backfills valid authority and removes every stale alternative."""
    config = db_config()
    downgrade_to(config, _MCP_CONNECTOR_INVARIANT_BEFORE)
    store = Storage(job_pool)

    canonical = await insert_connector(job_pool, user_id=_OWNER, name="Canonical")
    extra = await insert_connector(job_pool, user_id=_OWNER, name="Extra")
    wrong_owner = await insert_connector(job_pool, user_id=_OTHER, name="Other owner's")
    revoked = await insert_connector(job_pool, user_id=_OWNER, name="Revoked", revoked=True)

    valid = await _local_connection(
        job_pool, label="Valid canonical", connector_id=int(canonical["id"])
    )
    missing = await _local_connection(job_pool, label="Valid missing mapping")
    remote = await _remote_connection(store, label="Invalid remote")
    foreign = await _local_connection(job_pool, label="Invalid owner")
    revoked_route = await _local_connection(job_pool, label="Invalid revoked")
    deleted = await _local_connection(job_pool, label="Invalid deleted")
    no_route = await _local_connection(job_pool, label="No route")

    async with job_pool.acquire() as conn:
        await conn.execute(
            """
            UPDATE agent_mcp_connector_connections
            SET authorized_at = $3
            WHERE connector_id = $1 AND connection_id = $2
            """,
            canonical["id"],
            valid["id"],
            _PRESERVED_AUTHORIZED_AT,
        )
        # The historical composite primary key permits two connectors to
        # authorize one singly-routed connection.
        await conn.execute(
            """
            INSERT INTO agent_mcp_connector_connections (connector_id, connection_id)
            VALUES ($1, $2)
            """,
            extra["id"],
            valid["id"],
        )
        await conn.execute(
            """
            UPDATE agent_mcp_connections
            SET connector_id = CASE id
                WHEN $1 THEN $7
                WHEN $2 THEN $7
                WHEN $3 THEN $8
                WHEN $4 THEN $9
                WHEN $5 THEN $7
                ELSE connector_id
            END,
            deleted_at = CASE WHEN id = $5 THEN clock_timestamp() ELSE deleted_at END
            WHERE id = ANY($6::bigint[])
            """,
            missing["id"],
            remote["id"],
            foreign["id"],
            revoked_route["id"],
            deleted["id"],
            [
                missing["id"],
                remote["id"],
                foreign["id"],
                revoked_route["id"],
                deleted["id"],
            ],
            canonical["id"],
            wrong_owner["id"],
            revoked["id"],
        )
        await conn.executemany(
            """
            INSERT INTO agent_mcp_connector_connections (connector_id, connection_id)
            VALUES ($1, $2)
            """,
            [
                (canonical["id"], remote["id"]),
                (wrong_owner["id"], foreign["id"]),
                (revoked["id"], revoked_route["id"]),
                (canonical["id"], deleted["id"]),
                (extra["id"], no_route["id"]),
            ],
        )
        before_invalid = {
            int(row["id"]): (int(row["config_revision"]), int(row["authorization_epoch"]))
            for row in await conn.fetch(
                """
                SELECT id, config_revision, authorization_epoch
                FROM agent_mcp_connections
                WHERE id = ANY($1::bigint[])
                """,
                [remote["id"], foreign["id"], revoked_route["id"], deleted["id"]],
            )
        }

    try:
        apply_migrations(config, _MCP_CONNECTOR_INVARIANT_THIS)

        async with job_pool.acquire() as conn:
            rows = {
                int(row["id"]): row
                for row in await conn.fetch(
                    """
                    SELECT id, connector_id, config_revision, authorization_epoch
                    FROM agent_mcp_connections
                    WHERE id = ANY($1::bigint[])
                    """,
                    [
                        valid["id"],
                        missing["id"],
                        remote["id"],
                        foreign["id"],
                        revoked_route["id"],
                        deleted["id"],
                        no_route["id"],
                    ],
                )
            }
            mappings = await conn.fetch(
                """
                SELECT connector_id, connection_id, authorized_at
                FROM agent_mcp_connector_connections
                ORDER BY connection_id, connector_id
                """
            )
            constraint = await conn.fetchval(
                """
                SELECT COUNT(*)
                FROM pg_constraint
                WHERE conname = 'uq_agent_mcp_connector_connections_connection'
                """
            )

            with pytest.raises(asyncpg.UniqueViolationError):
                await conn.execute(
                    """
                    INSERT INTO agent_mcp_connector_connections (connector_id, connection_id)
                    VALUES ($1, $2)
                    """,
                    extra["id"],
                    valid["id"],
                )

        assert rows[int(valid["id"])]["connector_id"] == canonical["id"]
        assert rows[int(missing["id"])]["connector_id"] == canonical["id"]
        assert rows[int(no_route["id"])]["connector_id"] is None
        for invalid in (remote, foreign, revoked_route, deleted):
            row = rows[int(invalid["id"])]
            assert row["connector_id"] is None
            old_revision, old_epoch = before_invalid[int(invalid["id"])]
            assert row["config_revision"] == old_revision + 1
            assert row["authorization_epoch"] == old_epoch + 1

        assert [
            (row["connector_id"], row["connection_id"], row["authorized_at"]) for row in mappings
        ] == [
            (canonical["id"], valid["id"], _PRESERVED_AUTHORIZED_AT),
            (canonical["id"], missing["id"], mappings[1]["authorized_at"]),
        ]
        assert constraint == 1

        downgrade_to(config, _MCP_CONNECTOR_INVARIANT_BEFORE)
        async with job_pool.acquire() as conn:
            constraint_after_downgrade = await conn.fetchval(
                """
                SELECT COUNT(*)
                FROM pg_constraint
                WHERE conname = 'uq_agent_mcp_connector_connections_connection'
                """
            )
            still_repaired = await conn.fetchval(
                "SELECT connector_id FROM agent_mcp_connections WHERE id = $1",
                remote["id"],
            )
        assert constraint_after_downgrade == 0
        assert still_repaired is None
    finally:
        apply_migrations(config)


# ── 0061_mcp_catalog_sync_fence ───────────────────────────────────────
# The fenced MCP catalog cache stays safe across a rolling schema change.

_PREVIOUS = "0060_admin_sandbox_discard"


async def test_fenced_cache_migration_preserves_legacy_snapshot_both_directions(job_pool) -> None:
    """Old and new processes use isolated tables without losing the last snapshot."""
    config = db_config()
    downgrade_to(config, _PREVIOUS)
    legacy_time = datetime(2025, 1, 2, 3, 4, 5, tzinfo=UTC)
    fenced_time = datetime(2025, 2, 3, 4, 5, 6, tzinfo=UTC)
    try:
        async with job_pool.acquire() as conn:
            await conn.execute(
                """INSERT INTO agent_mcp_catalog_cache (singleton, entries, synced_at)
                   VALUES (TRUE, '[{"name":"com.example/legacy"}]'::jsonb, $1)""",
                legacy_time,
            )
        # Up to 0061 only: 0128 drops the cache 0061 kept beside the snapshot.
        apply_migrations(config, "0061_mcp_catalog_sync_fence")
        async with job_pool.acquire() as conn:
            copied = await conn.fetchrow(
                """SELECT entries, synced_at, registry_url, settings_revision, generation
                   FROM agent_mcp_catalog_snapshots WHERE singleton = TRUE"""
            )
            assert copied is not None
            assert copied["entries"] == '[{"name": "com.example/legacy"}]'
            assert copied["synced_at"] == legacy_time
            assert copied["registry_url"] is None
            assert copied["settings_revision"] is None
            assert copied["generation"] == 0
            await conn.execute(
                """UPDATE agent_mcp_catalog_snapshots
                   SET entries = '[{"name":"com.example/fenced"}]'::jsonb,
                       synced_at = $1,
                       registry_url = 'https://registry.example',
                       settings_revision = 7,
                       generation = 9
                   WHERE singleton = TRUE""",
                fenced_time,
            )
            # A process from the prior release still targets only the legacy
            # table, so its later write cannot corrupt the fenced snapshot.
            await conn.execute(
                """UPDATE agent_mcp_catalog_cache
                   SET entries = '[{"name":"com.example/rolling-writer"}]'::jsonb,
                       synced_at = NOW()
                   WHERE singleton = TRUE"""
            )
            assert (
                await conn.fetchval(
                    "SELECT entries FROM agent_mcp_catalog_snapshots WHERE singleton = TRUE"
                )
                == '[{"name": "com.example/fenced"}]'
            )
        downgrade_to(config, _PREVIOUS)
        async with job_pool.acquire() as conn:
            restored = await conn.fetchrow(
                """SELECT entries, synced_at FROM agent_mcp_catalog_cache
                   WHERE singleton = TRUE"""
            )
        assert restored is not None
        assert restored["entries"] == '[{"name": "com.example/fenced"}]'
        assert restored["synced_at"] == fenced_time
    finally:
        apply_migrations(config)
        async with job_pool.acquire() as conn:
            await reset_agent_tables(conn)


# ── 0115_mcp_retire_dead_locations ────────────────────────────────────
# ``0115_mcp_retire_dead_locations`` against a real database.
#
# What only Postgres settles: every row stored at a location nothing runs
# (``managed-worker``, ``user-connector``) becomes a ``sandbox`` program with its
# launch as stored and its decision versions moved, nothing is deleted, and the
# narrowed check refuses the two values afterwards. A downgrade admits them again
# and leaves the moved rows where they are.

_MCP_DEAD_LOCATIONS_BEFORE = "0114_admin_audit_attribution"
_MCP_DEAD_LOCATIONS_THIS = "0115_mcp_retire_dead_locations"

#: A launch a cloud worker would have been given: its mount and working
#: directory are what the sandbox refuses, and what the move must keep.
_WORKER_LAUNCH = {
    "command": "npx",
    "args": ["-y", "@scope/files@1.2.3", "/srv/data"],
    "env": {},
    "cwd": "/srv",
    "mounts": [{"source": "/srv/data", "target": "/workspace/mcp/0", "read_only": True}],
}
_CONNECTOR_LAUNCH = {
    "command": "npx",
    "args": ["-y", "@scope/notes@latest"],
    "env": {"TOKEN": "secret://TOKEN"},
    "env_secrets": {"TOKEN": "sealed-ciphertext"},
}
_SANDBOX_LAUNCH = {"command": "uvx", "args": ["mcp-server-fetch==2025.4.7"], "env": {}}

_MCP_DEAD_LOCATIONS_COLUMNS = (
    "location, launch_spec, status, error_kind, error_detail, connector_id, "
    "config_revision, authorization_epoch, deleted_at"
)


async def _insert(conn: asyncpg.Connection, **values: Any) -> int:
    """Insert one connection as the previous release stored it."""
    remote = values["location"] == "remote"
    return int(
        await conn.fetchval(
            """
            INSERT INTO agent_mcp_connections
                (user_id, label, transport, location, url, launch_spec, auth_kind,
                 auth_config, status, error_kind, error_detail, connector_id,
                 config_revision, authorization_epoch, deleted_at)
            VALUES ($1, $2, $3, $4, $5, $6::jsonb, 'none', '{}'::jsonb, $7, $8, $9, $10,
                    $11, $12, CASE WHEN $13::boolean THEN clock_timestamp() END)
            RETURNING id
            """,
            _OWNER,
            values["label"],
            "streamable-http" if remote else "stdio",
            values["location"],
            "https://docs.example.com/mcp" if remote else None,
            None if remote else json.dumps(values["launch"]),
            values.get("status", "draft"),
            values.get("error_kind", "none"),
            values.get("error_detail"),
            values.get("connector_id"),
            values.get("config_revision", 1),
            values.get("authorization_epoch", 1),
            values.get("deleted", False),
        )
    )


async def _mcp_dead_locations_rows(pool: asyncpg.Pool, ids: list[int]) -> dict[int, dict[str, Any]]:
    async with pool.acquire() as conn:
        rows = await conn.fetch(
            f"SELECT id, {_MCP_DEAD_LOCATIONS_COLUMNS} FROM agent_mcp_connections WHERE id = ANY($1::bigint[])",
            ids,
        )
    return {int(row["id"]): {**dict(row), "launch_spec": _json(row["launch_spec"])} for row in rows}


def _json(value: Any) -> Any:
    return json.loads(value) if isinstance(value, str) else value


@pytest.mark.asyncio
async def test_dead_locations_become_programs_and_nothing_is_deleted(job_pool) -> None:
    config = db_config()
    downgrade_to(config, _MCP_DEAD_LOCATIONS_BEFORE)
    try:
        connector = await insert_connector(job_pool, user_id=_OWNER, name="Laptop")
        async with job_pool.acquire() as conn:
            worker = await _insert(
                conn,
                label="Files",
                location="managed-worker",
                launch=_WORKER_LAUNCH,
                status="error",
                error_kind="launch_failed",
                error_detail="needs a managed worker that this deployment has not been given",
                config_revision=3,
                authorization_epoch=5,
            )
            routed = await _insert(
                conn,
                label="Notes",
                location="user-connector",
                launch=_CONNECTOR_LAUNCH,
                connector_id=int(connector["id"]),
            )
            await conn.execute(
                "INSERT INTO agent_mcp_connector_connections (connector_id, connection_id) "
                "VALUES ($1, $2)",
                connector["id"],
                routed,
            )
            tombstone = await _insert(
                conn,
                label="Gone",
                location="user-connector",
                launch=_SANDBOX_LAUNCH,
                status="disabled",
                deleted=True,
            )
            remote = await _insert(conn, label="Docs", location="remote", status="active")
            program = await _insert(conn, label="Fetch", location="sandbox", launch=_SANDBOX_LAUNCH)
        ids = [worker, routed, tombstone, remote, program]
        before = await _mcp_dead_locations_rows(job_pool, ids)

        apply_migrations(config, _MCP_DEAD_LOCATIONS_THIS)
        after = await _mcp_dead_locations_rows(job_pool, ids)

        assert {row_id: after[row_id]["location"] for row_id in ids} == {
            worker: "sandbox",
            routed: "sandbox",
            tombstone: "sandbox",
            remote: "remote",
            program: "sandbox",
        }
        for moved in (worker, routed, tombstone):
            # Kept exactly: the mounts, cwd, unpinned version and sealed keys
            # are the owner's to fix, and the sandbox refuses what it cannot run.
            assert after[moved]["launch_spec"] == before[moved]["launch_spec"]
            assert after[moved]["config_revision"] == before[moved]["config_revision"] + 1
            assert after[moved]["authorization_epoch"] == before[moved]["authorization_epoch"] + 1
            assert (after[moved]["error_kind"], after[moved]["error_detail"]) == ("none", None)
        assert after[worker]["status"] == "draft"
        assert after[routed]["status"] == "draft"
        assert after[tombstone]["status"] == "disabled"
        assert after[tombstone]["deleted_at"] == before[tombstone]["deleted_at"]
        for untouched in (remote, program):
            assert after[untouched] == before[untouched]

        async with job_pool.acquire() as conn:
            # The connector and its link stay, unread, for a later revision.
            assert after[routed]["connector_id"] == connector["id"]
            assert (
                await conn.fetchval(
                    "SELECT count(*) FROM agent_mcp_connector_connections WHERE connection_id = $1",
                    routed,
                )
                == 1
            )
            for location in ("managed-worker", "user-connector"):
                with pytest.raises(asyncpg.CheckViolationError):
                    await conn.execute(
                        "UPDATE agent_mcp_connections SET location = $1 WHERE id = $2",
                        location,
                        program,
                    )

        downgrade_to(config, _MCP_DEAD_LOCATIONS_BEFORE)
        async with job_pool.acquire() as conn:
            assert (
                await conn.fetchval(
                    "SELECT location FROM agent_mcp_connections WHERE id = $1", worker
                )
                == "sandbox"
            )
            await conn.execute(
                "UPDATE agent_mcp_connections SET location = 'user-connector' WHERE id = $1",
                program,
            )
            names = await conn.fetch(
                "SELECT conname FROM pg_constraint WHERE conrelid = "
                "'agent_mcp_connections'::regclass AND contype = 'c' "
                "AND position('location' in pg_get_constraintdef(oid)) > 0"
            )
        assert [row["conname"] for row in names] == ["agent_mcp_connections_location_check"]
    finally:
        apply_migrations(config)


# ── 0118_operator_model_connections ───────────────────────────────────
# ``0118_operator_model_connections`` against a real database.
#
# It only adds tables. What Postgres settles is its downgrade: it refuses while
# a provided connection exists or anything names one, drops the tables once
# nothing does, and an upgrade puts them back.

_OPERATOR_MODELS_BEFORE = "0117_connection_model_limit"
_OPERATOR_MODELS_THIS = "0118_operator_model_connections"
_OPERATOR_MODELS_ID = "oconn_" + "9" * 32
_OPERATOR_MODELS_TABLES = (
    "agent_operator_model_connections",
    "agent_operator_model_limits",
    "agent_operator_model_user_limits",
    "agent_operator_model_usage",
    "agent_operator_connection_residencies",
)


async def _present(pool: asyncpg.Pool) -> set[str]:
    async with pool.acquire() as conn:
        rows = await conn.fetch(
            "SELECT tablename FROM pg_tables WHERE tablename = ANY($1::text[])",
            list(_OPERATOR_MODELS_TABLES),
        )
    return {row["tablename"] for row in rows}


@pytest.mark.asyncio
async def test_a_downgrade_waits_until_nothing_names_a_provided_connection(job_pool) -> None:
    config = db_config()
    # A later revision drops one of these tables; this one's downgrade is what is tested.
    downgrade_to(config, _OPERATOR_MODELS_THIS)
    try:
        assert await _present(job_pool) == set(_OPERATOR_MODELS_TABLES)
        async with job_pool.acquire() as conn:
            await conn.execute(
                """
                INSERT INTO agent_operator_model_connections
                    (id, name, base_url, models, api_key_ciphertext)
                VALUES ($1, 'Provider', 'https://provider.example/v1', ARRAY['m1'], 'ciphertext')
                """,
                _OPERATOR_MODELS_ID,
            )
        with pytest.raises(Exception, match="provided model connections"):
            downgrade_to(config, _OPERATOR_MODELS_BEFORE)
        # Refused whole: nothing was dropped from under the connection.
        assert await _present(job_pool) == set(_OPERATOR_MODELS_TABLES)

        # A tombstone still counts: a turn may name it.
        async with job_pool.acquire() as conn:
            await conn.execute(
                "UPDATE agent_operator_model_connections "
                "SET deleted_at = NOW(), api_key_ciphertext = NULL WHERE id = $1",
                _OPERATOR_MODELS_ID,
            )
        with pytest.raises(Exception, match="provided model connections"):
            downgrade_to(config, _OPERATOR_MODELS_BEFORE)

        async with job_pool.acquire() as conn:
            await conn.execute(
                "DELETE FROM agent_operator_model_connections WHERE id = $1", _OPERATOR_MODELS_ID
            )
        downgrade_to(config, _OPERATOR_MODELS_BEFORE)
        assert await _present(job_pool) == set()
        apply_migrations(config, _OPERATOR_MODELS_THIS)
        assert await _present(job_pool) == set(_OPERATOR_MODELS_TABLES)
    finally:
        apply_migrations(config, "head")


@pytest.mark.asyncio
async def test_operator_models_the_schema_holds_what_no_flow_may_write(job_pool) -> None:
    insert = """
        INSERT INTO agent_operator_model_connections
            (id, name, base_url, models, api_key_ciphertext, enabled, deleted_at)
        VALUES ($1, $2, 'https://provider.example/v1', ARRAY['m1'], $3, $4, $5)
    """
    async with job_pool.acquire() as conn:
        # An owner connection's id, a live connection without a key, an enabled tombstone.
        for values in (
            ("mconn_" + "9" * 32, "A", "ciphertext", False, None),
            (_OPERATOR_MODELS_ID, "A", None, False, None),
        ):
            with pytest.raises(asyncpg.CheckViolationError):
                await conn.execute(insert, *values)
        with pytest.raises(asyncpg.CheckViolationError):
            await conn.execute(insert.replace("$5", "NOW()"), _OPERATOR_MODELS_ID, "A", None, True)
        # Two live connections of one name.
        async with conn.transaction():
            await conn.execute(insert, _OPERATOR_MODELS_ID, "Provider", "ciphertext", False, None)
            with pytest.raises(asyncpg.UniqueViolationError):
                async with conn.transaction():
                    await conn.execute(
                        insert, "oconn_" + "8" * 32, "PROVIDER", "ciphertext", False, None
                    )
            await conn.execute(
                "DELETE FROM agent_operator_model_connections WHERE id = $1", _OPERATOR_MODELS_ID
            )


# ── 0120_operator_model_budgets ───────────────────────────────────────
# ``0120_operator_model_budgets`` against a real database.
#
# It only adds columns and tables. What Postgres settles is what it carries
# over from the request limits it replaces, what the new columns refuse, and
# that a downgrade leaves the previous release what it reads.

_OPERATOR_MODEL_BUDGETS_BEFORE = "0119_drop_account_provisioning"
_OPERATOR_MODEL_BUDGETS_THIS = "0120_operator_model_budgets"
_OPERATOR_MODEL_BUDGETS_ID = "oconn_" + "7" * 32
_NEW_TABLES = ("agent_operator_user_budgets", "agent_operator_model_user_access")
_NEW_COLUMNS = {
    "agent_operator_model_connections": {"user_daily_budget_microusd"},
    "agent_operator_model_limits": {
        "input_price",
        "output_price",
        "cache_read_price",
        "cache_write_price",
        "named_only",
    },
    "agent_operator_model_usage": {
        "cost_microusd",
        "input_tokens",
        "cache_read_tokens",
        "cache_write_tokens",
        "output_tokens",
        "estimated_requests",
    },
}


async def _added(pool: asyncpg.Pool) -> tuple[set[str], dict[str, set[str]]]:
    """Which of the revision's tables and columns the database has."""
    async with pool.acquire() as conn:
        tables = await conn.fetch(
            "SELECT tablename FROM pg_tables WHERE tablename = ANY($1::text[])", list(_NEW_TABLES)
        )
        columns = await conn.fetch(
            "SELECT table_name, column_name FROM information_schema.columns "
            "WHERE table_schema = current_schema() AND table_name = ANY($1::text[])",
            list(_NEW_COLUMNS),
        )
    found: dict[str, set[str]] = {table: set() for table in _NEW_COLUMNS}
    for row in columns:
        if row["column_name"] in _NEW_COLUMNS[row["table_name"]]:
            found[row["table_name"]].add(row["column_name"])
    return {row["tablename"] for row in tables}, found


async def _connection(conn: asyncpg.Connection) -> None:
    await conn.execute(
        """
        INSERT INTO agent_operator_model_connections
            (id, name, base_url, models, api_key_ciphertext)
        VALUES ($1, 'Provider', 'https://provider.example/v1',
                ARRAY['open', 'named', 'unlimited'], 'ciphertext')
        """,
        _OPERATOR_MODEL_BUDGETS_ID,
    )


@pytest.mark.asyncio
async def test_who_a_model_was_for_is_carried_over_and_no_budget_is_invented(job_pool) -> None:
    config = db_config()
    downgrade_to(config, _OPERATOR_MODEL_BUDGETS_BEFORE)
    try:
        async with job_pool.acquire() as conn:
            await _connection(conn)
            # As the previous release wrote them: a default per model, where 0
            # is for named accounts only, and an account's own number.
            await conn.executemany(
                "INSERT INTO agent_operator_model_limits "
                "(operator_connection_id, model, user_daily_requests, global_concurrency) "
                "VALUES ($1, $2, $3, $4)",
                [
                    (_OPERATOR_MODEL_BUDGETS_ID, "open", 100, 8),
                    (_OPERATOR_MODEL_BUDGETS_ID, "named", 0, None),
                    (_OPERATOR_MODEL_BUDGETS_ID, "unlimited", None, None),
                ],
            )
            await conn.executemany(
                "INSERT INTO agent_operator_model_user_limits "
                "(operator_connection_id, user_id, model, daily_requests) VALUES ($1, $2, $3, $4)",
                [
                    (_OPERATOR_MODEL_BUDGETS_ID, "granted", "named", 25),
                    (_OPERATOR_MODEL_BUDGETS_ID, "granted", "unlimited", None),
                    (_OPERATOR_MODEL_BUDGETS_ID, "withheld", "open", 0),
                ],
            )
            await conn.execute(
                "INSERT INTO agent_operator_model_usage "
                "(operator_connection_id, user_id, model, day, requests) "
                "VALUES ($1, 'granted', 'named', CURRENT_DATE, 12)",
                _OPERATOR_MODEL_BUDGETS_ID,
            )
        apply_migrations(config, _OPERATOR_MODEL_BUDGETS_THIS)

        async with job_pool.acquire() as conn:
            models = await conn.fetch(
                "SELECT model, named_only, input_price, output_price, global_concurrency, "
                "user_daily_requests FROM agent_operator_model_limits ORDER BY model"
            )
            access = await conn.fetch(
                "SELECT user_id, model, offered FROM agent_operator_model_user_access "
                "ORDER BY user_id, model"
            )
            budget = await conn.fetchval(
                "SELECT user_daily_budget_microusd FROM agent_operator_model_connections"
            )
            budgets = await conn.fetchval("SELECT count(*) FROM agent_operator_user_budgets")
            usage = await conn.fetchrow(
                "SELECT requests, cost_microusd, input_tokens, estimated_requests "
                "FROM agent_operator_model_usage"
            )
        # No prices: each model is offered to nobody until it is given some.
        assert [tuple(row) for row in models] == [
            ("named", True, None, None, None, 0),
            ("open", False, None, None, 8, 100),
            ("unlimited", False, None, None, None, None),
        ]
        assert [tuple(row) for row in access] == [
            ("granted", "named", True),
            ("granted", "unlimited", True),
            ("withheld", "open", False),
        ]
        # A request count has no price, so no budget follows from one.
        assert budget is None and budgets == 0
        assert tuple(usage) == (12, 0, 0, 0)
    finally:
        apply_migrations(config, "head")
        async with job_pool.acquire() as conn:
            for table in (
                "agent_operator_model_usage",
                "agent_operator_model_limits",
                "agent_operator_model_connections",
            ):
                await conn.execute(f"DELETE FROM {table}")


@pytest.mark.asyncio
async def test_a_downgrade_drops_what_was_added_and_an_upgrade_puts_it_back(job_pool) -> None:
    config = db_config()
    # A later revision drops most of what this one added; this one is what is tested.
    downgrade_to(config, _OPERATOR_MODEL_BUDGETS_THIS)
    try:
        assert await _added(job_pool) == (set(_NEW_TABLES), _NEW_COLUMNS)
        downgrade_to(config, _OPERATOR_MODEL_BUDGETS_BEFORE)
        assert await _added(job_pool) == (set(), {table: set() for table in _NEW_COLUMNS})
        async with job_pool.acquire() as conn:
            # The previous release's own tables are as it left them.
            assert await conn.fetchval("SELECT count(*) FROM agent_operator_model_user_limits") == 0
        apply_migrations(config, _OPERATOR_MODEL_BUDGETS_THIS)
        assert await _added(job_pool) == (set(_NEW_TABLES), _NEW_COLUMNS)
    finally:
        apply_migrations(config, "head")


class _Undo(Exception):
    """Raised to roll back what the schema test wrote."""


@pytest.mark.asyncio
async def test_operator_model_budgets_the_schema_holds_what_no_flow_may_write(job_pool) -> None:
    with pytest.raises(_Undo):
        await _write_what_the_schema_refuses(job_pool)


async def _write_what_the_schema_refuses(pool: asyncpg.Pool) -> None:
    async with pool.acquire() as conn, conn.transaction():
        await _connection(conn)

        async def refused(statement: str, *args: object) -> None:
            with pytest.raises(asyncpg.CheckViolationError):
                async with conn.transaction():
                    await conn.execute(statement, *args)

        price = (
            "INSERT INTO agent_operator_model_limits "
            "(operator_connection_id, model, input_price, output_price, {column}) "
            "VALUES ($1, 'open', $2, $3, $4)"
        )
        await refused(
            price.format(column="cache_read_price"), _OPERATOR_MODEL_BUDGETS_ID, -1, 0, None
        )
        await refused(
            price.format(column="cache_read_price"), _OPERATOR_MODEL_BUDGETS_ID, 0, -1, None
        )
        # A cache price is a price or absent: zero would read as free.
        await refused(price.format(column="cache_read_price"), _OPERATOR_MODEL_BUDGETS_ID, 1, 1, 0)
        await refused(price.format(column="cache_write_price"), _OPERATOR_MODEL_BUDGETS_ID, 1, 1, 0)
        # A model may be free.
        await conn.execute(
            price.format(column="cache_read_price"), _OPERATOR_MODEL_BUDGETS_ID, 0, 0, None
        )
        for column in ("cost_microusd", "input_tokens", "output_tokens", "estimated_requests"):
            await refused(
                "INSERT INTO agent_operator_model_usage "
                f"(operator_connection_id, user_id, model, day, {column}) "
                "VALUES ($1, 'u', 'open', CURRENT_DATE, -1)",
                _OPERATOR_MODEL_BUDGETS_ID,
            )
        # Nothing of this is left for another test: the transaction is undone.
        raise _Undo


# ── 0121_drop_mcp_revocation ──────────────────────────────────────────
# ``0121_drop_mcp_revocation`` against a real database.
#
# It drops ``revocation_endpoint`` from both MCP tables and keeps every row and
# every other column as they were. A downgrade adds the column back, empty.

_MCP_REVOCATION_ENDPOINT_BEFORE = "0120_operator_model_budgets"
_MCP_REVOCATION_ENDPOINT_THIS = "0121_drop_mcp_revocation"
_MCP_REVOCATION_ENDPOINT_TABLES = ("agent_mcp_connections", "agent_mcp_oauth_flows")
_REVOCATION = "https://auth.example.com/revoke"


async def _with_column(pool: asyncpg.Pool) -> set[str]:
    """The MCP tables that have the column."""
    async with pool.acquire() as conn:
        rows = await conn.fetch(
            "SELECT table_name FROM information_schema.columns "
            "WHERE table_name = ANY($1::text[]) AND column_name = 'revocation_endpoint'",
            list(_MCP_REVOCATION_ENDPOINT_TABLES),
        )
    return {row["table_name"] for row in rows}


async def _store_as_before(pool: asyncpg.Pool) -> tuple[int, str]:
    """A connection and its flow in progress, each with an endpoint, as 0120 stored them."""
    async with pool.acquire() as conn:
        connection_id = int(
            await conn.fetchval(
                """
                INSERT INTO agent_mcp_connections
                    (user_id, label, transport, location, url, auth_kind, auth_config,
                     status, token_endpoint, revocation_endpoint)
                VALUES ($1, 'Docs', 'streamable-http', 'remote', 'https://docs.example.com/mcp',
                        'none', '{}'::jsonb, 'active', 'https://auth.example.com/token', $2)
                RETURNING id
                """,
                _OWNER,
                _REVOCATION,
            )
        )
        await conn.execute(
            """
            INSERT INTO agent_mcp_oauth_flows
                (state_hash, user_id, connection_id, config_revision, authorization_epoch,
                 oauth_generation, code_verifier_ciphertext, client_id, issuer, resource,
                 redirect_uri, authorization_endpoint, token_endpoint, revocation_endpoint,
                 expires_at)
            VALUES ('state-hash', $1, $2, 1, 1, 1, 'sealed-verifier', 'client',
                    'https://auth.example.com', 'https://docs.example.com/mcp',
                    'https://agent.example.com/callback', 'https://auth.example.com/authorize',
                    'https://auth.example.com/token', $3, $4)
            """,
            _OWNER,
            connection_id,
            _REVOCATION,
            datetime.now(UTC) + timedelta(minutes=10),
        )
    return connection_id, "state-hash"


async def _mcp_revocation_endpoint_rows(
    pool: asyncpg.Pool, connection_id: int
) -> dict[str, dict[str, Any]]:
    """Both rows, every column but the dropped one."""
    async with pool.acquire() as conn:
        connection = await conn.fetchrow(
            "SELECT * FROM agent_mcp_connections WHERE id = $1", connection_id
        )
        flow = await conn.fetchrow(
            "SELECT * FROM agent_mcp_oauth_flows WHERE connection_id = $1", connection_id
        )
    assert connection is not None and flow is not None
    return {
        table: {key: value for key, value in dict(row).items() if key != "revocation_endpoint"}
        for table, row in zip(_MCP_REVOCATION_ENDPOINT_TABLES, (connection, flow), strict=True)
    }


@pytest.mark.asyncio
async def test_the_column_goes_from_both_tables_and_every_row_stays(job_pool) -> None:
    config = db_config()
    assert await _with_column(job_pool) == set()
    downgrade_to(config, _MCP_REVOCATION_ENDPOINT_BEFORE)
    try:
        assert await _with_column(job_pool) == set(_MCP_REVOCATION_ENDPOINT_TABLES)
        connection_id, _state = await _store_as_before(job_pool)
        before = await _mcp_revocation_endpoint_rows(job_pool, connection_id)

        apply_migrations(config, _MCP_REVOCATION_ENDPOINT_THIS)

        assert await _with_column(job_pool) == set()
        assert await _mcp_revocation_endpoint_rows(job_pool, connection_id) == before
    finally:
        apply_migrations(config)


@pytest.mark.asyncio
async def test_a_downgrade_adds_the_column_back_empty(job_pool) -> None:
    config = db_config()
    downgrade_to(config, _MCP_REVOCATION_ENDPOINT_BEFORE)
    try:
        connection_id, state = await _store_as_before(job_pool)
        apply_migrations(config, _MCP_REVOCATION_ENDPOINT_THIS)

        downgrade_to(config, _MCP_REVOCATION_ENDPOINT_BEFORE)

        assert await _with_column(job_pool) == set(_MCP_REVOCATION_ENDPOINT_TABLES)
        async with job_pool.acquire() as conn:
            assert (
                await conn.fetchval(
                    "SELECT revocation_endpoint FROM agent_mcp_connections WHERE id = $1",
                    connection_id,
                )
                is None
            )
            assert (
                await conn.fetchval(
                    "SELECT revocation_endpoint FROM agent_mcp_oauth_flows WHERE state_hash = $1",
                    state,
                )
                is None
            )
    finally:
        apply_migrations(config)
    assert await _with_column(job_pool) == set()


# ── 0123_mcp_history_tool_counts ──────────────────────────────────────
# MCP history pages and the admin runs list's tool counts read through indexes.
#
# Nothing indexed an MCP call by its job or its conversation, so every history
# page scanned the whole invocation table. The admin runs list counted each
# turn's tool calls by reading every event of the turn, because no index held
# the event type. The plan checks run the statements the repositories actually
# send, captured on the wire, and count the rows each plan reads, so a later
# edit that stops an index from serving them fails here.

_MCP_HISTORY_TOOL_COUNTS_BEFORE = "0122_drop_goal_report_routing"
_MCP_HISTORY_TOOL_COUNTS_THIS = "0123_mcp_history_tool_counts"
_JOB_PAGE = "idx_agent_mcp_invocations_job_page"
_THREAD_PAGE = "idx_agent_mcp_invocations_thread_page"
_TOOL_USE = "idx_agent_job_events_tool_use"
#: Each index, the table it is on, and how its definition ends.
_INDEXES = {
    _JOB_PAGE: ("agent_mcp_invocations", "USING btree (job_id, id)"),
    _THREAD_PAGE: ("agent_mcp_invocations", "USING btree (thread_id, id)"),
    _TOOL_USE: ("agent_job_events", "USING btree (job_id) WHERE (event_type = 'tool_use'::text)"),
}
_MCP_HISTORY_TOOL_COUNTS_OWNER = "user-history"
#: Enough history that reading all of it is the plan to avoid: one turn per
#: conversation, one a minute, each with its held calls and its events.
_THREADS = 300
_CALLS = 20
_EVENTS = 40
#: Every fourth event is a tool call.
_TOOL_CALLS = _EVENTS // 4


async def _index(pool: asyncpg.Pool, name: str) -> asyncpg.Record | None:
    """Whether the index exists, its table, whether it is valid, and what it covers."""
    async with pool.acquire() as conn:
        return await conn.fetchrow(
            "SELECT i.indrelid::regclass::text AS table_name, i.indisvalid, "
            "pg_get_indexdef(i.indexrelid) AS definition "
            "FROM pg_index i WHERE i.indexrelid = to_regclass($1)",
            name,
        )


async def _seed(
    pool: asyncpg.Pool, store: Storage, *, threads: int, calls: int, events: int
) -> None:
    """``threads`` one-turn conversations of one owner, newest first a minute apart.

    Each turn has one finished attempt, ``calls`` held MCP calls and
    ``events`` events, every fourth of them a tool call.
    """
    connection = await store.mcp.create_mcp_connection(
        user_id=_MCP_HISTORY_TOOL_COUNTS_OWNER,
        label="History",
        transport="streamable-http",
        location="remote",
        url="https://history.example.com/mcp",
        launch_spec=None,
        auth_kind="none",
        auth_config={},
    )
    async with pool.acquire() as conn:
        await conn.execute(
            """
            INSERT INTO agent_threads
                (id, user_id, repo, title, title_source, setup_script, execution_profile)
            SELECT 'athr_hist_' || g, $2, 'example-org/example-repo',
                   'history', 'fallback', NULL, 'trusted-v1'
            FROM generate_series(1, $1) g
            """,
            threads,
            _MCP_HISTORY_TOOL_COUNTS_OWNER,
        )
        await conn.execute(
            """
            INSERT INTO agent_jobs
                (id, thread_id, user_id, turn_no, task_prompt, runtime, model, state,
                 native_turn_no, created_at, updated_at)
            SELECT 'ajob_hist_' || g, 'athr_hist_' || g, $2, 1, 'p',
                   'claude-code', 'glm-5.1', 'succeeded', 1,
                   NOW() - make_interval(mins => g), NOW()
            FROM generate_series(1, $1) g
            """,
            threads,
            _MCP_HISTORY_TOOL_COUNTS_OWNER,
        )
        await conn.execute(
            """
            INSERT INTO agent_attempts
                (job_id, thread_id, attempt_no, lease_owner, lease_generation,
                 lease_expires_at, status, finished_at)
            SELECT 'ajob_hist_' || g, 'athr_hist_' || g, 1, 'runner', 1,
                   NOW(), 'finished', NOW()
            FROM generate_series(1, $1) g
            """,
            threads,
        )
        await conn.execute(
            """
            INSERT INTO agent_mcp_invocations
                (job_id, lease_generation, thread_id, connection_id, capability_name,
                 capability_kind, arguments_digest, status, config_revision,
                 authorization_epoch, capability_revision, policy_revision, expires_at)
            SELECT 'ajob_hist_' || g, 0, 'athr_hist_' || g, $3, 'get_issue',
                   'tool', 'digest-' || s, 'completed', $4, $5, $6, 1,
                   NOW() + interval '10 minutes'
            FROM generate_series(1, $1) g CROSS JOIN generate_series(1, $2) s
            ORDER BY s, g
            """,
            threads,
            calls,
            int(connection["id"]),
            int(connection["config_revision"]),
            int(connection["authorization_epoch"]),
            int(connection["capability_revision"]),
        )
        await conn.execute(
            """
            INSERT INTO agent_job_events (job_id, attempt_id, seq, event_type, payload)
            SELECT a.job_id, a.id, s,
                   CASE WHEN s % 4 = 0 THEN 'tool_use' ELSE 'message' END,
                   jsonb_build_object('text', 'event ' || s)
            FROM agent_attempts a CROSS JOIN generate_series(1, $1) s
            WHERE a.job_id LIKE 'ajob_hist_%'
            ORDER BY s, a.id
            """,
            events,
        )
        for table in ("agent_threads", "agent_jobs", "agent_mcp_invocations", "agent_job_events"):
            await conn.execute(f"ANALYZE {table}")


@pytest.mark.asyncio
async def test_interrupted_builds_are_replaced_and_a_downgrade_drops_them(job_pool, job_store):
    """A failed concurrent build leaves an invalid index; the upgrade rebuilds it.

    ``IF NOT EXISTS`` would have kept the broken one, which the planner never
    uses, so the upgrade would have reported success over an index that does
    nothing.
    """
    config = db_config()
    try:
        # Seed while the current store matches the current schema. The rows
        # survive the downgrade, which changes none.
        await _seed(job_pool, job_store, threads=1, calls=2, events=8)
        downgrade_to(config, _MCP_HISTORY_TOOL_COUNTS_BEFORE)
        for name in _INDEXES:
            assert await _index(job_pool, name) is None, name
        # One turn's two calls and two tool calls fail a unique build part-way,
        # which is how an interrupted ``CONCURRENTLY`` build leaves its index.
        async with job_pool.acquire() as conn:
            for name, column in (
                (_JOB_PAGE, "agent_mcp_invocations (job_id)"),
                (_THREAD_PAGE, "agent_mcp_invocations (thread_id)"),
                (_TOOL_USE, "agent_job_events (job_id)"),
            ):
                with pytest.raises(asyncpg.UniqueViolationError):
                    await conn.execute(f"CREATE UNIQUE INDEX CONCURRENTLY {name} ON {column}")
                leftover = await _index(job_pool, name)
                assert leftover is not None and leftover["indisvalid"] is False, name

        apply_migrations(config, _MCP_HISTORY_TOOL_COUNTS_THIS)

        for name, (table, ending) in _INDEXES.items():
            built = await _index(job_pool, name)
            assert built is not None and built["indisvalid"] is True, name
            assert built["table_name"] == table
            assert built["definition"].endswith(ending), built["definition"]

        downgrade_to(config, _MCP_HISTORY_TOOL_COUNTS_BEFORE)
        for name in _INDEXES:
            assert await _index(job_pool, name) is None, name
        async with job_pool.acquire() as conn:
            assert await conn.fetchval("SELECT count(*) FROM agent_mcp_invocations") == 2
            assert await conn.fetchval("SELECT count(*) FROM agent_job_events") == 8
    finally:
        apply_migrations(config)


def _plan_nodes(node: dict[str, Any]) -> list[dict[str, Any]]:
    """Every node of one ``EXPLAIN (FORMAT JSON)`` plan, subplans included."""
    return [node, *(item for child in node.get("Plans", []) for item in _plan_nodes(child))]


async def _plan(pool: asyncpg.Pool, statement: Any) -> list[dict[str, Any]]:
    """The executed plan of one captured statement, with its arguments."""
    async with pool.acquire() as conn:
        plan = await conn.fetchval(
            f"EXPLAIN (ANALYZE, FORMAT JSON) {statement.query}", *statement.args
        )
    return _plan_nodes(json.loads(plan)[0]["Plan"])


def _rows_read(nodes: list[dict[str, Any]], table: str) -> int:
    """Rows the plan read from ``table``, kept or filtered out, across all loops."""
    return sum(
        (
            node["Actual Rows"]
            + node.get("Rows Removed by Filter", 0)
            + node.get("Rows Removed by Index Recheck", 0)
        )
        * node["Actual Loops"]
        for node in nodes
        if node.get("Relation Name") == table
    )


def _index_names(nodes: list[dict[str, Any]]) -> set[str]:
    return {node["Index Name"] for node in nodes if "Index Name" in node}


async def _capturing_pool() -> tuple[asyncpg.Pool, list[Any]]:
    """A one-connection pool that records every statement it sends."""
    captured: list[Any] = []

    async def capture_queries(conn: asyncpg.Connection) -> None:
        conn.add_query_logger(captured.append)

    reading = await asyncpg.create_pool(**db_config(), min_size=1, max_size=1, init=capture_queries)
    return reading, captured


@pytest.mark.asyncio
async def test_mcp_history_pages_read_only_their_own_calls(job_pool, job_store):
    """A job's page and a conversation's page each read their calls and nothing else."""
    await _seed(job_pool, job_store, threads=_THREADS, calls=_CALLS, events=4)
    reading, captured = await _capturing_pool()
    try:
        mcp = Storage(reading).mcp
        by_job = await mcp.list_mcp_invocations(
            user_id=_MCP_HISTORY_TOOL_COUNTS_OWNER, job_id="ajob_hist_7", limit=51
        )
        by_thread = await mcp.list_mcp_invocations(
            user_id=_MCP_HISTORY_TOOL_COUNTS_OWNER, thread_id="athr_hist_9", limit=51
        )
    finally:
        await reading.close()
    assert len(by_job) == _CALLS and {row["job_id"] for row in by_job} == {"ajob_hist_7"}
    assert len(by_thread) == _CALLS and {row["thread_id"] for row in by_thread} == {"athr_hist_9"}
    assert [row["id"] for row in by_job] == sorted((row["id"] for row in by_job), reverse=True)

    (job_page,) = [item for item in captured if "job_id = $2" in item.query]
    (thread_page,) = [item for item in captured if "thread_id = $2" in item.query]
    for statement, index in ((job_page, _JOB_PAGE), (thread_page, _THREAD_PAGE)):
        nodes = await _plan(job_pool, statement)
        read = _rows_read(nodes, "agent_mcp_invocations")
        assert read <= _CALLS, f"read {read} calls to page {_CALLS}"
        assert index in _index_names(nodes), sorted(_index_names(nodes))


@pytest.mark.asyncio
async def test_admin_runs_count_tool_calls_without_reading_other_events(job_pool, job_store):
    """Each listed turn's tool calls are counted from the partial index alone."""
    await _seed(job_pool, job_store, threads=_THREADS, calls=1, events=_EVENTS)
    reading, captured = await _capturing_pool()
    now = datetime.now(UTC)
    try:
        page = await PostgresAdminRunQueries(reading).list_runs(
            filters=RunFilters(), since=now - timedelta(days=1), until=now, cursor=None, limit=50
        )
    finally:
        await reading.close()
    assert len(page.runs) == 50 and page.next_cursor is not None
    assert {run.tool_calls for run in page.runs} == {_TOOL_CALLS}

    (runs,) = [item for item in captured if "ORDER BY j.created_at DESC, j.id DESC" in item.query]
    nodes = await _plan(job_pool, runs)
    read = _rows_read(nodes, "agent_job_events")
    # The page reads one row more than it returns, to know there is another.
    listed = len(page.runs) + 1
    assert read <= listed * _TOOL_CALLS, f"read {read} events to count {listed} turns"
    assert _TOOL_USE in _index_names(nodes), sorted(_index_names(nodes))


# ── 0127_drop_operator_allowances ─────────────────────────────────────
# ``0127_drop_operator_allowances`` against a real database.
#
# It drops the provided models' retired request limits, budgets and access
# answers, and the connections' retired choices. A connection, its prices and
# what was used keep everything else. The downgrade puts every column, index and
# table back, empty or at its default.

_OPERATOR_MODEL_ALLOWANCES_BEFORE = "0126_drop_audit_rollout_trigger"
_OPERATOR_MODEL_ALLOWANCES_THIS = "0127_drop_operator_allowances"
_OPERATOR_MODEL_ALLOWANCES_ID = "oconn_" + "6" * 32
_OPERATOR_MODEL_ALLOWANCES_TABLES = (
    "agent_operator_model_user_limits",
    "agent_operator_model_user_access",
    "agent_operator_user_budgets",
)
_OPERATOR_MODEL_ALLOWANCES_COLUMNS = {
    "agent_operator_model_limits": {"user_daily_requests", "global_concurrency", "named_only"},
    "agent_operator_model_connections": {
        "default_model",
        "is_default",
        "end_user_header",
        "user_concurrency",
        "user_daily_budget_microusd",
    },
}
_INDEX = "uq_agent_operator_model_connections_default"


async def _retired(pool: asyncpg.Pool) -> tuple[set[str], dict[str, set[str]], bool]:
    """Which of the retired tables, columns and the unique default index stand."""
    async with pool.acquire() as conn:
        tables = await conn.fetch(
            "SELECT tablename FROM pg_tables WHERE tablename = ANY($1::text[])",
            list(_OPERATOR_MODEL_ALLOWANCES_TABLES),
        )
        columns = await conn.fetch(
            "SELECT table_name, column_name FROM information_schema.columns "
            "WHERE table_schema = current_schema() AND table_name = ANY($1::text[])",
            list(_OPERATOR_MODEL_ALLOWANCES_COLUMNS),
        )
        index = await conn.fetchval("SELECT to_regclass($1) IS NOT NULL", _INDEX)
    found: dict[str, set[str]] = {table: set() for table in _OPERATOR_MODEL_ALLOWANCES_COLUMNS}
    for row in columns:
        if row["column_name"] in _OPERATOR_MODEL_ALLOWANCES_COLUMNS[row["table_name"]]:
            found[row["table_name"]].add(row["column_name"])
    return {row["tablename"] for row in tables}, found, index


async def _operator_model_allowances_clean_up(pool: asyncpg.Pool) -> None:
    async with pool.acquire() as conn:
        for table in (
            "agent_operator_model_usage",
            "agent_operator_model_limits",
            "agent_operator_model_connections",
        ):
            await conn.execute(f"DELETE FROM {table}")


@pytest.mark.asyncio
async def test_what_was_retired_goes_and_the_rest_stays(job_pool) -> None:
    config = db_config()
    downgrade_to(config, _OPERATOR_MODEL_ALLOWANCES_BEFORE)
    try:
        assert await _retired(job_pool) == (
            set(_OPERATOR_MODEL_ALLOWANCES_TABLES),
            _OPERATOR_MODEL_ALLOWANCES_COLUMNS,
            True,
        )
        async with job_pool.acquire() as conn:
            # As an earlier release left them: a default model, limits and budgets.
            await conn.execute(
                """
                INSERT INTO agent_operator_model_connections
                    (id, name, base_url, models, api_key_ciphertext, default_model,
                     is_default, end_user_header, user_concurrency, user_daily_budget_microusd)
                VALUES ($1, 'Provider', 'https://provider.example/v1', ARRAY['m1'],
                        'ciphertext', 'm1', TRUE, 'X-End-User', 8, 5000000)
                """,
                _OPERATOR_MODEL_ALLOWANCES_ID,
            )
            await conn.execute(
                "INSERT INTO agent_operator_model_limits (operator_connection_id, model, "
                "input_price, output_price, user_daily_requests, global_concurrency, named_only) "
                "VALUES ($1, 'm1', 2800000, 8800000, 0, 4, TRUE)",
                _OPERATOR_MODEL_ALLOWANCES_ID,
            )
            await conn.execute(
                "INSERT INTO agent_operator_model_user_limits "
                "(operator_connection_id, user_id, model, daily_requests) "
                "VALUES ($1, 'u-1', 'm1', 5)",
                _OPERATOR_MODEL_ALLOWANCES_ID,
            )
            await conn.execute(
                "INSERT INTO agent_operator_model_user_access "
                "(operator_connection_id, user_id, model, offered) VALUES ($1, 'u-1', 'm1', TRUE)",
                _OPERATOR_MODEL_ALLOWANCES_ID,
            )
            await conn.execute(
                "INSERT INTO agent_operator_user_budgets "
                "(operator_connection_id, user_id, daily_budget_microusd) VALUES ($1, 'u-1', 5)",
                _OPERATOR_MODEL_ALLOWANCES_ID,
            )
            await conn.execute(
                "INSERT INTO agent_operator_model_usage "
                "(operator_connection_id, user_id, model, day, requests, cost_microusd) "
                "VALUES ($1, 'u-1', 'm1', CURRENT_DATE, 3, 1200)",
                _OPERATOR_MODEL_ALLOWANCES_ID,
            )

        apply_migrations(config, _OPERATOR_MODEL_ALLOWANCES_THIS)

        assert await _retired(job_pool) == (
            set(),
            {table: set() for table in _OPERATOR_MODEL_ALLOWANCES_COLUMNS},
            False,
        )
        async with job_pool.acquire() as conn:
            connection = await conn.fetchrow(
                "SELECT name, base_url, models, api_key_ciphertext, enabled "
                "FROM agent_operator_model_connections WHERE id = $1",
                _OPERATOR_MODEL_ALLOWANCES_ID,
            )
            prices = await conn.fetchrow(
                "SELECT input_price, output_price FROM agent_operator_model_limits "
                "WHERE operator_connection_id = $1",
                _OPERATOR_MODEL_ALLOWANCES_ID,
            )
            usage = await conn.fetchrow(
                "SELECT user_id, requests, cost_microusd FROM agent_operator_model_usage "
                "WHERE operator_connection_id = $1",
                _OPERATOR_MODEL_ALLOWANCES_ID,
            )
        assert tuple(connection) == (
            "Provider",
            "https://provider.example/v1",
            ["m1"],
            "ciphertext",
            False,
        )
        assert tuple(prices) == (2_800_000, 8_800_000)
        assert tuple(usage) == ("u-1", 3, 1200)
    finally:
        apply_migrations(config)
        await _operator_model_allowances_clean_up(job_pool)


@pytest.mark.asyncio
async def test_a_downgrade_puts_everything_back_empty_or_at_its_default(job_pool) -> None:
    config = db_config()
    async with job_pool.acquire() as conn:
        await conn.execute(
            """
            INSERT INTO agent_operator_model_connections
                (id, name, base_url, models, api_key_ciphertext)
            VALUES ($1, 'Provider', 'https://provider.example/v1', ARRAY['m1'], 'ciphertext')
            """,
            _OPERATOR_MODEL_ALLOWANCES_ID,
        )
        await conn.execute(
            "INSERT INTO agent_operator_model_limits "
            "(operator_connection_id, model, input_price, output_price) "
            "VALUES ($1, 'm1', 1, 2)",
            _OPERATOR_MODEL_ALLOWANCES_ID,
        )
    downgrade_to(config, _OPERATOR_MODEL_ALLOWANCES_BEFORE)
    try:
        assert await _retired(job_pool) == (
            set(_OPERATOR_MODEL_ALLOWANCES_TABLES),
            _OPERATOR_MODEL_ALLOWANCES_COLUMNS,
            True,
        )
        async with job_pool.acquire() as conn:
            connection = await conn.fetchrow(
                "SELECT default_model, is_default, end_user_header, user_concurrency, "
                "user_daily_budget_microusd FROM agent_operator_model_connections WHERE id = $1",
                _OPERATOR_MODEL_ALLOWANCES_ID,
            )
            limits = await conn.fetchrow(
                "SELECT user_daily_requests, global_concurrency, named_only "
                "FROM agent_operator_model_limits WHERE operator_connection_id = $1",
                _OPERATOR_MODEL_ALLOWANCES_ID,
            )
            for table in _OPERATOR_MODEL_ALLOWANCES_TABLES:
                assert await conn.fetchval(f"SELECT count(*) FROM {table}") == 0, table
        assert tuple(connection) == (None, False, None, 4, None)
        assert tuple(limits) == (None, None, False)
    finally:
        apply_migrations(config)
        await _operator_model_allowances_clean_up(job_pool)


# ── 0132_drop_orphan_tables ───────────────────────────────────────────
# ``0132_drop_orphan_tables`` against a real database.
#
# It drops the five tables nothing reads, and the two functions the snapshot
# tables' triggers called. The MCP catalogue the control plane reads stays. The
# downgrade puts every table back, empty, with its triggers and functions.

_ORPHAN_TABLES_BEFORE = "0131_thread_stats_resume_state"
_ORPHAN_TABLES_THIS = "0132_drop_orphan_tables"
_ORPHAN_TABLES = {
    "agent_user_model_preferences",
    "agent_pr_archive_checks",
    "agent_sandbox_snapshots",
    "agent_snapshot_jobs",
    "agent_mcp_catalog_cache",
}
_FUNCTIONS = {"agent_notify_publication_changed", "agent_notify_background_snapshot_state"}
_TRIGGERS = {
    "agent_sandbox_snapshots_publication_changed",
    "agent_sandbox_snapshots_background",
}


async def _standing(pool: asyncpg.Pool) -> tuple[set[str], set[str], set[str]]:
    """Which of the tables, functions and snapshot triggers exist."""
    async with pool.acquire() as conn:
        tables = await conn.fetch(
            "SELECT tablename FROM pg_tables WHERE tablename = ANY($1::text[])",
            list(_ORPHAN_TABLES),
        )
        functions = await conn.fetch(
            "SELECT proname FROM pg_proc WHERE proname = ANY($1::text[])", list(_FUNCTIONS)
        )
        triggers = await conn.fetch(
            "SELECT tgname FROM pg_trigger WHERE tgname = ANY($1::text[])", list(_TRIGGERS)
        )
    return (
        {row["tablename"] for row in tables},
        {row["proname"] for row in functions},
        {row["tgname"] for row in triggers},
    )


async def _orphan_tables_clean_up(pool: asyncpg.Pool) -> None:
    async with pool.acquire() as conn:
        await conn.execute("DELETE FROM agent_mcp_catalog_snapshots")


@pytest.mark.asyncio
async def test_what_nothing_reads_goes_and_the_catalogue_stays(job_pool) -> None:
    config = db_config()
    downgrade_to(config, _ORPHAN_TABLES_BEFORE)
    try:
        assert await _standing(job_pool) == (_ORPHAN_TABLES, _FUNCTIONS, _TRIGGERS)
        async with job_pool.acquire() as conn:
            # As an earlier release left them: a model pin and the old cache.
            await conn.execute(
                "INSERT INTO agent_user_model_preferences (user_id, default_model) "
                "VALUES ('u-1', 'gateway-model')"
            )
            await conn.execute(
                "INSERT INTO agent_mcp_catalog_cache (entries, synced_at) VALUES ('[]', NOW())"
            )
            await conn.execute(
                "INSERT INTO agent_mcp_catalog_snapshots (entries, synced_at, generation) "
                'VALUES (\'[{"name": "kept"}]\', NOW(), 1)'
            )

        apply_migrations(config, _ORPHAN_TABLES_THIS)

        assert await _standing(job_pool) == (set(), set(), set())
        async with job_pool.acquire() as conn:
            kept = await conn.fetchval(
                "SELECT entries -> 0 ->> 'name' FROM agent_mcp_catalog_snapshots"
            )
        assert kept == "kept"
    finally:
        apply_migrations(config)
        await _orphan_tables_clean_up(job_pool)


@pytest.mark.asyncio
async def test_a_downgrade_puts_the_tables_back_empty_with_their_triggers(job_pool) -> None:
    config = db_config()
    downgrade_to(config, _ORPHAN_TABLES_BEFORE)
    try:
        assert await _standing(job_pool) == (_ORPHAN_TABLES, _FUNCTIONS, _TRIGGERS)
        async with job_pool.acquire() as conn:
            for table in _ORPHAN_TABLES:
                assert await conn.fetchval(f"SELECT count(*) FROM {table}") == 0, table
            anchor = await conn.fetchval(
                "SELECT condeferred FROM pg_constraint "
                "WHERE conname = 'fk_agent_sandbox_snapshots_anchor_included'"
            )
        # The snapshot's anchor is still checked at commit, as the baseline made it.
        assert anchor is True
        apply_migrations(config, _ORPHAN_TABLES_THIS)
        assert await _standing(job_pool) == (set(), set(), set())
    finally:
        apply_migrations(config)

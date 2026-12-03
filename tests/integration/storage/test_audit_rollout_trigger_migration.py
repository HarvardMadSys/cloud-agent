"""``0126_drop_audit_rollout_trigger`` against a real database.

The trigger and its function go. A row the trigger left without attribution
gets the one ``0114`` gave an undeclared action, a row with its own keeps it,
and the three columns become ``NOT NULL``. The downgrade makes them nullable
again and brings the trigger back as ``0114`` made it, so the upgrade runs
again from there.
"""

from __future__ import annotations

import json
from typing import Any

import asyncpg
import pytest
from tests.integration.storage.test_schema_upgrade import store as store
from tests.support.db import db_config
from tests.support.migrations import apply_migrations, downgrade_to

pytestmark = [pytest.mark.dbtest, pytest.mark.asyncio]

#: The revision before the one that added the trigger: upgrading from it adds it again.
_BEFORE_TRIGGER = "0113_sandbox_incidents"
_BEFORE = "0125_admin_sandbox_marker_guard"
_THIS = "0126_drop_audit_rollout_trigger"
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
    downgrade_to(config, _BEFORE)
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

        apply_migrations(config, _THIS)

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
    apply_migrations(config, _BEFORE)
    try:
        conn = await asyncpg.connect(**config)
        try:
            made = await _definitions(conn)
        finally:
            await conn.close()
        assert all(made)
        apply_migrations(config, _THIS)

        downgrade_to(config, _BEFORE)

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
        apply_migrations(config, _THIS)

        conn = await asyncpg.connect(**config)
        try:
            assert await _trigger_and_function(conn) == (False, False)
            assert await _nullable(conn) == dict.fromkeys(_COLUMNS, False)
        finally:
            await conn.close()
    finally:
        apply_migrations(config)

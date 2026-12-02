"""``0136_drop_sandbox_snapshot_state`` against a real database.

The column goes, with what the lifecycle recorder kept of it; a group's other
transitions are recorded as before, and events already recorded stay. The
downgrade puts the column back, every group ``quiescent``, and records its
changes again.
"""

from __future__ import annotations

import json
from typing import TYPE_CHECKING, Any

import pytest
from tests.integration.storage.test_agent_job_store import (
    _reserve_shared_chat,
    pool as pool,
    store as store,
)
from tests.integration.storage.test_schema_upgrade import _db_config
from tests.support.migrations import apply_migrations, downgrade_to

if TYPE_CHECKING:
    import asyncpg

pytestmark = [pytest.mark.dbtest, pytest.mark.asyncio]

_BEFORE = "0135_drop_residency_grants"
_THIS = "0136_drop_sandbox_snapshot_state"


async def _column_stands(pool: asyncpg.Pool) -> bool:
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


async def test_the_column_goes_and_the_other_transitions_are_still_recorded(store, pool) -> None:
    config = _db_config()
    _job, _claim, sandbox = await _reserve_shared_chat(store)
    sandbox_id = sandbox["sandbox_id"]
    downgrade_to(config, _BEFORE)
    try:
        assert await _column_stands(pool)
        async with pool.acquire() as conn:
            # As the removed publisher left a group: mid-capture, for good.
            await conn.execute(
                "UPDATE agent_sandboxes SET snapshot_state = 'pending' WHERE id = $1", sandbox_id
            )
        recorded = await _events(pool, sandbox_id)
        assert recorded[-1]["event_type"] == "snapshot_state_changed"

        apply_migrations(config, _THIS)

        assert not await _column_stands(pool)
        # What was recorded stays.
        assert await _events(pool, sandbox_id) == recorded
        async with pool.acquire() as conn:
            await conn.execute(
                "UPDATE agent_sandboxes SET state = 'stopping' WHERE id = $1", sandbox_id
            )
        changed = (await _events(pool, sandbox_id))[len(recorded) :]
        assert [(row["event_type"], row["to_state"]) for row in changed] == [
            ("state_changed", "stopping")
        ]
        # A new group's creation no longer names the column.
        _other, _other_claim, created = await _reserve_shared_chat(store)
        (first, *_rest) = await _events(pool, created["sandbox_id"])
        assert first["event_type"] == "created"
        assert "snapshot_state" not in first["details"]
        assert set(first["details"]) == {
            "container_present",
            "inventory_archived",
            "deletion_state",
        }
    finally:
        apply_migrations(config)


async def test_a_downgrade_puts_the_column_back_quiescent_and_records_it_again(store, pool) -> None:
    config = _db_config()
    _job, _claim, sandbox = await _reserve_shared_chat(store)
    sandbox_id = sandbox["sandbox_id"]
    assert not await _column_stands(pool)
    downgrade_to(config, _BEFORE)
    try:
        async with pool.acquire() as conn:
            assert (
                await conn.fetchval(
                    "SELECT snapshot_state FROM agent_sandboxes WHERE id = $1", sandbox_id
                )
                == "quiescent"
            )
            await conn.execute(
                "UPDATE agent_sandboxes SET snapshot_state = 'dirty' WHERE id = $1", sandbox_id
            )
        last = (await _events(pool, sandbox_id))[-1]
        assert (last["event_type"], last["from_state"], last["to_state"]) == (
            "snapshot_state_changed",
            "quiescent",
            "dirty",
        )
        apply_migrations(config, _THIS)
        assert not await _column_stands(pool)
    finally:
        apply_migrations(config)

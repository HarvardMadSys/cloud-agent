"""``0122_drop_goal_report_routing`` against a real database.

It removes ``goal_report_v1`` from every turn's ``metadata.requires``, and the
key where nothing else is left in it, and changes nothing else. The downgrade
changes nothing.
"""

from __future__ import annotations

import json
from typing import TYPE_CHECKING, Any

import pytest
from tests.integration.storage.test_agent_job_store import pool as pool
from tests.integration.storage.test_schema_upgrade import _db_config
from tests.support.migrations import apply_migrations, downgrade_to

if TYPE_CHECKING:
    import asyncpg

pytestmark = pytest.mark.dbtest

_BEFORE = "0121_drop_mcp_revocation"
_THIS = "0122_drop_goal_report_routing"

#: Each turn's metadata as an earlier release stored it, and what it must become.
_CASES: dict[str, tuple[dict[str, Any] | None, dict[str, Any] | None]] = {
    "round": (
        {"requires": ["goal_report_v1"], "ticket": "ABC"},
        {"ticket": "ABC"},
    ),
    "follow-up": (
        {"requires": ["goal_report_v1"], "_agent_base_ref": "dev"},
        {"_agent_base_ref": "dev"},
    ),
    "other-requirement": (
        {"requires": ["kata", "goal_report_v1"]},
        {"requires": ["kata"]},
    ),
    "untouched": ({"requires": ["kata"], "ticket": "XYZ"}, {"requires": ["kata"], "ticket": "XYZ"}),
    "no-requirement": ({"ticket": "XYZ"}, {"ticket": "XYZ"}),
    "no-metadata": (None, None),
    "not-a-list": ({"requires": "goal_report_v1"}, {"requires": "goal_report_v1"}),
}


async def _store_as_before(pool: asyncpg.Pool) -> None:
    """A conversation for each case, whose turn holds that case's metadata."""
    async with pool.acquire() as conn:
        for name, (metadata, _after) in _CASES.items():
            await conn.execute(
                "INSERT INTO agent_threads "
                "(id, user_id, repo, title, title_source, execution_profile) "
                "VALUES ($1, 'user-goal-req', 'owner/repo', 'Goal', 'fallback', 'trusted-v1')",
                f"athr_goal_req_{name}",
            )
            await conn.execute(
                """
                INSERT INTO agent_jobs
                    (id, thread_id, turn_no, user_id, task_prompt, runtime, model, metadata)
                VALUES ($1, $2, 1, 'user-goal-req', 'go', 'codex', 'm', $3::jsonb)
                """,
                f"ajob_goal_req_{name}",
                f"athr_goal_req_{name}",
                None if metadata is None else json.dumps(metadata),
            )


async def _metadata(pool: asyncpg.Pool) -> dict[str, Any]:
    """Each case's stored metadata, decoded."""
    async with pool.acquire() as conn:
        rows = await conn.fetch(
            "SELECT id, metadata FROM agent_jobs WHERE user_id = 'user-goal-req'"
        )
    return {
        row["id"].removeprefix("ajob_goal_req_"): (
            None if row["metadata"] is None else json.loads(row["metadata"])
        )
        for row in rows
    }


async def _clean_up(pool: asyncpg.Pool) -> None:
    async with pool.acquire() as conn:
        await conn.execute("DELETE FROM agent_jobs WHERE user_id = 'user-goal-req'")
        await conn.execute("DELETE FROM agent_threads WHERE user_id = 'user-goal-req'")


@pytest.mark.asyncio
async def test_the_requirement_goes_and_everything_else_stays(pool) -> None:
    config = _db_config()
    downgrade_to(config, _BEFORE)
    try:
        await _store_as_before(pool)

        apply_migrations(config, _THIS)

        assert await _metadata(pool) == {name: after for name, (_, after) in _CASES.items()}
    finally:
        apply_migrations(config)
        await _clean_up(pool)


@pytest.mark.asyncio
async def test_a_downgrade_changes_nothing(pool) -> None:
    config = _db_config()
    downgrade_to(config, _BEFORE)
    try:
        await _store_as_before(pool)
        apply_migrations(config, _THIS)
        migrated = await _metadata(pool)

        downgrade_to(config, _BEFORE)

        assert await _metadata(pool) == migrated
    finally:
        apply_migrations(config)
        await _clean_up(pool)

"""``0121_admin_sandbox_marker_guard`` against a real database.

Only the body of ``agent_mark_admin_sandbox_change`` changes: a transaction
that writes a sandbox group several times marks it changed once. A downgrade
puts back revision 0097's body, which writes the marker on every write.
"""

from __future__ import annotations

from typing import TYPE_CHECKING

import pytest
from alembic.config import Config
from alembic.script import ScriptDirectory
from tests.integration.storage.test_agent_job_store import pool as pool
from tests.integration.storage.test_schema_upgrade import _db_config
from tests.support.migrations import REPO, apply_migrations, downgrade_to

if TYPE_CHECKING:
    import asyncpg

pytestmark = pytest.mark.dbtest

_BEFORE = "0120_operator_model_budgets"
_THIS = "0121_admin_sandbox_marker_guard"


def test_the_revision_extends_the_one_migration_line() -> None:
    script = ScriptDirectory.from_config(Config(toml_file=str(REPO / "pyproject.toml")))
    assert script.get_revision(_THIS).down_revision == _BEFORE
    assert script.get_heads() == [_THIS]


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
async def test_a_group_is_marked_once_a_transaction_and_on_every_write_after_a_downgrade(pool):
    config = _db_config()
    async with pool.acquire() as conn:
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
        first, second = await _marker_versions(pool)
        assert second == first

        downgrade_to(config, _BEFORE)
        first, second = await _marker_versions(pool)
        assert second != first

        apply_migrations(config, _THIS)
        first, second = await _marker_versions(pool)
        assert second == first
    finally:
        apply_migrations(config)

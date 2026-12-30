"""The migration 0179: the copies kept of owners' model keys are deleted, the keys are not."""

from __future__ import annotations

from typing import TYPE_CHECKING

import pytest
from tests.support.agent_jobs import reserve_shared_chat
from tests.support.db import db_config
from tests.support.migrations import apply_migrations, downgrade_to
from tests.support.model_connections import OWNER_ID, use_test_cipher, verified_connection

if TYPE_CHECKING:
    import asyncpg

    from cloud_agent.storage.assembly import Storage

pytestmark = [pytest.mark.dbtest, pytest.mark.asyncio]

_BEFORE = "0178_new_sandbox_error"
_REVISION = "0179_delete_model_key_copies"


async def test_the_copies_go_and_the_connection_keeps_its_key(
    upgrade_store: Storage, mcp_pool: asyncpg.Pool, monkeypatch: pytest.MonkeyPatch
) -> None:
    use_test_cipher(monkeypatch)
    connection = await verified_connection(upgrade_store, OWNER_ID)
    job, _claim, sandbox = await reserve_shared_chat(upgrade_store, user_id=OWNER_ID)
    downgrade_to(db_config(), _BEFORE)
    await mcp_pool.execute(
        "INSERT INTO agent_model_connection_scan_keys "
        "(sandbox_id, connection_id, credential_revision, thread_id, key_ciphertext) "
        "SELECT $1, $2, revision, $3, 'a copy' FROM generate_series(1, 2) revision",
        sandbox["sandbox_id"],
        connection["id"],
        job["thread_id"],
    )

    apply_migrations(db_config(), _REVISION)

    assert await mcp_pool.fetchval("SELECT COUNT(*) FROM agent_model_connection_scan_keys") == 0
    assert connection == await upgrade_store.model_connections.get_model_connection(
        user_id=OWNER_ID, connection_id=connection["id"]
    )

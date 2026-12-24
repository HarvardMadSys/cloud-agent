"""The migration 0179: the copies kept of owners' model keys are deleted, the keys are not."""

from __future__ import annotations

from typing import TYPE_CHECKING

import pytest
from tests.support.agent_jobs import reserve_shared_chat
from tests.support.db import db_config
from tests.support.migrations import REPO, apply_migrations, downgrade_to
from tests.support.model_connections import OWNER_ID, use_test_cipher, verified_connection

if TYPE_CHECKING:
    import asyncpg

    from cloud_agent.storage.assembly import Storage

pytestmark = [pytest.mark.dbtest, pytest.mark.asyncio]

_BEFORE = "0178_new_sandbox_error"
_REVISION = "0179_delete_model_key_copies"
_HEADING = "### Copies of owners' model keys are deleted\n"


def _note_sql() -> str:
    notes = (REPO / "docs" / "developer" / "upgrade-notes.md").read_text(encoding="utf-8")
    section = notes.split(_HEADING, 1)[1].split("\n### ", 1)[0]
    assert section.count("```sql\n") == 1
    return section.split("```sql\n", 1)[1].split("```", 1)[0]


@pytest.mark.parametrize("through", ["revision", "note"])
async def test_the_copies_go_and_the_connection_keeps_its_key(
    upgrade_store: Storage,
    mcp_pool: asyncpg.Pool,
    monkeypatch: pytest.MonkeyPatch,
    through: str,
) -> None:
    use_test_cipher(monkeypatch)
    connection = await verified_connection(upgrade_store, OWNER_ID)
    job, _claim, sandbox = await reserve_shared_chat(upgrade_store, user_id=OWNER_ID)
    await mcp_pool.execute(
        "INSERT INTO agent_model_connection_scan_keys "
        "(sandbox_id, connection_id, credential_revision, thread_id, key_ciphertext) "
        "SELECT $1, $2, revision, $3, 'a copy' FROM generate_series(1, 2) revision",
        sandbox["sandbox_id"],
        connection["id"],
        job["thread_id"],
    )

    if through == "revision":
        downgrade_to(db_config(), _BEFORE)
        apply_migrations(db_config(), _REVISION)
    else:
        await mcp_pool.execute(_note_sql())

    assert await mcp_pool.fetchval("SELECT COUNT(*) FROM agent_model_connection_scan_keys") == 0
    assert connection == await upgrade_store.model_connections.get_model_connection(
        user_id=OWNER_ID, connection_id=connection["id"]
    )

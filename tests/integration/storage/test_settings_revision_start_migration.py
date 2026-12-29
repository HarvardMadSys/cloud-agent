"""A server added under an earlier server's name never repeats that server's revisions."""

from __future__ import annotations

import json

import asyncpg
import pytest
from tests.support.db import db_config
from tests.support.migrations import apply_migrations, downgrade_to

pytestmark = [pytest.mark.dbtest, pytest.mark.asyncio]

_BEFORE = "0200_settled_outcome"
_REVISION = "0201_settings_revision_start"

_ADD = "INSERT INTO agent_runner_hosts (host, credential_hash) VALUES ($1, 'hash')"
_READ = "SELECT settings_revision FROM agent_runner_hosts WHERE host = $1"


@pytest.fixture
async def conn(storage):
    connection = await asyncpg.connect(**db_config())
    yield connection
    await connection.close()
    apply_migrations(db_config())


async def test_every_server_starts_at_a_number_of_its_own(conn):
    downgrade_to(db_config(), _BEFORE)
    await conn.execute(_ADD, "runner-a")
    await conn.execute("UPDATE agent_runner_hosts SET settings_revision = 7, slots_desired = 3")
    assert await conn.fetchval(_READ, "runner-a") == 7

    apply_migrations(db_config(), _REVISION)

    first = await conn.fetchval(_READ, "runner-a")
    assert first >= 1_000_000
    # As the release before does it.
    await conn.execute("UPDATE agent_runner_hosts SET settings_revision = settings_revision + 1")
    assert await conn.fetchval(_READ, "runner-a") == first + 1

    await conn.execute("DELETE FROM agent_runner_hosts")
    await conn.execute(_ADD, "runner-a")
    assert await conn.fetchval(_READ, "runner-a") == first + 1_000_000

    downgrade_to(db_config(), _BEFORE)
    await conn.execute(_ADD, "runner-b")
    assert await conn.fetchval(_READ, "runner-a") == first + 1_000_000
    assert await conn.fetchval(_READ, "runner-b") == 0

    # A record of a server that is gone holds a higher number than any row.
    await conn.execute(
        """INSERT INTO agent_admin_audit_log
               (action, actor_id, admin_ip, target_type, target_id, details, success, outcome)
           VALUES ('agent.runner_host.set_slots', 'x', 'x', 'host', 'runner-c', $1::jsonb,
                   TRUE, 'applied')""",
        json.dumps({"revision": 9_000_002}),
    )
    apply_migrations(db_config(), _REVISION)
    starts = {await conn.fetchval(_READ, host) for host in ("runner-a", "runner-b")}
    assert starts == {10_000_000, 11_000_000}

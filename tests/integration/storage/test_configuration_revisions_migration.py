"""The revisions are added while the previous release writes the same rows."""

from __future__ import annotations

import asyncpg
import pytest
from tests.support.db import db_config
from tests.support.migrations import apply_migrations, downgrade_to

pytestmark = [pytest.mark.dbtest, pytest.mark.asyncio]

_BEFORE = "0195_forget_unused_sandbox"
_REVISION = "0196_configuration_revisions"

_READ = """SELECT host_settings_revision, compute_defaults_revision, settings_revision,
                  host_settings::text, compute_defaults::text, settings_desired::text, slots_desired
           FROM agent_runner_policy, agent_runner_hosts"""


@pytest.fixture
async def conn(storage):
    connection = await asyncpg.connect(**db_config())
    yield connection
    await connection.close()
    apply_migrations(db_config())


async def test_saved_values_stay_and_the_previous_release_still_writes(conn):
    downgrade_to(db_config(), _BEFORE)
    await conn.execute(
        """UPDATE agent_runner_policy SET host_settings='{"agent_timeout_s": 7200}',
               compute_defaults='{"ssh_connection_id": "key"}'"""
    )
    await conn.execute(
        """INSERT INTO agent_runner_hosts (host, credential_hash, settings_desired, slots_desired)
           VALUES ('runner-a', 'hash', '{"agent_timeout_s": 900}', 3)"""
    )

    apply_migrations(db_config(), _REVISION)

    saved = ('{"agent_timeout_s": 7200}', '{"ssh_connection_id": "key"}')
    assert tuple(await conn.fetchrow(_READ)) == (0, 0, 0, *saved, '{"agent_timeout_s": 900}', 3)

    # Its statements name neither revision.
    await conn.execute(
        """INSERT INTO agent_runner_policy (id, host_settings, host_settings_import_excluded)
           VALUES (TRUE, '{}', '{agent_timeout_s}')
           ON CONFLICT (id) DO UPDATE SET host_settings = EXCLUDED.host_settings"""
    )
    await conn.execute("UPDATE agent_runner_hosts SET slots_desired=4 WHERE host='runner-a'")
    await conn.execute("INSERT INTO agent_runner_hosts (host, credential_hash) VALUES ('b', 'h')")
    assert await conn.fetchval("SELECT SUM(settings_revision) FROM agent_runner_hosts") == 0
    assert tuple(await conn.fetchrow(_READ + " WHERE host='runner-a'")) == (
        *(0, 0, 0, "{}", '{"ssh_connection_id": "key"}'),
        *('{"agent_timeout_s": 900}', 4),
    )

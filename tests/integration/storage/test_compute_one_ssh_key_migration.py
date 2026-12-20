"""Revision 0158: one SSH key, named in Settings, for every machine.

The upgrade names the key machines already trust first, Server setup's,
forgets each provider's own key and drops the auto-scaling policy's; the
downgrade gives them all the one key again.
"""

from __future__ import annotations

import json
from typing import TYPE_CHECKING

import asyncpg
import pytest
from tests.support.db import db_config
from tests.support.migrations import apply_migrations, downgrade_to

if TYPE_CHECKING:
    from cloud_agent.storage.assembly import Storage

pytestmark = [pytest.mark.dbtest, pytest.mark.asyncio]

_BEFORE = "0157_provider_sign_in_key"
_REVISION = "0158_one_ssh_key"

_KEYS = """
    INSERT INTO agent_compute_connections
        (id, name, provider_id, secret_ciphertext, masked_summary)
    SELECT id, id, provider, 'ciphertext', 'configured'
    FROM (VALUES ('setup-key', 'existing_ssh'), ('cloud-key', 'existing_ssh'),
                 ('policy-key', 'existing_ssh'), ('server-key', 'existing_ssh'),
                 ('lab', 'cloudlab')) AS saved(id, provider);
"""


async def _execute(config, *statements: tuple[str, ...]) -> None:
    conn = await asyncpg.connect(**config)
    try:
        for statement, *args in statements:
            await conn.execute(statement, *args)
    finally:
        await conn.close()


async def _defaults(config) -> dict:
    conn = await asyncpg.connect(**config)
    try:
        return json.loads(
            await conn.fetchval("SELECT compute_defaults FROM agent_runner_policy WHERE id")
        )
    finally:
        await conn.close()


async def _policy_key(config) -> str | None:
    conn = await asyncpg.connect(**config)
    try:
        return await conn.fetchval(
            "SELECT ssh_connection_id FROM agent_cloudlab_autoscaling_policy WHERE id"
        )
    finally:
        await conn.close()


async def _policy_columns(config) -> set[str]:
    conn = await asyncpg.connect(**config)
    try:
        rows = await conn.fetch(
            """SELECT column_name FROM information_schema.columns
               WHERE table_name = 'agent_cloudlab_autoscaling_policy'"""
        )
    finally:
        await conn.close()
    return {row["column_name"] for row in rows}


async def test_server_setups_key_becomes_the_one_key_and_the_others_go(upgrade_store: Storage):
    config = db_config()
    downgrade_to(config, _BEFORE)
    await _execute(
        config,
        (_KEYS,),
        (
            """INSERT INTO agent_cloudlab_autoscaling_policy
                   (id, provider_id, connection_id, ssh_connection_id)
               VALUES (TRUE, 'cloudlab', 'lab', 'policy-key')
               ON CONFLICT (id) DO UPDATE SET provider_id=EXCLUDED.provider_id,
                   connection_id=EXCLUDED.connection_id,
                   ssh_connection_id=EXCLUDED.ssh_connection_id""",
        ),
        (
            "UPDATE agent_runner_policy SET compute_defaults=$1::jsonb WHERE id",
            json.dumps(
                {
                    "cloudlab": {"project": "lab", "ssh_connection_id": "cloud-key"},
                    "chameleon": {"ssh_connection_id": "policy-key"},
                    "automatic_setup": {"request": {"control": {"connection_id": "setup-key"}}},
                }
            ),
        ),
    )

    apply_migrations(config, _REVISION)

    # Server setup's machine trusts only its key; a new node installs any key.
    assert await _defaults(config) == {
        "ssh_connection_id": "setup-key",
        "cloudlab": {"project": "lab"},
        "chameleon": {},
        "automatic_setup": {"request": {"control": {"connection_id": "setup-key"}}},
    }
    assert "ssh_connection_id" not in await _policy_columns(config)

    downgrade_to(config, _BEFORE)
    assert await _defaults(config) == {
        "cloudlab": {"project": "lab", "ssh_connection_id": "setup-key"},
        "chameleon": {"ssh_connection_id": "setup-key"},
        "automatic_setup": {"request": {"control": {"connection_id": "setup-key"}}},
    }
    assert await _policy_key(config) == "setup-key"


async def test_a_running_pool_keeps_a_verified_key(upgrade_store: Storage):
    """An unverified key would stop the pool: it could neither acquire nor be checked."""
    config = db_config()
    downgrade_to(config, _BEFORE)
    await _execute(
        config,
        (_KEYS,),
        ("UPDATE agent_compute_connections SET status='verified' WHERE id='policy-key'",),
        (
            """INSERT INTO agent_cloudlab_autoscaling_policy
                   (id, enabled, provider_id, connection_id, ssh_connection_id)
               VALUES (TRUE, TRUE, 'cloudlab', 'lab', 'policy-key')
               ON CONFLICT (id) DO UPDATE SET enabled=EXCLUDED.enabled,
                   provider_id=EXCLUDED.provider_id, connection_id=EXCLUDED.connection_id,
                   ssh_connection_id=EXCLUDED.ssh_connection_id""",
        ),
        (
            "UPDATE agent_runner_policy SET compute_defaults=$1::jsonb WHERE id",
            json.dumps({"cloudlab": {"ssh_connection_id": "cloud-key"}}),
        ),
    )

    apply_migrations(config, _REVISION)

    assert (await _defaults(config))["ssh_connection_id"] == "policy-key"


async def test_an_existing_ssh_servers_key_is_named_when_nothing_else_is(
    upgrade_store: Storage,
):
    config = db_config()
    downgrade_to(config, _BEFORE)
    await _execute(
        config,
        (_KEYS,),
        (
            """INSERT INTO agent_compute_allocations
                   (id, name, provider_id, connection_id, mode, configuration)
               VALUES ('machine', 'machine', 'existing_ssh', 'server-key', 'attach', '{}')""",
        ),
        ("UPDATE agent_runner_policy SET compute_defaults='{}'::jsonb WHERE id",),
    )

    apply_migrations(config, _REVISION)

    assert await _defaults(config) == {"ssh_connection_id": "server-key"}


async def test_no_key_is_named_when_none_is_in_use(upgrade_store: Storage):
    config = db_config()
    downgrade_to(config, _BEFORE)
    await _execute(
        config,
        ("UPDATE agent_runner_policy SET compute_defaults=$1::jsonb WHERE id", '{"cloudlab": {}}'),
    )

    apply_migrations(config, _REVISION)

    assert await _defaults(config) == {"cloudlab": {}}

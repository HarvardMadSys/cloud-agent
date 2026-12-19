"""Revision 0157: each provider's defaults name the one SSH key new servers sign in with.

The upgrade names the key the auto-scaling policy uses, or else the newest
server's, and forgets every pasted SSH public key; the downgrade forgets the
named keys again.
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

_BEFORE = "0156_subscription_models"
_REVISION = "0157_provider_sign_in_key"
_PASTED = "ssh-ed25519 AAAAC3NzaC1lZDI1NTE5AAAAIPasted researcher@lab"

#: Saved keys and accounts, CloudLab servers whose newest signs in with
#: ``new-key``, a Chameleon server, a Chameleon auto-scaling policy, and an
#: acquisition awaiting placement that checkpointed its configuration, as
#: revision 0156 held them: defaults and configurations carry a pasted key.
_HISTORY = f"""
    INSERT INTO agent_compute_connections
        (id, name, provider_id, secret_ciphertext, masked_summary)
    SELECT id, id, provider, 'ciphertext', 'configured'
    FROM (VALUES ('old-key', 'existing_ssh'), ('new-key', 'existing_ssh'),
                 ('policy-key', 'existing_ssh'), ('lab', 'cloudlab'),
                 ('bare-metal', 'chameleon')) AS saved(id, provider);
    INSERT INTO agent_compute_allocations
        (id, name, provider_id, connection_id, ssh_connection_id, mode, configuration,
         created_at)
    VALUES
        ('older', 'older', 'cloudlab', 'lab', 'old-key', 'provision',
         '{{"project": "lab", "ssh_public_key": "{_PASTED}"}}', TIMESTAMPTZ '2026-01-01'),
        ('newer', 'newer', 'cloudlab', 'lab', 'new-key', 'provision',
         '{{"project": "lab"}}', TIMESTAMPTZ '2026-02-01'),
        ('leased', 'leased', 'chameleon', 'bare-metal', 'old-key', 'provision',
         '{{"ssh_public_key": "{_PASTED}"}}', TIMESTAMPTZ '2026-03-01');
    INSERT INTO agent_cloudlab_autoscaling_policy
        (id, provider_id, connection_id, ssh_connection_id, configuration)
    VALUES (TRUE, 'chameleon', 'bare-metal', 'policy-key',
            '{{"duration": 6, "ssh_public_key": "{_PASTED}"}}')
    ON CONFLICT (id) DO UPDATE SET provider_id=EXCLUDED.provider_id,
        connection_id=EXCLUDED.connection_id, ssh_connection_id=EXCLUDED.ssh_connection_id,
        configuration=EXCLUDED.configuration;
    INSERT INTO agent_compute_operations
        (id, request_id, fingerprint, kind, allocation_id, state, result)
    VALUES ('placing', 'placing', 'f', 'acquire', 'older', 'waiting',
            '{{"resource_ref": {{"external_id": "lab,exp",
               "config": {{"project": "lab", "ssh_public_key": "{_PASTED}"}}}}}}');
"""


async def _read(config) -> tuple[dict, dict, dict]:
    conn = await asyncpg.connect(**config)
    try:
        defaults = await conn.fetchval("SELECT compute_defaults FROM agent_runner_policy WHERE id")
        servers = await conn.fetch("SELECT id, configuration FROM agent_compute_allocations")
        policy = await conn.fetchval(
            "SELECT configuration FROM agent_cloudlab_autoscaling_policy WHERE id"
        )
    finally:
        await conn.close()
    return (
        json.loads(defaults),
        {row["id"]: json.loads(row["configuration"]) for row in servers},
        json.loads(policy) if policy is not None else {},
    )


async def test_the_upgrade_names_the_key_in_use_and_forgets_pasted_keys(upgrade_store: Storage):
    config = db_config()
    downgrade_to(config, _BEFORE)
    conn = await asyncpg.connect(**config)
    try:
        await conn.execute(_HISTORY)
        await conn.execute(
            "UPDATE agent_runner_policy SET compute_defaults=$1::jsonb WHERE id",
            json.dumps(
                {
                    "cloudlab": {"project": "lab", "ssh_public_key": _PASTED},
                    "chameleon": {"ssh_public_key": _PASTED},
                    "automatic_setup": {"request": {"control": {"connection_id": "old-key"}}},
                }
            ),
        )
    finally:
        await conn.close()

    apply_migrations(config, _REVISION)
    defaults, servers, policy = await _read(config)

    # The newest CloudLab server's key; the Chameleon policy's key before any server's.
    assert defaults["cloudlab"] == {"project": "lab", "ssh_connection_id": "new-key"}
    assert defaults["chameleon"] == {"ssh_connection_id": "policy-key"}
    assert defaults["automatic_setup"] == {"request": {"control": {"connection_id": "old-key"}}}
    assert servers == {"older": {"project": "lab"}, "newer": {"project": "lab"}, "leased": {}}
    assert policy == {"duration": 6}
    conn = await asyncpg.connect(**config)
    try:
        # The checkpoint an acquisition resumes from passes CloudLab's checks again.
        checkpoint = json.loads(
            await conn.fetchval("SELECT result FROM agent_compute_operations WHERE id='placing'")
        )
    finally:
        await conn.close()
    assert checkpoint == {"resource_ref": {"external_id": "lab,exp", "config": {"project": "lab"}}}

    downgrade_to(config, _BEFORE)
    defaults, _servers, _policy = await _read(config)
    assert defaults["cloudlab"] == {"project": "lab"}
    assert defaults["chameleon"] == {}


async def test_the_upgrade_names_no_key_when_nothing_signs_in_with_one(
    upgrade_store: Storage,
):
    config = db_config()
    downgrade_to(config, _BEFORE)
    conn = await asyncpg.connect(**config)
    try:
        await conn.execute(
            "UPDATE agent_runner_policy SET compute_defaults=$1::jsonb WHERE id",
            json.dumps({"cloudlab": {"project": "lab"}}),
        )
    finally:
        await conn.close()

    apply_migrations(config, _REVISION)
    defaults, _servers, _policy = await _read(config)

    # No server or policy signs in with a key, so none is named.
    assert defaults == {"cloudlab": {"project": "lab"}}

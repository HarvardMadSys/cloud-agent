"""The archive policy keeps another bucket in PostgreSQL, stores no default, and sets it once.

The bucket can change only while nothing read back from it is stored there
(#1014).
"""

from __future__ import annotations

from typing import TYPE_CHECKING

import pytest
from tests.support.admin_sandboxes import seed
from tests.support.configuration import save_settings
from tests.support.host_pool import archive_settings as _archive_settings

from cloud_agent.domain.configuration import SettingsRefused
from cloud_agent_shared.sandbox_archive_settings import (
    SANDBOX_ARCHIVE_BUCKET,
    SANDBOX_ARCHIVE_S3_URI,
)

if TYPE_CHECKING:
    from typing import Any

    from cloud_agent.storage.assembly import Storage
    from cloud_agent.storage.repositories.host_pool import PostgresHostPoolRepository

pytestmark = [pytest.mark.dbtest, pytest.mark.asyncio]

_OTHER = "example-archives"
_OTHER_URI = f"s3://{_OTHER}/cloud-agent/sandbox"
_IMAGE = "ghcr.io/example/cloud-agent-sandbox@sha256:" + "a" * 64


async def test_archive_policy_keeps_another_bucket_and_stores_no_default(
    host_pool_db, host_pool_store, hosts: PostgresHostPoolRepository
):
    """A configured bucket survives the round trip; the default is never stored.

    So a row saved before the bucket was a setting reads the same as one saved
    after it.
    """
    assert await _save(host_pool_store, 0, **_archive_settings(bucket=_OTHER)) == 1
    assert (await hosts.sandbox_archive_settings())["s3_uri"] == _OTHER_URI
    # A save that does not name the bucket keeps it.
    assert await _save(host_pool_store, 1, max_archive_bytes=1024**3) == 2
    assert (await hosts.sandbox_archive_settings())["s3_uri"] == _OTHER_URI

    assert await _save(host_pool_store, 2, bucket=SANDBOX_ARCHIVE_BUCKET) == 3
    assert (await hosts.sandbox_archive_settings())["s3_uri"] == SANDBOX_ARCHIVE_S3_URI
    async with host_pool_db.acquire() as conn:
        stored = await conn.fetchval(
            "SELECT sandbox_archive_settings ? 's3_uri' FROM agent_runner_policy WHERE id"
        )
    assert stored is False


async def _save(store: Storage, reviewed: int, **changes: Any) -> int:
    return await save_settings(store, "sandbox-archive", changes, reviewed=reviewed)


async def _archives_on(store: Storage) -> None:
    assert await _save(store, 0, **_archive_settings()) == 1


async def _moves(store: Storage) -> None:
    """The bucket can be changed, with archives left on."""
    assert await _save(store, 1, bucket=_OTHER) == 2
    saved = await store.host_pool.sandbox_archive_settings()
    assert (saved["enabled"], saved["s3_uri"]) == (True, _OTHER_URI)


async def _refused(store: Storage, reviewed: int, **changes: Any) -> str:
    """The message of a refused bucket change, which leaves the policy as it was."""
    before = await store.host_pool.sandbox_archive_settings()
    with pytest.raises(SettingsRefused) as refused:
        await _save(store, reviewed, bucket=_OTHER, **changes)
    assert await store.host_pool.sandbox_archive_settings() == before
    [refusal] = refused.value.refusals
    assert (refusal.key, refusal.reason) == ("bucket", "bucket_in_use")
    return refusal.message


async def _checkpointed(db, store, sandbox_id: str) -> None:
    """A stopped group on runner-a with one checkpoint stored in the bucket."""
    await seed(db, store, sandbox_id, state="stopped", host="runner-a")
    async with db.acquire() as conn:
        await conn.execute(
            """INSERT INTO agent_sandbox_checkpoints
               (id, sandbox_id, generation, host, container_id, base_image, runtime_id,
                object_key, sha256, size_bytes, new_layer_bytes, layer_count,
                format_version, captured_at, start_seq)
               VALUES ($1, $2, 1, 'runner-a', $3, $4, 'claude-code',
                       $5, $6, 4096, 2048, 3, 1, NOW(), 0)""",
            "c" * 32,
            sandbox_id,
            f"container-{sandbox_id}",
            _IMAGE,
            f"cloud-agent/sandbox/v2/{sandbox_id}.oci.tar",
            "e" * 64,
        )


async def test_the_bucket_stays_once_a_live_sandbox_has_a_checkpoint(host_pool_db, host_pool_store):
    """Restores read the bucket in force now, and a checkpoint row names none."""
    await _archives_on(host_pool_store)
    await _checkpointed(host_pool_db, host_pool_store, "kept")

    message = await _refused(host_pool_store, 1)
    assert (
        "1 checkpoint of a sandbox that may still be restored is stored in "
        f"{SANDBOX_ARCHIVE_S3_URI} and can be read back or deleted only in that bucket."
    ) in message
    assert "Moving a deployment to another bucket is not supported." in message
    # Disabling archives does not make the change safe: restores read it later.
    await _refused(host_pool_store, 1, enabled=False)

    assert await _save(host_pool_store, 1, max_archive_bytes=1024**3) == 2

    async with host_pool_db.acquire() as conn:
        await conn.execute("UPDATE agent_sandboxes SET state = 'lost' WHERE id = 'kept'")
    assert await _save(host_pool_store, 2, bucket=_OTHER) == 3


@pytest.mark.parametrize(
    ("state", "held"),
    [
        ("ready", True),
        ("queued", False),
        # Deleted through the bucket the policy names when the delete is signed.
        ("deleting", True),
    ],
)
async def test_the_bucket_stays_while_an_environment_snapshot_is_stored(
    host_pool_db, host_pool_store, state: str, held: bool
):
    """A snapshot is loaded from, and deleted in, the bucket in force now.

    One being built uploads to it.
    """
    await _archives_on(host_pool_store)
    async with host_pool_db.acquire() as conn:
        await conn.execute(
            "INSERT INTO agent_environment_snapshots (id, user_id, environment_id, revision, "
            "setup_fingerprint, state, base_image, source_sha, object_key, sha256, size_bytes, "
            "ready_at) VALUES ($1, 'u1', 'env-1', 1, $2, $3, $4, $5, $6, $7, 1024, NOW())",
            "d" * 32,
            "f" * 64,
            state,
            _IMAGE,
            "b" * 40,
            "cloud-agent/sandbox/env/snapshot.oci.tar",
            "e" * 64,
        )

    if held:
        assert "1 environment snapshot is stored in" in await _refused(host_pool_store, 1)
    else:
        await _moves(host_pool_store)


async def test_no_host_holds_back_a_bucket_change(host_pool_store, hosts):
    """Every host is sent the policy as it is saved, so none keeps the bucket.

    Whatever a host advertises, archives enabled in another bucket save at once.
    """
    await _archives_on(host_pool_store)
    await hosts.register_host(
        host="runner-a", credential_hash="a-hash", capabilities=["shared-sandbox-v1"]
    )
    await hosts.register_host(host="runner-b", credential_hash="b-hash")

    await _moves(host_pool_store)


#: The receipt columns each deletion state requires of a group.
_DELETION_RECEIPT = {
    "pending": "",
    "deleted": ", deletion_discard = TRUE",
}


@pytest.mark.parametrize(
    ("deletion", "held"),
    [("pending", True), ("deleted", False)],
)
async def test_a_checkpoint_holds_the_bucket_until_its_groups_deletion_completes(
    host_pool_db, host_pool_store, deletion: str, held: bool
):
    """A deletion that has not completed can still leave its group in service."""
    await _archives_on(host_pool_store)
    await _checkpointed(host_pool_db, host_pool_store, "kept")
    async with host_pool_db.acquire() as conn:
        await conn.execute(
            f"UPDATE agent_sandboxes SET deletion_state = $1{_DELETION_RECEIPT[deletion]} "
            "WHERE id = 'kept'",
            deletion,
        )

    if held:
        message = await _refused(host_pool_store, 1)
        assert "1 checkpoint of a sandbox that may still be restored is stored in" in message
    else:
        await _moves(host_pool_store)

"""The archive policy keeps another bucket in PostgreSQL, stores no default, and sets it once.

The bucket can change only while nothing read back from it is stored there
(#1014).
"""

from __future__ import annotations

from typing import TYPE_CHECKING

import pytest
from tests.support.admin_sandboxes import seed
from tests.support.host_pool import archive_settings as _archive_settings

from cloud_agent.domain.errors import Refused
from cloud_agent_shared.sandbox_archive_settings import SANDBOX_ARCHIVE_S3_URI

if TYPE_CHECKING:
    from typing import Any

    from cloud_agent.storage.repositories.host_pool import PostgresHostPoolRepository

pytestmark = [pytest.mark.dbtest, pytest.mark.asyncio]

_OTHER = "s3://example-archives/cloud-agent/sandbox"
_IMAGE = "ghcr.io/example/cloud-agent-sandbox@sha256:" + "a" * 64


async def test_archive_policy_keeps_another_bucket_and_stores_no_default(
    host_pool_db, hosts: PostgresHostPoolRepository
):
    """A configured bucket survives the round trip; the default is never stored.

    So a row saved before the bucket was a setting reads the same as one saved
    after it.
    """
    uri = "s3://example-archives/cloud-agent/sandbox"
    changed = await hosts.set_sandbox_archive_settings(
        expected_revision=0, settings=_archive_settings(s3_uri=uri)
    )
    assert changed is not None and changed["s3_uri"] == uri
    assert (await hosts.sandbox_archive_settings())["s3_uri"] == uri

    back = await hosts.set_sandbox_archive_settings(
        expected_revision=1, settings=_archive_settings(s3_uri=SANDBOX_ARCHIVE_S3_URI)
    )
    assert back is not None and back["revision"] == 2
    assert back["s3_uri"] == SANDBOX_ARCHIVE_S3_URI
    async with host_pool_db.acquire() as conn:
        stored = await conn.fetchval(
            "SELECT sandbox_archive_settings ? 's3_uri' FROM agent_runner_policy WHERE id"
        )
    assert stored is False


async def _save(
    hosts: PostgresHostPoolRepository, revision: int, **changes: Any
) -> dict[str, Any] | None:
    return await hosts.set_sandbox_archive_settings(
        expected_revision=revision, settings=_archive_settings(**changes)
    )


async def _refused(hosts: PostgresHostPoolRepository, revision: int, **changes: Any) -> str:
    """The message of a refused bucket change, which leaves the policy as it was."""
    before = await hosts.sandbox_archive_settings()
    with pytest.raises(Refused) as refused:
        await _save(hosts, revision, **changes)
    assert (refused.value.kind, refused.value.type) == ("conflict", "archive_bucket_locked")
    assert await hosts.sandbox_archive_settings() == before
    return refused.value.message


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


async def test_the_bucket_stays_once_a_live_sandbox_has_a_checkpoint(
    host_pool_db, host_pool_store, hosts
):
    """Restores read the bucket in force now, and a checkpoint row names none.

    So a change would leave the group to fail its restores and be lost. Other
    edits still save, and a group that can no longer be restored holds nothing.
    """
    assert await _save(hosts, 0) is not None
    await _checkpointed(host_pool_db, host_pool_store, "kept")

    message = await _refused(hosts, 1, s3_uri=_OTHER)
    assert (
        "1 checkpoint of a sandbox that may still be restored is stored in "
        f"{SANDBOX_ARCHIVE_S3_URI} and can be read back or deleted only in that bucket."
    ) in message
    assert "Moving a deployment to another bucket is not supported." in message
    # Disabling archives does not make the change safe: restores read it later.
    await _refused(hosts, 1, s3_uri=_OTHER, enabled=False)

    edited = await _save(hosts, 1, max_archive_bytes=1024**3)
    assert edited is not None and edited["revision"] == 2

    async with host_pool_db.acquire() as conn:
        await conn.execute("UPDATE agent_sandboxes SET state = 'lost' WHERE id = 'kept'")
    moved = await _save(hosts, 2, s3_uri=_OTHER, max_archive_bytes=1024**3)
    assert moved is not None and moved["s3_uri"] == _OTHER


@pytest.mark.parametrize(
    ("state", "held"),
    [
        ("ready", True),
        ("superseded", True),
        ("building", True),
        ("queued", False),
        ("failed", False),
        # Deleted through the bucket the policy names when the delete is signed.
        ("deleting", True),
    ],
)
async def test_the_bucket_stays_while_an_environment_snapshot_is_stored(
    host_pool_db, hosts, state: str, held: bool
):
    """A snapshot is loaded from, and deleted in, the bucket in force now.

    One being built uploads to it.
    """
    assert await _save(hosts, 0) is not None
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
        assert "1 environment snapshot is stored in" in await _refused(hosts, 1, s3_uri=_OTHER)
    else:
        moved = await _save(hosts, 1, s3_uri=_OTHER)
        assert moved is not None and moved["s3_uri"] == _OTHER


async def test_no_host_holds_back_a_bucket_change(host_pool_db, hosts):
    """Every host is sent the policy as it is saved, so none keeps the bucket.

    Whatever a host advertises, archives enabled in another bucket save at once.
    """
    assert await _save(hosts, 0) is not None
    await hosts.register_host(
        host="runner-a", credential_hash="a-hash", capabilities=["shared-sandbox-v1"]
    )
    await hosts.register_host(host="runner-b", credential_hash="b-hash")

    moved = await _save(hosts, 1, s3_uri=_OTHER)
    assert moved is not None
    assert (moved["enabled"], moved["s3_uri"], moved["revision"]) == (True, _OTHER, 2)


#: The receipt columns each deletion state requires of a group.
_DELETION_RECEIPT = {
    "pending": "",
    "archived": ", deletion_archive_key = 'cloud-agent/sandbox/deleted/kept.tar.zst', "
    "deletion_sha256 = repeat('e', 64), deletion_size_bytes = 4096",
    "failed": "",
    "deleted": ", deletion_discard = TRUE",
}


@pytest.mark.parametrize(
    ("deletion", "held"),
    [("pending", True), ("archived", True), ("failed", True), ("deleted", False)],
)
async def test_a_checkpoint_holds_the_bucket_until_its_groups_deletion_completes(
    host_pool_db, host_pool_store, hosts, deletion: str, held: bool
):
    """A deletion that has not completed can still leave its group in service.

    A ``pending`` or ``archived`` deletion that fails returns the group to
    service, as a ``failed`` one has, and the group is restored from its
    checkpoint like any other. Only a completed deletion lets the bucket go.
    """
    assert await _save(hosts, 0) is not None
    await _checkpointed(host_pool_db, host_pool_store, "kept")
    async with host_pool_db.acquire() as conn:
        await conn.execute(
            f"UPDATE agent_sandboxes SET deletion_state = $1{_DELETION_RECEIPT[deletion]} "
            "WHERE id = 'kept'",
            deletion,
        )

    if held:
        message = await _refused(hosts, 1, s3_uri=_OTHER)
        assert "1 checkpoint of a sandbox that may still be restored is stored in" in message
    else:
        moved = await _save(hosts, 1, s3_uri=_OTHER)
        assert moved is not None and moved["s3_uri"] == _OTHER

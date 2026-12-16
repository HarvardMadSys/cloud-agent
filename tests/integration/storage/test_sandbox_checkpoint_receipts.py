"""Real Postgres checks for host-reported sandbox checkpoint receipts."""

from datetime import timedelta

import pytest
from tests.support.admin_sandboxes import seed
from tests.support.sandbox_checkpoints import CAPTURED as _CAPTURED, checkpoint as _checkpoint

from cloud_agent.storage.repositories.admin.sandboxes import PostgresAdminSandboxQueries
from cloud_agent_shared.sandbox_archive_keys import checkpoint_object_key

pytestmark = [pytest.mark.dbtest, pytest.mark.asyncio]


async def test_a_receipt_is_recorded_once_for_the_groups_current_host(ledger_db, ledger_store):
    job = await seed(ledger_db, ledger_store, "asbx_receipt")

    first = await ledger_store.sandbox.record_sandbox_checkpoint(
        host="runner-one", thread_id=job["thread_id"], checkpoint=_checkpoint("asbx_receipt")
    )
    repeated = await ledger_store.sandbox.record_sandbox_checkpoint(
        host="runner-one", thread_id=job["thread_id"], checkpoint=_checkpoint("asbx_receipt")
    )

    assert first is True
    assert repeated is False
    async with ledger_db.acquire() as conn:
        rows = await conn.fetch("SELECT * FROM agent_sandbox_checkpoints")
    assert len(rows) == 1
    assert rows[0]["host"] == "runner-one"
    assert rows[0]["state"] == "reported"
    assert rows[0]["captured_at"] == _CAPTURED
    assert rows[0]["size_bytes"] == 4096


@pytest.mark.parametrize(
    ("host", "changes"),
    [
        ("runner-two", {}),
        ("runner-one", {"generation": 2}),
        ("runner-one", {"sandbox_id": "asbx_other"}),
    ],
)
async def test_a_stale_or_foreign_receipt_is_ignored(ledger_db, ledger_store, host, changes):
    job = await seed(ledger_db, ledger_store, "asbx_receipt")

    recorded = await ledger_store.sandbox.record_sandbox_checkpoint(
        host=host,
        thread_id=job["thread_id"],
        checkpoint=_checkpoint("asbx_receipt", **changes),
    )

    assert recorded is False
    async with ledger_db.acquire() as conn:
        assert await conn.fetchval("SELECT COUNT(*) FROM agent_sandbox_checkpoints") == 0


@pytest.mark.parametrize(
    "object_key",
    [
        # Another sandbox's checkpoint: a restore of this group would be signed a read of it.
        checkpoint_object_key(sandbox_id="asbx_victim", generation=1, checkpoint_id="c" * 32),
        # This sandbox's, but another generation's or another checkpoint's.
        checkpoint_object_key(sandbox_id="asbx_receipt", generation=2, checkpoint_id="c" * 32),
        checkpoint_object_key(sandbox_id="asbx_receipt", generation=1, checkpoint_id="f" * 32),
        "not-an-archive-key",
    ],
)
async def test_a_receipt_naming_another_object_is_refused(ledger_db, ledger_store, object_key):
    job = await seed(ledger_db, ledger_store, "asbx_receipt")

    recorded = await ledger_store.sandbox.record_sandbox_checkpoint(
        host="runner-one",
        thread_id=job["thread_id"],
        checkpoint=_checkpoint("asbx_receipt", object_key=object_key),
    )

    assert recorded is False
    async with ledger_db.acquire() as conn:
        assert await conn.fetchval("SELECT COUNT(*) FROM agent_sandbox_checkpoints") == 0
        assert (
            await conn.fetchval(
                "SELECT restore_checkpoint_id FROM agent_sandboxes WHERE id = 'asbx_receipt'"
            )
            is None
        )


@pytest.mark.parametrize("version_id", [None, "", "null"])
async def test_a_receipt_without_the_committed_version_is_refused(
    ledger_db, ledger_store, version_id
):
    job = await seed(ledger_db, ledger_store, "asbx_receipt")

    recorded = await ledger_store.sandbox.record_sandbox_checkpoint(
        host="runner-one",
        thread_id=job["thread_id"],
        checkpoint=_checkpoint("asbx_receipt", version_id=version_id),
    )

    assert recorded is False
    async with ledger_db.acquire() as conn:
        assert await conn.fetchval("SELECT COUNT(*) FROM agent_sandbox_checkpoints") == 0


async def test_admin_views_show_the_newest_checkpoint(ledger_db, ledger_store):
    job = await seed(ledger_db, ledger_store, "asbx_receipt")
    queries = PostgresAdminSandboxQueries(ledger_db)
    empty = await queries.detail("asbx_receipt")
    assert empty is not None
    assert empty.latest_checkpoint is None
    for index, captured in enumerate((_CAPTURED, _CAPTURED + timedelta(hours=1))):
        await ledger_store.sandbox.record_sandbox_checkpoint(
            host="runner-one",
            thread_id=job["thread_id"],
            checkpoint=_checkpoint(
                "asbx_receipt",
                checkpoint_id=f"{index}" * 32,
                created_at=captured.isoformat(),
                size_bytes=1000 + index,
            ),
        )

    detail = await queries.detail("asbx_receipt")
    trajectory = await queries.trajectory("asbx_receipt", cursor=None, limit=10)

    assert detail is not None and trajectory is not None
    for latest in (detail.latest_checkpoint, trajectory.latest_checkpoint):
        assert latest is not None
        assert latest.id == "1" * 32
        assert latest.size_bytes == 1001
        assert latest.durations_ms == {"commit": 10, "export": 20, "upload": 30}

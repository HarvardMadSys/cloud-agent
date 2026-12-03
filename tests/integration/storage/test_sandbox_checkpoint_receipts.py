"""Real Postgres checks for host-reported sandbox checkpoint receipts."""

from datetime import timedelta

import pytest
from tests.support.admin_sandboxes import seed
from tests.support.sandbox_checkpoints import CAPTURED as _CAPTURED, checkpoint as _checkpoint

from cloud_agent.storage.repositories.admin.sandboxes import PostgresAdminSandboxQueries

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
        ("runner-one", {"container_id": "container-replaced"}),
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


async def test_admin_views_show_the_newest_checkpoint(ledger_db, ledger_store):
    job = await seed(ledger_db, ledger_store, "asbx_receipt")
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
    queries = PostgresAdminSandboxQueries(ledger_db)

    detail = await queries.detail("asbx_receipt")
    trajectory = await queries.trajectory("asbx_receipt", cursor=None, limit=10)

    assert detail is not None and trajectory is not None
    for latest in (detail.latest_checkpoint, trajectory.latest_checkpoint):
        assert latest is not None
        assert latest.id == "1" * 32
        assert latest.size_bytes == 1001
        assert latest.durations_ms == {"commit": 10, "export": 20, "upload": 30}


async def test_a_sandbox_without_checkpoints_reports_none(ledger_db, ledger_store):
    await seed(ledger_db, ledger_store, "asbx_receipt")

    detail = await PostgresAdminSandboxQueries(ledger_db).detail("asbx_receipt")

    assert detail is not None
    assert detail.latest_checkpoint is None

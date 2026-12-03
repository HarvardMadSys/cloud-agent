"""A provider's refusal is kept on exactly the credential revision it refused."""

from __future__ import annotations

import asyncio
from uuid import uuid4

import pytest

from cloud_agent.storage._sql.compute_admission import lock_compute_entry

pytestmark = [pytest.mark.dbtest, pytest.mark.asyncio]


async def _account(repo, *, revision: int | None = None, secret: str = "token-v1") -> dict:
    return await repo.save_connection(
        connection_id="rejected-account",
        name="CloudLab account",
        provider_id="cloudlab",
        configuration={},
        secret_ciphertext=secret,
        masked_summary="API token configured",
        status="verified" if revision is None else "unverified",
        expected_revision=revision,
    )


async def test_a_refusal_marks_the_refused_revision_without_taking_a_new_one(
    host_pool_db, host_pool_store
):
    repo = host_pool_store.compute_resources
    saved = await _account(repo)

    assert await repo.reject_connection(connection_id=saved["id"], revision=saved["revision"])
    assert not await repo.reject_connection(connection_id=saved["id"], revision=saved["revision"])

    row = await repo.get_connection(saved["id"])
    assert row["status"] == "rejected"
    # An observation, not an edit: an editor holding this revision still saves.
    assert row["revision"] == saved["revision"]
    assert row["observed_at"] is not None
    replaced = await _account(repo, revision=saved["revision"], secret="token-v2")
    assert replaced["status"] == "unverified"


async def test_a_late_refusal_of_a_replaced_credential_leaves_the_new_one_alone(
    host_pool_db, host_pool_store
):
    repo = host_pool_store.compute_resources
    old = await _account(repo)
    new = await _account(repo, revision=old["revision"], secret="token-v2")

    assert not await repo.reject_connection(connection_id=old["id"], revision=old["revision"])

    assert (await repo.get_connection(new["id"]))["status"] == "unverified"


async def test_an_answered_read_clears_only_the_rejection_it_was_made_with(
    host_pool_db, host_pool_store
):
    repo = host_pool_store.compute_resources
    saved = await _account(repo)
    # Nothing to clear yet.
    assert not await repo.accept_connection(connection_id=saved["id"], revision=saved["revision"])
    assert await repo.reject_connection(connection_id=saved["id"], revision=saved["revision"])

    assert not await repo.accept_connection(
        connection_id=saved["id"], revision=saved["revision"] - 1
    )
    assert await repo.accept_connection(connection_id=saved["id"], revision=saved["revision"])

    row = await repo.get_connection(saved["id"])
    assert (row["status"], row["revision"]) == ("verified", saved["revision"])
    # A new, unchecked credential is not verified by a read made with the old one.
    new = await _account(repo, revision=saved["revision"], secret="token-v2")
    assert not await repo.accept_connection(connection_id=new["id"], revision=new["revision"])
    assert (await repo.get_connection(new["id"]))["status"] == "unverified"


async def test_an_answer_that_changes_nothing_does_not_wait_for_the_compute_fence(
    host_pool_db, host_pool_store
):
    # Every answered read of a working account reports to its account, and
    # host admission waits for the same fence.
    repo = host_pool_store.compute_resources
    saved = await _account(repo)
    account = {"connection_id": saved["id"], "revision": saved["revision"]}

    async with host_pool_db.acquire() as holder, holder.transaction():
        await lock_compute_entry(holder, exclusive=True)
        assert not await asyncio.wait_for(repo.accept_connection(**account), timeout=5)

    assert await repo.reject_connection(**account)
    async with host_pool_db.acquire() as holder, holder.transaction():
        await lock_compute_entry(holder, exclusive=True)
        assert not await asyncio.wait_for(repo.reject_connection(**account), timeout=5)
    assert (await repo.get_connection(saved["id"]))["status"] == "rejected"


async def test_allocations_carry_their_accounts_status_and_revision(host_pool_db, host_pool_store):
    repo = host_pool_store.compute_resources
    saved = await _account(repo)
    request = str(uuid4())
    operation = await repo.create_allocation_operation(
        request_id=request,
        fingerprint=request,
        kind="import",
        allocation={
            "name": "tracked",
            "provider_id": "cloudlab",
            "mode": "attach",
            "connection_id": saved["id"],
        },
        parameters={},
        requested_by="admin",
    )
    await repo.reject_connection(connection_id=saved["id"], revision=saved["revision"])

    single = await repo.get_allocation(operation["allocation_id"])
    snapshot = await repo.scheduling_inventory()
    (listed,) = [row for row in snapshot.allocations if row["id"] == operation["allocation_id"]]

    for row in (single, listed):
        assert row["connection_status"] == "rejected"
        assert row["connection_revision"] == saved["revision"]

"""What the control plane still knows of a finished deletion when its server is released.

Each deletion runs through the real store and the shipped Host code, and the shipped inventory then
compares the Host's receipts with the store's record.
"""

from __future__ import annotations

import json

import pytest
from tests.support.admin_sandboxes import member, seed
from tests.support.sandbox_deletions import request_delete, worker_fence
from tests.unit.test_compute_host_bootstrap import (
    INTENT,
    _host_archives,
    _run_inventory,
    _saved_checkpoint,
)
from tests.unit.test_sandbox_deletion_backup import _Manager, _upload

from cloud_agent.sandbox_archive.sandbox_archive import (
    DELETION_ARCHIVE_PREFIX,
    deletion_archive_key,
)
from cloud_agent.storage._sql.local_erasure import erase_owner_rows
from cloud_agent_host.archive.sandbox_deletion_backup import (
    ArchiveIdentity,
    SandboxDeletionBackupService,
)
from cloud_agent_host.container.chat_sandbox import ChatSandboxSpec
from cloud_agent_host.supervisor.shared_session_state import SharedMemberManifest
from cloud_agent_host.supervisor.shared_session_supervisor import SharedChatSessionSupervisor

pytestmark = [pytest.mark.dbtest, pytest.mark.asyncio]

HOST = INTENT.host
SANDBOX = "asbx_release"


async def _delete(db, store, archives, how, *, host=HOST) -> str:
    """Delete one chat's sandbox at the store and on its Host; the chat's owner."""
    origin = await seed(db, store, SANDBOX, state="stopped", host=host)
    await member(db, SANDBOX, origin, 0)
    assert await request_delete(store, SANDBOX, discard=how == "discarded") == "accepted"
    claim = await store.sandbox.claim_due_admin_sandbox_deletion(ttl_seconds=3600)
    fence = worker_fence(claim)
    spec = ChatSandboxSpec(
        thread_id=origin["thread_id"],
        sandbox_id=SANDBOX,
        generation=fence["generation"],
        runtime_id="claude-code",
    )
    supervisor = SharedChatSessionSupervisor(manager := _Manager(spec))
    manager.current = manager.current.__class__(
        **{**vars(manager.current), "container_id": fence["container_id"]}
    )
    supervisor.register_manifest(
        spec,
        [
            SharedMemberManifest(
                thread_id=origin["thread_id"], native_session_id="native", resident_slot_id=0
            )
        ],
        expected_container_id=fence["container_id"],
    )
    service = SandboxDeletionBackupService(supervisor, state_dir=archives)
    key = deletion_archive_key(SANDBOX, fence["request_id"], prefix=DELETION_ARCHIVE_PREFIX)
    request = (origin["thread_id"], fence["request_id"], fence["generation"], fence["container_id"])
    if how != "discarded":
        identity = ArchiveIdentity(*request, key)
        receipt = service.prepare(identity)
        _upload(service, identity, receipt)
    if how == "archived":
        stored = {"sha256": receipt["sha256"], "size_bytes": receipt["size_bytes"]}
        assert await store.sandbox.record_admin_sandbox_archive(
            **fence, archive_key=f"s3://bucket/{key}", **stored
        )
        service.commit(identity, **stored)
        # The container is gone, but the store does not know it yet.
        assert await _deletions(store) == {}
        assert await store.sandbox.complete_admin_sandbox_deletion(**fence)
        return origin["user_id"]
    if how in ("given_up", "aborted"):
        # Aborted, the request ends; otherwise it stays open and is given up for a discard.
        if how == "aborted":
            service.abort(identity)
        decision = await store.sandbox.fail_admin_sandbox_deletion(
            **fence, error="no answer", retain_pending=how == "given_up", retry_class="transient"
        )
        assert decision.recorded
        assert await request_delete(store, SANDBOX, discard=True) == "accepted"
        claim = await store.sandbox.claim_due_admin_sandbox_deletion(ttl_seconds=3600)
        assert (claim["deletion_request_id"] == fence["request_id"]) is (how == "given_up")
        fence = worker_fence(claim)
        request = (request[0], fence["request_id"], *request[2:])
    service.discard(ArchiveIdentity(*request, ""), sandbox_id=SANDBOX)
    assert await _deletions(store) == {}
    assert await store.sandbox.complete_admin_sandbox_discard(**fence)
    return origin["user_id"]


async def _deletions(store, kind="deletions") -> dict:
    return (await store.compute_resources.recorded_host_state(host=HOST))[kind]


@pytest.mark.parametrize("how", ["archived", "discarded", "given_up", "aborted"])
async def test_a_finished_deletion_is_still_known_once_its_account_is_erased(
    ledger_db, ledger_store, tmp_path, monkeypatch, capsys, how
):
    archives = _host_archives(tmp_path)
    owner = await _delete(ledger_db, ledger_store, archives, how)

    async def orphaned() -> bool:
        recorded = await ledger_store.compute_resources.recorded_host_state(host=HOST)
        return _run_inventory(tmp_path, monkeypatch, capsys, recorded)["orphan_state"]

    known = await _deletions(ledger_store)
    assert len(known) == 1
    # The request that ended without success, and none that went on and finished.
    aborted = await _deletions(ledger_store, "aborted")
    assert len(aborted) == (how == "aborted") and not aborted.keys() & known.keys()
    assert await orphaned() is False

    if how == "aborted":
        # A request recorded before the audit trail named the conversation: its sandbox still does.
        async with ledger_db.acquire() as conn, conn.transaction():
            before = await conn.fetch("SELECT id, details FROM agent_admin_audit_log")
            await conn.execute("UPDATE agent_admin_audit_log SET details = details - 'thread_id'")
        assert await _deletions(ledger_store, "aborted") == aborted
        assert await orphaned() is False
        async with ledger_db.acquire() as conn:
            for row in before:
                await conn.execute(
                    "UPDATE agent_admin_audit_log SET details = $2 WHERE id = $1", *row.values()
                )

    async with ledger_db.acquire() as conn, conn.transaction():
        await erase_owner_rows(conn, owner)
    async with ledger_db.acquire() as conn:
        assert await conn.fetchval("SELECT count(*) FROM agent_sandboxes") == 0
    # From the audit trail, which outlives the account.
    assert await _deletions(ledger_store) == known
    assert await _deletions(ledger_store, "aborted") == aborted
    assert await orphaned() is False
    assert (await ledger_store.compute_resources.recorded_host_state(host="other"))[
        "deletions"
    ] == {}

    # A request that ended another way is not a finished deletion.
    async with ledger_db.acquire() as conn:
        await conn.execute("UPDATE agent_admin_audit_outcomes SET outcome = 'cancelled'")
    assert await _deletions(ledger_store) == {}
    assert await orphaned() is True


async def test_a_server_an_erased_sandbox_had_moved_away_from_can_be_released(
    ledger_db, ledger_store, tmp_path, monkeypatch, capsys
):
    """Its deletion names the other Host, and its checkpoints and removals are erased with it."""
    archives = _host_archives(tmp_path)
    _saved_checkpoint(archives, SANDBOX)
    [receipt] = (archives / "checkpoints").iterdir()
    receipt.write_text(json.dumps({**json.loads(receipt.read_text()), "generation": 1}))
    owner = await _delete(
        ledger_db, ledger_store, tmp_path / "other-archives", "discarded", host="other"
    )

    async def orphaned() -> bool:
        recorded = await ledger_store.compute_resources.recorded_host_state(host=HOST)
        return _run_inventory(tmp_path, monkeypatch, capsys, recorded)["orphan_state"]

    # Its row is still there, and nothing on record says that it was ever on this Host.
    assert await _deletions(ledger_store, "erased") == {}
    assert await _deletions(ledger_store, "deleted") == {}
    assert await orphaned() is True

    async with ledger_db.acquire() as conn, conn.transaction():
        await erase_owner_rows(conn, owner)

    assert await _deletions(ledger_store, "erased") == {SANDBOX: 1}
    assert await orphaned() is False
    # Without a finished deletion on record, a missing row proves nothing.
    async with ledger_db.acquire() as conn:
        await conn.execute("UPDATE agent_admin_audit_outcomes SET outcome = 'cancelled'")
    assert await _deletions(ledger_store, "erased") == {}
    assert await orphaned() is True

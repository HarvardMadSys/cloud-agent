"""Real Postgres safety fences and ledger retention for archive-before-delete."""

import asyncio
import contextlib
import json
from datetime import UTC, datetime, timedelta

import asyncpg
import pytest
from tests.support.admin_sandboxes import archive_request, member, seed
from tests.support.agent_jobs import (
    claim_job as _claim,
    reserve_shared_chat as _reserve_shared_chat,
    shared_claim_attestation as _shared_claim_attestation,
)
from tests.support.follow_ups import append_follow_up
from tests.support.sandbox_deletions import request_delete, worker_fence
from tests.support.sandbox_restores import RESTORE_HOST as _RESTORE_HOST, enrol_host as _host
from tests.support.session_forks import refused_fork
from tests.support.usage import START

from cloud_agent.storage.repositories.sandbox import admin_deletion
from cloud_agent.workers import sandbox_deletion

pytestmark = [pytest.mark.dbtest, pytest.mark.asyncio]

ARCHIVE_URI = "s3://sandbox-archive-bucket/archives/exact-request.tar"
DIGEST = "a" * 64
#: What the result of an archived deletion names.
STORED = {"archive_key": ARCHIVE_URI, "sha256": DIGEST, "size_bytes": 4096}
ATTEMPT_LIMIT = "_DELETION_ATTEMPT_TELEMETRY_TIMEOUT_SECONDS"
ATTEMPT_LIMIT_S = getattr(admin_deletion, ATTEMPT_LIMIT)


@pytest.fixture(autouse=True)
def every_attempt_is_recorded(monkeypatch):
    """Wait for the record of an attempt, which a deletion on a busy machine goes on without."""
    monkeypatch.setattr(admin_deletion, ATTEMPT_LIMIT, 30)


@contextlib.contextmanager
def attempt_limit(monkeypatch):
    """The limit on the record of an attempt as it is in production."""
    with monkeypatch.context() as limited:
        limited.setattr(admin_deletion, ATTEMPT_LIMIT, ATTEMPT_LIMIT_S)
        yield


async def final_result(conn, sandbox_request="agent.sandbox.delete.requested"):
    """The final result the worker reported against the newest deletion request."""
    row = await conn.fetchrow(
        "SELECT r.outcome, r.reported_by, r.details FROM agent_admin_audit_outcomes r "
        "JOIN agent_admin_audit_log l ON l.id = r.event_id "
        "WHERE l.action = $1 ORDER BY l.id DESC LIMIT 1",
        sandbox_request,
    )
    if row is None:
        return None
    return row["outcome"], row["reported_by"], json.loads(row["details"])


async def checkpoint_archive(store, claim, **overrides):
    """Persist a receipt only after the worker independently verifies S3."""
    return await store.sandbox.record_admin_sandbox_archive(
        **(
            worker_fence(claim)
            | {"archive_key": ARCHIVE_URI, "sha256": DIGEST, "size_bytes": 4096}
            | overrides
        )
    )


async def test_discard_deletes_without_an_archive_receipt(ledger_db, ledger_store):
    origin = await seed(ledger_db, ledger_store, "asbx_discard", state="stopped")
    await member(ledger_db, "asbx_discard", origin, 0)
    assert await request_delete(ledger_store, "asbx_discard", discard=True) == "accepted"
    claim = await ledger_store.sandbox.claim_due_admin_sandbox_deletion(ttl_seconds=3600)
    assert claim is not None and claim["deletion_discard"] is True
    assert claim["deletion_state"] == "pending"
    assert not await ledger_store.sandbox.complete_admin_sandbox_deletion(**worker_fence(claim))
    assert await ledger_store.sandbox.complete_admin_sandbox_discard(**worker_fence(claim))
    assert await ledger_store.sandbox.complete_admin_sandbox_discard(**worker_fence(claim))
    detail = await ledger_store.admin_sandboxes.detail("asbx_discard")
    assert detail is not None
    assert detail.sandbox.deletion_state == "deleted"
    assert detail.sandbox.deletion_discard is True
    assert detail.sandbox.state == "lost"
    assert detail.sandbox.deletion_archive_key is None
    assert detail.sandbox.deleted_at is not None
    # Like an archived deletion, a finished discard leaves the default
    # inventory and is listed only with removed sandboxes.
    assert detail.sandbox.archived_at is not None
    listed = await ledger_store.admin_sandboxes.list_sandboxes(cursor=None, limit=100, state="all")
    assert listed.sandboxes == [] and listed.total_count == 0
    removed = await ledger_store.admin_sandboxes.list_sandboxes(
        cursor=None, limit=100, state="all", include_archived=True
    )
    assert [row.id for row in removed.sandboxes] == ["asbx_discard"]
    assert removed.sandboxes[0].deletion_state == "deleted"
    native = await ledger_store.sandbox.thread_sandbox(thread_id=origin["thread_id"])
    assert native is not None and native["native_state"] == "lost"
    async with ledger_db.acquire() as conn:
        actions = await conn.fetch("SELECT action FROM agent_admin_audit_log ORDER BY id")
        result = await final_result(conn)
        visibility = await conn.fetch(
            "SELECT from_state, to_state FROM agent_sandbox_events "
            "WHERE sandbox_id='asbx_discard' AND event_type='inventory_visibility_changed'"
        )
    # The administrator's request is the row; the worker reports its result.
    assert [row["action"] for row in actions] == ["agent.sandbox.delete.requested"]
    assert result == ("applied", "sandbox-deletion-worker", {"discarded": True})
    assert [tuple(row) for row in visibility] == [("visible", "archived")]
    # Its inventory entry can be restored and removed again, as an archived one can.
    assert await archive_request(ledger_store, "asbx_discard", archived=False) == "accepted"
    listed = await ledger_store.admin_sandboxes.list_sandboxes(cursor=None, limit=100, state="all")
    assert [row.id for row in listed.sandboxes] == ["asbx_discard"]
    assert await archive_request(ledger_store, "asbx_discard", archived=True) == "accepted"


async def test_a_retry_gets_the_checksum_of_an_archive_stored_in_parts(ledger_db, ledger_store):
    """S3 verifies the object again by it before the container goes."""
    composite = "A" * 43 + "=-6400"
    origin = await seed(ledger_db, ledger_store, "asbx_parts", state="stopped")
    await member(ledger_db, "asbx_parts", origin, 0)
    assert await request_delete(ledger_store, "asbx_parts") == "accepted"
    claim = await ledger_store.sandbox.claim_due_admin_sandbox_deletion(ttl_seconds=3600)
    assert claim is not None and claim["deletion_composite_sha256"] is None
    with pytest.raises(asyncpg.CheckViolationError):
        await checkpoint_archive(ledger_store, claim, composite_sha256=DIGEST)
    assert await checkpoint_archive(ledger_store, claim, composite_sha256=composite)
    assert await checkpoint_archive(ledger_store, claim, composite_sha256=composite)
    assert not await checkpoint_archive(ledger_store, claim)
    await ledger_store.sandbox.fail_admin_sandbox_deletion(
        **worker_fence(claim), error="lost answer", retain_pending=True, retry_class="transient"
    )
    async with ledger_db.acquire() as conn:
        await conn.execute("UPDATE agent_sandboxes SET deletion_retry_at = NOW()")
    again = await ledger_store.sandbox.claim_due_admin_sandbox_deletion(ttl_seconds=3600)
    assert again is not None
    assert (again["deletion_state"], again["deletion_composite_sha256"]) == ("archived", composite)


async def test_deletion_requires_verified_archive_and_retains_native_and_job_ledger(
    ledger_db, ledger_store
):
    origin = await seed(ledger_db, ledger_store, "asbx_delete", state="stopped")
    await member(ledger_db, "asbx_delete", origin, 0)
    assert await request_delete(ledger_store, "asbx_delete") == "accepted"
    assert await request_delete(ledger_store, "asbx_delete") == "accepted"
    assert not await ledger_store.sandbox.thread_workspace_ready(thread_id=origin["thread_id"])
    claim = await ledger_store.sandbox.claim_due_admin_sandbox_deletion(ttl_seconds=3600)
    assert claim is not None and claim["deletion_state"] == "pending"
    assert not await ledger_store.sandbox.complete_admin_sandbox_deletion(**worker_fence(claim))
    assert await checkpoint_archive(ledger_store, claim, archive_version_id="immutable-version")
    assert await checkpoint_archive(ledger_store, claim, archive_version_id="immutable-version")
    assert not await checkpoint_archive(
        ledger_store, claim, archive_key="s3://other-bucket/other.tar"
    )
    assert await ledger_store.sandbox.complete_admin_sandbox_deletion(**worker_fence(claim))
    assert await ledger_store.sandbox.complete_admin_sandbox_deletion(**worker_fence(claim))
    detail = await ledger_store.admin_sandboxes.detail("asbx_delete")
    assert detail is not None
    assert detail.sandbox.deletion_state == "deleted" and detail.sandbox.state == "lost"
    assert detail.sandbox.deletion_archive_key == ARCHIVE_URI
    assert detail.sandbox.deletion_archive_version_id == "immutable-version"
    assert detail.sandbox.deletion_sha256 == DIGEST
    assert detail.sandbox.deletion_size_bytes == 4096
    assert detail.sandbox.deleted_at is not None and detail.sandbox.archived_at is not None
    native = await ledger_store.sandbox.thread_sandbox(thread_id=origin["thread_id"])
    assert native is not None and native["native_state"] == native["context_status"] == "lost"
    assert native["native_session_id"] == f"PRIVATE-session-{origin['thread_id']}"
    assert not await ledger_store.sandbox.thread_workspace_ready(thread_id=origin["thread_id"])
    async with ledger_db.acquire() as conn:
        assert (
            await conn.fetchval("SELECT state FROM agent_jobs WHERE id=$1", origin["id"])
            == "failed"
        )
        logs = await conn.fetch("SELECT action, actor_id FROM agent_admin_audit_log ORDER BY id")
        result = await final_result(conn)
    # Requested twice, recorded once; the steps stay in the sandbox's history.
    assert [row["action"] for row in logs] == ["agent.sandbox.delete.requested"]
    assert logs[0]["actor_id"] == "admin:operator"
    assert result == ("applied", "sandbox-deletion-worker", STORED)
    assert await ledger_store.sandbox.claim_due_admin_sandbox_deletion(ttl_seconds=3600) is None
    assert await archive_request(ledger_store, "asbx_delete", archived=False) == "accepted"
    assert await archive_request(ledger_store, "asbx_delete", archived=True) == "accepted"
    assert "PRIVATE" not in detail.model_dump_json()


@pytest.mark.parametrize(
    ("change", "result"),
    [
        ("state='running'", "not_stopped"),
        ("active_operation_count=1", "busy"),
    ],
)
async def test_delete_refuses_live_or_unsettled_group(ledger_db, ledger_store, change, result):
    await seed(ledger_db, ledger_store, "asbx_busy", state="stopped")
    async with ledger_db.acquire() as conn:
        await conn.execute(f"UPDATE agent_sandboxes SET {change} WHERE id='asbx_busy'")
    assert await request_delete(ledger_store, "asbx_busy") == result
    async with ledger_db.acquire() as conn:
        assert await conn.fetchval("SELECT COUNT(*) FROM agent_admin_audit_log") == 0


@pytest.mark.parametrize(
    "changed", [{"generation": 2}, {"container_id": "other"}, {"last_activity_at": START}]
)
async def test_delete_rejects_changed_review(ledger_db, ledger_store, changed):
    await seed(ledger_db, ledger_store, "asbx_stale", state="stopped")
    assert await request_delete(ledger_store, "asbx_stale", **changed) == "stale"


async def test_sandbox_manager_confirmed_force_delete_atomically_repairs_stale_running_state(
    ledger_db, ledger_store
):
    origin = await seed(ledger_db, ledger_store, "asbx_force", state="running")
    await member(ledger_db, "asbx_force", origin, 0)
    async with ledger_db.acquire() as conn:
        await conn.execute(
            """
            UPDATE agent_sandboxes
            SET idle_deadline=NULL, terminal_count=0, terminal_count_observed_at=NOW(),
                resource_snapshot='{}'::jsonb, resource_sampled_at=NOW(),
                resource_received_at=NOW()
            WHERE id='asbx_force'
            """
        )

    assert (
        await request_delete(
            ledger_store,
            "asbx_force",
            sandbox_manager_confirmed_stopped=True,
            confirmed_docker_status="stopped",
        )
        == "accepted"
    )
    async with ledger_db.acquire() as conn:
        group = await conn.fetchrow(
            """
            SELECT state, deletion_state, idle_deadline, stop_requested_at,
                   resource_snapshot, resource_sampled_at, resource_received_at,
                   terminal_count, terminal_count_observed_at
            FROM agent_sandboxes WHERE id='asbx_force'
            """
        )
        resident_state = await conn.fetchval(
            "SELECT resident_state FROM agent_thread_sandbox_memberships "
            "WHERE sandbox_id='asbx_force'"
        )
        audit_proof = await conn.fetchrow(
            "SELECT details->>'force' AS force, "
            "details->>'sandbox_manager_confirmed_stopped' AS sandbox_manager_confirmed_stopped, "
            "details->>'docker_status' AS docker_status FROM agent_admin_audit_log "
            "WHERE action='agent.sandbox.delete.requested'"
        )
    assert group["state"] == "stopped" and group["deletion_state"] == "pending"
    for field in (
        "idle_deadline",
        "stop_requested_at",
        "resource_snapshot",
        "resource_sampled_at",
        "resource_received_at",
        "terminal_count",
        "terminal_count_observed_at",
    ):
        assert group[field] is None
    assert resident_state == "stopped"
    assert dict(audit_proof) == {
        "force": "true",
        "sandbox_manager_confirmed_stopped": "true",
        "docker_status": "stopped",
    }
    claim = await ledger_store.sandbox.claim_due_admin_sandbox_deletion(ttl_seconds=3600)
    assert claim is not None and claim["id"] == "asbx_force"


@pytest.mark.parametrize(("docker_status", "discard"), [("dead", True), ("paused", False)])
async def test_force_delete_repair_accepts_only_stopped_or_dead_host_status(
    ledger_db, ledger_store, docker_status, discard
):
    sandbox_id = f"asbx_force_{docker_status or 'missing'}"
    await seed(ledger_db, ledger_store, sandbox_id, state="running")
    result = await request_delete(
        ledger_store,
        sandbox_id,
        sandbox_manager_confirmed_stopped=True,
        confirmed_docker_status=docker_status,
        discard=discard,
    )
    detail = await ledger_store.admin_sandboxes.detail(sandbox_id)
    assert detail is not None
    if docker_status == "dead":
        assert result == "accepted"
        assert detail.sandbox.state == "stopped" and detail.sandbox.deletion_state == "pending"
        assert detail.sandbox.deletion_discard is discard
        async with ledger_db.acquire() as conn:
            recorded = await conn.fetchval(
                "SELECT details->>'docker_status' FROM agent_admin_audit_log "
                "WHERE action='agent.sandbox.delete.requested'"
            )
        assert recorded == "dead"
    else:
        assert result == "not_stopped"
        assert detail.sandbox.state == "running" and detail.sandbox.deletion_state == "none"


async def test_broker_confirmed_force_delete_keeps_all_busy_fences(ledger_db, ledger_store):
    await seed(ledger_db, ledger_store, "asbx_force_busy", state="running")
    async with ledger_db.acquire() as conn:
        await conn.execute(
            "UPDATE agent_sandboxes SET active_operation_count=1 WHERE id='asbx_force_busy'"
        )
    assert (
        await request_delete(
            ledger_store,
            "asbx_force_busy",
            sandbox_manager_confirmed_stopped=True,
            confirmed_docker_status="dead",
        )
        == "busy"
    )
    detail = await ledger_store.admin_sandboxes.detail("asbx_force_busy")
    assert detail is not None
    assert detail.sandbox.state == "running" and detail.sandbox.deletion_state == "none"


async def test_a_force_delete_whose_audit_fails_still_repairs_and_fences(ledger_db, ledger_store):
    """Recording never fails the action: the repair and the fence commit, the miss is counted."""
    origin = await seed(ledger_db, ledger_store, "asbx_force_audit", state="running")
    await member(ledger_db, "asbx_force_audit", origin, 0)
    async with ledger_db.acquire() as conn:
        await conn.execute(
            "ALTER TABLE agent_admin_audit_log ADD CONSTRAINT reject_force_delete_audit "
            "CHECK (action <> 'agent.sandbox.delete.requested')"
        )
    try:
        assert (
            await request_delete(
                ledger_store,
                "asbx_force_audit",
                sandbox_manager_confirmed_stopped=True,
                confirmed_docker_status="stopped",
            )
            == "accepted"
        )
        detail = await ledger_store.admin_sandboxes.detail("asbx_force_audit")
        assert detail is not None
        assert detail.sandbox.state == "stopped" and detail.sandbox.deletion_state == "pending"
        async with ledger_db.acquire() as conn:
            assert (
                await conn.fetchval(
                    "SELECT resident_state FROM agent_thread_sandbox_memberships "
                    "WHERE sandbox_id='asbx_force_audit'"
                )
                == "stopped"
            )
            assert await conn.fetchval("SELECT count(*) FROM agent_admin_audit_log") == 0
            failures = await conn.fetch(
                "SELECT action, error FROM agent_admin_audit_write_failures"
            )
            assert [tuple(row) for row in failures] == [
                ("agent.sandbox.delete.requested", "CheckViolationError")
            ]
    finally:
        async with ledger_db.acquire() as conn:
            await conn.execute(
                "ALTER TABLE agent_admin_audit_log DROP CONSTRAINT reject_force_delete_audit"
            )


async def test_delete_claim_excludes_other_workers_and_expired_worker_receipts(
    ledger_db, ledger_store
):
    await seed(ledger_db, ledger_store, "asbx_lease", state="stopped")
    assert await request_delete(ledger_store, "asbx_lease") == "accepted"
    claims = await asyncio.gather(
        ledger_store.sandbox.claim_due_admin_sandbox_deletion(ttl_seconds=3600),
        ledger_store.sandbox.claim_due_admin_sandbox_deletion(ttl_seconds=3600),
    )
    first = next(claim for claim in claims if claim is not None)
    assert sum(claim is not None for claim in claims) == 1
    assert await ledger_store.sandbox.renew_admin_sandbox_deletion_claim(
        **worker_fence(first), ttl_seconds=300
    )
    async with ledger_db.acquire() as conn:
        await conn.execute(
            "UPDATE agent_sandboxes SET deletion_claim_expires_at=NOW()-INTERVAL '1 second'"
        )
    assert not await checkpoint_archive(ledger_store, first)
    assert not await ledger_store.sandbox.renew_admin_sandbox_deletion_claim(**worker_fence(first))
    replacement = await ledger_store.sandbox.claim_due_admin_sandbox_deletion(ttl_seconds=3600)
    assert replacement is not None
    assert replacement["deletion_request_id"] == first["deletion_request_id"]
    assert replacement["deletion_claim_token"] != first["deletion_claim_token"]
    assert not await ledger_store.sandbox.fail_admin_sandbox_deletion(
        **worker_fence(first), error="stale"
    )
    assert await checkpoint_archive(ledger_store, replacement)


async def test_claim_serves_a_newer_request_before_older_ones_due_again(ledger_db, ledger_store):
    """Two slow failures taking turns ahead of a newer request must not starve it."""
    for sandbox_id in ("asbx_old_a", "asbx_old_b", "asbx_new"):
        await seed(ledger_db, ledger_store, sandbox_id, state="stopped")
    assert await request_delete(ledger_store, "asbx_old_a", discard=True) == "accepted"
    assert await request_delete(ledger_store, "asbx_old_b", discard=True) == "accepted"
    old_a = await ledger_store.sandbox.claim_due_admin_sandbox_deletion(ttl_seconds=3600)
    assert old_a is not None and old_a["id"] == "asbx_old_a"
    assert await ledger_store.sandbox.fail_admin_sandbox_deletion(
        **worker_fence(old_a),
        error="The host timed out.",
        retain_pending=True,
        retry_class="transient",
    )
    old_b = await ledger_store.sandbox.claim_due_admin_sandbox_deletion(ttl_seconds=3600)
    assert old_b is not None and old_b["id"] == "asbx_old_b"
    # The newer request arrives while that attempt is still waiting on its host.
    assert await request_delete(ledger_store, "asbx_new", discard=True) == "accepted"
    assert await ledger_store.sandbox.fail_admin_sandbox_deletion(
        **worker_fence(old_b),
        error="The host timed out.",
        retain_pending=True,
        retry_class="transient",
    )
    # The attempt outlasted the retry delay, so the first request is due again.
    async with ledger_db.acquire() as conn:
        await conn.execute(
            "UPDATE agent_sandboxes SET deletion_retry_at = clock_timestamp() WHERE id = $1",
            "asbx_old_a",
        )
    claim = await ledger_store.sandbox.claim_due_admin_sandbox_deletion(ttl_seconds=3600)
    assert claim is not None and claim["id"] == "asbx_new"
    retry = await ledger_store.sandbox.claim_due_admin_sandbox_deletion(ttl_seconds=3600)
    assert retry is not None and retry["id"] == "asbx_old_a"


async def test_a_claim_can_leave_out_what_takes_hours_or_all_else(ledger_db, ledger_store):
    """One deletion's archive must not hold up a discard, or the rest of an archived deletion."""

    async def claim_all(**selection):
        claims = []
        while claim := await ledger_store.sandbox.claim_due_admin_sandbox_deletion(
            ttl_seconds=3600, **selection
        ):
            claims.append(claim)
        return claims

    for sandbox_id in ("asbx_pack", "asbx_stored", "asbx_cleanup", "asbx_discard"):
        await seed(ledger_db, ledger_store, sandbox_id, state="stopped")
        discard = sandbox_id == "asbx_discard"
        assert await request_delete(ledger_store, sandbox_id, discard=discard) == "accepted"
    claims = {claim["id"]: claim for claim in await claim_all()}
    assert len(claims) == 4
    assert await checkpoint_archive(ledger_store, claims["asbx_stored"])
    assert await ledger_store.sandbox.renew_admin_sandbox_deletion_claim(
        **worker_fence(claims["asbx_cleanup"]), for_cleanup=True, cleanup_archive_key="key"
    )
    async with ledger_db.acquire() as conn:
        await conn.execute("UPDATE agent_sandboxes SET deletion_claim_expires_at=NULL")

    assert [claim["id"] for claim in await claim_all(packing=True)] == ["asbx_pack"]
    assert {claim["id"] for claim in await claim_all(packing=False)} == {
        "asbx_stored",
        "asbx_cleanup",
        "asbx_discard",
    }


async def test_deletion_receipt_rechecks_claim_expiry_after_a_plain_row_lock(
    ledger_db, ledger_store
):
    await seed(ledger_db, ledger_store, "asbx_blocked_lease", state="stopped")
    assert await request_delete(ledger_store, "asbx_blocked_lease") == "accepted"
    claim = await ledger_store.sandbox.claim_due_admin_sandbox_deletion(ttl_seconds=0.4)
    assert claim is not None
    archiving = None
    async with ledger_db.acquire() as blocker, blocker.transaction():
        blocker_pid = await blocker.fetchval("SELECT pg_backend_pid()")
        await blocker.fetchval(
            "SELECT id FROM agent_sandboxes WHERE id = $1 FOR UPDATE",
            claim["id"],
        )
        archiving = asyncio.create_task(checkpoint_archive(ledger_store, claim))
        waiting = False
        for _ in range(3000):
            waiting = await blocker.fetchval(
                "SELECT EXISTS (SELECT 1 FROM pg_locks "
                "WHERE NOT granted AND $1 = ANY(pg_blocking_pids(pid)))",
                blocker_pid,
            )
            if waiting:
                break
            await asyncio.sleep(0.01)
        assert waiting, "archive receipt did not wait on the sandbox row lock"
        await asyncio.sleep(0.55)

    assert archiving is not None
    assert not await asyncio.wait_for(archiving, timeout=30)
    detail = await ledger_store.admin_sandboxes.detail(claim["id"])
    assert detail is not None
    assert detail.sandbox.deletion_state == "pending"
    assert detail.sandbox.deletion_archive_key is None


@pytest.mark.parametrize(
    "changed",
    [
        {"request_id": "other-request"},
        {"claim_token": "other-worker"},
        {"generation": 2},
        {"container_id": "other-container"},
    ],
)
async def test_archive_and_completion_reject_changed_worker_fence(ledger_db, ledger_store, changed):
    await seed(ledger_db, ledger_store, "asbx_fence", state="stopped")
    assert await request_delete(ledger_store, "asbx_fence") == "accepted"
    claim = await ledger_store.sandbox.claim_due_admin_sandbox_deletion(ttl_seconds=3600)
    assert claim is not None
    assert not await checkpoint_archive(ledger_store, claim, **changed)
    assert await checkpoint_archive(ledger_store, claim)
    assert not await ledger_store.sandbox.complete_admin_sandbox_deletion(
        **(worker_fence(claim) | changed)
    )


@pytest.mark.parametrize("checkpoint", ["pending", "archived"])
async def test_failure_keeps_verified_or_uncertain_archives_fenced(
    ledger_db, ledger_store, checkpoint
):
    origin = await seed(ledger_db, ledger_store, "asbx_retry", state="stopped")
    await member(ledger_db, "asbx_retry", origin, 0)
    assert await request_delete(ledger_store, "asbx_retry") == "accepted"
    claim = await ledger_store.sandbox.claim_due_admin_sandbox_deletion(ttl_seconds=3600)
    assert claim is not None
    if checkpoint == "archived":
        assert await checkpoint_archive(ledger_store, claim)
    decision = await ledger_store.sandbox.fail_admin_sandbox_deletion(
        **worker_fence(claim),
        error="Archive operation will retry.",
        retain_pending=True,
        retry_class="transient",
    )
    assert decision.recorded is True
    assert decision.retry_scheduled is True
    assert decision.retry_at is not None
    assert decision.terminal_reason is None
    detail = await ledger_store.admin_sandboxes.detail("asbx_retry")
    assert detail is not None and detail.sandbox.deletion_state == checkpoint
    assert not await ledger_store.sandbox.thread_workspace_ready(thread_id=origin["thread_id"])
    assert await ledger_store.sandbox.claim_due_admin_sandbox_deletion(ttl_seconds=3600) is None
    async with ledger_db.acquire() as conn:
        await conn.execute("UPDATE agent_sandboxes SET deletion_retry_at=NOW()")
    retry = await ledger_store.sandbox.claim_due_admin_sandbox_deletion(ttl_seconds=3600)
    assert retry is not None and retry["deletion_request_id"] == claim["deletion_request_id"]
    assert retry["deletion_archive_key"] == (ARCHIVE_URI if checkpoint == "archived" else None)


async def test_safe_prearchive_failure_preserves_native_resume(ledger_db, ledger_store):
    origin = await seed(ledger_db, ledger_store, "asbx_failed", state="stopped")
    await member(ledger_db, "asbx_failed", origin, 0)
    assert await request_delete(ledger_store, "asbx_failed") == "accepted"
    claim = await ledger_store.sandbox.claim_due_admin_sandbox_deletion(ttl_seconds=3600)
    assert claim is not None
    decision = await ledger_store.sandbox.fail_admin_sandbox_deletion(
        **worker_fence(claim), error="Host confirmed archive preparation was aborted."
    )
    assert decision.recorded is True
    assert decision.retry_scheduled is False
    assert decision.retry_at is None
    assert decision.terminal_reason == "operator_action_required"
    detail = await ledger_store.admin_sandboxes.detail("asbx_failed")
    assert detail is not None and detail.sandbox.deletion_state == "failed"
    assert detail.sandbox.deletion_retry_exhausted_at is None
    async with ledger_db.acquire() as conn:
        # Not retained, so nothing runs again: the request has failed.
        assert await final_result(conn) == ("failed", "sandbox-deletion-worker", {})
    assert await ledger_store.sandbox.thread_workspace_ready(thread_id=origin["thread_id"])
    assert await request_delete(ledger_store, "asbx_failed") == "accepted"
    replacement = await ledger_store.admin_sandboxes.detail("asbx_failed")
    assert replacement is not None
    assert replacement.sandbox.deletion_request_id != claim["deletion_request_id"]
    assert replacement.sandbox.deletion_retry_exhausted_at is None


async def test_deletion_attempt_ledger_records_sanitized_failure_details(ledger_db, ledger_store):
    await seed(ledger_db, ledger_store, "asbx_attempt_ledger", state="stopped")
    assert await request_delete(ledger_store, "asbx_attempt_ledger") == "accepted"
    claim = await ledger_store.sandbox.claim_due_admin_sandbox_deletion(ttl_seconds=3600)
    assert claim is not None
    correlation_id = claim["deletion_attempt_correlation_id"]
    assert claim["deletion_attempt_number"] == 1
    assert await ledger_store.sandbox.update_admin_sandbox_deletion_attempt_stage(
        correlation_id=correlation_id,
        stage="archive_upload",
        sandbox_manager_status=503,
        cleanup_outcome="unconfirmed",
    )
    assert await ledger_store.sandbox.finish_admin_sandbox_deletion_attempt(
        correlation_id=correlation_id,
        failure_code="sandbox_manager_unavailable",
        sandbox_manager_status=503,
        retry_class="transient",
        cleanup_outcome="unconfirmed",
    )
    detail = await ledger_store.admin_sandboxes.detail("asbx_attempt_ledger")
    assert detail is not None and detail.sandbox.deletion_state == "pending"
    assert len(detail.deletion_attempts) == 1
    attempt = detail.deletion_attempts[0]
    assert attempt.correlation_id == correlation_id
    assert attempt.request_id == claim["deletion_request_id"]
    assert attempt.host_id == claim["host"]
    assert attempt.stage == "archive_upload"
    assert attempt.outcome == "lease_expired"
    assert attempt.failure_code == "sandbox_manager_unavailable"
    assert attempt.sandbox_manager_status == 503
    assert attempt.retry_class == "transient"
    assert attempt.retry_scheduled is None
    assert attempt.cleanup_outcome == "unconfirmed"


async def test_a_failed_attempt_that_runs_again_is_recorded_as_retrying(ledger_db, ledger_store):
    await seed(ledger_db, ledger_store, "asbx_attempt_retry", state="stopped")
    assert await request_delete(ledger_store, "asbx_attempt_retry") == "accepted"
    claim = await ledger_store.sandbox.claim_due_admin_sandbox_deletion(ttl_seconds=3600)
    assert claim is not None
    assert await ledger_store.sandbox.fail_admin_sandbox_deletion(
        **worker_fence(claim),
        error="The container is retained.",
        retain_pending=True,
        attempt_correlation_id=claim["deletion_attempt_correlation_id"],
        failure_code="sandbox_manager_unavailable",
        sandbox_manager_status=503,
        retry_class="transient",
        cleanup_outcome="unconfirmed",
    )
    detail = await ledger_store.admin_sandboxes.detail("asbx_attempt_retry")
    assert detail is not None and detail.sandbox.deletion_state == "pending"
    [attempt] = detail.deletion_attempts
    assert (attempt.outcome, attempt.retry_scheduled) == ("retrying", True)
    assert attempt.failure_code == "sandbox_manager_unavailable"
    assert attempt.sandbox_manager_status == 503
    assert attempt.retry_class == "transient"
    assert attempt.cleanup_outcome == "unconfirmed"


async def test_attempt_ledger_insert_timeout_does_not_rollback_or_strand_claim(
    ledger_db, ledger_store, monkeypatch
):
    """A telemetry outage cannot undo a properly fenced deletion claim."""
    sandbox_id = "asbx_attempt_telemetry_timeout"
    await seed(ledger_db, ledger_store, sandbox_id, state="stopped")
    assert await request_delete(ledger_store, sandbox_id) == "accepted"
    async with ledger_db.acquire() as conn:
        await conn.execute(
            """
            CREATE OR REPLACE FUNCTION stall_deletion_attempt_ledger_insert()
            RETURNS trigger LANGUAGE plpgsql AS $$
            BEGIN
                IF NEW.sandbox_id = 'asbx_attempt_telemetry_timeout' THEN
                    PERFORM pg_sleep(10);
                END IF;
                RETURN NEW;
            END;
            $$
            """
        )
        await conn.execute(
            """
            CREATE TRIGGER stall_deletion_attempt_ledger_insert
            BEFORE INSERT ON agent_sandbox_deletion_attempts
            FOR EACH ROW EXECUTE FUNCTION stall_deletion_attempt_ledger_insert()
            """
        )
    try:
        with attempt_limit(monkeypatch):
            async with asyncio.timeout(2):
                claim = await ledger_store.sandbox.claim_due_admin_sandbox_deletion(
                    ttl_seconds=3600
                )
        assert claim is not None
        assert claim["deletion_attempt_correlation_id"] is None
        assert claim["deletion_attempt_number"] is None
        async with ledger_db.acquire() as conn:
            assert (
                await conn.fetchval(
                    "SELECT deletion_claim_token FROM agent_sandboxes WHERE id=$1", sandbox_id
                )
                == claim["deletion_claim_token"]
            )
            assert (
                await conn.fetchval(
                    "SELECT deletion_retry_count FROM agent_sandboxes WHERE id=$1", sandbox_id
                )
                == 1
            )
    finally:
        async with ledger_db.acquire() as conn:
            await conn.execute(
                "DROP TRIGGER IF EXISTS stall_deletion_attempt_ledger_insert "
                "ON agent_sandbox_deletion_attempts"
            )
            await conn.execute("DROP FUNCTION IF EXISTS stall_deletion_attempt_ledger_insert()")

    async with ledger_db.acquire() as conn:
        await conn.execute(
            "UPDATE agent_sandboxes SET deletion_claim_expires_at=NOW()-INTERVAL '1 second' "
            "WHERE id=$1",
            sandbox_id,
        )
    reclaimed = await ledger_store.sandbox.claim_due_admin_sandbox_deletion(ttl_seconds=3600)
    assert reclaimed is not None
    assert reclaimed["id"] == sandbox_id
    assert reclaimed["deletion_retry_count"] == 2
    assert reclaimed["deletion_attempt_number"] == 1


async def test_attempt_ledger_finish_timeout_does_not_rollback_deletion(
    ledger_db, ledger_store, monkeypatch
):
    """A diagnostic write cannot undo an externally confirmed deletion."""
    sandbox_id = "asbx_attempt_finish_telemetry_timeout"
    await seed(ledger_db, ledger_store, sandbox_id, state="stopped")
    assert await request_delete(ledger_store, sandbox_id) == "accepted"
    claim = await ledger_store.sandbox.claim_due_admin_sandbox_deletion(ttl_seconds=3600)
    assert claim is not None
    assert await checkpoint_archive(ledger_store, claim)
    async with ledger_db.acquire() as conn:
        await conn.execute(
            """
            CREATE OR REPLACE FUNCTION stall_deletion_attempt_ledger_finish()
            RETURNS trigger LANGUAGE plpgsql AS $$
            BEGIN
                IF OLD.sandbox_id = 'asbx_attempt_finish_telemetry_timeout'
                   AND NEW.outcome <> 'running' THEN
                    PERFORM pg_sleep(10);
                END IF;
                RETURN NEW;
            END;
            $$
            """
        )
        await conn.execute(
            """
            CREATE TRIGGER stall_deletion_attempt_ledger_finish
            BEFORE UPDATE ON agent_sandbox_deletion_attempts
            FOR EACH ROW EXECUTE FUNCTION stall_deletion_attempt_ledger_finish()
            """
        )
    try:
        with attempt_limit(monkeypatch):
            async with asyncio.timeout(2):
                assert await ledger_store.sandbox.complete_admin_sandbox_deletion(
                    **worker_fence(claim),
                    attempt_correlation_id=claim["deletion_attempt_correlation_id"],
                )
        detail = await ledger_store.admin_sandboxes.detail(sandbox_id)
        assert detail is not None and detail.sandbox.deletion_state == "deleted"
        assert detail.sandbox.deletion_archive_key == ARCHIVE_URI
        assert detail.sandbox.deletion_sha256 == DIGEST
        assert detail.sandbox.deletion_size_bytes == 4096
        assert detail.deletion_attempts[0].outcome == "running"
    finally:
        async with ledger_db.acquire() as conn:
            await conn.execute(
                "DROP TRIGGER IF EXISTS stall_deletion_attempt_ledger_finish "
                "ON agent_sandbox_deletion_attempts"
            )
            await conn.execute("DROP FUNCTION IF EXISTS stall_deletion_attempt_ledger_finish()")


async def test_uncertain_host_abort_retries_cleanup_only_and_keeps_original_key(
    ledger_db, ledger_store
):
    origin = await seed(ledger_db, ledger_store, "asbx_cleanup", state="stopped")
    await member(ledger_db, "asbx_cleanup", origin, 0)
    assert await request_delete(ledger_store, "asbx_cleanup") == "accepted"
    claim = await ledger_store.sandbox.claim_due_admin_sandbox_deletion(ttl_seconds=3600)
    assert claim is not None
    assert await ledger_store.sandbox.renew_admin_sandbox_deletion_claim(
        **worker_fence(claim), for_cleanup=True, cleanup_archive_key="original-prefix/request.tar"
    )
    assert await ledger_store.sandbox.renew_admin_sandbox_deletion_claim(**worker_fence(claim))
    assert not await checkpoint_archive(ledger_store, claim)
    assert await ledger_store.sandbox.fail_admin_sandbox_deletion(
        **worker_fence(claim),
        error="Host archive cleanup will retry.",
        retain_pending=True,
        retry_class="transient",
    )
    assert not await ledger_store.sandbox.thread_workspace_ready(thread_id=origin["thread_id"])
    async with ledger_db.acquire() as conn:
        await conn.execute("UPDATE agent_sandboxes SET deletion_retry_at=NOW()")
    retry = await ledger_store.sandbox.claim_due_admin_sandbox_deletion(ttl_seconds=3600)
    assert retry is not None and retry["deletion_cleanup_required"]
    assert retry["deletion_cleanup_archive_key"] == "original-prefix/request.tar"
    assert not await ledger_store.sandbox.renew_admin_sandbox_deletion_claim(
        **worker_fence(retry), for_cleanup=True, cleanup_archive_key="changed-prefix/request.tar"
    )
    decision = await ledger_store.sandbox.fail_admin_sandbox_deletion(
        **worker_fence(retry),
        error="Host confirmed the original archive operation was aborted.",
        cleanup_outcome="acknowledged",
    )
    assert decision.recorded is True
    assert decision.retry_scheduled is False
    assert decision.retry_at is None
    assert decision.terminal_reason == "operator_action_required"
    assert await ledger_store.sandbox.thread_workspace_ready(thread_id=origin["thread_id"])
    assert await request_delete(ledger_store, "asbx_cleanup") == "accepted"
    replacement = await ledger_store.sandbox.claim_due_admin_sandbox_deletion(ttl_seconds=3600)
    assert replacement is not None and not replacement["deletion_cleanup_required"]
    assert replacement["deletion_request_id"] != claim["deletion_request_id"]
    assert replacement["deletion_cleanup_archive_key"] is None
    assert await checkpoint_archive(ledger_store, replacement)
    assert not await ledger_store.sandbox.renew_admin_sandbox_deletion_claim(
        **worker_fence(replacement), for_cleanup=True, cleanup_archive_key="new/request.tar"
    )


@pytest.mark.parametrize(
    ("retry_class", "failure_code"),
    [
        ("permanent", "sandbox_manager_rejected"),
    ],
)
async def test_nontransient_failure_stops_retries_and_preserves_archive(
    ledger_db, ledger_store, retry_class, failure_code
):
    await seed(ledger_db, ledger_store, "asbx_nontransient", state="stopped")
    assert await request_delete(ledger_store, "asbx_nontransient") == "accepted"
    claim = await ledger_store.sandbox.claim_due_admin_sandbox_deletion(ttl_seconds=3600)
    assert claim is not None
    assert await checkpoint_archive(ledger_store, claim)

    decision = await ledger_store.sandbox.fail_admin_sandbox_deletion(
        **worker_fence(claim),
        error="The host rejected this deletion request.",
        retain_pending=True,
        attempt_correlation_id=claim["deletion_attempt_correlation_id"],
        failure_code=failure_code,
        retry_class=retry_class,
    )
    assert decision.recorded is True
    assert decision.retry_scheduled is False
    assert decision.retry_at is None
    assert decision.terminal_reason == (
        "permanent_failure" if retry_class == "permanent" else "operator_action_required"
    )

    detail = await ledger_store.admin_sandboxes.detail("asbx_nontransient")
    assert detail is not None
    assert detail.sandbox.deletion_state == "archived"
    assert detail.sandbox.deletion_retry_exhausted_at is not None
    assert detail.sandbox.deletion_request_id == claim["deletion_request_id"]
    assert detail.sandbox.deletion_archive_key == ARCHIVE_URI
    assert detail.deletion_attempts[0].outcome == "failed"
    assert detail.deletion_attempts[0].failure_code == failure_code
    assert detail.deletion_attempts[0].retry_class == retry_class
    assert detail.deletion_attempts[0].retry_scheduled is False
    async with ledger_db.acquire() as conn:
        assert (
            await conn.fetchval(
                "SELECT deletion_retry_at FROM agent_sandboxes WHERE id=$1",
                "asbx_nontransient",
            )
            is None
        )
    assert await ledger_store.sandbox.claim_due_admin_sandbox_deletion(ttl_seconds=3600) is None

    assert await request_delete(ledger_store, "asbx_nontransient") == "accepted"
    resumed = await ledger_store.admin_sandboxes.detail("asbx_nontransient")
    assert resumed is not None
    assert resumed.sandbox.deletion_request_id == claim["deletion_request_id"]
    assert resumed.sandbox.deletion_archive_key == ARCHIVE_URI
    assert resumed.sandbox.deletion_retry_exhausted_at is None
    retry = await ledger_store.sandbox.claim_due_admin_sandbox_deletion(ttl_seconds=3600)
    assert retry is not None
    assert retry["deletion_request_id"] == claim["deletion_request_id"]
    assert retry["deletion_archive_key"] == ARCHIVE_URI

    # The request keeps the failure that stopped it; the resumption gets its own result.
    assert await ledger_store.sandbox.complete_admin_sandbox_deletion(**worker_fence(retry))
    async with ledger_db.acquire() as conn:
        requested = await final_result(conn)
        resumed_result = await final_result(conn, "agent.sandbox.delete.retry_resumed")
    assert requested == ("failed", "sandbox-deletion-worker", {})
    assert resumed_result == ("applied", "sandbox-deletion-worker", STORED)


async def test_automatic_retry_budget_exhaustion_preserves_receipt_and_resumes_same_request(
    ledger_db, ledger_store
):
    origin = await seed(ledger_db, ledger_store, "asbx_retry_budget", state="stopped")
    await member(ledger_db, "asbx_retry_budget", origin, 0)
    assert await request_delete(ledger_store, "asbx_retry_budget") == "accepted"
    request_id = None
    for attempt_number in range(1, 9):
        if attempt_number > 1:
            async with ledger_db.acquire() as conn:
                await conn.execute(
                    "UPDATE agent_sandboxes SET deletion_retry_at=NOW() WHERE id=$1",
                    "asbx_retry_budget",
                )
        claim = await ledger_store.sandbox.claim_due_admin_sandbox_deletion(ttl_seconds=3600)
        assert claim is not None
        request_id = request_id or claim["deletion_request_id"]
        assert claim["deletion_request_id"] == request_id
        assert claim["deletion_retry_count"] == attempt_number
        if attempt_number == 1:
            assert await checkpoint_archive(ledger_store, claim)
        assert await ledger_store.sandbox.fail_admin_sandbox_deletion(
            **worker_fence(claim),
            error="The host timed out.",
            retain_pending=True,
            attempt_correlation_id=claim["deletion_attempt_correlation_id"],
            failure_code="sandbox_manager_unavailable",
            retry_class="transient",
        )

    detail = await ledger_store.admin_sandboxes.detail("asbx_retry_budget")
    assert detail is not None
    assert detail.sandbox.deletion_state == "archived"
    assert detail.sandbox.deletion_retry_exhausted_at is not None
    assert detail.sandbox.deletion_request_id == request_id
    assert detail.sandbox.deletion_archive_key == ARCHIVE_URI
    # Detail returns attempts newest first.
    assert detail.deletion_attempts[0].outcome == "failed"
    assert detail.deletion_attempts[0].failure_code == "retry_budget_exhausted"
    assert await ledger_store.sandbox.claim_due_admin_sandbox_deletion(ttl_seconds=3600) is None

    assert await request_delete(ledger_store, "asbx_retry_budget") == "accepted"
    resumed = await ledger_store.admin_sandboxes.detail("asbx_retry_budget")
    assert resumed is not None
    assert resumed.sandbox.deletion_request_id == request_id
    assert resumed.sandbox.deletion_archive_key == ARCHIVE_URI
    assert resumed.sandbox.deletion_retry_exhausted_at is None
    claim = await ledger_store.sandbox.claim_due_admin_sandbox_deletion(ttl_seconds=3600)
    assert claim is not None
    assert claim["deletion_request_id"] == request_id
    assert claim["deletion_retry_count"] == 1
    assert claim["deletion_attempt_number"] == 9
    assert claim["deletion_archive_key"] == ARCHIVE_URI


@pytest.mark.parametrize("retry_stop_mode", ["budget_exhausted", "operator_action"])
async def test_reclaimed_discard_recovers_after_automatic_retries_stop(
    ledger_db, ledger_store, retry_stop_mode
):
    sandbox_id = f"asbx_reclaimed_after_{retry_stop_mode}"
    origin = await seed(ledger_db, ledger_store, sandbox_id, state="stopped")
    await member(ledger_db, sandbox_id, origin, 0)
    assert await request_delete(ledger_store, sandbox_id, discard=True) == "accepted"

    if retry_stop_mode == "budget_exhausted":
        for attempt_number in range(1, 9):
            if attempt_number > 1:
                async with ledger_db.acquire() as conn:
                    await conn.execute(
                        "UPDATE agent_sandboxes SET deletion_retry_at=NOW() WHERE id=$1",
                        sandbox_id,
                    )
            claim = await ledger_store.sandbox.claim_due_admin_sandbox_deletion(ttl_seconds=3600)
            assert claim is not None and claim["deletion_retry_count"] == attempt_number
            decision = await ledger_store.sandbox.fail_admin_sandbox_deletion(
                **worker_fence(claim),
                error="The host timed out.",
                retain_pending=True,
                attempt_correlation_id=claim["deletion_attempt_correlation_id"],
                failure_code="sandbox_manager_unavailable",
                retry_class="transient",
            )
            assert decision.recorded is True
            assert decision.retry_scheduled is (attempt_number < 8)
        expected_retry_count = 8
    else:
        claim = await ledger_store.sandbox.claim_due_admin_sandbox_deletion(ttl_seconds=3600)
        assert claim is not None and claim["deletion_retry_count"] == 1
        decision = await ledger_store.sandbox.fail_admin_sandbox_deletion(
            **worker_fence(claim),
            error="The sandbox manager is not configured.",
            retain_pending=True,
            attempt_correlation_id=claim["deletion_attempt_correlation_id"],
            failure_code="sandbox_manager_resolution_rejected",
            retry_class="operator_action",
        )
        assert decision.recorded is True
        assert decision.retry_scheduled is False
        assert decision.terminal_reason == "operator_action_required"
        expected_retry_count = 1

    await _host(ledger_store, "runner-one", _RESTORE_HOST)
    allocation_id = f"{sandbox_id}_allocation"
    async with ledger_db.acquire() as conn:
        await conn.execute(
            "INSERT INTO agent_compute_allocations "
            "(id,name,provider_id,mode,observed_state) "
            "VALUES ($1,$1,'cloudlab','provision','ready')",
            allocation_id,
        )
        await conn.execute(
            "INSERT INTO agent_compute_nodes "
            "(id,allocation_id,provider_node_id,instance_identity,name) "
            "VALUES ($1 || '-node',$1,'node0',$1 || ':node0',$1)",
            allocation_id,
        )
        await conn.execute(
            "UPDATE agent_runner_hosts SET compute_node_id=$1 || '-node', "
            "last_heartbeat_at=clock_timestamp() WHERE host='runner-one'",
            allocation_id,
        )

    # Stopped retries remain terminal while the provider still says the host is live.
    assert not await ledger_store.sandbox.recover_reclaimed_admin_sandbox_discard(
        reclaimed_quiet_seconds=600
    )
    assert await ledger_store.sandbox.claim_due_admin_sandbox_deletion(ttl_seconds=3600) is None

    async with ledger_db.acquire() as conn:
        await conn.execute(
            "UPDATE agent_compute_allocations SET observed_state='terminated' WHERE id=$1",
            allocation_id,
        )
        await conn.execute(
            "UPDATE agent_runner_hosts SET last_heartbeat_at="
            "clock_timestamp()-INTERVAL '20 minutes' WHERE host='runner-one'"
        )

    # The storage-only recovery completes without another worker lease or host call.
    assert await sandbox_deletion.delete_one_archived_sandbox(ledger_store)

    async with ledger_db.acquire() as conn:
        row = await conn.fetchrow(
            "SELECT state, deletion_state, deletion_retry_count, "
            "deletion_retry_exhausted_at, deletion_error, archived_at IS NOT NULL AS removed "
            "FROM agent_sandboxes WHERE id=$1",
            sandbox_id,
        )
        attempt_counts = await conn.fetchrow(
            "SELECT COUNT(*) AS total, COUNT(*) FILTER (WHERE outcome='running') AS running "
            "FROM agent_sandbox_deletion_attempts WHERE sandbox_id=$1",
            sandbox_id,
        )
        event = await conn.fetchrow(
            "SELECT details->>'host_reclaimed' AS host_reclaimed "
            "FROM agent_sandbox_events WHERE sandbox_id=$1 "
            "AND event_type='deletion_completed' ORDER BY id DESC LIMIT 1",
            sandbox_id,
        )
    assert dict(row) == {
        "state": "lost",
        "deletion_state": "deleted",
        "deletion_retry_count": expected_retry_count,
        "deletion_retry_exhausted_at": None,
        "deletion_error": None,
        "removed": True,
    }
    assert dict(attempt_counts) == {"total": expected_retry_count, "running": 0}
    assert event["host_reclaimed"] == "true"
    assert await ledger_store.sandbox.claim_due_admin_sandbox_deletion(ttl_seconds=3600) is None


async def test_concurrent_reclaimed_discard_recovery_finalizes_once(ledger_db, ledger_store):
    """Competing recovery sweeps cannot double-finalize a reclaimed container."""
    sandbox_id = "asbx_concurrent_reclaimed_recovery"
    origin = await seed(ledger_db, ledger_store, sandbox_id, state="stopped")
    await member(ledger_db, sandbox_id, origin, 0)
    assert await request_delete(ledger_store, sandbox_id, discard=True) == "accepted"
    claim = await ledger_store.sandbox.claim_due_admin_sandbox_deletion(ttl_seconds=3600)
    assert claim is not None
    decision = await ledger_store.sandbox.fail_admin_sandbox_deletion(
        **worker_fence(claim),
        error="The sandbox manager needs operator action.",
        retain_pending=True,
        attempt_correlation_id=claim["deletion_attempt_correlation_id"],
        failure_code="sandbox_manager_resolution_rejected",
        retry_class="operator_action",
    )
    assert decision.retry_scheduled is False

    await _host(ledger_store, "runner-one", _RESTORE_HOST)
    allocation_id = f"{sandbox_id}_allocation"
    async with ledger_db.acquire() as conn:
        await conn.execute(
            "INSERT INTO agent_compute_allocations "
            "(id,name,provider_id,mode,observed_state) "
            "VALUES ($1,$1,'cloudlab','provision','terminated')",
            allocation_id,
        )
        await conn.execute(
            "INSERT INTO agent_compute_nodes "
            "(id,allocation_id,provider_node_id,instance_identity,name) "
            "VALUES ($1 || '-node',$1,'node0',$1 || ':node0',$1)",
            allocation_id,
        )
        await conn.execute(
            "UPDATE agent_runner_hosts SET compute_node_id=$1 || '-node', "
            "last_heartbeat_at=clock_timestamp()-INTERVAL '20 minutes' "
            "WHERE host='runner-one'",
            allocation_id,
        )

    outcomes = await asyncio.gather(
        ledger_store.sandbox.recover_reclaimed_admin_sandbox_discard(reclaimed_quiet_seconds=600),
        ledger_store.sandbox.recover_reclaimed_admin_sandbox_discard(reclaimed_quiet_seconds=600),
    )
    assert sorted(outcomes) == [False, True]

    async with ledger_db.acquire() as conn:
        row = await conn.fetchrow(
            "SELECT state, deletion_state FROM agent_sandboxes WHERE id=$1",
            sandbox_id,
        )
        completion_count = await conn.fetchval(
            "SELECT COUNT(*) FROM agent_sandbox_events "
            "WHERE sandbox_id=$1 AND event_type='deletion_completed'",
            sandbox_id,
        )
        attempts = await conn.fetchrow(
            "SELECT COUNT(*) AS total, COUNT(*) FILTER (WHERE outcome='running') AS running "
            "FROM agent_sandbox_deletion_attempts WHERE sandbox_id=$1",
            sandbox_id,
        )
    assert dict(row) == {"state": "lost", "deletion_state": "deleted"}
    assert completion_count == 1
    assert dict(attempts) == {"total": 1, "running": 0}


async def test_expired_final_attempt_marks_budget_exhausted_without_reclaiming(
    ledger_db, ledger_store
):
    await seed(ledger_db, ledger_store, "asbx_crashed_final_attempt", state="stopped")
    assert await request_delete(ledger_store, "asbx_crashed_final_attempt") == "accepted"
    claim = await ledger_store.sandbox.claim_due_admin_sandbox_deletion(ttl_seconds=3600)
    assert claim is not None
    async with ledger_db.acquire() as conn:
        await conn.execute(
            "UPDATE agent_sandboxes SET deletion_retry_count=8, "
            "deletion_claim_expires_at=NOW()-INTERVAL '1 second' WHERE id=$1",
            claim["id"],
        )
    assert await ledger_store.sandbox.claim_due_admin_sandbox_deletion(ttl_seconds=3600) is None
    detail = await ledger_store.admin_sandboxes.detail(claim["id"])
    assert detail is not None
    assert detail.sandbox.deletion_state == "pending"
    assert detail.sandbox.deletion_retry_exhausted_at is not None
    assert detail.deletion_attempts[0].outcome == "failed"
    assert detail.deletion_attempts[0].failure_code == "retry_budget_exhausted"


async def test_retry_exhaustion_is_batched_and_concurrent_passes_do_not_duplicate_audit(
    ledger_db, ledger_store, monkeypatch
):
    # A small batch bounds the sweep exactly as the production size does, with fewer groups.
    batch = 3
    monkeypatch.setattr(admin_deletion, "_DELETION_RETRY_EXHAUSTION_BATCH", batch)
    exhausted_ids = [f"asbx_retry_sweep_{index:03d}" for index in range(batch + 3)]
    eligible_id = "asbx_retry_sweep_eligible"
    for sandbox_id in [*exhausted_ids, eligible_id]:
        await seed(ledger_db, ledger_store, sandbox_id, state="stopped")
        assert await request_delete(ledger_store, sandbox_id) == "accepted"
    async with ledger_db.acquire() as conn:
        await conn.execute(
            """
            UPDATE agent_sandboxes AS sandbox
            SET deletion_retry_at=NOW(),
                deletion_requested_at=NOW()
                    + ($2 - seeded.ordinal) * INTERVAL '1 second'
            FROM unnest($1::text[]) WITH ORDINALITY AS seeded(id, ordinal)
            WHERE sandbox.id=seeded.id
            """,
            exhausted_ids,
            len(exhausted_ids) - 1,
        )
        await conn.execute(
            "UPDATE agent_sandboxes SET deletion_retry_at=NOW(), "
            "deletion_requested_at=NOW()+INTERVAL '1 day' WHERE id=$1",
            eligible_id,
        )
    first_attempt = await ledger_store.sandbox.claim_due_admin_sandbox_deletion(ttl_seconds=3600)
    assert first_attempt is not None and first_attempt["id"] == exhausted_ids[-1]
    async with ledger_db.acquire() as conn:
        await conn.execute(
            "UPDATE agent_sandboxes SET deletion_retry_count=8 WHERE id=ANY($1::text[])",
            exhausted_ids,
        )
        await conn.execute(
            "UPDATE agent_sandboxes SET deletion_claim_expires_at=NOW()-INTERVAL '1 second' "
            "WHERE id=$1",
            first_attempt["id"],
        )
        await conn.execute(
            """
            CREATE OR REPLACE FUNCTION stall_retry_exhaustion_attempt_update()
            RETURNS trigger LANGUAGE plpgsql AS $$
            BEGIN
                IF OLD.sandbox_id LIKE 'asbx_retry_sweep_%'
                   AND NEW.failure_code = 'retry_budget_exhausted' THEN
                    PERFORM pg_sleep(10);
                END IF;
                RETURN NEW;
            END;
            $$
            """
        )
        await conn.execute(
            """
            CREATE TRIGGER stall_retry_exhaustion_attempt_update
            BEFORE UPDATE ON agent_sandbox_deletion_attempts
            FOR EACH ROW EXECUTE FUNCTION stall_retry_exhaustion_attempt_update()
            """
        )

    try:
        with attempt_limit(monkeypatch):
            async with asyncio.timeout(2):
                claim = await ledger_store.sandbox.claim_due_admin_sandbox_deletion(
                    ttl_seconds=3600
                )
        assert claim is not None and claim["id"] == eligible_id
        async with ledger_db.acquire() as conn:
            assert (
                await conn.fetchval(
                    "SELECT COUNT(*) FROM agent_sandboxes "
                    "WHERE id=ANY($1::text[]) AND deletion_retry_exhausted_at IS NOT NULL",
                    exhausted_ids,
                )
                == batch
            )
            selected = await conn.fetch(
                "SELECT id FROM agent_sandboxes "
                "WHERE id=ANY($1::text[]) AND deletion_retry_exhausted_at IS NOT NULL",
                exhausted_ids,
            )
            assert {row["id"] for row in selected} == set(exhausted_ids[-batch:])
            assert (
                await conn.fetchval(
                    "SELECT COUNT(*) FROM agent_admin_audit_outcomes WHERE outcome='failed'"
                )
                == batch
            )
            assert (
                await conn.fetchval(
                    "SELECT outcome FROM agent_sandbox_deletion_attempts WHERE request_id=$1",
                    first_attempt["deletion_request_id"],
                )
                == "running"
            )
    finally:
        async with ledger_db.acquire() as conn:
            await conn.execute(
                "DROP TRIGGER IF EXISTS stall_retry_exhaustion_attempt_update "
                "ON agent_sandbox_deletion_attempts"
            )
            await conn.execute("DROP FUNCTION IF EXISTS stall_retry_exhaustion_attempt_update()")

    remaining_ids = set(exhausted_ids[:-batch])
    assert len(remaining_ids) == 3
    locked_id = min(remaining_ids)
    async with ledger_db.acquire() as lock_conn, lock_conn.transaction():
        assert (
            await lock_conn.fetchval(
                "SELECT id FROM agent_sandboxes WHERE id=$1 FOR UPDATE", locked_id
            )
            == locked_id
        )
        results = await asyncio.gather(
            ledger_store.sandbox.claim_due_admin_sandbox_deletion(ttl_seconds=3600),
            ledger_store.sandbox.claim_due_admin_sandbox_deletion(ttl_seconds=3600),
        )
        assert results == [None, None]
        async with ledger_db.acquire() as conn:
            assert (
                await conn.fetchval(
                    "SELECT COUNT(*) FROM agent_sandboxes "
                    "WHERE id=ANY($1::text[]) AND deletion_retry_exhausted_at IS NOT NULL",
                    exhausted_ids,
                )
                == batch + 2
            )
    assert await ledger_store.sandbox.claim_due_admin_sandbox_deletion(ttl_seconds=3600) is None
    async with ledger_db.acquire() as conn:
        # Each exhausted request's result is "failed" once, against its request.
        events = await conn.fetch(
            """
            SELECT l.details->>'sandbox_id' AS sandbox_id, COUNT(*) AS count
            FROM agent_admin_audit_outcomes r
            JOIN agent_admin_audit_log l ON l.id = r.event_id
            WHERE r.outcome = 'failed'
            GROUP BY l.details->>'sandbox_id'
            """
        )
    assert {row["sandbox_id"]: int(row["count"]) for row in events} == dict.fromkeys(
        exhausted_ids, 1
    )


async def test_retry_window_expiry_is_durable_and_keeps_archive_receipt(ledger_db, ledger_store):
    await seed(ledger_db, ledger_store, "asbx_retry_window", state="stopped")
    assert await request_delete(ledger_store, "asbx_retry_window") == "accepted"
    claim = await ledger_store.sandbox.claim_due_admin_sandbox_deletion(ttl_seconds=3600)
    assert claim is not None
    assert await checkpoint_archive(ledger_store, claim)
    async with ledger_db.acquire() as conn:
        await conn.execute(
            "UPDATE agent_sandboxes SET deletion_claim_expires_at=NULL, "
            "deletion_retry_started_at=NOW()-INTERVAL '25 hours' WHERE id=$1",
            claim["id"],
        )
    assert await ledger_store.sandbox.claim_due_admin_sandbox_deletion(ttl_seconds=3600) is None
    detail = await ledger_store.admin_sandboxes.detail(claim["id"])
    assert detail is not None
    assert detail.sandbox.deletion_state == "archived"
    assert detail.sandbox.deletion_retry_exhausted_at is not None
    assert detail.sandbox.deletion_request_id == claim["deletion_request_id"]
    assert detail.sandbox.deletion_archive_key == ARCHIVE_URI


@pytest.mark.parametrize("resumed", [False, True])
async def test_the_retry_window_opens_with_the_first_attempt(ledger_db, ledger_store, resumed):
    """A request can wait for longer than the window while the ones before it are packed."""
    await seed(ledger_db, ledger_store, "asbx_waited", state="stopped")
    assert await request_delete(ledger_store, "asbx_waited") == "accepted"
    if resumed:
        async with ledger_db.acquire() as conn:
            await conn.execute("UPDATE agent_sandboxes SET deletion_retry_exhausted_at=NOW()")
        assert await request_delete(ledger_store, "asbx_waited") == "accepted"
    async with ledger_db.acquire() as conn:
        await conn.execute(
            "UPDATE agent_sandboxes SET deletion_requested_at=NOW()-INTERVAL '25 hours', "
            "deletion_retry_at=NOW()-INTERVAL '25 hours', "
            "deletion_retry_started_at=NOW()-INTERVAL '25 hours'"
        )
    claim = await ledger_store.sandbox.claim_due_admin_sandbox_deletion(ttl_seconds=3600)
    assert claim is not None
    assert claim["deletion_retry_count"] == 1
    assert datetime.now(UTC) - claim["deletion_retry_started_at"] < timedelta(minutes=5)
    decision = await ledger_store.sandbox.fail_admin_sandbox_deletion(
        **worker_fence(claim), error="timed out", retain_pending=True, retry_class="transient"
    )
    assert decision.retry_scheduled
    # A later attempt does not open it again.
    async with ledger_db.acquire() as conn:
        await conn.execute(
            "UPDATE agent_sandboxes SET deletion_retry_at=NOW(), "
            "deletion_retry_started_at=NOW()-INTERVAL '23 hours'"
        )
    claim = await ledger_store.sandbox.claim_due_admin_sandbox_deletion(ttl_seconds=3600)
    assert claim is not None
    assert datetime.now(UTC) - claim["deletion_retry_started_at"] > timedelta(hours=22)


@pytest.mark.parametrize("before", ["queued", "retrying", "expired claim", "exhausted", "cleanup"])
async def test_a_discard_takes_over_a_request_whose_archive_is_not_stored(
    ledger_db, ledger_store, before
):
    origin = await seed(ledger_db, ledger_store, "asbx_takeover", state="stopped")
    await member(ledger_db, "asbx_takeover", origin, 0)
    assert await request_delete(ledger_store, "asbx_takeover") == "accepted"
    old = None
    if before != "queued":
        old = await ledger_store.sandbox.claim_due_admin_sandbox_deletion(ttl_seconds=3600)
        assert old is not None
        fence = worker_fence(old)
        if before == "cleanup":
            assert await ledger_store.sandbox.renew_admin_sandbox_deletion_claim(
                **fence, for_cleanup=True, cleanup_archive_key="archives/request.tar"
            )
        if before == "expired claim":
            async with ledger_db.acquire() as conn:
                await conn.execute(
                    "UPDATE agent_sandboxes SET deletion_claim_expires_at=NOW()-INTERVAL '1 second'"
                )
        else:
            decision = await ledger_store.sandbox.fail_admin_sandbox_deletion(
                **fence,
                error="S3 did not answer.",
                retain_pending=True,
                retry_class="transient" if before == "retrying" else "operator_action",
            )
            assert decision.retry_scheduled is (before == "retrying")

    assert await request_delete(ledger_store, "asbx_takeover", discard=True) == "accepted"
    # Asked again, it changes nothing more.
    assert await request_delete(ledger_store, "asbx_takeover", discard=True) == "accepted"
    # A page that still shows the archive must not hear that one will be made.
    assert await request_delete(ledger_store, "asbx_takeover") == "discarding"
    if old is not None:
        # The worker that had the request can neither store an archive nor release the sandbox.
        assert not await checkpoint_archive(ledger_store, old)
        assert not await ledger_store.sandbox.renew_admin_sandbox_deletion_claim(
            **worker_fence(old), for_cleanup=True, cleanup_archive_key="archives/request.tar"
        )
    claim = await ledger_store.sandbox.claim_due_admin_sandbox_deletion(
        ttl_seconds=3600, packing=False
    )
    assert claim is not None
    assert claim["deletion_discard"] is True
    assert claim["deletion_retry_count"] == 1
    assert not claim["deletion_cleanup_required"]
    assert claim["deletion_cleanup_archive_key"] is None
    if old is not None:
        # The host holds the sandbox, and what it packed, under this id.
        assert claim["deletion_request_id"] == old["deletion_request_id"]
    assert await ledger_store.sandbox.complete_admin_sandbox_discard(**worker_fence(claim))
    async with ledger_db.acquire() as conn:
        events = await conn.fetch(
            "SELECT event_type, actor_id, details FROM agent_sandbox_events "
            "WHERE sandbox_id='asbx_takeover' AND event_type='admin_delete_requested' ORDER BY id"
        )
        results = await conn.fetch(
            "SELECT r.outcome, r.reported_by FROM agent_admin_audit_log l "
            "LEFT JOIN agent_admin_audit_outcomes r ON r.event_id = l.id "
            "WHERE l.action = 'agent.sandbox.delete.requested' ORDER BY l.id"
        )
    assert [json.loads(row["details"])["discard"] for row in events] == [False, True]
    assert {row["actor_id"] for row in events} == {"admin:operator"}
    stopped = before in {"exhausted", "cleanup"}
    assert [tuple(row) for row in results] == [
        ("failed", "sandbox-deletion-worker") if stopped else ("cancelled", "admin:operator"),
        ("applied", "sandbox-deletion-worker"),
    ]


async def test_a_discard_is_refused_while_the_sandbox_is_being_archived(ledger_db, ledger_store):
    await seed(ledger_db, ledger_store, "asbx_archiving", state="stopped")
    assert await request_delete(ledger_store, "asbx_archiving") == "accepted"
    claim = await ledger_store.sandbox.claim_due_admin_sandbox_deletion(ttl_seconds=3600)
    assert claim is not None
    assert await request_delete(ledger_store, "asbx_archiving", discard=True) == "archiving"
    # An archive that is stored stays, and the container goes with this request.
    assert await checkpoint_archive(ledger_store, claim)
    assert await request_delete(ledger_store, "asbx_archiving", discard=True) == "accepted"
    detail = await ledger_store.admin_sandboxes.detail("asbx_archiving")
    assert detail.sandbox.deletion_state == "archived"
    assert not detail.sandbox.deletion_discard
    assert await ledger_store.sandbox.complete_admin_sandbox_deletion(**worker_fence(claim))


@pytest.mark.parametrize("transition", ["requested", "completed"])
async def test_a_record_that_cannot_be_written_never_stops_the_transition(
    ledger_db, ledger_store, transition
):
    """The request's row and the worker's result are both best effort."""
    await seed(ledger_db, ledger_store, "asbx_audit", state="stopped")
    claim = None
    if transition == "completed":
        assert await request_delete(ledger_store, "asbx_audit") == "accepted"
        claim = await ledger_store.sandbox.claim_due_admin_sandbox_deletion(ttl_seconds=3600)
        assert claim is not None
        assert await checkpoint_archive(ledger_store, claim)
    table, check = (
        ("agent_admin_audit_log", "action <> 'agent.sandbox.delete.requested'")
        if transition == "requested"
        else ("agent_admin_audit_outcomes", "outcome <> 'applied'")
    )
    async with ledger_db.acquire() as conn:
        await conn.execute(
            f"ALTER TABLE {table} ADD CONSTRAINT reject_deletion_audit CHECK ({check})"
        )
    try:
        if transition == "requested":
            assert await request_delete(ledger_store, "asbx_audit") == "accepted"
        else:
            assert await ledger_store.sandbox.complete_admin_sandbox_deletion(**worker_fence(claim))
        detail = await ledger_store.admin_sandboxes.detail("asbx_audit")
        assert detail is not None
        assert (
            detail.sandbox.deletion_state
            == {"requested": "pending", "completed": "deleted"}[transition]
        )
    finally:
        async with ledger_db.acquire() as conn:
            await conn.execute(f"ALTER TABLE {table} DROP CONSTRAINT reject_deletion_audit")


async def settled_group(db, store):
    """Settle native context and publication so a stopped group can be deleted."""
    job, claim, sandbox = await _reserve_shared_chat(store)
    fence = {
        "thread_id": job["thread_id"],
        "attempt_id": claim["attempt_id"],
        "lease_generation": claim["lease_generation"],
        "sandbox_generation": sandbox["generation"],
        "activation_generation": sandbox["activation_generation"],
    }
    assert await store.sandbox.mark_thread_sandbox_running(
        **fence, container_id="container-deletion", context_status="new"
    )
    assert await store.sandbox.admit_thread_sandbox_turn(
        **fence, residency_generation=sandbox["residency_generation"], job_id=job["id"]
    )
    assert await store.sandbox.settle_thread_sandbox(
        **fence,
        residency_generation=sandbox["residency_generation"],
        job_id=job["id"],
        context_status="live",
        native_session_id="native-survives",
        idle_timeout_seconds=1800,
        base_sha=job["base_sha"],
    )
    assert await store.attempt_commands.transition(
        job_id=job["id"],
        attempt_id=claim["attempt_id"],
        lease_generation=claim["lease_generation"],
        to_state="succeeded",
    )
    async with db.acquire() as conn:
        await conn.execute("UPDATE agent_sandboxes SET state='stopped'")
    return job, sandbox


async def test_pending_deletion_fences_claim_fork_reserve_and_stale_running_heartbeat(
    ledger_db, ledger_store
):
    job, sandbox = await settled_group(ledger_db, ledger_store)
    follow_up = await append_follow_up(
        ledger_db, parent_job_id=job["id"], user_id=job["user_id"], prompt="Wait during deletion"
    )
    assert follow_up is not None
    assert await request_delete(ledger_store, sandbox["sandbox_id"]) == "accepted"
    assert (
        await _claim(
            ledger_store,
            worker_id="delete-fence",
            lease_ttl_seconds=60,
            host="shared-runner",
            host_credential_hash="test-credential-hash",
            claim_attestation=_shared_claim_attestation(),
        )
        is None
    )
    assert await refused_fork(ledger_store, job, "delete-pending-fork") == "sandbox_not_ready"
    assert (
        await ledger_store.sandbox.reconcile_thread_sandbox_observation(
            thread_id=job["thread_id"],
            host="shared-runner",
            sandbox_id=sandbox["sandbox_id"],
            container_id="container-deletion",
            sandbox_generation=sandbox["generation"],
            running=True,
        )
        is None
    )
    detail = await ledger_store.admin_sandboxes.detail(sandbox["sandbox_id"])
    assert detail is not None and detail.sandbox.deletion_state == "pending"
    assert detail.sandbox.state == "stopped"
    deletion = await ledger_store.sandbox.claim_due_admin_sandbox_deletion(ttl_seconds=3600)
    assert deletion is not None
    assert await checkpoint_archive(ledger_store, deletion)
    assert await ledger_store.sandbox.complete_admin_sandbox_deletion(**worker_fence(deletion))
    async with ledger_db.acquire() as conn:
        assert (
            await conn.fetchval("SELECT state FROM agent_jobs WHERE id=$1", follow_up["id"])
            == "failed"
        )
        assert (
            await conn.fetchval("SELECT COUNT(*) FROM agent_attempts WHERE job_id=$1", job["id"])
            == 1
        )


async def test_fork_preparation_makes_removed_stopped_group_visible_immediately(
    ledger_db, ledger_store
):
    job, sandbox = await settled_group(ledger_db, ledger_store)
    assert await archive_request(ledger_store, sandbox["sandbox_id"]) == "accepted"
    operation = await ledger_store.session_fork.prepare_session_fork(
        source_job_id=job["id"], user_id=job["user_id"], idempotency_key="restore-on-fork"
    )
    assert operation is not None
    detail = await ledger_store.admin_sandboxes.detail(sandbox["sandbox_id"])
    assert detail is not None and detail.sandbox.archived_at is None

"""Deleting a sandbox that records no container: its first turn, or its last restore, failed.

The worker and the store are the real ones, and so are the host's deletion service and supervisor.
Only Docker and the connection between them are stand-ins.
"""

from __future__ import annotations

import json
from typing import TYPE_CHECKING, Any

import httpx
import pytest
from tests.support.agent_jobs import create_job
from tests.support.archive_policy import hooked_supervisor
from tests.support.audit import BY_ADMIN
from tests.support.follow_ups import append_follow_up
from tests.support.host_calls import AnswersCalls, answers
from tests.support.host_pool import archive_settings
from tests.support.local_accounts import LOCAL_SECRET, act, finish_termination, make_account
from tests.support.sandbox_restores import (
    ARCHIVE_HOST,
    RESTORE_HOST,
    age_restore_failure,
    claim_on_host,
    covered,
    enable_archives,
    enrol_host,
    reserve,
    sandbox_fence,
)
from tests.support.supervisor_stand_ins import StandInManager

from cloud_agent.accounts import config
from cloud_agent.domain.accounts import AccountTransitionRefused
from cloud_agent.domain.errors import Refused
from cloud_agent.domain.sandbox_deletion import NEVER_CREATED_QUIET_SECONDS
from cloud_agent.sandbox_manager.sandbox_manager_client import SandboxManagerError
from cloud_agent.storage._sql.hosts import HOST_RETAINED_GROUP
from cloud_agent.workers import sandbox_deletion
from cloud_agent_host.container.chat_sandbox import ChatSandboxSpec, RetainedChatLost
from cloud_agent_host.member_manifest import SharedMemberManifest
from cloud_agent_host.session_lifecycle import SessionLeaseLost
from cloud_agent_host.supervisor.sandbox_deletion_backup import SandboxDeletionBackupService
from cloud_agent_shared.contract.manager_deletion import DISCARD_ABSENT
from cloud_agent_shared.sandbox_restore import (
    CHECKPOINT_INVALID_RELEASE_REASON,
    INVALID_REPORTS_OF_ONE_HOST,
    RESTORE_FAILED_RELEASE_REASON,
    RESTORE_RETRY_DELAYS_S,
)

if TYPE_CHECKING:
    from pathlib import Path

    from tests.support.host_calls import Asked

    from cloud_agent.schemas.admin_sandboxes import AdminSandbox
    from cloud_agent.storage.assembly import Storage

pytestmark = [pytest.mark.dbtest, pytest.mark.asyncio]

NEVER = "asbx_never"
MOVED = "asbx_restore"


class _Host(AnswersCalls):
    """The host's own deletion service, reached without a network."""

    def __init__(self, state_dir: Path) -> None:
        self.docker = StandInManager()
        self.supervisor = hooked_supervisor(self.docker)
        self.service = SandboxDeletionBackupService(self.supervisor, state_dir=state_dir)
        self.asked = 0
        #: Raised instead of an answer: before the host acts, or after it.
        self.error: SandboxManagerError | None = None
        self.lose_answer = False
        self.changed_answer: dict[str, Any] = {}

    @answers(DISCARD_ABSENT)
    async def discard_absent(self, asked: Asked) -> dict[str, Any]:
        self.asked += 1
        if self.error is not None:
            raise self.error
        try:
            answer = self.service.discard_absent(
                asked.request.request_id,
                thread_id=asked.path["thread_id"],
                sandbox_id=asked.request.sandbox_id,
                generation=asked.request.generation,
            )
        except SessionLeaseLost as exc:
            raise SandboxManagerError(409, str(exc)) from exc
        if self.lose_answer:
            self.lose_answer = False
            raise SandboxManagerError(503, "no answer") from httpx.ReadTimeout("no answer")
        return answer | self.changed_answer

    def create(self, group: dict[str, Any]) -> None:
        """What a runner that was frozen asks for once it goes on."""
        spec = ChatSandboxSpec(
            thread_id=group["origin_thread_id"],
            sandbox_id=group["id"],
            generation=group["generation"],
            runtime_id="claude-code",
        )
        self.supervisor.register_manifest(
            spec,
            [
                SharedMemberManifest(
                    thread_id=spec.thread_id, native_session_id=None, resident_slot_id=0
                )
            ],
        )

    @property
    def holds_a_container(self) -> bool:
        return bool(self.docker.items)


@pytest.fixture
def host(tmp_path, monkeypatch) -> _Host:
    stand_in = _Host(tmp_path)
    monkeypatch.setattr(sandbox_deletion, "sandbox_manager_for_host", lambda _row: stand_in)
    return stand_in


async def _group(pool, sandbox_id: str = NEVER) -> dict[str, Any]:
    async with pool.acquire() as conn:
        return dict(await conn.fetchrow("SELECT * FROM agent_sandboxes WHERE id = $1", sandbox_id))


async def _change(pool, assignments: str, sandbox_id: str = NEVER) -> None:
    async with pool.acquire() as conn:
        await conn.execute(f"UPDATE agent_sandboxes SET {assignments} WHERE id = $1", sandbox_id)


async def _execute(pool, sql: str) -> None:
    async with pool.acquire() as conn:
        await conn.execute(sql)


async def _seen(store: Storage, sandbox_id: str = NEVER) -> AdminSandbox:
    """What the admin console reads of the sandbox."""
    detail = await store.admin_sandboxes.detail(sandbox_id)
    assert detail is not None
    return detail.sandbox


async def _never_created(pool, store: Storage, *, reaped: bool = True) -> dict[str, Any]:
    """A chat whose first turn ended before its host had made a container."""
    await enable_archives(store)
    await enrol_host(store, "runner-a", ARCHIVE_HOST)
    job = await create_job(store)
    claim = await claim_on_host(store, "runner-a", ARCHIVE_HOST)
    assert claim is not None
    await reserve(store, job, claim, "runner-a", NEVER)
    if reaped:
        async with pool.acquire() as conn:
            await conn.execute(
                "UPDATE agent_attempts SET lease_expires_at = NOW() - INTERVAL '1 hour'"
            )
        await store.attempt_commands.reap_expired()
    else:
        assert await store.attempt_commands.transition(
            job_id=job["id"],
            attempt_id=claim["attempt_id"],
            lease_generation=claim["lease_generation"],
            to_state="failed",
            detail="could not create the sandbox",
        )
    assert (await _group(pool))["container_id"] is None
    return job


async def _failed_restores(
    pool, store: Storage, failures: int, *, invalid: bool = False, user_id: str = "user-1"
) -> None:
    """A moved chat that ``runner-c``, the only live host, failed to restore.

    ``invalid`` is whether the host found the checkpoint itself invalid.
    """
    job, _ = await covered(pool, store, user_id=user_id)
    follow_up = await append_follow_up(
        pool, parent_job_id=job["id"], user_id=user_id, prompt="continue"
    )
    assert follow_up is not None
    assert await store.host_pool.remove_host(host="runner-a", allow_unmoved=True) == "ok"
    await enrol_host(store, "runner-c", RESTORE_HOST)
    for attempt in range(failures):
        if attempt:
            await age_restore_failure(pool, max(RESTORE_RETRY_DELAYS_S))
        claim = await claim_on_host(store, "runner-c", RESTORE_HOST)
        assert claim is not None
        await reserve(store, follow_up, claim, "runner-c")
        assert await store.attempt_commands.release_claim(
            job_id=follow_up["id"],
            attempt_id=claim["attempt_id"],
            lease_generation=claim["lease_generation"],
            reason=CHECKPOINT_INVALID_RELEASE_REASON if invalid else RESTORE_FAILED_RELEASE_REASON,
            retry_after_seconds=0,
        )


async def _delete(store: Storage, group: dict[str, Any], *, discard: bool = True) -> str:
    return await store.sandbox.request_admin_delete(
        sandbox_id=group["id"],
        generation=group["generation"],
        container_id=group["container_id"],
        last_activity_at=group["last_activity_at"],
        actor_id="admin:operator",
        admin_ip="127.0.0.1",
        discard=discard,
    )


async def _outcome(pool) -> tuple[str, dict[str, Any]] | None:
    """The newest deletion request's reported result."""
    async with pool.acquire() as conn:
        row = await conn.fetchrow(
            "SELECT r.outcome, r.details FROM agent_admin_audit_outcomes r "
            "JOIN agent_admin_audit_log l ON l.id = r.event_id "
            "WHERE l.action = 'agent.sandbox.delete.requested' ORDER BY l.id DESC LIMIT 1"
        )
    return None if row is None else (row["outcome"], json.loads(row["details"] or "{}"))


@pytest.mark.parametrize("reaped", [True, False])
@pytest.mark.parametrize("discard", [True, False])
async def test_a_live_host_proves_the_absence_before_the_sandbox_is_deleted(
    job_pool, job_store: Storage, host: _Host, reaped: bool, discard: bool
):
    await _never_created(job_pool, job_store, reaped=reaped)
    group = await _group(job_pool)

    assert await _delete(job_store, group, discard=discard) == "accepted"
    pending = await _group(job_pool)
    assert (pending["deletion_state"], pending["deletion_discard"]) == ("pending", True)
    assert host.asked == 0

    assert await sandbox_deletion.delete_one_archived_sandbox(job_store)
    deleted = await _group(job_pool)
    assert (deleted["deletion_state"], deleted["state"]) == ("deleted", "lost")
    assert await _outcome(job_pool) == (
        "applied",
        {"discarded": True, "container_absent": True, "retired_checkpoints": 0},
    )
    # The runner goes on only now.
    with pytest.raises(RetainedChatLost):
        host.create(group)
    assert not host.holds_a_container
    assert await _delete(job_store, group) == "accepted"


async def test_a_container_the_host_holds_after_all_is_kept_and_recorded(
    job_pool, job_store: Storage, host: _Host
):
    """The runner went on before the deletion. The host's next report adds its container."""
    job = await _never_created(job_pool, job_store)
    group = await _group(job_pool)
    assert await _delete(job_store, group) == "accepted"
    host.create(group)

    assert await sandbox_deletion.delete_one_archived_sandbox(job_store)

    refused = await _group(job_pool)
    assert refused["deletion_state"] == "failed"
    assert "holds a container of this sandbox" in refused["deletion_error"]
    assert host.holds_a_container
    outcome = await _outcome(job_pool)
    assert outcome is not None and outcome[0] == "failed"

    await job_store.sandbox.reconcile_thread_sandbox_observations(
        host="runner-a",
        observations=[
            {
                "thread_id": job["thread_id"],
                "sandbox_id": NEVER,
                "sandbox_generation": group["generation"],
                "container_id": "container-late",
                "running": True,
                "members": [],
            }
        ],
    )
    assert (await _group(job_pool))["container_id"] == "container-late"


async def test_a_container_recorded_after_the_request_ends_it_and_is_not_deleted(
    job_pool, job_store: Storage, host: _Host
):
    await _never_created(job_pool, job_store)
    assert await _delete(job_store, await _group(job_pool)) == "accepted"
    await _change(job_pool, "container_id = 'container-late', state = 'stopped'")

    assert not await sandbox_deletion.delete_one_archived_sandbox(job_store)

    group = await _group(job_pool)
    assert (group["deletion_state"], group["container_id"]) == ("failed", "container-late")
    assert "changed after its deletion was requested" in group["deletion_error"]
    assert host.asked == 0
    outcome = await _outcome(job_pool)
    assert outcome is not None and outcome[0] == "failed"
    async with job_pool.acquire() as conn:
        event = await conn.fetchrow(
            "SELECT from_state, to_state FROM agent_sandbox_events "
            "WHERE sandbox_id = $1 AND event_type = 'deletion_failed'",
            NEVER,
        )
    assert tuple(event) == ("pending", "failed")
    # It can be reviewed and deleted as any other sandbox.
    assert await _delete(job_store, group) == "accepted"


async def test_a_container_recorded_under_a_claim_is_not_deleted_by_it(
    job_pool, job_store: Storage
):
    await _never_created(job_pool, job_store)
    assert await _delete(job_store, await _group(job_pool)) == "accepted"
    claim = await job_store.sandbox.claim_due_admin_sandbox_deletion(ttl_seconds=900)
    assert claim is not None and claim["container_id"] is None
    fence = {
        "sandbox_id": NEVER,
        "request_id": claim["deletion_request_id"],
        "claim_token": claim["deletion_claim_token"],
        "generation": claim["generation"],
        "container_id": None,
    }
    assert await job_store.sandbox.renew_admin_sandbox_deletion_claim(**fence)
    await _change(job_pool, "container_id = 'container-late'")

    assert not await job_store.sandbox.renew_admin_sandbox_deletion_claim(**fence)
    assert not await job_store.sandbox.complete_admin_sandbox_discard(**fence)
    lost = await job_store.sandbox.fail_admin_sandbox_deletion(**fence, error="lost")
    assert not lost.recorded
    # The claim is still live, so its worker may be at work. The request ends once it expires.
    assert await job_store.sandbox.claim_due_admin_sandbox_deletion(ttl_seconds=900) is None
    assert (await _group(job_pool))["deletion_state"] == "pending"
    await _change(job_pool, "deletion_claim_expires_at = NOW() - INTERVAL '1 second'")
    assert await job_store.sandbox.claim_due_admin_sandbox_deletion(ttl_seconds=900) is None
    assert (await _group(job_pool))["deletion_state"] == "failed"


async def test_a_lost_answer_is_asked_for_again(job_pool, job_store: Storage, host: _Host):
    await _never_created(job_pool, job_store)
    assert await _delete(job_store, await _group(job_pool)) == "accepted"
    host.lose_answer = True

    assert await sandbox_deletion.delete_one_archived_sandbox(job_store)
    waiting = await _group(job_pool)
    assert (waiting["deletion_state"], waiting["deletion_retry_exhausted_at"]) == ("pending", None)

    await _change(job_pool, "deletion_retry_at = NOW()")
    assert await sandbox_deletion.delete_one_archived_sandbox(job_store)
    assert (await _group(job_pool))["deletion_state"] == "deleted"


@pytest.mark.parametrize(
    "changed", [{"absent": False}, {"sandbox_id": "asbx_other"}, {"generation": 7}]
)
async def test_an_answer_that_proves_nothing_deletes_nothing(
    job_pool, job_store: Storage, host: _Host, changed: dict[str, Any]
):
    await _never_created(job_pool, job_store)
    assert await _delete(job_store, await _group(job_pool)) == "accepted"
    host.changed_answer = changed

    assert await sandbox_deletion.delete_one_archived_sandbox(job_store)

    assert (await _group(job_pool))["deletion_state"] == "pending"


async def test_a_host_too_old_to_refuse_a_late_create_deletes_nothing(
    job_pool, job_store: Storage, host: _Host
):
    await _never_created(job_pool, job_store)
    assert await _delete(job_store, await _group(job_pool)) == "accepted"
    host.error = SandboxManagerError(404, "Not Found")

    assert await sandbox_deletion.delete_one_archived_sandbox(job_store)

    group = await _group(job_pool)
    assert group["deletion_state"] == "failed"
    assert "Update that host" in group["deletion_error"]


@pytest.mark.parametrize(
    ("failures", "invalid"),
    [
        (1, False),
        (INVALID_REPORTS_OF_ONE_HOST - 1, True),
        (2 * INVALID_REPORTS_OF_ONE_HOST, False),
        (INVALID_REPORTS_OF_ONE_HOST, True),
    ],
)
async def test_a_failed_restore_is_deleted_once_its_host_proves_the_absence(
    job_pool, job_store: Storage, host: _Host, failures: int, invalid: bool
):
    """Between tries the row names the live host that failed, and no container.

    Until the checkpoint is given up, another try may bring the chat back, however many failed.
    So its owner has to delete it first.
    """
    await _failed_restores(job_pool, job_store, failures, invalid=invalid)
    given_up = invalid and failures == INVALID_REPORTS_OF_ONE_HOST
    group = await _group(job_pool, MOVED)
    assert (group["state"], group["host"]) == ("lost" if given_up else "cold", "runner-c")

    assert await _delete(job_store, group, discard=False) == "checkpoint_only"
    if not given_up:
        assert await _delete(job_store, group) == "restore_awaited"
        assert (await _group(job_pool, MOVED))["deletion_state"] == "none"
        await _execute(job_pool, "UPDATE agent_threads SET deleted_at = NOW()")
    assert await _delete(job_store, group) == "accepted"
    assert (await _group(job_pool, MOVED))["deletion_state"] == "pending"
    # A restore cannot begin while the deletion waits.
    assert await claim_on_host(job_store, "runner-c", RESTORE_HOST) is None

    assert await sandbox_deletion.delete_one_archived_sandbox(job_store)
    assert (await _group(job_pool, MOVED))["deletion_state"] == "deleted"
    assert host.asked == 1
    async with job_pool.acquire() as conn:
        assert await conn.fetchval("SELECT array_agg(state) FROM agent_sandbox_checkpoints") == [
            "superseded"
        ]


@pytest.mark.parametrize("removed", [False, True])
async def test_deleting_a_lost_sandbox_frees_the_bucket_its_checkpoint_is_in(
    job_pool, job_store: Storage, host: _Host, removed: bool
):
    """Also when S3 no longer has the checkpoint: nothing asks S3 for it."""
    await _failed_restores(job_pool, job_store, INVALID_REPORTS_OF_ONE_HOST, invalid=True)
    settings = await job_store.host_pool.sandbox_archive_settings()

    async def move() -> Any:
        return await job_store.host_pool.set_sandbox_archive_settings(
            expected_revision=settings["revision"],
            settings=archive_settings(s3_uri="s3://example-archives/cloud-agent/sandbox"),
            **BY_ADMIN,
        )

    # An administrator could still let the chat be restored from it.
    with pytest.raises(Refused) as refused:
        await move()
    assert refused.value.type == "archive_bucket_locked"
    if removed:
        assert await job_store.host_pool.remove_host(host="runner-c") == "ok"
    assert await _delete(job_store, await _group(job_pool, MOVED)) == "accepted"
    if not removed:
        with pytest.raises(Refused):
            await move()
        assert await sandbox_deletion.delete_one_archived_sandbox(job_store)
    assert host.asked == (0 if removed else 1)
    assert await move() is not None


@pytest.mark.parametrize("context", ["active", "lost"])
async def test_a_lost_sandbox_is_kept_while_a_message_waits_and_its_checkpoint_exists(
    job_pool, job_store: Storage, context: str
):
    """Whatever queued it, a message that waits says that its chat is wanted."""
    await _failed_restores(job_pool, job_store, INVALID_REPORTS_OF_ONE_HOST, invalid=True)
    group = await _group(job_pool, MOVED)
    seen = await _seen(job_store, MOVED)
    assert (seen.state, seen.restorable, seen.awaited) == ("lost", True, None)
    if context == "lost":
        await _execute(
            job_pool, "UPDATE agent_thread_sandbox_memberships SET context_status = 'lost'"
        )
    await _execute(
        job_pool,
        "UPDATE agent_jobs SET state = 'queued' WHERE id = (SELECT MAX(id) FROM agent_jobs)",
    )

    assert (await _seen(job_store, MOVED)).awaited == "turn"
    assert await _delete(job_store, group) == "turn_awaited"
    async with job_pool.acquire() as conn:
        assert await conn.fetchval("SELECT state FROM agent_sandbox_checkpoints") != "superseded"


@pytest.mark.parametrize("answered", [True, False])
async def test_a_message_no_host_takes_is_stopped_and_then_the_sandbox_goes(
    job_pool, job_store: Storage, host: _Host, answered: bool
):
    """The host gave the first turn back before it had made a container, and takes no more.

    ``answered`` is whether it also reached the control plane about the sandbox.
    """
    await enable_archives(job_store)
    await enrol_host(job_store, "runner-a", ARCHIVE_HOST)
    job = await create_job(job_store)
    claim = await claim_on_host(job_store, "runner-a", ARCHIVE_HOST)
    assert claim is not None
    sandbox = await reserve(job_store, job, claim, "runner-a", NEVER)
    if answered:
        assert await job_store.sandbox.abandon_thread_sandbox(
            **sandbox_fence(job, claim, sandbox), lost=False, detail=None, idle_timeout_seconds=60
        )
    assert await job_store.attempt_commands.release_claim(
        job_id=job["id"],
        attempt_id=claim["attempt_id"],
        lease_generation=claim["lease_generation"],
        reason="host_busy",
        retry_after_seconds=0,
    )
    await _execute(job_pool, "UPDATE agent_runner_hosts SET status = 'draining'")
    assert await claim_on_host(job_store, "runner-a", ARCHIVE_HOST) is None

    seen = await _seen(job_store)
    state = "provisioning" if answered else "starting"
    assert (seen.state, seen.restorable, seen.awaited) == (state, False, "turn")
    assert await _delete(job_store, await _group(job_pool)) == "turn_awaited"

    assert await job_store.attempt_commands.request_cancel(job_id=job["id"], user_id="user-1")
    assert (await _seen(job_store)).awaited is None
    assert await _delete(job_store, await _group(job_pool)) == "accepted"
    assert await sandbox_deletion.delete_one_archived_sandbox(job_store)
    assert (await _group(job_pool))["deletion_state"] == "deleted"


async def test_a_lost_sandbox_that_was_brought_back_is_kept_for_its_chats(
    job_pool, job_store: Storage
):
    """An administrator returned it to its checkpoint, so a message can restore it again."""
    await _failed_restores(job_pool, job_store, INVALID_REPORTS_OF_ONE_HOST, invalid=True)
    lost = await _group(job_pool, MOVED)
    assert (await _seen(job_store, MOVED)).awaited is None
    assert (
        await job_store.sandbox.return_lost_to_checkpoint(
            sandbox_id=MOVED,
            checkpoint_id=lost["restore_checkpoint_id"],
            generation=lost["generation"],
            container_id=None,
            last_activity_at=lost["last_activity_at"],
            actor_id="admin:operator",
            admin_ip="127.0.0.1",
        )
        == "accepted"
    )

    assert (await _seen(job_store, MOVED)).awaited == "restore"
    assert await _delete(job_store, await _group(job_pool, MOVED)) == "restore_awaited"


async def test_a_restore_nobody_asks_for_ends_with_its_chat(
    job_pool, job_store: Storage, host: _Host
):
    """Tries are left and nobody sends a message. The owner deletes the chat, and the rest goes."""
    await _failed_restores(job_pool, job_store, 1)
    async with job_pool.acquire() as conn:
        waiting = await conn.fetchrow("SELECT id, thread_id FROM agent_jobs WHERE state = 'queued'")
    assert await job_store.attempt_commands.request_cancel(job_id=waiting["id"], user_id="user-1")
    group = await _group(job_pool, MOVED)
    assert (await _seen(job_store, MOVED)).awaited == "restore"
    assert await _delete(job_store, group) == "restore_awaited"

    await job_store.conversation_commands.delete_sessions(
        thread_ids=[waiting["thread_id"]], user_id="user-1"
    )
    assert (await _seen(job_store, MOVED)).awaited is None
    assert await _delete(job_store, group) == "accepted"
    assert await sandbox_deletion.delete_one_archived_sandbox(job_store)
    assert (await _group(job_pool, MOVED))["deletion_state"] == "deleted"


@pytest.mark.parametrize(
    "ended",
    [
        "UPDATE agent_thread_sandbox_memberships SET context_status = 'lost'",
        "UPDATE agent_thread_sandbox_memberships SET native_state = 'lost'",
        "UPDATE agent_runner_policy SET sandbox_archive_settings = "
        "jsonb_set(sandbox_archive_settings, '{enabled}', 'false')",
    ],
)
async def test_a_restore_that_no_host_can_try_again_keeps_nothing(
    job_pool, job_store: Storage, ended: str
):
    """Its chats lost their context, or archives are off."""
    await _failed_restores(job_pool, job_store, 1)
    assert (await _seen(job_store, MOVED)).awaited == "restore"
    await _execute(job_pool, ended)

    assert await claim_on_host(job_store, "runner-b", ARCHIVE_HOST) is None
    seen = await _seen(job_store, MOVED)
    assert (seen.awaited, seen.restorable) == (None, True)
    assert await _delete(job_store, await _group(job_pool, MOVED)) == "accepted"


async def test_an_account_can_be_erased_with_a_failed_restore(
    job_pool, job_store: Storage, host: _Host, monkeypatch
):
    """Closing the account leaves its chats, and the erasure needs its sandboxes gone."""
    monkeypatch.setenv("AGENT_SOURCE_CONTROL_ENCRYPTION_KEY", "erasure-test-key")
    monkeypatch.setenv(config.ENV_LOCAL_SESSION_SECRET, LOCAL_SECRET)
    config._derived.cache_clear()
    account_id = await make_account(job_store, "leaving@example.com", admission="approved")
    await _failed_restores(job_pool, job_store, 1, user_id=account_id)
    assert await _delete(job_store, await _group(job_pool, MOVED)) == "restore_awaited"

    async def erase() -> None:
        await job_store.local_accounts.erase_account(
            account_id=account_id, actor_id="admin-token", actor_account_id=None, admin_ip="t"
        )

    await act(job_store, account_id, "delete")
    await finish_termination(job_store, account_id)
    with pytest.raises(AccountTransitionRefused, match="Delete the account's sandboxes first"):
        await erase()

    assert await _delete(job_store, await _group(job_pool, MOVED)) == "accepted"
    assert await sandbox_deletion.delete_one_archived_sandbox(job_store)
    await erase()
    async with job_pool.acquire() as conn:
        assert await conn.fetchval("SELECT COUNT(*) FROM agent_sandboxes") == 0


async def test_a_first_turn_still_running_is_not_deleted(job_pool, job_store: Storage):
    await enable_archives(job_store)
    await enrol_host(job_store, "runner-a", ARCHIVE_HOST)
    job = await create_job(job_store)
    claim = await claim_on_host(job_store, "runner-a", ARCHIVE_HOST)
    assert claim is not None
    await reserve(job_store, job, claim, "runner-a", NEVER)
    await _change(job_pool, "state = 'provisioning'")

    assert await _delete(job_store, await _group(job_pool)) == "busy"
    assert await job_store.host_pool.forget_runner_host(host="runner-a") != "deleted"

    # A host removed by any means still runs the turn, which creates the container there.
    async with job_pool.acquire() as conn:
        await conn.execute("UPDATE agent_runner_hosts SET status = 'disabled'")
    assert await _delete(job_store, await _group(job_pool)) == "busy"
    async with job_pool.acquire() as conn:
        assert await conn.fetchval(
            f"SELECT {HOST_RETAINED_GROUP} FROM agent_sandboxes g WHERE g.id = $1", NEVER
        )


@pytest.mark.parametrize("reaped", [True, False])
async def test_a_removed_host_is_forgotten_with_a_sandbox_that_never_had_a_container(
    job_pool, job_store: Storage, host: _Host, reaped: bool
):
    await _never_created(job_pool, job_store, reaped=reaped)
    assert (
        await job_store.host_pool.forget_runner_host(host="runner-a") == "retained_groups_present"
    )
    assert await job_store.host_pool.remove_host(host="runner-a") == "ok"
    assert await job_store.host_pool.forget_runner_host(host="runner-a") == "deleted"

    # Nobody is left to ask.
    assert await _delete(job_store, await _group(job_pool)) == "accepted"
    assert (await _group(job_pool))["deletion_state"] == "deleted"
    assert host.asked == 0


async def test_a_request_whose_host_is_removed_meanwhile_is_finished(
    job_pool, job_store: Storage, host: _Host
):
    await _never_created(job_pool, job_store)
    assert await _delete(job_store, await _group(job_pool)) == "accepted"
    host.error = SandboxManagerError(503, "unreachable")
    assert await sandbox_deletion.delete_one_archived_sandbox(job_store)
    assert (await _group(job_pool))["deletion_state"] == "pending"

    assert await job_store.host_pool.remove_host(host="runner-a") == "ok"
    assert await sandbox_deletion.delete_one_archived_sandbox(job_store)

    assert (await _group(job_pool))["deletion_state"] == "deleted"
    assert host.asked == 1
    assert await _outcome(job_pool) == (
        "applied",
        {"discarded": True, "host_gone": True, "retired_checkpoints": 0},
    )


async def test_a_silent_host_is_not_a_removed_one(job_pool, job_store: Storage, host: _Host):
    """It may come back, and with it the runner that was creating the container."""
    await _never_created(job_pool, job_store)
    async with job_pool.acquire() as conn:
        await conn.execute(
            "UPDATE agent_runner_hosts SET last_heartbeat_at = NOW() - INTERVAL '1 day'"
        )
    assert await _delete(job_store, await _group(job_pool)) == "accepted"
    host.error = SandboxManagerError(503, "unreachable")

    assert await sandbox_deletion.delete_one_archived_sandbox(job_store)
    assert (await _group(job_pool))["deletion_state"] == "pending"


async def _sweep(store: Storage) -> int:
    return await sandbox_deletion.retire_deleted_session_sandboxes(store)


async def test_the_sweep_of_deleted_chats_takes_a_sandbox_that_never_had_a_container(
    job_pool, job_store: Storage, host: _Host
):
    job = await _never_created(job_pool, job_store)
    quiet = f"updated_at = NOW() - INTERVAL '{NEVER_CREATED_QUIET_SECONDS + 1} seconds'"
    await _change(job_pool, quiet)
    assert await _sweep(job_store) == 0, "its chat is still there"
    await job_store.conversation_commands.delete_sessions(
        thread_ids=[job["thread_id"]], user_id="user-1"
    )
    await _change(job_pool, "updated_at = NOW()")
    assert await _sweep(job_store) == 0, "a container may still be reported"

    await _change(job_pool, quiet)
    assert await _sweep(job_store) == 1
    assert await _sweep(job_store) == 0
    host.create(await _group(job_pool))
    assert await sandbox_deletion.delete_one_archived_sandbox(job_store)
    assert (await _group(job_pool))["deletion_state"] == "failed"

    # The host's next report adds the container, and the sweep takes it as any other.
    await _change(job_pool, "container_id = 'container-shared', state = 'stopped'")
    assert await _sweep(job_store) == 1
    group = await _group(job_pool)
    assert group["deletion_state"] == "pending"
    assert group["deletion_container_id"] == "container-shared"
    # Archives are enabled here, so a sandbox with a container is archived.
    assert group["deletion_discard"] is False


async def test_the_sweep_waits_longer_after_each_refusal(job_pool, job_store: Storage, host: _Host):
    """A host that stays on an earlier release must not get a new request every few minutes."""
    await _never_created(job_pool, job_store)
    await _execute(job_pool, "UPDATE agent_threads SET deleted_at = NOW()")
    host.error = SandboxManagerError(404, "Not Found")
    waits = [15, 30, 60, 120, 240, 480, 960, 1440, 1440]
    for minutes in waits:
        await _change(job_pool, f"updated_at = NOW() - INTERVAL '{minutes - 1} minutes'")
        assert await _sweep(job_store) == 0, minutes
        await _change(job_pool, f"updated_at = NOW() - INTERVAL '{minutes + 1} minutes'")
        assert await _sweep(job_store) == 1, minutes
        assert await sandbox_deletion.delete_one_archived_sandbox(job_store)
        assert (await _group(job_pool))["deletion_state"] == "failed"


async def test_the_sweep_leaves_a_failed_restore_with_its_checkpoint(job_pool, job_store: Storage):
    await _failed_restores(job_pool, job_store, INVALID_REPORTS_OF_ONE_HOST, invalid=True)
    group = await _group(job_pool, MOVED)
    await job_store.conversation_commands.delete_sessions(
        thread_ids=[group["origin_thread_id"]], user_id="user-1"
    )
    await _change(job_pool, "updated_at = NOW() - INTERVAL '1 day'", MOVED)

    assert await _sweep(job_store) == 0
    assert (await _group(job_pool, MOVED))["deletion_state"] == "none"

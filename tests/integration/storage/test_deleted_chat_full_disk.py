"""The sweep of deleted chats asks again for an archive that a full disk refused.

The worker and the store are real. The host and S3 are stand-ins.
"""

from __future__ import annotations

import asyncio
from typing import TYPE_CHECKING, Any

import pytest
from tests.support.audit import BY_ADMIN
from tests.support.host_calls import AnswersCalls, answers, member_state
from tests.support.sandbox_restores import settled_stopped_group

from cloud_agent.sandbox_manager.sandbox_manager_client import SandboxManagerError
from cloud_agent.storage.repositories.sandbox import admin_deletion
from cloud_agent.workers import sandbox_deletion as worker
from cloud_agent_shared.contract.manager_deletion import (
    ABORT_DELETION,
    DISCARD_SANDBOX,
    PREPARE_ARCHIVE,
    READ_SANDBOX,
)

if TYPE_CHECKING:
    from collections.abc import AsyncIterator

    from tests.support.host_calls import Asked

    from cloud_agent.storage.assembly import Storage

pytestmark = [pytest.mark.dbtest, pytest.mark.asyncio]


class _Host(AnswersCalls):
    """A sandbox manager that refuses to pack the sandbox with ``status``."""

    def __init__(self) -> None:
        self.status = 507
        self.packs = 0
        self.discards = 0
        self.aborts = 0
        self.answers_aborts = True

    @answers(READ_SANDBOX)
    async def held(self, asked: Asked) -> dict[str, Any]:
        thread_id = asked.path["thread_id"]
        return member_state(
            thread_id=thread_id,
            origin_thread_id=thread_id,
            sandbox_id="asbx_restore",
            container_id="container-aa",
        )

    @answers(PREPARE_ARCHIVE)
    async def pack(self, _asked: Asked) -> dict[str, Any]:
        self.packs += 1
        raise SandboxManagerError(self.status, "refused")

    @answers(ABORT_DELETION)
    async def abort(self, asked: Asked) -> dict[str, Any]:
        self.aborts += 1
        if not self.answers_aborts:
            raise SandboxManagerError(500, "internal error")
        return {
            "request_id": asked.request.request_id,
            "container_id": asked.request.expected_container_id,
            "archive_key": asked.request.archive_key,
            "aborted": True,
            "upload_ids": [],
        }

    @answers(DISCARD_SANDBOX)
    async def discard(self, _asked: Asked) -> dict[str, Any]:
        self.discards += 1
        raise AssertionError("nothing may be deleted without an archive")


class _Archives:
    available = True

    def key_for(self, sandbox: str, request: str) -> str:
        return f"cloud-agent/sandbox/deletion/{sandbox}/{request}/archive.tar"

    async def abort_upload(self, *_args: Any) -> None: ...


@pytest.fixture
def host(monkeypatch) -> _Host:
    stand_in = _Host()

    async def archives(_host_pool) -> _Archives:
        return _Archives()

    monkeypatch.setattr(worker.S3SandboxArchiveStore, "for_deployment", archives)
    monkeypatch.setattr(worker, "sandbox_manager_for_host", lambda _host: stand_in)
    return stand_in


async def _execute(pool, sql: str) -> None:
    async with pool.acquire() as conn:
        await conn.execute(sql)


async def _group(pool) -> dict[str, Any]:
    async with pool.acquire() as conn:
        return dict(await conn.fetchrow("SELECT * FROM agent_sandboxes"))


async def _age(pool, minutes: int) -> None:
    """Make the last answer of the host ``minutes`` old."""
    async with pool.acquire() as conn, conn.transaction():
        # The events are append-only.
        await conn.execute("SET LOCAL session_replication_role = replica")
        await conn.execute(
            "UPDATE agent_sandbox_events SET created_at = NOW() - make_interval(mins => $1)",
            minutes,
        )


@pytest.fixture(params=["INSERT", "UPDATE"])
async def slow_history(request, job_pool) -> AsyncIterator[None]:
    """Writes of the attempt history take longer than the deletion waits for them."""
    await _execute(
        job_pool,
        f"""
        CREATE FUNCTION stall_attempt_history() RETURNS trigger LANGUAGE plpgsql AS $$
        BEGIN PERFORM pg_sleep(10); RETURN NEW; END; $$;
        CREATE TRIGGER stall_attempt_history BEFORE {request.param}
        ON agent_sandbox_deletion_attempts
        FOR EACH ROW EXECUTE FUNCTION stall_attempt_history();
        """,
    )
    yield
    await _execute(job_pool, "DROP FUNCTION stall_attempt_history() CASCADE")


async def _refused(pool, store: Storage, *, minutes_ago: int, state: str = "failed") -> str:
    """A deleted chat whose sandbox its host refused to pack; the refused request's id."""
    await settled_stopped_group(pool, store)
    await _execute(pool, "UPDATE agent_threads SET deleted_at = NOW()")
    assert await worker.retire_deleted_session_sandboxes(store) == 1
    assert await worker.delete_one_archived_sandbox(store)
    group = await _group(pool)
    assert group["deletion_state"] == state
    await _age(pool, minutes_ago)
    return str(group["deletion_request_id"])


async def test_it_is_asked_for_again_with_an_archive(job_pool, job_store: Storage, host: _Host):
    refused = await _refused(job_pool, job_store, minutes_ago=61)

    assert await worker.retire_deleted_session_sandboxes(job_store) == 1
    group = await _group(job_pool)
    assert (group["deletion_state"], group["deletion_discard"]) == ("pending", False)
    assert group["deletion_request_id"] != refused

    # Still full: the next try waits from the last answer, whatever the first one's age.
    assert await worker.delete_one_archived_sandbox(job_store)
    assert (host.packs, host.discards) == (2, 0)
    assert (await _group(job_pool))["deletion_state"] == "failed"
    assert await worker.retire_deleted_session_sandboxes(job_store) == 0


@pytest.mark.usefixtures("slow_history")
async def test_it_is_asked_for_again_when_the_attempt_history_was_not_written(
    job_pool, job_store: Storage, host: _Host
):
    refused = await _refused(job_pool, job_store, minutes_ago=59)
    async with job_pool.acquire() as conn:
        assert not await conn.fetchval(
            "SELECT COUNT(*) FROM agent_sandbox_deletion_attempts "
            "WHERE finished_at IS NOT NULL OR sandbox_manager_status IS NOT NULL"
        )
    assert await worker.retire_deleted_session_sandboxes(job_store) == 0
    await _age(job_pool, 61)
    assert await worker.retire_deleted_session_sandboxes(job_store) == 1
    assert (await _group(job_pool))["deletion_request_id"] != refused


@pytest.mark.usefixtures("slow_history")
async def test_it_is_asked_for_again_when_the_worker_ended_before_it_recorded_the_refusal(
    job_pool, job_store: Storage, host: _Host, monkeypatch
):
    await settled_stopped_group(job_pool, job_store)
    await _execute(job_pool, "UPDATE agent_threads SET deleted_at = NOW()")
    assert await worker.retire_deleted_session_sandboxes(job_store) == 1

    async def ends(*_args: Any) -> dict[str, Any]:
        raise asyncio.CancelledError

    with monkeypatch.context() as patch:
        patch.setattr(host, "abort", ends)
        with pytest.raises(asyncio.CancelledError):
            await worker.delete_one_archived_sandbox(job_store)

    # The next worker only has the host drop the archive.
    await _execute(job_pool, "UPDATE agent_sandboxes SET deletion_claim_expires_at = NOW()")
    assert await worker.delete_one_archived_sandbox(job_store)
    assert (host.packs, host.aborts) == (1, 1)
    assert (await _group(job_pool))["deletion_state"] == "failed"
    await _age(job_pool, 61)
    assert await worker.retire_deleted_session_sandboxes(job_store) == 1


@pytest.mark.parametrize("answers_aborts", [True, False])
async def test_a_request_from_before_the_events_held_the_status_is_asked_for_again(
    job_pool, job_store: Storage, host: _Host, monkeypatch, answers_aborts: bool
):
    # Only the attempt history names the full disk, so here it has to be written.
    monkeypatch.setattr(worker, "ATTEMPT_TELEMETRY_TIMEOUT_SECONDS", 30)
    monkeypatch.setattr(admin_deletion, "_DELETION_ATTEMPT_TELEMETRY_TIMEOUT_SECONDS", 30)
    host.answers_aborts = answers_aborts
    await _refused(
        job_pool, job_store, minutes_ago=59, state="failed" if answers_aborts else "pending"
    )
    async with job_pool.acquire() as conn, conn.transaction():
        await conn.execute("SET LOCAL session_replication_role = replica")
        await conn.execute(
            "DELETE FROM agent_sandbox_events WHERE event_type = 'deletion_cleanup_started'"
        )
        await conn.execute(
            "UPDATE agent_sandbox_events SET details = details - 'sandbox_manager_status'"
        )

    # The second round's own events hold a status, which is not that of the full disk.
    for hours in (1, 2):
        await _age(job_pool, hours * 60 - 1)
        assert await worker.retire_deleted_session_sandboxes(job_store) == 0
        await _age(job_pool, hours * 60 + 1)
        assert await worker.retire_deleted_session_sandboxes(job_store) == 1
        assert await worker.delete_one_archived_sandbox(job_store)
    assert (host.packs, host.discards) == (3 if answers_aborts else 1, 0)


async def test_it_waits_longer_after_each_refusal_up_to_a_day(
    job_pool, job_store: Storage, host: _Host
):
    await _refused(job_pool, job_store, minutes_ago=0)
    for hours in (1, 2, 4, 8, 16, 24, 24):
        await _age(job_pool, hours * 60 - 1)
        assert await worker.retire_deleted_session_sandboxes(job_store) == 0
        await _age(job_pool, hours * 60 + 1)
        assert await worker.retire_deleted_session_sandboxes(job_store) == 1
        assert await worker.delete_one_archived_sandbox(job_store)
    assert (host.packs, host.discards) == (8, 0)


async def test_failures_that_were_tried_again_do_not_lengthen_the_wait(
    job_pool, job_store: Storage, host: _Host
):
    host.status = 503
    await _refused(job_pool, job_store, minutes_ago=0, state="pending")
    host.status = 507
    await _execute(job_pool, "UPDATE agent_sandboxes SET deletion_retry_at = NOW()")
    assert await worker.delete_one_archived_sandbox(job_store)
    assert (await _group(job_pool))["deletion_state"] == "failed"
    await _age(job_pool, 61)
    assert await worker.retire_deleted_session_sandboxes(job_store) == 1


async def test_a_host_that_never_confirmed_it_dropped_the_archive_is_asked_that_first(
    job_pool, job_store: Storage, host: _Host
):
    """The disk was too full for the host's own record that it stopped."""
    host.answers_aborts = False
    refused = await _refused(job_pool, job_store, minutes_ago=59, state="pending")
    group = await _group(job_pool)
    assert group["deletion_cleanup_required"] and group["deletion_retry_exhausted_at"] is not None
    assert await worker.retire_deleted_session_sandboxes(job_store) == 0

    # Each round asks the same request's question again, and packs nothing.
    for hours in (1, 2):
        await _age(job_pool, hours * 60 + 1)
        assert await worker.retire_deleted_session_sandboxes(job_store) == 1
        assert await worker.delete_one_archived_sandbox(job_store)
        assert await worker.retire_deleted_session_sandboxes(job_store) == 0
    assert (host.packs, host.aborts, host.discards) == (1, 3, 0)

    host.answers_aborts = True
    await _age(job_pool, 4 * 60 + 1)
    assert await worker.retire_deleted_session_sandboxes(job_store) == 1
    assert await worker.delete_one_archived_sandbox(job_store)
    group = await _group(job_pool)
    assert (group["deletion_state"], group["deletion_request_id"]) == ("failed", refused)
    assert host.packs == 1

    # The host answered, so a new request may pack the sandbox.
    await _age(job_pool, 8 * 60 + 1)
    assert await worker.retire_deleted_session_sandboxes(job_store) == 1
    assert (await _group(job_pool))["deletion_request_id"] != refused
    assert await worker.delete_one_archived_sandbox(job_store)
    assert (host.packs, host.discards) == (2, 0)


async def test_a_request_whose_cleanup_could_not_be_recorded_is_packed_again(
    job_pool, job_store: Storage, host: _Host, monkeypatch
):
    async def times_out(**_fence: Any) -> bool:
        raise TimeoutError

    with monkeypatch.context() as patch:
        patch.setattr(job_store.sandbox, "renew_admin_sandbox_deletion_claim", times_out)
        refused = await _refused(job_pool, job_store, minutes_ago=59, state="pending")
    group = await _group(job_pool)
    assert not group["deletion_cleanup_required"]
    assert group["deletion_retry_exhausted_at"] is not None
    assert await worker.retire_deleted_session_sandboxes(job_store) == 0

    # The host was not asked to drop anything, so it accepts the same request again.
    await _age(job_pool, 61)
    assert await worker.retire_deleted_session_sandboxes(job_store) == 1
    assert await worker.delete_one_archived_sandbox(job_store)
    group = await _group(job_pool)
    assert (group["deletion_state"], group["deletion_request_id"]) == ("failed", refused)
    assert (host.packs, host.aborts, host.discards) == (2, 1, 0)


async def test_it_is_never_deleted_without_an_archive_once_archives_are_disabled(
    job_pool, job_store: Storage, host: _Host
):
    await _refused(job_pool, job_store, minutes_ago=61)
    disabled = await job_store.host_pool.set_sandbox_archive_settings(
        expected_revision=1, settings={"enabled": False}, **BY_ADMIN
    )
    assert disabled is not None

    assert await worker.retire_deleted_session_sandboxes(job_store) == 0
    assert (await _group(job_pool))["deletion_state"] == "failed"


@pytest.mark.parametrize("status", [409, 413])
async def test_another_refusal_stays_with_the_administrator(
    job_pool, job_store: Storage, host: _Host, status: int
):
    host.status = status
    await _refused(job_pool, job_store, minutes_ago=61)
    assert await worker.retire_deleted_session_sandboxes(job_store) == 0


@pytest.mark.parametrize(
    "kept",
    [
        "UPDATE agent_threads SET deleted_at = NULL",
        "UPDATE agent_sandboxes SET deletion_discard = TRUE",
        "UPDATE agent_sandboxes SET state = 'running'",
        "UPDATE agent_sandboxes SET deletion_state = 'pending'",
        "UPDATE agent_runner_hosts SET status = 'offline'",
    ],
)
async def test_only_a_stopped_sandbox_of_deleted_chats_is_asked_for(
    job_pool, job_store: Storage, host: _Host, kept: str
):
    await _refused(job_pool, job_store, minutes_ago=61)
    await _execute(job_pool, kept)
    # Listed, it would take the place of one that can be deleted.
    assert await job_store.sandbox.sandboxes_of_deleted_sessions(archives_enabled=True) == []
    assert await worker.retire_deleted_session_sandboxes(job_store) == 0

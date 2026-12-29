"""Writers that meet on the same rows, interleaved on real Postgres.

The order every transaction takes shared rows in is written down once, in :mod:`cloud_agent.storage`.
A test here holds one writer part-way through, runs another real repository call into it, and then
lets the held writer go on: two orders over the same rows is a deadlock, and Postgres says so.
"""

from __future__ import annotations

import ast
import asyncio
import time
from datetime import timedelta
from pathlib import Path
from typing import TYPE_CHECKING

import asyncpg
import pytest
from tests.support.agent_jobs import (
    claim_job as _claim,
    create_job as _create_job,
    expire_attempt as _expire_attempt,
    reserve_shared_chat as _reserve_shared_chat,
)
from tests.support.context_queries import (
    BASE as _HISTORY_START,
    OWNER as _HISTORY_OWNER,
    claude as _claude,
    events as _events,
    thread as _thread,
)
from tests.support.db import close_a_cycle as _close_a_cycle, settle_task as _settle
from tests.support.environment_snapshots import (
    claim as _claim_environment_run,
    ready_snapshot as _ready_snapshot,
    receipt as _receipt,
)
from tests.support.environments import save as _save_environment
from tests.support.follow_ups import append_follow_up
from tests.support.local_accounts import (
    LOCAL_SECRET,
    act as _act,
    make_account as _make_account,
)
from tests.support.sandbox_restores import (
    RESTORE_HOST as _RESTORE_HOST,
    claim_on_host as _claim_on_host,
    covered as _covered,
    enrol_host as _enrol_host,
    reserve as _reserve_restore,
    state as _restore_state,
)
from tests.support.session_forks import (
    fork_of as _fork_of,
    forked as _forked,
    hosts_can_copy_workspaces as _hosts_can_copy_workspaces,
    materialized as _materialized,
    record_receipt as _record_receipt,
    run_turn as _run_turn,
)

from cloud_agent import storage
from cloud_agent.accounts import config as account_config
from cloud_agent.storage._sql import turn_ledger
from cloud_agent.storage._sql.attempt_rollups import (
    refresh_attempt_rollups,
    store_attempt_rollups,
)
from cloud_agent.storage._sql.sandbox import fence_sandbox_start
from cloud_agent.storage.repositories import session_fork as session_fork_module
from cloud_agent.storage.repositories.attempt_commands import (
    claims as attempt_claims,
    lifecycle as attempt_lifecycle,
    reports as attempt_reports,
)
from cloud_agent.storage.repositories.github_relay import PostgresGitHubRelayRepository
from cloud_agent.storage.repositories.sandbox import (
    members as sandbox_members,
    observation_chunks,
)

if TYPE_CHECKING:
    from collections.abc import Awaitable, Callable, Iterator
    from types import ModuleType

    from cloud_agent.storage.assembly import Storage

pytestmark = [pytest.mark.dbtest, pytest.mark.asyncio]

_HOST = "shared-runner"
_HOST_CREDENTIAL = "test-credential-hash"


async def _blocked_by(pool, pid: int) -> None:
    """Return once another backend waits on a lock that ``pid`` holds."""
    await _waiting_on(pool, pid)


async def _waiting_on(pool, pid: int) -> int:
    """The backend that waits on a lock ``pid`` holds, once one does."""
    async with asyncio.timeout(10), pool.acquire() as observer:
        while True:
            waiter = await observer.fetchval(
                "SELECT pid FROM pg_locks "
                "WHERE NOT granted AND $1 = ANY(pg_blocking_pids(pid)) LIMIT 1",
                pid,
            )
            if waiter is not None:
                return waiter
            await asyncio.sleep(0.01)


async def _first_try_only(write: str, transaction):
    """Run a write once: the lock order alone has to keep it out of a cycle."""
    return await transaction()


async def test_an_event_append_picked_as_a_deadlock_victim_is_tried_again(
    job_pool, job_store: Storage
):
    """A reply Postgres aborted to break a lock cycle is appended on a second try."""
    job = await _create_job(job_store)
    claim = await _claim(job_store, worker_id="w1", lease_ttl_seconds=60)
    assert claim is not None
    append = None
    async with job_pool.acquire() as rival:
        try:
            async with rival.transaction():
                await rival.execute(
                    "SELECT id FROM agent_threads WHERE id = $1 FOR UPDATE", job["thread_id"]
                )
                append = asyncio.create_task(
                    job_store.attempt_commands.append_event(
                        attempt_id=claim["attempt_id"],
                        lease_generation=claim["lease_generation"],
                        event_type="message",
                        payload={"text": "Reading the failing test."},
                        event_seq=1,
                    )
                )
                await _blocked_by(job_pool, await rival.fetchval("SELECT pg_backend_pid()"))
                await _close_a_cycle(
                    rival,
                    "SELECT id FROM agent_attempts WHERE id = $1 FOR UPDATE",
                    claim["attempt_id"],
                )
            event_id = await asyncio.wait_for(append, timeout=10)
        finally:
            await _settle(append)
    assert event_id is not None
    async with job_pool.acquire() as conn:
        mirrored = await conn.fetch(
            "SELECT source_event_id FROM agent_thread_messages "
            "WHERE job_id = $1 AND role = 'assistant'",
            job["id"],
        )
    assert [row["source_event_id"] for row in mirrored] == [event_id]


async def test_cancelling_a_turn_does_not_deadlock_with_its_streaming_reply(
    job_pool, job_store: Storage, monkeypatch
):
    """A cancel and the reply being appended both take the conversation first."""
    job = await _create_job(job_store)
    claim = await _claim(job_store, worker_id="w1", lease_ttl_seconds=60)
    assert claim is not None
    held, release = asyncio.Event(), asyncio.Event()
    cancel_pid: list[int] = []
    original = attempt_lifecycle.lock_conversation_by_job

    async def hold_the_conversation(conn, *, job_id):
        thread_id = await original(conn, job_id=job_id)
        cancel_pid.append(await conn.fetchval("SELECT pg_backend_pid()"))
        held.set()
        await release.wait()
        return thread_id

    monkeypatch.setattr(attempt_lifecycle, "lock_conversation_by_job", hold_the_conversation)
    # A deadlock the append lost would otherwise be retried out of sight.
    monkeypatch.setattr(attempt_reports, "retry_deadlock_victim", _first_try_only)
    cancel = append = None
    try:
        cancel = asyncio.create_task(job_store.attempt_commands.request_cancel(job_id=job["id"]))
        await asyncio.wait_for(held.wait(), timeout=10)
        append = asyncio.create_task(
            job_store.attempt_commands.append_event(
                attempt_id=claim["attempt_id"],
                lease_generation=claim["lease_generation"],
                event_type="message",
                payload={"text": "Still reading the failing test."},
            )
        )
        await _blocked_by(job_pool, cancel_pid[0])
        release.set()
        assert await asyncio.wait_for(cancel, timeout=10) == "running"
        assert await asyncio.wait_for(append, timeout=10) is not None
    finally:
        release.set()
        await _settle(cancel)
        await _settle(append)


async def _first_turn(job_store: Storage) -> tuple[dict, Callable[[], Awaitable[dict | None]]]:
    """A new chat's claimed first turn, and the reservation of its sandbox."""
    job = await _create_job(job_store, base_sha="a" * 40)
    claim = await _claim(
        job_store,
        worker_id="first-turn",
        lease_ttl_seconds=60,
        host=_HOST,
        host_credential_hash=_HOST_CREDENTIAL,
    )
    assert claim is not None and claim["id"] == job["id"]

    def reserve() -> Awaitable[dict | None]:
        return job_store.sandbox.reserve_thread_sandbox(
            thread_id=job["thread_id"],
            attempt_id=claim["attempt_id"],
            lease_generation=claim["lease_generation"],
            host=_HOST,
            sandbox_id="asbx_lock_order",
            container_name="freeinference-lock-order",
            runtime_id="claude-code",
            runtime_version=claim.get("runtime_version"),
            sandbox_image_digest=claim.get("sandbox_image_digest"),
            execution_profile=job["execution_profile"],
        )

    return job, reserve


async def test_cancelling_a_first_turn_does_not_deadlock_with_its_reservation(
    job_pool, job_store: Storage, monkeypatch
):
    """A cancel holds the conversation a chat's first reservation names, and waits for its turn."""
    job, first_reservation = await _first_turn(job_store)
    held, release = asyncio.Event(), asyncio.Event()
    turn_held, reserve_on = asyncio.Event(), asyncio.Event()
    reserve_pid: list[int] = []
    lock_conversation = attempt_lifecycle.lock_conversation_by_job
    lease_is_live = sandbox_members.attempt_lease_is_live

    async def hold_the_conversation(conn, *, job_id):
        thread_id = await lock_conversation(conn, job_id=job_id)
        held.set()
        await release.wait()
        return thread_id

    async def hold_the_turn(conn, attempt_id):
        reserve_pid.append(await conn.fetchval("SELECT pg_backend_pid()"))
        turn_held.set()
        await reserve_on.wait()
        return await lease_is_live(conn, attempt_id)

    monkeypatch.setattr(attempt_lifecycle, "lock_conversation_by_job", hold_the_conversation)
    monkeypatch.setattr(sandbox_members, "attempt_lease_is_live", hold_the_turn)
    cancel = reserve = None
    try:
        cancel = asyncio.create_task(job_store.attempt_commands.request_cancel(job_id=job["id"]))
        await asyncio.wait_for(held.wait(), timeout=10)
        reserve = asyncio.create_task(first_reservation())
        await asyncio.wait_for(turn_held.wait(), timeout=10)
        release.set()
        await _blocked_by(job_pool, reserve_pid[0])
        reserve_on.set()
        assert await asyncio.wait_for(cancel, timeout=10) == "running"
        reserved = await asyncio.wait_for(reserve, timeout=10)
    finally:
        release.set()
        reserve_on.set()
        await _settle(cancel)
        await _settle(reserve)
    assert reserved is not None and reserved["sandbox_id"] == "asbx_lock_order"


async def test_a_first_reservation_takes_its_conversation_before_its_turn(
    job_pool, job_store: Storage
):
    """A reservation waiting for a conversation that is being deleted does not hold its turn."""
    job, first_reservation = await _first_turn(job_store)
    reserve = None
    async with job_pool.acquire() as erasure:
        try:
            async with erasure.transaction():
                await erasure.execute(_LOCK_CONVERSATION, job["thread_id"])
                reserve = asyncio.create_task(first_reservation())
                await _blocked_by(job_pool, await erasure.fetchval("SELECT pg_backend_pid()"))
                await erasure.execute(
                    "SELECT id FROM agent_jobs WHERE id = $1 FOR UPDATE NOWAIT", job["id"]
                )
            reserved = await asyncio.wait_for(reserve, timeout=10)
        finally:
            await _settle(reserve)
    assert reserved is not None


# A membership or a group written twice in one transaction has its foreign keys checked again after
# it is locked: its conversation, its last turn and its Fork operation. A person's message holds the
# conversation, and the newest turn, while it waits for the membership.


async def _met_by_a_message(
    job_pool,
    job_store: Storage,
    monkeypatch,
    *,
    job: dict,
    write: Callable[[], Awaitable[object]],
    pause: tuple[ModuleType, str],
    sends: str,
) -> tuple[object, dict | None]:
    """Run ``write``, and send a message while it holds the membership; both answers.

    ``pause`` names a function that ``write`` calls, and after which it holds the membership and
    has not written it. The message either waits in the chat's queue or becomes its next turn,
    which also locks the newest turn.
    """
    module, name = pause
    original = getattr(module, name)
    held, write_on = asyncio.Event(), asyncio.Event()
    write_pid: list[int] = []

    async def hold_the_membership(conn, *args):
        await original(conn, *args)
        write_pid.append(await conn.fetchval("SELECT pg_backend_pid()"))
        held.set()
        await write_on.wait()

    def send() -> Awaitable[dict | None]:
        if sends == "turn":
            return append_follow_up(
                job_pool,
                parent_job_id=job["id"],
                user_id=job["user_id"],
                prompt="and update the docs",
            )
        return job_store.pending_messages.submit_message(
            thread_id=job["thread_id"],
            user_id=job["user_id"],
            prompt="and update the docs",
            skill_ids=None,
            attachment_ids=None,
            model=None,
            reasoning_effort=None,
        )

    monkeypatch.setattr(module, name, hold_the_membership)
    writing = message = None
    try:
        writing = asyncio.create_task(write())
        await asyncio.wait_for(held.wait(), timeout=10)
        message = asyncio.create_task(send())
        await _blocked_by(job_pool, write_pid[0])
        write_on.set()
        written = await asyncio.wait_for(writing, timeout=10)
        return written, await asyncio.wait_for(message, timeout=10)
    finally:
        write_on.set()
        await _settle(writing)
        await _settle(message)


@pytest.mark.parametrize("sends", ["queued message", "turn"])
async def test_a_message_does_not_deadlock_with_a_fork_that_freezes_its_chat(
    job_pool, job_store: Storage, monkeypatch, sends: str
):
    """Freezing the source for a Fork writes its membership twice."""
    job, claim, sandbox = await _reserve_shared_chat(job_store)
    await _run_turn(job_store, job, claim, sandbox)
    operation = await job_store.session_fork.prepare_session_fork(
        source_job_id=job["id"], user_id=job["user_id"], idempotency_key="lock-order-fork"
    )
    assert operation is not None
    assert await job_store.session_fork.claim_session_fork_materialization(
        operation_id=operation["id"], coordinator_token="coordinator", lease_seconds=990
    )

    residencies, sent = await _met_by_a_message(
        job_pool,
        job_store,
        monkeypatch,
        job=job,
        write=lambda: job_store.session_fork.establish_session_fork_residencies(
            operation_id=operation["id"], coordinator_token="coordinator", ttl_seconds=120
        ),
        pause=(session_fork_module, "lock_memberships"),
        sends=sends,
    )

    assert residencies is not None and sent is not None


@pytest.mark.parametrize("sends", ["queued message", "turn"])
async def test_a_message_does_not_deadlock_with_a_heartbeat_that_records_a_stop(
    job_pool, job_store: Storage, monkeypatch, sends: str
):
    """A heartbeat clears the terminal census and stops the group, two writes of its row."""
    job, claim, sandbox = await _reserve_shared_chat(job_store)
    await _run_turn(job_store, job, claim, sandbox)
    async with job_pool.acquire() as conn:
        await conn.execute(
            "UPDATE agent_sandboxes SET idle_deadline = NOW() - interval '1 second', "
            "terminal_count = 0, terminal_count_observed_at = NOW() WHERE id = $1",
            sandbox["sandbox_id"],
        )

    state, sent = await _met_by_a_message(
        job_pool,
        job_store,
        monkeypatch,
        job=job,
        write=lambda: job_store.sandbox.reconcile_thread_sandbox_observation(
            host=_HOST,
            sandbox_id=sandbox["sandbox_id"],
            thread_id=job["thread_id"],
            sandbox_generation=sandbox["generation"],
            container_id="container-lock-order",
            running=False,
        ),
        pause=(observation_chunks, "_adopt_containers"),
        sends=sends,
    )

    assert state == "stopped" and sent is not None


async def test_abandoning_an_activation_takes_its_attempt_before_its_membership(
    job_pool, job_store: Storage
):
    """A lost activation's attempt is locked first, as the reaper locks it."""
    job, claim, sandbox = await _reserve_shared_chat(job_store)
    await _expire_attempt(job_pool, job_store, claim["attempt_id"])
    abandon = None
    async with job_pool.acquire() as reaper:
        try:
            async with reaper.transaction():
                # The reaper's first lock: the expired attempt, with its job and
                # conversation, in ``_lock_expired_attempt``'s one statement.
                await reaper.execute(
                    "SELECT a.id FROM agent_attempts a "
                    "JOIN agent_jobs j ON j.id = a.job_id "
                    "JOIN agent_threads t ON t.id = j.thread_id "
                    "WHERE a.id = $1 FOR UPDATE OF a, j, t",
                    claim["attempt_id"],
                )
                abandon = asyncio.create_task(
                    job_store.sandbox.abandon_thread_sandbox(
                        thread_id=job["thread_id"],
                        attempt_id=claim["attempt_id"],
                        lease_generation=claim["lease_generation"],
                        sandbox_generation=sandbox["generation"],
                        activation_generation=sandbox["activation_generation"],
                        lost=True,
                        detail="the runner lost its Agent CLI mid-turn",
                        idle_timeout_seconds=1800,
                    )
                )
                await _blocked_by(job_pool, await reaper.fetchval("SELECT pg_backend_pid()"))
                # Its next two, which the waiting abandon must not be holding.
                await reaper.execute(
                    "SELECT thread_id FROM agent_thread_sandbox_memberships "
                    "WHERE thread_id = $1 FOR UPDATE NOWAIT",
                    job["thread_id"],
                )
                await reaper.execute(
                    "SELECT id FROM agent_sandboxes WHERE id = $1 FOR UPDATE NOWAIT",
                    sandbox["sandbox_id"],
                )
            abandoned = await asyncio.wait_for(abandon, timeout=10)
        finally:
            await _settle(abandon)
    assert abandoned is not None and abandoned["context_status"] == "lost"


async def test_losing_an_activation_waits_for_a_deletion_that_holds_its_queued_turns(
    job_pool, job_store: Storage
):
    """Both serialize on the conversation instead of crossing over its turns."""
    job, claim, sandbox = await _reserve_shared_chat(job_store)
    queued = await append_follow_up(
        job_pool, parent_job_id=job["id"], user_id=job["user_id"], prompt="and update the docs"
    )
    assert queued is not None and queued.get("error") is None
    abandon = None
    async with job_pool.acquire() as deletion:
        try:
            async with deletion.transaction():
                # ``delete_sessions`` up to its residency release: the
                # conversation, then the turns queued in it.
                await deletion.execute(
                    "SELECT id FROM agent_threads WHERE id = $1 FOR UPDATE", job["thread_id"]
                )
                await deletion.execute(
                    "UPDATE agent_jobs SET state = 'cancelled', cancel_requested = TRUE "
                    "WHERE thread_id = $1 AND state = 'queued'",
                    job["thread_id"],
                )
                abandon = asyncio.create_task(
                    job_store.sandbox.abandon_thread_sandbox(
                        thread_id=job["thread_id"],
                        attempt_id=claim["attempt_id"],
                        lease_generation=claim["lease_generation"],
                        sandbox_generation=sandbox["generation"],
                        activation_generation=sandbox["activation_generation"],
                        lost=True,
                        detail="the runner lost its Agent CLI mid-turn",
                        idle_timeout_seconds=1800,
                    )
                )
                await _blocked_by(job_pool, await deletion.fetchval("SELECT pg_backend_pid()"))
                # Its next lock, which the waiting abandon must not be holding.
                await deletion.execute(
                    "SELECT thread_id FROM agent_thread_sandbox_memberships "
                    "WHERE thread_id = $1 FOR UPDATE NOWAIT",
                    job["thread_id"],
                )
            abandoned = await asyncio.wait_for(abandon, timeout=10)
        finally:
            await _settle(abandon)
    assert abandoned is not None and abandoned["context_status"] == "lost"


async def test_a_claim_takes_its_turns_group_before_the_host_row(job_pool, job_store: Storage):
    """A claim waiting for a group holds no host row that a finishing member needs."""
    job, claim, sandbox = await _reserve_shared_chat(job_store)
    await _run_turn(job_store, job, claim, sandbox)
    follow = await append_follow_up(
        job_pool, parent_job_id=job["id"], user_id=job["user_id"], prompt="and update the docs"
    )
    assert follow is not None and follow.get("error") is None
    claiming = None
    async with job_pool.acquire() as member:
        try:
            async with member.transaction():
                # A member's finish, up to its slot: it has written the group.
                await member.execute(
                    "UPDATE agent_sandboxes SET last_activity_at = NOW() WHERE id = $1",
                    sandbox["sandbox_id"],
                )
                claiming = asyncio.create_task(
                    _claim(
                        job_store,
                        worker_id="next-turn",
                        lease_ttl_seconds=60,
                        host=_HOST,
                        host_credential_hash=_HOST_CREDENTIAL,
                    )
                )
                await _blocked_by(job_pool, await member.fetchval("SELECT pg_backend_pid()"))
                # The finish's slot next, which the waiting claim must not hold.
                await member.execute(
                    "SELECT host FROM agent_runner_hosts WHERE host = $1 FOR UPDATE NOWAIT",
                    _HOST,
                )
            claimed = await asyncio.wait_for(claiming, timeout=10)
        finally:
            await _settle(claiming)
    assert claimed is not None and claimed["id"] == follow["id"]


async def test_a_claim_counts_an_environment_run_started_while_it_waited(
    job_pool, job_store: Storage, monkeypatch
):
    """Taken after the group, the host row is still locked before the slots are counted."""
    monkeypatch.setenv("AGENT_SOURCE_CONTROL_ENCRYPTION_KEY", "environment-test-key")
    job, claim, sandbox = await _reserve_shared_chat(job_store)
    await _run_turn(job_store, job, claim, sandbox)
    follow = await append_follow_up(
        job_pool, parent_job_id=job["id"], user_id=job["user_id"], prompt="and update the docs"
    )
    assert follow is not None and follow.get("error") is None
    environment = await _save_environment(job_store)
    run = await job_store.environments.create_environment_run(
        "alice",
        repo="org/repo",
        base_sha="a" * 40,
        selection={"environment_id": environment["id"], "environment_id_provided": True},
        key="test",
    )
    async with job_pool.acquire() as conn:
        await conn.execute("UPDATE agent_runner_hosts SET slots_total = 1 WHERE host = $1", _HOST)
    claiming = None
    async with job_pool.acquire() as environment_claim:
        try:
            async with environment_claim.transaction():
                # ``claim_environment_run`` up to its commit: the host row, then the run.
                await environment_claim.execute(
                    "SELECT host FROM agent_runner_hosts WHERE host = $1 FOR UPDATE", _HOST
                )
                await environment_claim.execute(
                    "UPDATE agent_environment_runs SET state = 'running', host = $2, "
                    "lease_generation = lease_generation + 1, "
                    "lease_expires_at = NOW() + INTERVAL '120 seconds', started_at = NOW() "
                    "WHERE id = $1",
                    run["id"],
                    _HOST,
                )
                claiming = asyncio.create_task(
                    _claim(
                        job_store,
                        worker_id="next-turn",
                        lease_ttl_seconds=60,
                        host=_HOST,
                        host_credential_hash=_HOST_CREDENTIAL,
                    )
                )
                await _blocked_by(
                    job_pool, await environment_claim.fetchval("SELECT pg_backend_pid()")
                )
            # The run holds the host's only slot.
            assert await asyncio.wait_for(claiming, timeout=10) is None
        finally:
            await _settle(claiming)
    async with job_pool.acquire() as conn:
        await conn.execute(
            "UPDATE agent_environment_runs SET cleanup_complete = TRUE WHERE id = $1", run["id"]
        )
    claimed = await _claim(
        job_store,
        worker_id="next-turn",
        lease_ttl_seconds=60,
        host=_HOST,
        host_credential_hash=_HOST_CREDENTIAL,
    )
    assert claimed is not None and claimed["id"] == follow["id"]


async def test_a_removal_counts_a_hosts_groups_under_their_locks(job_pool, job_store: Storage):
    """A workspace start fenced while a removal decides cannot strand its group."""
    _job, group = await _covered(job_pool, job_store)
    removing = None
    async with job_pool.acquire() as request:
        try:
            async with request.transaction():
                # The request's fence, held until it is forwarded to the host.
                fenced = await fence_sandbox_start(
                    request, group["sandbox_id"], host="runner-a", generation=1
                )
                assert fenced is not None and fenced[0] == "stopped"
                removing = asyncio.create_task(job_store.host_pool.remove_host(host="runner-a"))
                await _blocked_by(job_pool, await request.fetchval("SELECT pg_backend_pid()"))
            removed = await asyncio.wait_for(removing, timeout=10)
        finally:
            await _settle(removing)
    # The fence came first, so the group no longer moves: the administrator is
    # asked, and the host is not revoked under it.
    assert removed == "cannot_move"
    assert (await _restore_state(job_pool, group["sandbox_id"]))["state"] == "stopped"
    kept = await job_store.host_pool.get_host(host="runner-a")
    assert kept is not None and kept["status"] == "online"


@pytest.mark.parametrize("sibling", ["claim", "finish"])
async def test_the_attempt_reaper_gives_a_slot_back_after_writing_the_group(
    job_pool, job_store: Storage, sibling: str
):
    """The reaper takes a group before its host, as a claim and a finish do."""
    _job, claim, sandbox = await _reserve_shared_chat(job_store)
    await _expire_attempt(job_pool, job_store, claim["attempt_id"])
    reap = None
    async with job_pool.acquire() as member:
        try:
            async with member.transaction():
                if sibling == "claim":
                    await member.execute(
                        "SELECT id FROM agent_sandboxes WHERE id = $1 FOR SHARE",
                        sandbox["sandbox_id"],
                    )
                else:
                    await member.execute(
                        "UPDATE agent_sandboxes SET last_activity_at = NOW() WHERE id = $1",
                        sandbox["sandbox_id"],
                    )
                member_pid = await member.fetchval("SELECT pg_backend_pid()")
                reap = asyncio.create_task(job_store.attempt_commands.reap_expired())
                await _blocked_by(job_pool, member_pid)
                # The sibling's slot next, which the waiting reaper must not hold.
                await member.execute(
                    "SELECT host FROM agent_runner_hosts WHERE host = $1 FOR UPDATE NOWAIT",
                    _HOST,
                )
            actions = await asyncio.wait_for(reap, timeout=10)
        finally:
            await _settle(reap)
    assert [(action["attempt_id"], action["action"]) for action in actions] == [
        (claim["attempt_id"], "failed")
    ]


async def _turn_on_a_group(job_pool, job_store: Storage, group: str) -> tuple[dict, str, str]:
    """A claimed turn that has not started its agent, the group it holds and that group's host.

    ``group`` is ``running``, or ``restoring`` before or after the host ``reserved`` it.
    """
    if group == "running":
        _job, claim, sandbox = await _reserve_shared_chat(job_store)
        return claim, sandbox["sandbox_id"], _HOST
    job, stopped = await _covered(job_pool, job_store)
    assert await append_follow_up(
        job_pool, parent_job_id=job["id"], user_id=job["user_id"], prompt="and update the docs"
    )
    await _enrol_host(job_store, "runner-c", _RESTORE_HOST)
    assert await job_store.host_pool.remove_host(host="runner-a") == "ok"
    claim = await _claim_on_host(job_store, "runner-c", _RESTORE_HOST)
    assert claim is not None
    if group == "restoring, reserved":
        await _reserve_restore(job_store, claim, claim, "runner-c")
    assert (await _restore_state(job_pool))["restore_attempt_id"] == claim["attempt_id"]
    return claim, stopped["sandbox_id"], "runner-c"


#: Each function that gives a host's slot back, and the call that reaches it.
_SLOT_GIVERS = {
    "_sql/turn_ledger.py:_hand_back": "release_claim",
    "_sql/turn_ledger.py:end_turns": "transition",
    "_sql/turn_ledger.py:_expire": "reap_expired",
}


def _users(node: ast.AST, name: str, inside: str = "") -> Iterator[str]:
    """The functions of ``node`` that mention the function ``name``, called there or not."""
    for child in ast.iter_child_nodes(node):
        if isinstance(child, ast.alias):
            assert child.name != name or child.asname is None, "an alias hides who uses it"
        is_function = isinstance(child, ast.FunctionDef | ast.AsyncFunctionDef)
        within = child.name if is_function else inside
        if name in {getattr(child, "id", None), getattr(child, "attr", None)}:
            yield within
        yield from _users(child, name, within)


async def test_every_function_that_gives_a_slot_back_is_run_below():
    """A new one is not in the documented order just because these are."""
    package = Path(storage.__file__).parent
    trees = {
        module.relative_to(package).as_posix(): ast.parse(module.read_text(encoding="utf-8"))
        for module in package.rglob("*.py")
    }

    def found(name: str) -> set[str]:
        return {f"{module}:{user}" for module, tree in trees.items() for user in _users(tree, name)}

    assert found("release_host_slot") == {"_sql/turn_ledger.py:_attempt_ended"}
    assert found("_attempt_ended") == set(_SLOT_GIVERS)


@pytest.mark.parametrize("group", ["running", "restoring", "restoring, reserved"])
@pytest.mark.parametrize("ended_by", _SLOT_GIVERS.values())
async def test_a_turns_end_gives_its_slot_back_after_writing_the_group(
    job_pool, job_store: Storage, ended_by: str, group: str
):
    """Whoever ends an attempt holds no host row while it waits for the turn's group."""
    claim, sandbox_id, host = await _turn_on_a_group(job_pool, job_store, group)
    fence = {
        "job_id": claim["id"],
        "attempt_id": claim["attempt_id"],
        "lease_generation": claim["lease_generation"],
    }
    if ended_by == "reap_expired":
        await _expire_attempt(job_pool, job_store, claim["attempt_id"])

    def end() -> Awaitable[object]:
        commands = job_store.attempt_commands
        if ended_by == "release_claim":
            return commands.release_claim(**fence, reason="sandbox_restore_failed")
        if ended_by == "transition":
            return commands.transition(**fence, from_states=("running",), to_state="failed")
        return commands.reap_expired()

    ending = None
    async with job_pool.acquire() as rival:
        try:
            async with rival.transaction():
                # Another writer of the group and then its host, in the documented order.
                await rival.execute(
                    "SELECT id FROM agent_sandboxes WHERE id = $1 FOR UPDATE", sandbox_id
                )
                ending = asyncio.create_task(end())
                await _blocked_by(job_pool, await rival.fetchval("SELECT pg_backend_pid()"))
                await _close_a_cycle(
                    rival, "SELECT host FROM agent_runner_hosts WHERE host = $1 FOR UPDATE", host
                )
            assert await asyncio.wait_for(ending, timeout=10)
        finally:
            await _settle(ending)
    ended = await job_store.host_pool.get_host(host=host)
    assert ended is not None and ended["slots_used"] == 0


async def test_an_attempt_the_reaper_cannot_close_does_not_undo_the_others(
    job_pool, job_store: Storage, monkeypatch
):
    """Each expired attempt is reaped in a transaction of its own."""
    for n in range(3):
        await _create_job(job_store, task_prompt=f"task {n}")
    claims = []
    for n in range(3):
        claim = await _claim(job_store, worker_id=f"w{n}", lease_ttl_seconds=60)
        assert claim is not None
        claims.append(claim)
        await _expire_attempt(job_pool, job_store, claim["attempt_id"])
    stuck = claims[1]["attempt_id"]
    original = turn_ledger.insert_events

    async def deadlock_on_one(conn, **fields):
        if fields["attempt_id"] == stuck:
            raise asyncpg.exceptions.DeadlockDetectedError("deadlock detected")
        return await original(conn, **fields)

    monkeypatch.setattr(turn_ledger, "insert_events", deadlock_on_one)
    actions = await job_store.attempt_commands.reap_expired()
    assert [action["attempt_id"] for action in actions] == [
        claims[0]["attempt_id"],
        claims[2]["attempt_id"],
    ]
    async with job_pool.acquire() as conn:
        statuses = await conn.fetch(
            "SELECT id, status FROM agent_attempts WHERE id = ANY($1::bigint[]) ORDER BY id",
            [claim["attempt_id"] for claim in claims],
        )
    assert [row["status"] for row in statuses] == ["superseded", "running", "superseded"]

    monkeypatch.undo()
    assert [action["attempt_id"] for action in await job_store.attempt_commands.reap_expired()] == [
        stuck
    ]


async def test_the_attempt_reaper_ends_a_turn_by_the_membership_it_wrote(
    job_pool, job_store: Storage
):
    """A release between the reaper's read and its write leaves the context intact."""
    job, claim, _sandbox = await _reserve_shared_chat(job_store)
    queued = await append_follow_up(
        job_pool, parent_job_id=job["id"], user_id=job["user_id"], prompt="and update the docs"
    )
    assert queued is not None and queued.get("error") is None
    await _expire_attempt(job_pool, job_store, claim["attempt_id"])
    reap = None
    async with job_pool.acquire() as releaser:
        try:
            async with releaser.transaction():
                # The membership, as a release takes it: the reaper reads it
                # and then waits to write it.
                await releaser.execute(
                    "SELECT thread_id FROM agent_thread_sandbox_memberships "
                    "WHERE thread_id = $1 FOR UPDATE",
                    job["thread_id"],
                )
                reap = asyncio.create_task(job_store.attempt_commands.reap_expired(max_attempts=3))
                await _blocked_by(job_pool, await releaser.fetchval("SELECT pg_backend_pid()"))
                # What releasing the activation before admission leaves.
                await releaser.execute(
                    "UPDATE agent_thread_sandbox_memberships "
                    "SET active_attempt_id = NULL, resident_state = 'stopped' "
                    "WHERE thread_id = $1",
                    job["thread_id"],
                )
            actions = await asyncio.wait_for(reap, timeout=10)
        finally:
            await _settle(reap)
    # An ordinary expiry: the turn waits in the queue for its next attempt.
    assert actions == [{"job_id": job["id"], "attempt_id": claim["attempt_id"], "action": "queued"}]
    member = await job_store.sandbox.thread_sandbox(thread_id=job["thread_id"])
    assert member is not None and member["context_status"] == "new"
    still_queued = await job_store.conversation_queries.get_job(queued["id"])
    assert still_queued is not None and still_queued["state"] == "queued"
    async with job_pool.acquire() as conn:
        assert (
            await conn.fetchval(
                "SELECT context_status FROM agent_attempts WHERE id = $1", claim["attempt_id"]
            )
            != "lost"
        )


async def test_releasing_an_activation_waits_for_the_reaper_holding_its_attempt(
    job_pool, job_store: Storage, monkeypatch
):
    """The reaper and a release cannot both decide what an activation left."""
    job, claim, sandbox = await _reserve_shared_chat(job_store)
    queued = await append_follow_up(
        job_pool, parent_job_id=job["id"], user_id=job["user_id"], prompt="and update the docs"
    )
    assert queued is not None and queued.get("error") is None
    await _expire_attempt(job_pool, job_store, claim["attempt_id"])
    original = turn_ledger.insert_events
    reaper_pid: list[int] = []
    resume = asyncio.Event()

    async def pause_after_the_read(conn, **fields):
        # The reaper's control event: after it read the membership, before it
        # writes the membership.
        if fields["attempt_id"] == claim["attempt_id"]:
            reaper_pid.append(await conn.fetchval("SELECT pg_backend_pid()"))
            await resume.wait()
        return await original(conn, **fields)

    monkeypatch.setattr(turn_ledger, "insert_events", pause_after_the_read)
    reap = asyncio.create_task(job_store.attempt_commands.reap_expired(max_attempts=3))
    abandon = None
    try:
        async with asyncio.timeout(10):
            while not reaper_pid:
                await asyncio.sleep(0.01)
        abandon = asyncio.create_task(
            job_store.sandbox.abandon_thread_sandbox(
                thread_id=job["thread_id"],
                attempt_id=claim["attempt_id"],
                lease_generation=claim["lease_generation"],
                sandbox_generation=sandbox["generation"],
                activation_generation=sandbox["activation_generation"],
                lost=False,
                detail="checkout failed",
                idle_timeout_seconds=1800,
            )
        )
        await _blocked_by(job_pool, reaper_pid[0])
        resume.set()
        actions = await asyncio.wait_for(reap, timeout=10)
        abandoned = await asyncio.wait_for(abandon, timeout=10)
    finally:
        resume.set()
        await _settle(abandon)
        await _settle(reap)
    assert abandoned is None
    assert [(action["attempt_id"], action["action"]) for action in actions] == [
        (claim["attempt_id"], "failed")
    ]
    member = await job_store.sandbox.thread_sandbox(thread_id=job["thread_id"])
    assert member is not None and member["context_status"] == "lost"
    failed = await job_store.conversation_queries.get_job(queued["id"])
    assert failed is not None and failed["state"] == "failed"


async def test_deleting_snapshots_does_not_deadlock_with_a_build_receipt(
    job_pool, job_store: Storage, monkeypatch
):
    """A build's receipt and a deletion of its snapshots both take the owner's snapshot lock first."""
    older, binding, _older_run = await _ready_snapshot(job_store, job_pool, monkeypatch)
    snapshots = job_store.environment_snapshots
    newer = await snapshots.queue_prebuild(
        user_id="alice", binding_id=binding, repo="org/repo", base_sha="f" * 40, requested=True
    )
    build = await _claim_environment_run(job_store)
    assert build is not None and build["snapshot_id"] == newer
    assert await snapshots.capture_target(build, "environment-host")
    environment_id = (await job_store.environments.list_environments("alice"))[0]["id"]
    async with job_pool.acquire() as conn:
        # Statistics that say the table is small, as production's are before it
        # grows: the deletion then scans the rows in their order, older first.
        await conn.execute("ANALYZE agent_environment_snapshots")
    receipt = deletion = None
    async with job_pool.acquire() as rival:
        try:
            async with rival.transaction():
                # Hold the build's run, so the receipt stops after taking the
                # rows it locks before the run.
                await rival.execute(
                    "SELECT id FROM agent_environment_runs WHERE id = $1 FOR KEY SHARE",
                    build["id"],
                )
                receipt = asyncio.create_task(
                    snapshots.record_capture(
                        run_id=build["id"],
                        host="environment-host",
                        generation=build["lease_generation"],
                        receipt=_receipt(newer, source_sha="f" * 40),
                    )
                )
                receipt_pid = await _waiting_on(
                    job_pool, await rival.fetchval("SELECT pg_backend_pid()")
                )
                deletion = asyncio.create_task(snapshots.discard("alice", environment_id))
                await _blocked_by(job_pool, receipt_pid)
            # The run is free: the receipt goes on to the older build.
            outcomes = await asyncio.wait_for(
                asyncio.gather(receipt, deletion, return_exceptions=True), timeout=20
            )
        finally:
            await _settle(receipt)
            await _settle(deletion)
    assert outcomes == [True, 2]
    async with job_pool.acquire() as conn:
        states = dict(
            await conn.fetch(
                "SELECT id, state FROM agent_environment_snapshots WHERE id = ANY($1::text[])",
                [older, newer],
            )
        )
    assert states == {older: "deleting", newer: "deleting"}


_LOCK_MEMBER = (
    "SELECT thread_id FROM agent_thread_sandbox_memberships WHERE thread_id = $1 FOR UPDATE"
)


@pytest.mark.parametrize("target_sorts_first", [True, False], ids=["target-first", "source-first"])
@pytest.mark.parametrize("writer", ["establish", "finalize", "fail", "reap", "delete"])
async def test_a_write_to_both_fork_members_takes_them_in_a_heartbeats_order(
    job_pool, job_store: Storage, monkeypatch, writer: str, target_sorts_first: bool
):
    """A write to both members of a Fork takes them in thread order, as a heartbeat does."""
    operation, job = await _forked(job_store, monkeypatch, target_sorts_first=target_sorts_first)
    if writer in {"finalize", "delete"}:
        await _materialized(job_store, operation)
    if writer == "delete":
        assert await job_store.session_fork.finalize_session_fork(operation_id=operation["id"])
    if writer == "fail":
        # Refused before its residencies were minted, with no coordinator at work.
        async with job_pool.acquire() as conn:
            await conn.execute(
                "UPDATE agent_session_forks SET coordinator_token = NULL, "
                "coordinator_lease_expires_at = NULL, source_residency_generation = NULL "
                "WHERE id = $1",
                operation["id"],
            )
    if writer == "reap":
        # Its coordinator stopped before the host's receipt was recorded.
        async with job_pool.acquire() as conn:
            await conn.execute(
                "UPDATE agent_session_forks "
                "SET coordinator_lease_expires_at = NOW() - INTERVAL '1 second' WHERE id = $1",
                operation["id"],
            )
    members = (job["thread_id"], operation["target_thread_id"])
    writes = {
        "establish": lambda: job_store.session_fork.establish_session_fork_residencies(
            operation_id=operation["id"], coordinator_token="coordinator", ttl_seconds=120
        ),
        "finalize": lambda: job_store.session_fork.finalize_session_fork(
            operation_id=operation["id"]
        ),
        "fail": lambda: job_store.session_fork.fail_unstarted_session_fork(
            operation_id=operation["id"], error="the host is busy"
        ),
        "reap": lambda: job_store.session_fork.reap_stalled_session_forks(stall_seconds=0),
        "delete": lambda: job_store.conversation_commands.delete_sessions(
            thread_ids=list(members), user_id=job["user_id"]
        ),
    }
    first, second = sorted(members)
    write = None
    async with job_pool.acquire() as beat:
        try:
            async with beat.transaction():
                await beat.execute(_LOCK_MEMBER, first)
                write = asyncio.create_task(writes[writer]())
                await _blocked_by(job_pool, await beat.fetchval("SELECT pg_backend_pid()"))
                await _close_a_cycle(beat, _LOCK_MEMBER, second)
            written = await asyncio.wait_for(write, timeout=10)
        finally:
            await _settle(write)
    assert written
    if writer == "delete":
        assert sorted(written["thread_ids"]) == sorted(members)
        assert len(written["released_residencies"]) == 2


_LOCK_CONVERSATION = "SELECT id FROM agent_threads WHERE id = $1 FOR UPDATE"


@pytest.mark.parametrize("target_sorts_first", [True, False], ids=["target-first", "source-first"])
async def test_fork_finalization_takes_both_conversations_in_id_order(
    job_pool, job_store: Storage, monkeypatch, target_sorts_first: bool
):
    """Finalizing a Fork takes its two conversations in id order, as an archive does."""
    operation, job = await _forked(job_store, monkeypatch, target_sorts_first=target_sorts_first)
    await _materialized(job_store, operation)
    first, second = sorted((job["thread_id"], operation["target_thread_id"]))
    finalize = None
    async with job_pool.acquire() as owner:
        try:
            async with owner.transaction():
                await owner.execute(_LOCK_CONVERSATION, first)
                finalize = asyncio.create_task(
                    job_store.session_fork.finalize_session_fork(operation_id=operation["id"])
                )
                await _blocked_by(job_pool, await owner.fetchval("SELECT pg_backend_pid()"))
                await _close_a_cycle(owner, _LOCK_CONVERSATION, second)
            anchor = await asyncio.wait_for(finalize, timeout=10)
        finally:
            await _settle(finalize)
    assert anchor is not None and anchor["thread_id"] == operation["target_thread_id"]


_LOCK_GROUP = "SELECT id FROM agent_sandboxes WHERE id = $1 FOR UPDATE"


@pytest.mark.parametrize("own_sorts_first", [True, False], ids=["own-first", "source-first"])
@pytest.mark.parametrize("rival_holds", ["member", "group"])
async def test_recording_a_forks_own_sandbox_takes_its_rows_in_order(
    job_pool, job_store: Storage, monkeypatch, rival_holds: str, own_sorts_first: bool
):
    """The members come before either group, and the groups in id order, as a removal takes them."""
    _hosts_can_copy_workspaces(monkeypatch)
    job, claim, sandbox = await _reserve_shared_chat(job_store)
    await _run_turn(job_store, job, claim, sandbox)
    own = "asbx_" + ("0" if own_sorts_first else "z") * 16
    monkeypatch.setattr(session_fork_module, "new_sandbox_id", lambda: own)
    operation = await _fork_of(
        job_store, monkeypatch, job, target="athr_fork", idempotency_key="own", own_workspace=True
    )
    first, second = sorted((own, sandbox["sandbox_id"]))
    record = None
    async with job_pool.acquire() as rival:
        try:
            async with rival.transaction():
                if rival_holds == "member":
                    await rival.execute(_LOCK_MEMBER, job["thread_id"])
                else:
                    await rival.execute(_LOCK_GROUP, first)
                record = asyncio.create_task(_materialized(job_store, operation, files="now"))
                await _blocked_by(job_pool, await rival.fetchval("SELECT pg_backend_pid()"))
                await _close_a_cycle(rival, _LOCK_GROUP, second)
                await rival.execute(_LOCK_GROUP, first)
            await asyncio.wait_for(record, timeout=10)
        finally:
            await _settle(record)
    groups = [await _restore_state(job_pool, group) for group in (first, second)]
    assert [group["state"] for group in groups] == ["running", "running"]


async def test_a_fork_is_not_recorded_with_a_sandbox_its_child_lost(
    job_pool, job_store: Storage, monkeypatch
):
    """The child's member says what sandbox it has, and may change before the record locks it."""
    _hosts_can_copy_workspaces(monkeypatch)
    job, claim, sandbox = await _reserve_shared_chat(job_store)
    await _run_turn(job_store, job, claim, sandbox)
    operation = await _fork_of(
        job_store, monkeypatch, job, target="athr_fork", idempotency_key="own", own_workspace=True
    )
    record = None
    async with job_pool.acquire() as rival:
        try:
            async with rival.transaction():
                await rival.execute(
                    "DELETE FROM agent_thread_sandbox_memberships WHERE thread_id = $1",
                    operation["target_thread_id"],
                )
                record = asyncio.create_task(_record_receipt(job_store, operation, files="now"))
                await _blocked_by(job_pool, await rival.fetchval("SELECT pg_backend_pid()"))
            assert await asyncio.wait_for(record, timeout=10) is None
        finally:
            await _settle(record)
        assert await rival.fetchval("SELECT state FROM agent_session_forks") == "preparing"
        states = await rival.fetch("SELECT id, state FROM agent_sandboxes")
    assert {row["state"] for row in states if row["id"] != sandbox["sandbox_id"]} == {
        "provisioning"
    }


async def _two_stalled_forks(
    job_store: Storage, monkeypatch, *, targets: list[str], own_sandbox: str | None
) -> list[dict]:
    """Forks of a chat and of its Fork, with these ``targets``, in the order the reaper meets them.

    The two chats share a sandbox, unless the second has ``own_sandbox``.
    """
    _hosts_can_copy_workspaces(monkeypatch)
    job, claim, sandbox = await _reserve_shared_chat(job_store)
    await _run_turn(job_store, job, claim, sandbox)
    monkeypatch.setattr(session_fork_module, "new_sandbox_id", lambda: own_sandbox)
    operation = await _fork_of(
        job_store,
        monkeypatch,
        job,
        target="athr_" + "f" * 16,
        idempotency_key="first",
        own_workspace=own_sandbox is not None,
    )
    await _materialized(job_store, operation, files="now" if own_sandbox else None)
    # A finalized Fork is a chat of its own, which can be forked in turn.
    child = await job_store.session_fork.finalize_session_fork(operation_id=operation["id"])
    assert child is not None
    fork_ids, target_ids = iter(["asfork_" + "1" * 32, "asfork_" + "2" * 32]), iter(targets)
    monkeypatch.setattr(session_fork_module, "new_session_fork_id", lambda: next(fork_ids))
    monkeypatch.setattr(session_fork_module, "new_thread_id", lambda: next(target_ids))
    stalled = []
    for source in (job, child):
        fork = await job_store.session_fork.prepare_session_fork(
            source_job_id=source["id"], user_id=job["user_id"], idempotency_key=source["id"]
        )
        assert fork is not None
        stalled.append(fork)
    return stalled


@pytest.mark.parametrize("in_fork_order", [False, True], ids=["reversed", "in-order"])
@pytest.mark.parametrize("rows", ["target_thread_id", "sandbox_id"])
async def test_the_fork_reaper_takes_the_rows_of_several_forks_in_id_order(
    job_pool, job_store: Storage, monkeypatch, rows: str, in_fork_order: bool
):
    """A reaper pass that fails several Forks takes their targets, then their groups, so."""
    targets = ["athr_" + "1" * 16, "athr_" + "2" * 16]
    own_sandbox = None
    if rows == "sandbox_id":
        # The chat's own is ``asbx_shared_test``.
        own_sandbox = "asbx_" + ("z" if in_fork_order else "0") * 16
    elif not in_fork_order:
        targets.reverse()
    stalled = await _two_stalled_forks(
        job_store, monkeypatch, targets=targets, own_sandbox=own_sandbox
    )
    lock = _LOCK_CONVERSATION if own_sandbox is None else _LOCK_GROUP
    first, second = sorted(fork[rows] for fork in stalled)
    reap = None
    async with job_pool.acquire() as owner:
        try:
            async with owner.transaction():
                await owner.execute(lock, first)
                reap = asyncio.create_task(
                    job_store.session_fork.reap_stalled_session_forks(stall_seconds=0)
                )
                await _blocked_by(job_pool, await owner.fetchval("SELECT pg_backend_pid()"))
                await _close_a_cycle(owner, lock, second)
            reaped = await asyncio.wait_for(reap, timeout=10)
        finally:
            await _settle(reap)
    assert [(action["id"], action["recovery_action"]) for action in reaped] == [
        (fork["id"], "cleanup") for fork in stalled
    ]


# A write to a turn writes its conversation's activity time too, so every writer of a turn takes the
# conversation first. The rival here is an owner's write, which then asks for the turn.

_HOLD_CONVERSATION = "SELECT id FROM agent_threads WHERE id = $1 FOR NO KEY UPDATE"


async def test_a_claim_waits_out_a_brief_writer_of_its_turns_conversation(
    job_pool, job_store: Storage, monkeypatch
):
    """A writer that holds the conversation for a moment delays the claim, not the turn."""
    # Far past the hold, so a loaded machine cannot stretch the hold past the
    # claim's patience; the bound and the budget themselves are the next tests'.
    monkeypatch.setattr(attempt_claims, "CLAIM_CONVERSATION_WAIT_MS", 10_000)
    monkeypatch.setattr(attempt_claims, "CLAIM_CONVERSATION_BUDGET_SHARE", 10)
    job = await _create_job(job_store)
    claim = None
    async with job_pool.acquire() as writer:
        try:
            async with writer.transaction():
                await writer.execute(_HOLD_CONVERSATION, job["thread_id"])
                claim = asyncio.create_task(_claim(job_store, worker_id="w1", lease_ttl_seconds=60))
                await _blocked_by(job_pool, await writer.fetchval("SELECT pg_backend_pid()"))
                await asyncio.sleep(0.05)
            claimed = await asyncio.wait_for(claim, timeout=10)
        finally:
            await _settle(claim)
    assert claimed is not None and claimed["id"] == job["id"]


async def test_an_owner_who_asks_for_the_claimed_turn_gets_it_as_the_claim_gives_up(
    job_pool, job_store: Storage
):
    """The claim holds the turn and waits for the conversation; the owner, the other way round."""
    job = await _create_job(job_store)
    claim = None
    async with job_pool.acquire() as owner:
        try:
            async with owner.transaction():
                await owner.execute(_LOCK_CONVERSATION, job["thread_id"])
                started = time.monotonic()
                claim = asyncio.create_task(_claim(job_store, worker_id="w1", lease_ttl_seconds=60))
                await _blocked_by(job_pool, await owner.fetchval("SELECT pg_backend_pid()"))
                # The owner's next lock: the turn the waiting claim holds.
                cancelled = await asyncio.wait_for(
                    owner.execute(
                        "UPDATE agent_jobs SET state = 'cancelled', updated_at = NOW() "
                        "WHERE id = $1 AND state = 'queued'",
                        job["id"],
                    ),
                    timeout=10,
                )
            claimed = await asyncio.wait_for(claim, timeout=10)
            waited = time.monotonic() - started
        finally:
            await _settle(claim)
    assert claimed is None and cancelled == "UPDATE 1"
    assert waited < 1.0
    assert (await job_store.conversation_queries.get_job(job["id"]))["state"] == "cancelled"


async def test_a_claim_gives_its_turn_up_once_the_conversation_stays_busy_for_the_bound(
    job_pool, job_store: Storage, monkeypatch
):
    """A conversation held longer than the bound costs the claim the bound, then the turn."""
    # The bound alone ends this wait, not what is left of the budget.
    monkeypatch.setattr(attempt_claims, "CLAIM_CONVERSATION_BUDGET_SHARE", 10)
    job = await _create_job(job_store)
    bound = attempt_claims.CLAIM_CONVERSATION_WAIT_MS / 1000
    async with job_pool.acquire() as owner, owner.transaction():
        await owner.execute(_HOLD_CONVERSATION, job["thread_id"])
        started = time.monotonic()
        busy = await asyncio.wait_for(
            _claim(job_store, worker_id="w1", lease_ttl_seconds=60), timeout=10
        )
        waited = time.monotonic() - started
        # Its next lock, which the claim must not have kept.
        await owner.execute("SELECT id FROM agent_jobs WHERE id = $1 FOR UPDATE NOWAIT", job["id"])
    assert busy is None
    assert bound <= waited < bound + 0.8
    claim = await _claim(job_store, worker_id="w1", lease_ttl_seconds=60)
    assert claim is not None and claim["id"] == job["id"]


async def test_the_claims_wait_leaves_the_transactions_lock_timeout_as_it_was(
    job_pool, job_store: Storage
):
    """The bound is the conversation's alone: the claim's later waits keep their own."""
    job = await _create_job(job_store)
    take = attempt_claims._take_conversation
    async with job_pool.acquire() as holder, holder.transaction():
        await holder.execute(_HOLD_CONVERSATION, job["thread_id"])
        async with job_pool.acquire() as conn, conn.transaction():
            await conn.execute("SET LOCAL lock_timeout = '7s'")
            assert not await take(conn, job["thread_id"], selected_at=time.monotonic())
            assert await conn.fetchval("SHOW lock_timeout") == "7s"
    async with job_pool.acquire() as conn, conn.transaction():
        await conn.execute("SET LOCAL lock_timeout = '7s'")
        assert await take(conn, job["thread_id"], selected_at=time.monotonic())
        assert await conn.fetchval("SHOW lock_timeout") == "7s"


async def test_a_claim_stops_waiting_for_the_conversation_once_its_budget_is_spent(
    job_pool, job_store: Storage, monkeypatch
):
    """Once its budget is spent, a claim asks for the conversation without waiting."""
    monkeypatch.setattr(attempt_claims, "CLAIM_CONVERSATION_WAIT_MS", 60_000)
    monkeypatch.setattr(attempt_claims, "CLAIM_CONVERSATION_BUDGET_SHARE", 0.3)
    job, claim, sandbox = await _reserve_shared_chat(job_store)
    await _run_turn(job_store, job, claim, sandbox)
    follow = await append_follow_up(
        job_pool, parent_job_id=job["id"], user_id=job["user_id"], prompt="and update the docs"
    )
    assert follow is not None and follow.get("error") is None

    def claim_next():
        return _claim(
            job_store,
            worker_id="next-turn",
            lease_ttl_seconds=60,
            host=_HOST,
            host_credential_hash=_HOST_CREDENTIAL,
        )

    async with job_pool.acquire() as owner, owner.transaction():
        await owner.execute(_HOLD_CONVERSATION, job["thread_id"])
        busy = await asyncio.wait_for(claim_next(), timeout=10)
    assert busy is None
    claimed = await claim_next()
    assert claimed is not None and claimed["id"] == follow["id"]


async def test_a_claim_passes_over_a_turn_whose_conversation_stays_busy(
    job_pool, job_store: Storage
):
    """A conversation held for long costs its own turn a claim, not the rest of the queue."""
    job, claim, sandbox = await _reserve_shared_chat(job_store)
    await _run_turn(job_store, job, claim, sandbox)
    newer = await append_follow_up(
        job_pool, parent_job_id=job["id"], user_id=job["user_id"], prompt="and update the docs"
    )
    assert newer is not None and newer.get("error") is None
    older = await _create_job(job_store)
    async with job_pool.acquire() as conn:
        await conn.execute(
            "UPDATE agent_jobs SET created_at = created_at - interval '1 hour' WHERE id = $1",
            older["id"],
        )

    def claim_next(worker_id: str):
        return _claim(
            job_store,
            worker_id=worker_id,
            lease_ttl_seconds=60,
            host=_HOST,
            host_credential_hash=_HOST_CREDENTIAL,
        )

    claiming = None
    async with job_pool.acquire() as holder, job_pool.acquire() as group_writer:
        try:
            async with holder.transaction():
                await holder.execute(_HOLD_CONVERSATION, older["thread_id"])
                async with group_writer.transaction():
                    await group_writer.execute(
                        "SELECT id FROM agent_sandboxes WHERE id = $1 FOR UPDATE",
                        sandbox["sandbox_id"],
                    )
                    claiming = asyncio.create_task(claim_next("next-turn"))
                    await _blocked_by(
                        job_pool, await group_writer.fetchval("SELECT pg_backend_pid()")
                    )
                    # The turn passed over, which the claim has let go of.
                    await holder.execute(
                        "SELECT id FROM agent_jobs WHERE id = $1 FOR UPDATE NOWAIT", older["id"]
                    )
                claimed = await asyncio.wait_for(claiming, timeout=10)
        finally:
            await _settle(claiming)
    assert claimed is not None and claimed["id"] == newer["id"]
    assert (await job_store.conversation_queries.get_job(older["id"]))["state"] == "queued"
    later = await claim_next("later")
    assert later is not None and later["id"] == older["id"]


async def test_a_claims_budget_is_a_share_of_the_servers_deadlock_timeout(
    job_pool, job_store: Storage, monkeypatch
):
    """A server that looks for deadlocks sooner has its claims give a busy turn up sooner."""
    sooner = "SET LOCAL deadlock_timeout = '500ms'"
    monkeypatch.setattr(attempt_claims, "CLAIM_CONVERSATION_WAIT_MS", 60_000)
    lock_policy = attempt_claims.lock_runner_policy

    async def lock_runner_policy(conn) -> None:
        await conn.execute(sooner)
        await lock_policy(conn)

    monkeypatch.setattr(attempt_claims, "lock_runner_policy", lock_runner_policy)
    job = await _create_job(job_store)
    claim = None
    async with job_pool.acquire() as owner:
        try:
            async with owner.transaction():
                await owner.execute(sooner)
                await owner.execute(_LOCK_CONVERSATION, job["thread_id"])
                claim = asyncio.create_task(_claim(job_store, worker_id="w1", lease_ttl_seconds=60))
                await _blocked_by(job_pool, await owner.fetchval("SELECT pg_backend_pid()"))
                # The owner's next lock: the turn the waiting claim holds.
                cancelled = await asyncio.wait_for(
                    owner.execute(
                        "UPDATE agent_jobs SET state = 'cancelled', updated_at = NOW() "
                        "WHERE id = $1 AND state = 'queued'",
                        job["id"],
                    ),
                    timeout=10,
                )
            claimed = await asyncio.wait_for(claim, timeout=10)
        finally:
            await _settle(claim)
    assert claimed is None and cancelled == "UPDATE 1"


async def test_erasing_an_account_takes_its_conversations_before_their_turns(
    job_pool, job_store: Storage, monkeypatch
):
    """An erasure waits for a conversation its turns are written under, holding none of them."""
    monkeypatch.setenv(account_config.ENV_LOCAL_SESSION_SECRET, LOCAL_SECRET)
    owner = await _make_account(job_store, "erased@example.edu")
    job = await _create_job(job_store, user_id=owner)
    await _act(job_store, owner, "delete")
    await job_store.owner_work.end_owner_work(owner)
    async with job_pool.acquire() as conn:
        # As if the termination pass had acknowledged the deletion's cleanup.
        await conn.execute(
            "UPDATE agent_local_access_terminations SET completed_at = NOW() WHERE account_id = $1",
            owner,
        )
    erasing = None
    async with job_pool.acquire() as writer:
        try:
            async with writer.transaction():
                await writer.execute(_HOLD_CONVERSATION, job["thread_id"])
                erasing = asyncio.create_task(
                    job_store.local_accounts.erase_account(
                        account_id=owner,
                        actor_id="admin-token",
                        actor_account_id=None,
                        admin_ip="test",
                    )
                )
                await _blocked_by(job_pool, await writer.fetchval("SELECT pg_backend_pid()"))
                await _close_a_cycle(
                    writer, "SELECT id FROM agent_jobs WHERE id = $1 FOR UPDATE", job["id"]
                )
            erased = await asyncio.wait_for(erasing, timeout=10)
        finally:
            await _settle(erasing)
    assert erased.deleted.get("agent_jobs") == 1


async def test_recording_a_pull_request_takes_the_conversation_before_its_turn(
    job_pool, job_store: Storage
):
    """Naming a pull request on its turn waits for the conversation, holding nothing."""
    job, claim, _sandbox = await _reserve_shared_chat(job_store)
    url = "https://github.com/example-org/example-repo/pull/7"
    record = None
    async with job_pool.acquire() as owner:
        try:
            async with owner.transaction():
                await owner.execute(_HOLD_CONVERSATION, job["thread_id"])
                record = asyncio.create_task(
                    PostgresGitHubRelayRepository(job_pool).record_pull_request(
                        thread_id=job["thread_id"],
                        job_id=job["id"],
                        user_id=job["user_id"],
                        repo="example-org/example-repo",
                        number=7,
                        url=url,
                        head_ref="fix/one",
                        base_ref="dev",
                        draft=False,
                    )
                )
                await _blocked_by(job_pool, await owner.fetchval("SELECT pg_backend_pid()"))
                await _close_a_cycle(
                    owner, "SELECT id FROM agent_jobs WHERE id = $1 FOR UPDATE", job["id"]
                )
            await asyncio.wait_for(record, timeout=10)
        finally:
            await _settle(record)
    assert claim is not None
    assert (await job_store.conversation_queries.get_job(job["id"]))["published_pr_url"] == url


async def test_releasing_an_intact_activation_takes_its_conversation_after_its_attempt(
    job_pool, job_store: Storage
):
    """An activation released intact takes the conversation before its membership."""
    job, claim, sandbox = await _reserve_shared_chat(job_store)
    abandon = None
    async with job_pool.acquire() as owner:
        try:
            async with owner.transaction():
                await owner.execute(_HOLD_CONVERSATION, job["thread_id"])
                abandon = asyncio.create_task(
                    job_store.sandbox.abandon_thread_sandbox(
                        thread_id=job["thread_id"],
                        attempt_id=claim["attempt_id"],
                        lease_generation=claim["lease_generation"],
                        sandbox_generation=sandbox["generation"],
                        activation_generation=sandbox["activation_generation"],
                        lost=False,
                        detail="checkout failed",
                        idle_timeout_seconds=1800,
                    )
                )
                await _blocked_by(job_pool, await owner.fetchval("SELECT pg_backend_pid()"))
                # Its next locks, which the waiting release must not be holding.
                await owner.execute(
                    "SELECT thread_id FROM agent_thread_sandbox_memberships "
                    "WHERE thread_id = $1 FOR UPDATE NOWAIT",
                    job["thread_id"],
                )
                await owner.execute(
                    "SELECT id FROM agent_sandboxes WHERE id = $1 FOR UPDATE NOWAIT",
                    sandbox["sandbox_id"],
                )
            abandoned = await asyncio.wait_for(abandon, timeout=10)
        finally:
            await _settle(abandon)
    assert abandoned is not None


async def test_the_follow_up_sweep_leaves_a_busy_conversation_to_its_next_pass(
    job_pool, job_store: Storage
):
    """Failing the turns a lost context strands takes their conversation first, or skips it."""
    job, claim, sandbox = await _reserve_shared_chat(job_store)
    await _run_turn(job_store, job, claim, sandbox)
    queued = await append_follow_up(
        job_pool, parent_job_id=job["id"], user_id=job["user_id"], prompt="and update the docs"
    )
    assert queued is not None and queued.get("error") is None
    async with job_pool.acquire() as conn:
        await conn.execute(
            "UPDATE agent_thread_sandbox_memberships SET context_status = 'lost' "
            "WHERE thread_id = $1",
            job["thread_id"],
        )
    async with job_pool.acquire() as owner, owner.transaction():
        await owner.execute(_HOLD_CONVERSATION, job["thread_id"])
        await asyncio.wait_for(job_store.attempt_commands.sweep_queued_follow_ups(), timeout=10)
        await owner.execute(
            "SELECT id FROM agent_jobs WHERE id = $1 FOR UPDATE NOWAIT", queued["id"]
        )
    assert (await job_store.conversation_queries.get_job(queued["id"]))["state"] == "queued"
    await job_store.attempt_commands.sweep_queued_follow_ups()
    assert (await job_store.conversation_queries.get_job(queued["id"]))["state"] == "failed"


async def test_the_goal_sweep_leaves_a_busy_conversations_stale_round_to_its_next_pass(
    job_pool, job_store: Storage
):
    """Cancelling a round that no longer matches its goal takes its conversation first, or skips it."""
    job = await _create_job(job_store)
    async with job_pool.acquire() as conn:
        # An automatic round whose goal is gone: the claim would never hand it out.
        await conn.execute(
            "UPDATE agent_jobs SET turn_source = 'goal', goal_id = 'goal-gone', "
            "goal_revision = 1, goal_round = 1, goal_round_kind = 'work' WHERE id = $1",
            job["id"],
        )
    sweep = {"arm_after_seconds": 60.0, "stalled_after_seconds": 3600.0}
    async with job_pool.acquire() as owner, owner.transaction():
        await owner.execute(_HOLD_CONVERSATION, job["thread_id"])
        await asyncio.wait_for(job_store.goals.sweep_goal_scheduling(**sweep), timeout=10)
        await owner.execute("SELECT id FROM agent_jobs WHERE id = $1 FOR UPDATE NOWAIT", job["id"])
    assert (await job_store.conversation_queries.get_job(job["id"]))["state"] == "queued"
    await job_store.goals.sweep_goal_scheduling(**sweep)
    assert (await job_store.conversation_queries.get_job(job["id"]))["state"] == "cancelled"


async def test_fork_finalization_takes_its_target_before_the_turns_it_copies(
    job_pool, job_store: Storage, monkeypatch
):
    """The copied turns write the target's activity time, so the target is taken for that write."""
    operation, job = await _forked(job_store, monkeypatch, target_sorts_first=True)
    await _materialized(job_store, operation)
    target = operation["target_thread_id"]
    finalize = None
    async with job_pool.acquire() as owner:
        try:
            async with owner.transaction():
                await owner.execute(_HOLD_CONVERSATION, target)
                finalize = asyncio.create_task(
                    job_store.session_fork.finalize_session_fork(operation_id=operation["id"])
                )
                await _blocked_by(job_pool, await owner.fetchval("SELECT pg_backend_pid()"))
                await _close_a_cycle(owner, _LOCK_CONVERSATION, job["thread_id"])
            anchor = await asyncio.wait_for(finalize, timeout=10)
        finally:
            await _settle(finalize)
    assert anchor is not None and anchor["thread_id"] == target
    async with job_pool.acquire() as conn:
        activity = await conn.fetchrow(
            "SELECT t.last_activity_at AS stored, GREATEST(t.updated_at, max(j.updated_at)) AS due "
            "FROM agent_threads t JOIN agent_jobs j ON j.thread_id = t.id "
            "WHERE t.id = $1 GROUP BY t.id",
            target,
        )
    assert activity is not None and activity["stored"] == activity["due"]


async def _stored_around(pool, held: str, attempt_id: int, *reads) -> None:
    """Run two reads that store the same attempts, both under way before either can finish.

    ``held`` writes the row of ``attempt_id``, one between their first and their last, so each
    read has stored what comes before it in its own order and waits.
    """
    async with pool.acquire() as holder, pool.acquire() as observer:
        hold = holder.transaction()
        await hold.start()
        await holder.execute(held, attempt_id)
        tasks = [asyncio.create_task(read) for read in reads]
        try:
            async with asyncio.timeout(10):
                while await observer.fetchval(
                    "SELECT count(DISTINCT pid) FROM pg_locks JOIN pg_stat_activity "
                    "USING (pid) WHERE NOT granted AND datname = current_database()"
                ) < len(tasks):
                    await asyncio.sleep(0.01)
            await hold.rollback()
            await asyncio.wait_for(asyncio.gather(*tasks), timeout=10)
        finally:
            for task in tasks:
                await _settle(task)


async def _reported_turns(pool, store: Storage) -> tuple[list[str], list[int]]:
    """Three turns of one chat that each reported usage no read has reduced yet."""
    jobs = await _thread(pool, store, "athr_lock_order", turns=3)
    for number, job in enumerate(jobs):
        await _events(pool, job, [_claude(f"m{number}", 1000)])
    rows = await pool.fetch("SELECT id, job_id FROM agent_attempts ORDER BY id")
    attempts = {row["job_id"]: row["id"] for row in rows}
    return jobs, [attempts[job] for job in jobs]


async def test_the_context_view_and_the_insights_store_profiles_in_one_order(
    job_pool, job_store: Storage
):
    """The view reads a chat's turns from the oldest, the insights from the newest."""
    jobs, attempts = await _reported_turns(job_pool, job_store)
    queries = job_store.context_queries
    await _stored_around(
        job_pool,
        "INSERT INTO agent_attempt_context_profiles (attempt_id, event_seq, reducer_version, "
        "main_requests, subagent_requests, compactions, profile) "
        "VALUES ($1, 1, 1, 0, 0, 0, '{}'::jsonb)",
        attempts[1],
        queries.thread_context(job_id=jobs[0], user_id=_HISTORY_OWNER),
        queries.insights_page(
            user_id=_HISTORY_OWNER,
            since=_HISTORY_START - timedelta(days=1),
            until=_HISTORY_START + timedelta(days=1),
            sort="peak",
            cursor=None,
            limit=10,
            refresh_attempts=10,
            refresh_events=10_000,
            pending_cap=100,
        ),
    )


async def test_two_usage_reads_store_rollups_in_one_order(job_pool, job_store: Storage):
    """A chat's token stats go by turn and the Usage page by turn id, which is random."""
    jobs, attempts = await _reported_turns(job_pool, job_store)
    stale = [
        {"attempt_id": attempt, "job_id": job, "event_seq": 1, "resume": None}
        for job, attempt in zip(jobs, attempts, strict=True)
    ]

    async def read(targets: list[dict]) -> None:
        async with job_pool.acquire() as conn:
            rollups = await refresh_attempt_rollups(conn, targets)
            await store_attempt_rollups(conn, targets, rollups)

    await _stored_around(
        job_pool,
        "INSERT INTO agent_attempt_thread_stats (attempt_id, event_seq, reducer_version, rollup) "
        "VALUES ($1, 1, 1, '{}'::jsonb)",
        attempts[1],
        read([dict(target) for target in stale]),
        read([dict(target) for target in reversed(stale)]),
    )

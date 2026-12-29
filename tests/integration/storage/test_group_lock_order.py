"""Writes of several sandbox groups beside others that lock the same rows, on real Postgres.

One statement over several rows locks them in the order its plan reads them. The groups lie here in
the reverse of their ids, so a write that leaves the order to its plan takes the last one first.
"""

from __future__ import annotations

import asyncio
from typing import TYPE_CHECKING, Any

import pytest
from tests.integration.storage.test_compute_rotation_host_status import fall_silent
from tests.support import sandbox_restores
from tests.support.agent_jobs import reserve_shared_chat
from tests.support.compute_resources import resource
from tests.support.db import settle_task
from tests.support.local_accounts import LOCAL_SECRET, act, finish_termination, make_account
from tests.support.sandbox_deletions import request_delete, worker_fence
from tests.support.sandbox_restores import RESTORE_HOST, enrol_host, receipt, settled_stopped_group
from tests.support.session_forks import (
    fork_of,
    hosts_can_copy_workspaces,
    record_receipt,
    run_turn,
)

from cloud_agent.accounts import config
from cloud_agent.domain.sandbox_deletion import DELETION_RETRY_MAX_ATTEMPTS
from cloud_agent.storage.repositories import conversation_commands, session_fork

if TYPE_CHECKING:
    from collections.abc import Awaitable, Callable

    from cloud_agent.storage.assembly import Storage

pytestmark = [pytest.mark.dbtest, pytest.mark.asyncio]

_OWNER = "01" + "0" * 24
_GROUPS = ["asbx_1", "asbx_2", "asbx_3"]

_HOLD_GROUP = "SELECT 1 FROM agent_sandboxes WHERE id = $1 FOR UPDATE"
_HOLD_CONVERSATION = "SELECT 1 FROM agent_threads WHERE id = $1 FOR UPDATE"
#: What renaming a chat holds of its sandbox.
_HOLD_MARKER = (
    "SELECT 1 FROM agent_admin_sandbox_changes WHERE kind = 'sandbox' AND entity_id = $1 FOR UPDATE"
)


@pytest.fixture(autouse=True)
def _session_secret(monkeypatch):
    monkeypatch.setenv(config.ENV_LOCAL_SESSION_SECRET, LOCAL_SECRET)
    config._derived.cache_clear()


async def _stopped_groups(pool, store: Storage, monkeypatch) -> list[dict[str, Any]]:
    """The groups of three chats of one owner, stopped on ``runner-a``, and what it reports.

    The last group comes first, and its chat and turn have the first ids. So a plan that reads the
    groups through any other table or in the order they were made takes them backwards.
    """

    async def already_enabled(_store: Storage) -> None: ...

    for made, prefix in (("new_thread_id", "athr"), ("new_job_id", "ajob")):
        ids = iter([f"{prefix}_{digit * 16}" for digit in "123"])
        monkeypatch.setattr(conversation_commands, made, lambda ids=ids: next(ids))
    held = []
    for sandbox_id in reversed(_GROUPS):
        job, group = await settled_stopped_group(pool, store, sandbox_id, user_id=_OWNER)
        monkeypatch.setattr(sandbox_restores, "enable_archives", already_enabled)
        container_id = f"container-of-{sandbox_id}"
        async with pool.acquire() as conn:
            await conn.execute(
                "UPDATE agent_sandboxes SET container_name = $2, container_id = $2 WHERE id = $1",
                sandbox_id,
                container_id,
            )
        held.append((job, group, container_id))
    return [
        {
            "sandbox_id": group["sandbox_id"],
            "generation": group["generation"],
            "container_id": container_id,
            "origin_thread_id": job["thread_id"],
            "checkpoint": receipt(
                group, job, checkpoint_id=group["sandbox_id"][-1] * 32, container_id=container_id
            ),
        }
        for job, group, container_id in held
    ]


async def _cover(store: Storage, held: list[dict[str, Any]]) -> None:
    """The groups' checkpoints arrive, so each may be handed to another host."""
    for group in held:
        assert await store.sandbox.record_sandbox_checkpoint(
            host="runner-a", thread_id=group["origin_thread_id"], checkpoint=group["checkpoint"]
        )


async def _lay_out_backwards(pool) -> None:
    async with pool.acquire() as conn:
        for table, column in (
            ("agent_sandboxes", "id"),
            ("agent_thread_sandbox_memberships", "sandbox_id"),
            ("agent_sandbox_checkpoints", "sandbox_id"),
        ):
            await conn.execute(f"CREATE INDEX backwards ON {table} ({column} DESC)")
            await conn.execute(f"CLUSTER {table} USING backwards")
            await conn.execute("DROP INDEX backwards")
        read = await conn.fetch("SELECT id FROM agent_sandboxes")
    assert [row["id"] for row in read] == _GROUPS[::-1]


async def _waits_or_ended(pool, task: asyncio.Task[Any], waiting: int) -> None:
    """Until ``waiting`` sessions wait for a lock, or ``task`` found nothing to wait for."""
    async with asyncio.timeout(20):
        while not task.done() and waiting > await pool.fetchval(
            "SELECT count(*) FROM pg_stat_activity "
            "WHERE datname = current_database() AND wait_event_type = 'Lock'"
        ):
            await asyncio.sleep(0.01)


async def _meet(
    pool,
    *writes: Callable[[], Awaitable[Any]],
    held: tuple[str, str] = (_HOLD_GROUP, _GROUPS[1]),
) -> list[Any]:
    """The answers of two writes that both reach the row ``held`` while another write has it.

    The first of them gets the row first.
    """
    running: list[asyncio.Task[Any]] = []
    try:
        async with pool.acquire() as holder, holder.transaction():
            await holder.execute(*held)
            for write in writes:
                running.append(asyncio.ensure_future(write()))
                await _waits_or_ended(pool, running[-1], len(running))
        return await asyncio.wait_for(asyncio.gather(*running), timeout=20)
    finally:
        for task in running:
            await settle_task(task)


async def _states(pool) -> list[str]:
    rows = await pool.fetch("SELECT state FROM agent_sandboxes ORDER BY id")
    return [row["state"] for row in rows]


@pytest.mark.parametrize("ended_by", ["provider", "administrator"])
async def test_handing_on_the_groups_of_a_machine_that_ended_meets_a_removal_of_containers(
    job_pool, job_store: Storage, monkeypatch, ended_by: str
):
    held = await _stopped_groups(job_pool, job_store, monkeypatch)
    await _cover(job_store, held)
    repo = job_store.compute_resources
    allocation_id, node, _ = await resource(job_store)
    await job_pool.execute(
        "UPDATE agent_runner_hosts SET compute_node_id = $1, "
        "last_heartbeat_at = NOW() - INTERVAL '1 day' WHERE host = 'runner-a'",
        node["id"],
    )
    server = await repo.get_allocation(allocation_id)
    assert server is not None
    await _lay_out_backwards(job_pool)

    def end() -> Awaitable[Any]:
        if ended_by == "provider":
            return repo.observe_allocation(
                allocation_id=allocation_id,
                observation={"observed_state": "terminated", "scope_complete": True},
            )
        return repo.record_allocation_gone(
            allocation_id=allocation_id, expected_revision=server["revision"], quiet_seconds=60
        )

    await _meet(job_pool, end, lambda: _authorize(job_store, held))
    assert await _states(job_pool) == ["cold"] * 3


def _authorize(store: Storage, held: list[dict[str, Any]]) -> Awaitable[Any]:
    """The release of ``runner-a`` asks which containers it lists may go."""
    return store.compute_resources.authorize_superseded_removals(
        host="runner-a", containers=held, operation_id=None
    )


@pytest.mark.parametrize("rival", ["removal of containers", "enrollment", "removal"])
async def test_handing_on_late_checkpoints_meets_a_writer_of_the_same_groups(
    job_pool, job_store: Storage, monkeypatch, rival: str
):
    held = await _stopped_groups(job_pool, job_store, monkeypatch)
    await fall_silent(job_pool, "runner-a")
    assert await job_store.host_pool.remove_host(host="runner-a", force=True) == "ok"
    await _cover(job_store, held)
    await _lay_out_backwards(job_pool)
    rivals: dict[str, Callable[[], Awaitable[Any]]] = {
        "removal of containers": lambda: _authorize(job_store, held),
        "enrollment": lambda: enrol_host(job_store, "runner-a", RESTORE_HOST),
        "removal": lambda: job_store.host_pool.remove_host(host="runner-a", force=True),
    }
    await _meet(job_pool, job_store.host_pool.finish_host_removals, rivals[rival])
    assert await _states(job_pool) == ["cold"] * 3


def _erase(store: Storage) -> Awaitable[Any]:
    return store.local_accounts.erase_account(
        account_id=_OWNER, actor_id="admin-token", actor_account_id=None, admin_ip="t"
    )


async def test_erasing_an_account_meets_a_removal_of_its_containers(
    job_pool, job_store: Storage, monkeypatch
):
    await make_account(job_store, "gone@example.org", admission="approved", account_id=_OWNER)
    held = await _stopped_groups(job_pool, job_store, monkeypatch)
    await act(job_store, _OWNER, "delete")
    await finish_termination(job_store, _OWNER)
    for group in held:
        assert await request_delete(job_store, group["sandbox_id"], discard=True) == "accepted"
        claim = await job_store.sandbox.claim_due_admin_sandbox_deletion(ttl_seconds=60)
        assert claim is not None
        assert await job_store.sandbox.complete_admin_sandbox_discard(**worker_fence(claim))
    await _lay_out_backwards(job_pool)
    erased, _ = await _meet(
        job_pool, lambda: _erase(job_store), lambda: _authorize(job_store, held)
    )
    assert erased.deleted["agent_sandboxes"] == 3
    assert await _states(job_pool) == []


async def test_erasing_an_account_meets_the_reaper_of_its_stalled_fork(
    job_pool, job_store: Storage
):
    """The reaper takes the Fork before its chat, so the erasure must too.

    Closing an account leaves a Fork that its host never answered in progress.
    """
    await make_account(job_store, "gone@example.org", admission="approved", account_id=_OWNER)
    job, claim, sandbox = await reserve_shared_chat(job_store, user_id=_OWNER)
    await run_turn(job_store, job, claim, sandbox)
    fork = await job_store.session_fork.prepare_session_fork(
        source_job_id=job["id"], user_id=_OWNER, idempotency_key="stalled"
    )
    assert fork is not None
    await fall_silent(job_pool, sandbox["host"])
    assert await job_store.host_pool.remove_host(host=sandbox["host"], force=True) == "ok"
    await act(job_store, _OWNER, "delete")
    await finish_termination(job_store, _OWNER)
    erased, _ = await _meet(
        job_pool,
        lambda: _erase(job_store),
        lambda: job_store.session_fork.reap_stalled_session_forks(stall_seconds=0),
        held=(_HOLD_CONVERSATION, fork["target_thread_id"]),
    )
    assert erased.deleted["agent_session_forks"] == 1


async def _in_one_project(pool, store: Storage) -> Callable[[], Awaitable[Any]]:
    """Every chat moves to one project; how to rename it, which marks each sandbox as changed."""
    project = await store.projects.create_named_project(
        user_id=_OWNER, name="Checkout", repositories=[]
    )
    await pool.execute("UPDATE agent_threads SET project_id = $1, repo = NULL", project["id"])
    return lambda: store.projects.update_named_project(
        user_id=_OWNER,
        project_id=project["id"],
        expected_revision=project["revision"],
        name="Payments",
        repositories=[],
    )


@pytest.mark.parametrize("write", ["late checkpoints", "removal of the host", "spent deletions"])
async def test_a_write_of_several_groups_meets_the_rename_of_their_project(
    job_pool, job_store: Storage, monkeypatch, write: str
):
    """Such a write marks the groups in the order of its plan, and a rename in id order."""
    held = await _stopped_groups(job_pool, job_store, monkeypatch)
    writes: dict[str, Callable[[], Awaitable[Any]]] = {
        "late checkpoints": job_store.host_pool.finish_host_removals,
        "removal of the host": lambda: job_store.host_pool.remove_host(
            host="runner-a", allow_unmoved=True
        ),
        "spent deletions": lambda: job_store.sandbox.claim_due_admin_sandbox_deletion(
            ttl_seconds=60
        ),
    }
    if write == "late checkpoints":
        await fall_silent(job_pool, "runner-a")
        assert await job_store.host_pool.remove_host(host="runner-a", force=True) == "ok"
    if write == "spent deletions":
        for group in held:
            assert await request_delete(job_store, group["sandbox_id"], discard=True) == "accepted"
        await job_pool.execute(
            "UPDATE agent_sandboxes SET deletion_retry_count = $1", DELETION_RETRY_MAX_ATTEMPTS
        )
    else:
        await _cover(job_store, held)
    rename = await _in_one_project(job_pool, job_store)
    await _lay_out_backwards(job_pool)
    _, renamed = await _meet(job_pool, writes[write], rename, held=(_HOLD_MARKER, _GROUPS[1]))
    assert renamed["name"] == "Payments"


async def test_recording_a_fork_meets_the_rename_of_its_project(
    job_pool, job_store: Storage, monkeypatch
):
    """The Fork's own sandbox is marked before its source's, whatever their ids."""
    hosts_can_copy_workspaces(monkeypatch)
    monkeypatch.setattr(session_fork, "new_sandbox_id", lambda: "asbx_zzz")
    job, claim, sandbox = await reserve_shared_chat(job_store, user_id=_OWNER)
    await run_turn(job_store, job, claim, sandbox)
    fork = await fork_of(
        job_store,
        monkeypatch,
        job,
        target="athr_" + "f" * 16,
        idempotency_key="own files",
        own_workspace=True,
    )
    rename = await _in_one_project(job_pool, job_store)
    recorded, renamed = await _meet(
        job_pool,
        lambda: record_receipt(job_store, fork, files="now"),
        rename,
        held=(_HOLD_MARKER, "asbx_zzz"),
    )
    assert (recorded["state"], renamed["name"]) == ("materialized", "Payments")

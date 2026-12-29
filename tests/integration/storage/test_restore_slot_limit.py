"""How many restores a host runs at once, and what it claims beside them."""

from __future__ import annotations

import asyncio
from typing import TYPE_CHECKING

import pytest
from tests.support import sandbox_restores
from tests.support.agent_jobs import create_job
from tests.support.db import settle_task, waiting_on
from tests.support.follow_ups import append_follow_up
from tests.support.sandbox_restores import (
    CONTAINER_NAME,
    RESTORE_HOST,
    claim_on_host,
    enrol_host,
    receipt,
    reserve,
    sandbox_fence,
    settled_stopped_group,
)

if TYPE_CHECKING:
    from typing import Any

    from cloud_agent.storage.assembly import Storage

pytestmark = [pytest.mark.dbtest, pytest.mark.asyncio]


async def _lost_host(pool: Any, store: Storage, monkeypatch, *, slots: int | None) -> list[dict]:
    """Three chats of a removed host, each with a message, and ``runner-c`` to restore them."""

    async def already_enabled(_store: Storage) -> None: ...

    moved = []
    for index, letter in enumerate("cde"):
        job, group = await settled_stopped_group(
            pool, store, f"asbx_{letter}", user_id=f"owner-{index}"
        )
        monkeypatch.setattr(sandbox_restores, "enable_archives", already_enabled)
        async with pool.acquire() as conn:
            await conn.execute(
                "UPDATE agent_sandboxes SET container_name = id || '-name', "
                "container_id = 'container-' || id WHERE id = $1",
                group["sandbox_id"],
            )
        assert await store.sandbox.record_sandbox_checkpoint(
            host="runner-a",
            thread_id=job["thread_id"],
            checkpoint=receipt(
                group, job, checkpoint_id=letter * 32, container_id=f"container-asbx_{letter}"
            ),
        )
        moved.append(job)
    assert await store.host_pool.remove_host(host="runner-a", allow_unmoved=True) == "ok"
    await enrol_host(store, "runner-c", RESTORE_HOST)
    await pool.execute(
        "UPDATE agent_runner_hosts SET slots_total = $1 WHERE host = 'runner-c'", slots
    )
    messages = []
    for index, job in enumerate(moved):
        message = await append_follow_up(
            pool, parent_job_id=job["id"], user_id=f"owner-{index}", prompt="continue"
        )
        assert message is not None
        messages.append(message)
    return messages


async def test_restores_leave_slots_for_other_turns_and_each_gets_its_turn(
    job_pool, job_store: Storage, monkeypatch
):
    messages = await _lost_host(job_pool, job_store, monkeypatch, slots=3)
    others = [
        await create_job(job_store, user_id=f"other-{index}", task_prompt="unrelated chat")
        for index in range(3)
    ]

    async def take() -> dict | None:
        return await claim_on_host(job_store, "runner-c", RESTORE_HOST)

    first = await take()
    assert first is not None and first["id"] == messages[0]["id"]
    # The other restores are older, and pass their turn while one runs.
    claims = [await take() for _ in range(3)]
    assert [claim and claim["id"] for claim in claims] == [others[0]["id"], others[1]["id"], None]

    # Restored, its turn still holds the slot; the next free slot goes to the next restore.
    await job_pool.execute(
        "UPDATE agent_sandboxes SET container_name = $1 WHERE id = 'asbx_c'", CONTAINER_NAME
    )
    sandbox = await reserve(job_store, messages[0], first, "runner-c", "asbx_c")
    assert await job_store.sandbox.mark_thread_sandbox_running(
        **sandbox_fence(messages[0], first, sandbox),
        container_id="container-c",
        context_status="restored",
    )
    other = claims[0]
    assert other is not None
    assert await job_store.attempt_commands.transition(
        job_id=other["id"],
        attempt_id=other["attempt_id"],
        lease_generation=other["lease_generation"],
        from_states=("running",),
        to_state="failed",
    )
    following = await take()
    assert following is not None and following["id"] == messages[1]["id"]


@pytest.mark.parametrize(("slots", "restores"), [(1, 1), (2, 1), (4, 2), (None, 3)])
async def test_half_of_the_slots_and_at_least_one_may_restore(
    job_pool, job_store: Storage, monkeypatch, slots: int | None, restores: int
):
    messages = await _lost_host(job_pool, job_store, monkeypatch, slots=slots)
    claims = [await claim_on_host(job_store, "runner-c", RESTORE_HOST) for _ in range(4)]
    assert [claim["id"] for claim in claims if claim is not None] == [
        message["id"] for message in messages[:restores]
    ]


async def test_claims_at_the_same_moment_keep_the_limit(job_pool, job_store: Storage, monkeypatch):
    """Both see no restore running, and only the host's row orders them."""
    messages = await _lost_host(job_pool, job_store, monkeypatch, slots=3)
    other = await create_job(job_store, user_id="other", task_prompt="unrelated chat")
    claims = []
    async with job_pool.acquire() as holder:
        locked = holder.transaction()
        await locked.start()
        await holder.execute("SELECT 1 FROM agent_runner_hosts WHERE host = 'runner-c' FOR UPDATE")
        blocked = await holder.fetchval("SELECT pg_backend_pid()")
        try:
            for _ in range(2):
                claims.append(
                    asyncio.create_task(claim_on_host(job_store, "runner-c", RESTORE_HOST))
                )
                # The second waits behind the first.
                blocked = await waiting_on(job_pool, blocked)
            await locked.rollback()
            claimed = await asyncio.wait_for(asyncio.gather(*claims), timeout=10)
        finally:
            for claim in claims:
                await settle_task(claim)
    assert [claim and claim["id"] for claim in claimed] == [messages[0]["id"], None]
    host = await job_pool.fetchrow("SELECT * FROM agent_runner_hosts WHERE host = 'runner-c'")
    assert host["slots_used"] == 1
    following = await claim_on_host(job_store, "runner-c", RESTORE_HOST)
    assert following is not None and following["id"] == other["id"]

"""Which hosts queued turns can only run on."""

from __future__ import annotations

from typing import TYPE_CHECKING

import pytest
from tests.support.agent_jobs import create_job
from tests.support.follow_ups import append_follow_up
from tests.support.sandbox_restores import covered, settled_stopped_group

if TYPE_CHECKING:
    from typing import Any

    from cloud_agent.storage.assembly import Storage

pytestmark = [pytest.mark.dbtest, pytest.mark.asyncio]


async def _message(pool: Any, job: dict[str, Any]) -> dict[str, Any]:
    message = await append_follow_up(
        pool, parent_job_id=job["id"], user_id=job["user_id"], prompt="go on"
    )
    assert message is not None
    return message


async def _waited(store: Storage, job_id: str | None = None) -> list[str]:
    return [host["host"] for host in await store.host_pool.hosts_waited_for(job_id=job_id)]


async def _outstanding(store: Storage, *refusing: str, cap: int = 0) -> tuple[int, int]:
    """How many turns are counted as waiting for a host, and for the update of one."""
    counts = await store.host_pool.queue_health(
        expected_deployment_sha="",
        queue_alert_after_s=600,
        max_running_turns_per_user=cap,
        refusing_hosts=refusing,
    )
    return counts["queued"], counts.get("update_outstanding", 0)


async def _waited_long(pool: Any) -> None:
    await pool.execute(
        "UPDATE agent_jobs SET updated_at = NOW() - INTERVAL '1 hour' WHERE state = 'queued'"
    )


async def test_a_chat_waits_for_the_host_of_its_sandbox(job_pool, job_store: Storage):
    job, _ = await settled_stopped_group(job_pool, job_store)
    assert await _waited(job_store) == []
    message = await _message(job_pool, job)

    assert await _waited(job_store) == ["runner-a"]
    assert await _waited(job_store, message["id"]) == ["runner-a"]
    assert await _waited(job_store, job["id"]) == [], "it has run"


async def test_turns_that_wait_for_an_update_are_counted_once(job_pool, job_store: Storage):
    """Only among those that wait for a host, or another stall would be hidden behind them."""
    job, _ = await settled_stopped_group(job_pool, job_store)
    message = await _message(job_pool, job)
    # Only the chat's next turn counts, once it has waited.
    await _message(job_pool, message)
    assert await _outstanding(job_store, "runner-a") == (0, 0)
    await _waited_long(job_pool)
    assert await _outstanding(job_store, "runner-a") == (1, 1)
    assert await _outstanding(job_store, "runner-b") == (1, 0)
    assert await _outstanding(job_store) == (1, 0)

    await job_pool.execute(
        "UPDATE agent_runner_hosts SET last_heartbeat_at = NOW() - INTERVAL '1 day'"
    )
    assert await _outstanding(job_store, "runner-a") == (1, 0), "no host serves it"


async def test_a_turn_held_by_its_owners_cap_waits_for_no_update(job_pool, job_store: Storage):
    job, _ = await settled_stopped_group(job_pool, job_store)
    running = await create_job(job_store, task_prompt="another chat")
    await job_pool.execute(
        "UPDATE agent_jobs SET state = 'running', updated_at = NOW() - INTERVAL '1 hour' "
        "WHERE id = $1",
        running["id"],
    )
    await _message(job_pool, job)
    await _waited_long(job_pool)

    assert await _outstanding(job_store, "runner-a") == (1, 1)
    assert await _outstanding(job_store, "runner-a", cap=1) == (0, 0)


@pytest.mark.parametrize("group", ["cold", "restoring"])
async def test_a_sandbox_that_another_host_may_restore_waits_for_none(
    job_pool, job_store: Storage, group: str
):
    job, _ = await covered(job_pool, job_store)
    message = await _message(job_pool, job)
    assert await _waited(job_store, message["id"]) == ["runner-a"]
    await job_pool.execute("UPDATE agent_sandboxes SET state = $1", group)

    assert await _waited(job_store, message["id"]) == []
    assert await _waited(job_store) == []


async def test_a_new_chat_waits_only_for_the_host_that_new_chats_are_pinned_to(
    job_pool, job_store: Storage
):
    await settled_stopped_group(job_pool, job_store)
    new_chat = await create_job(job_store, task_prompt="a new chat")
    assert await _waited(job_store, new_chat["id"]) == []

    await job_pool.execute("UPDATE agent_runner_policy SET active_host = 'runner-a' WHERE id")
    assert await _waited(job_store, new_chat["id"]) == ["runner-a"]

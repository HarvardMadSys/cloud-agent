"""A chat leaves its server after a run that was cut short.

A sandbox manager that ends with a run is told nothing of it. The next one stops the container and
takes the checkpoint its predecessor owed, which names the run before.
"""

from __future__ import annotations

from typing import Any

import pytest
from tests.integration.storage.test_host_move_out_store import _moving_out
from tests.integration.storage.test_interrupted_runs import (
    IDLE_TIMEOUT_S,
    _first_run_on_a_movable_group,
    _interrupt,
    _run_on_a_movable_group,
)
from tests.integration.storage.test_unadmitted_turn_sandbox import _finish
from tests.support import sandbox_restores as restores
from tests.support.follow_ups import append_follow_up

from cloud_agent.api import hosts as hosts_api
from cloud_agent.schemas.hosts import HostHeartbeatRequest
from cloud_agent.workers.sandbox_move_out import move_out_sandboxes

pytestmark = [pytest.mark.dbtest, pytest.mark.asyncio]

_HOSTS = ("runner-a", "runner-c")
_SESSION = "native-restore"


async def _record(store: Any, job: Any, receipt: dict[str, Any]) -> bool:
    return await store.sandbox.record_sandbox_checkpoint(
        host="runner-a", thread_id=job["thread_id"], checkpoint=receipt
    )


async def _cut_short(
    pool: Any, store: Any, *, first: bool = False, interrupted: bool = True
) -> tuple[Any, dict[str, Any]]:
    """The last turn, and what the next manager reports of its stopped container, unsent.

    Not ``interrupted``, the run settled, though the checkpoint names the run before all the same.
    """
    if first:
        job, claim, sandbox = await _first_run_on_a_movable_group(pool, store)
        before = None
    else:
        parent, _ = await restores.settled_stopped_group(pool, store)
        job, claim, sandbox = await _run_on_a_movable_group(pool, store, parent)
        before = parent["id"]
    if interrupted:
        await _interrupt(store, job, claim, sandbox, **({"session": _SESSION} if first else {}))
    else:
        async with pool.acquire() as conn:
            residency = await conn.fetchval(
                "SELECT residency_generation FROM agent_thread_sandbox_memberships"
            )
        assert await store.sandbox.settle_thread_sandbox(
            **restores.sandbox_fence(job, claim, sandbox),
            residency_generation=residency,
            job_id=job["id"],
            context_status="live",
            native_session_id=_SESSION,
            idle_timeout_seconds=IDLE_TIMEOUT_S,
            base_sha=job["base_sha"],
        )
    await _finish(store, job, claim, state="failed" if interrupted else "succeeded")
    async with pool.acquire() as conn:
        await conn.execute("UPDATE agent_sandboxes SET state = 'stopped', idle_deadline = NULL")
    group = await store.sandbox.thread_sandbox(thread_id=job["thread_id"])
    receipt = restores.receipt(group, job)
    receipt["members"][0]["last_settled_job_id"] = before
    if first:
        receipt["members"][0].update(native_session_id=None, context_status="new")
    return job, receipt


async def _leaves(pool: Any, store: Any) -> list[str]:
    """Which servers take the chat's next message once its own has to end."""
    await restores.enrol_host(store, "runner-c", restores.RESTORE_HOST)
    await _moving_out(pool)
    await move_out_sandboxes(store)
    return [
        host
        for host in _HOSTS
        if await restores.claim_on_host(store, host, restores.RESTORE_HOST) is not None
    ]


@pytest.mark.parametrize("first", [False, True], ids=["later-turn", "first-turn"])
async def test_the_next_message_goes_on_from_the_saved_session_elsewhere(
    job_pool, job_store, first
):
    job, receipt = await _cut_short(job_pool, job_store, first=first)
    assert await _record(job_store, job, receipt)
    await restores.enrol_host(job_store, "runner-c", restores.RESTORE_HOST)
    await _moving_out(job_pool)
    await move_out_sandboxes(job_store)
    await append_follow_up(job_pool, parent_job_id=job["id"], user_id="user-1", prompt="next")

    assert await restores.claim_on_host(job_store, "runner-a", restores.RESTORE_HOST) is None
    claim = await restores.claim_on_host(job_store, "runner-c", restores.RESTORE_HOST)

    assert claim is not None
    sandbox = await restores.reserve(job_store, claim, claim, "runner-c")
    # The new server knows only this manifest: the checkpoint's own names no session or an old run.
    [member] = sandbox["group_members"]
    for told in (sandbox, member):
        assert (told["native_session_id"], told["last_settled_job_id"]) == (_SESSION, job["id"])
    assert sandbox["context_status"] == "restored"
    assert (sandbox["state"], sandbox["container_id"]) == ("restoring", None)
    assert (await restores.state(job_pool))["restore_checkpoint_id"] == receipt["checkpoint_id"]


@pytest.mark.parametrize("first", [False, True], ids=["later-turn", "first-turn"])
async def test_its_server_can_be_removed(job_pool, job_store, first):
    job, receipt = await _cut_short(job_pool, job_store, first=first)
    assert await _record(job_store, job, receipt)
    await restores.enrol_host(job_store, "runner-c", restores.RESTORE_HOST)

    assert await job_store.host_pool.remove_host(host="runner-a") in {"ok", "moving_out"}


async def test_it_outlives_the_machine_of_its_server(job_pool, job_store):
    job, receipt = await _cut_short(job_pool, job_store)
    assert await _record(job_store, job, receipt)
    async with job_pool.acquire() as conn:
        await conn.execute(
            "INSERT INTO agent_compute_allocations (id, name, provider_id, mode, observed_state) "
            "VALUES ('gone', 'gone', 'p', 'provision', 'terminated')"
        )
        await conn.execute(
            "INSERT INTO agent_compute_nodes (id, allocation_id, provider_node_id, "
            "instance_identity, name) VALUES ('node', 'gone', 'node', 'node', 'node')"
        )
        await conn.execute(
            "UPDATE agent_runner_hosts SET compute_node_id = 'node', "
            "last_heartbeat_at = NOW() - INTERVAL '1 hour' WHERE host = 'runner-a'"
        )

    lost = await job_store.compute_resources.lose_reclaimed_groups(
        allocation_id="gone", quiet_seconds=600
    )

    assert lost == []
    assert (await restores.state(job_pool))["state"] == "cold"


async def _of_the_run_before(_store: Any, _job: Any, receipt: dict[str, Any]) -> None:
    receipt["start_seq"] -= 1


async def _of_no_known_run(_store: Any, _job: Any, receipt: dict[str, Any]) -> None:
    receipt["start_seq"] = None


async def _of_another_container(_store: Any, _job: Any, receipt: dict[str, Any]) -> None:
    receipt["container_id"] = "container-bb"


async def _without_the_chat(_store: Any, _job: Any, receipt: dict[str, Any]) -> None:
    receipt["members"][0]["thread_id"] = "athr_other"


async def _started_since(store: Any, job: Any, _receipt: dict[str, Any]) -> None:
    assert await store.sandbox.fence_workspace_start(
        thread_id=job["thread_id"], host="runner-a", generation=1
    )


@pytest.mark.parametrize(
    "spoil",
    [
        _of_the_run_before,
        _of_no_known_run,
        _of_another_container,
        _without_the_chat,
        _started_since,
    ],
)
async def test_a_checkpoint_that_may_lack_the_runs_work_moves_nothing(job_pool, job_store, spoil):
    job, receipt = await _cut_short(job_pool, job_store)
    await spoil(job_store, job, receipt)
    await _record(job_store, job, receipt)
    await append_follow_up(job_pool, parent_job_id=job["id"], user_id="user-1", prompt="next")

    assert await _leaves(job_pool, job_store) == []
    assert (await restores.state(job_pool))["state"] == "stopped"


async def test_a_checkpoint_taken_while_the_container_runs_moves_nothing(job_pool, job_store):
    job, receipt = await _cut_short(job_pool, job_store)
    async with job_pool.acquire() as conn:
        await conn.execute("UPDATE agent_sandboxes SET state = 'running'")
    await _record(job_store, job, receipt)
    await append_follow_up(job_pool, parent_job_id=job["id"], user_id="user-1", prompt="next")

    assert await _leaves(job_pool, job_store) == []
    assert (await restores.state(job_pool))["restore_checkpoint_id"] is None


async def test_a_settled_run_the_checkpoint_does_not_name_stays_uncovered(job_pool, job_store):
    """Only a run that was cut short explains why a host names the one before."""
    job, receipt = await _cut_short(job_pool, job_store, interrupted=False)
    assert await _record(job_store, job, receipt)
    await append_follow_up(job_pool, parent_job_id=job["id"], user_id="user-1", prompt="next")

    assert await _leaves(job_pool, job_store) == []


# -- a container that stopped before its run ended here --------------------------------------------


async def _beat(store: Any, receipt: dict[str, Any]) -> None:
    """The server reports the container and its checkpoint, as every heartbeat does."""
    await hosts_api.heartbeat_host(
        HostHeartbeatRequest.model_validate(
            {
                "sandbox_archive_settings_applied_revision": 1,
                "retained_sandboxes": [
                    {
                        "thread_id": receipt["members"][0]["thread_id"],
                        "sandbox_id": receipt["sandbox_id"],
                        "container_id": receipt["container_id"],
                        "generation": receipt["generation"],
                        "running": False,
                        "activation_generation": 1,
                        "members": [],
                        "checkpoint": receipt,
                    }
                ],
            }
        ),
        host={"host": "runner-a", "credential_hash": "runner-a-hash"},
        store=store,
    )


async def test_the_end_of_a_run_does_not_mark_a_stopped_container_as_running(job_pool, job_store):
    parent, _ = await restores.settled_stopped_group(job_pool, job_store)
    job, claim, sandbox = await _run_on_a_movable_group(job_pool, job_store, parent)
    await _interrupt(job_store, job, claim, sandbox)
    group = await job_store.sandbox.thread_sandbox(thread_id=job["thread_id"])
    receipt = restores.receipt(group, parent)
    await _beat(job_store, receipt)
    before = await restores.state(job_pool)
    assert (before["state"], before["restore_checkpoint_id"]) == (
        "stopped",
        receipt["checkpoint_id"],
    )

    await _finish(job_store, job, claim, state="failed")

    assert await restores.state(job_pool) == before


# -- a message given back before its sandbox manager heard of it -----------------------------------


async def _reserved(pool: Any, store: Any, parent: Any) -> tuple[Any, Any]:
    """The next turn of the resting chat of ``parent``, claimed and reserved on its server."""
    await append_follow_up(pool, parent_job_id=parent["id"], user_id="user-1", prompt="next")
    claim = await restores.claim_on_host(store, "runner-a", restores.ARCHIVE_HOST)
    return claim, await restores.reserve(store, claim, claim, "runner-a")


async def _given_back(store: Any, claim: Any, sandbox: Any, **said: Any) -> Any:
    left = await store.sandbox.abandon_thread_sandbox(
        **restores.sandbox_fence(claim, claim, sandbox),
        lost=False,
        detail="the sandbox manager is restarting",
        idle_timeout_seconds=IDLE_TIMEOUT_S,
        **said,
    )
    await store.attempt_commands.release_claim(
        job_id=claim["id"],
        attempt_id=claim["attempt_id"],
        lease_generation=claim["lease_generation"],
        reason="sandbox_manager_unavailable",
        retry_after_seconds=0,
    )
    return left


@pytest.mark.parametrize("after", ["settled", "interrupted"])
async def test_a_start_nobody_was_asked_for_ties_the_chat_to_no_server(job_pool, job_store, after):
    if after == "interrupted":
        parent, receipt = await _cut_short(job_pool, job_store)
        assert await _record(job_store, parent, receipt)
    else:
        parent, group = await restores.covered(job_pool, job_store)
        receipt = restores.receipt(group, parent)
    claim, sandbox = await _reserved(job_pool, job_store, parent)
    assert sandbox["start_seq"] == receipt["start_seq"] + 1

    said = {"unused_start_seq": sandbox["start_seq"]}
    assert (await _given_back(job_store, claim, sandbox, **said))["start_seq"] == receipt[
        "start_seq"
    ]
    # An answer that was lost makes the runner say it again.
    assert await _given_back(job_store, claim, sandbox, **said) is None
    await _beat(job_store, receipt)

    state = await restores.state(job_pool)
    assert (state["state"], state["restore_checkpoint_id"]) == ("stopped", receipt["checkpoint_id"])
    assert await _leaves(job_pool, job_store) == ["runner-c"]


@pytest.mark.parametrize("since", [False, True], ids=["may-have-started", "another-start-since"])
async def test_a_start_that_may_have_happened_stays_counted(job_pool, job_store, since):
    parent, group = await restores.covered(job_pool, job_store)
    receipt = restores.receipt(group, parent)
    claim, sandbox = await _reserved(job_pool, job_store, parent)
    if since:
        assert await job_store.sandbox.fence_workspace_start(
            thread_id=claim["thread_id"], host="runner-a", generation=1
        )
    said = {"unused_start_seq": sandbox["start_seq"]} if since else {}
    await _given_back(job_store, claim, sandbox, **said)

    await _beat(job_store, receipt)

    assert (await restores.state(job_pool))["restore_checkpoint_id"] is None
    assert await _leaves(job_pool, job_store) == []

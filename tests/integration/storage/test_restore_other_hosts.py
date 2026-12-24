"""A chat whose restore fails on one host is offered to the others, and kept while none can."""

from __future__ import annotations

from typing import TYPE_CHECKING

import pytest
from tests.support.follow_ups import append_follow_up
from tests.support.sandbox_restores import (
    RESTORE_HOST,
    age_restore_failure,
    claim_on_host,
    covered,
    enrol_host,
    reserve,
    sandbox_fence,
    state,
)

from cloud_agent.deployment.operational_health import queue_alarm
from cloud_agent.schemas.admin_sandboxes import AdminSandbox
from cloud_agent.storage._sql.admin_sandbox_inventory import inventory_rows
from cloud_agent_shared.sandbox_restore import (
    MAX_RESTORE_ATTEMPTS,
    RESTORE_ALERT_FAILURES,
    RESTORE_OTHER_HOSTS_FIRST_S,
    RESTORE_RETRY_DELAYS_S,
)

if TYPE_CHECKING:
    from typing import Any

    from cloud_agent.storage.assembly import Storage

pytestmark = [pytest.mark.dbtest, pytest.mark.asyncio]


async def _moving(pool: Any, store: Storage, *hosts: str) -> dict:
    """A message to a chat whose host was removed, with ``hosts`` left to restore it."""
    job, _ = await covered(pool, store)
    message = await append_follow_up(
        pool, parent_job_id=job["id"], user_id="user-1", prompt="continue"
    )
    assert message is not None
    assert await store.host_pool.remove_host(host="runner-a") == "ok"
    for host in hosts:
        await enrol_host(store, host, RESTORE_HOST)
    return message


async def _take(store: Storage, message: dict, host: str) -> tuple[dict, dict] | None:
    """Have ``host`` ask for work and reserve the chat's group, as a restore does first."""
    claim = await claim_on_host(store, host, RESTORE_HOST)
    if claim is None:
        return None
    assert claim["id"] == message["id"]
    return claim, await reserve(store, message, claim, host)


async def _try_and_fail(
    store: Storage, message: dict, host: str, *, checkpoint_invalid: bool = False
) -> bool:
    """One restore that ``host`` reports as failed; whether it was given one to try."""
    taken = await _take(store, message, host)
    if taken is None:
        return False
    claim, sandbox = taken
    left = await store.sandbox.abandon_thread_sandbox(
        **sandbox_fence(message, claim, sandbox),
        lost=False,
        checkpoint_invalid=checkpoint_invalid,
        detail="sandbox restore failed",
        idle_timeout_seconds=1800,
    )
    assert left is not None
    if left["state"] != "lost":
        assert await store.attempt_commands.release_claim(
            job_id=message["id"],
            attempt_id=claim["attempt_id"],
            lease_generation=claim["lease_generation"],
            reason=(
                "sandbox_checkpoint_invalid" if checkpoint_invalid else "sandbox_restore_failed"
            ),
        )
    return True


def _wait(failures: int) -> float:
    return RESTORE_RETRY_DELAYS_S[min(failures, len(RESTORE_RETRY_DELAYS_S)) - 1]


async def _health(store: Storage) -> dict[str, int]:
    return await store.host_pool.queue_health(expected_deployment_sha="", queue_alert_after_s=600)


async def test_the_next_try_goes_to_a_host_that_has_not_just_failed(job_pool, job_store: Storage):
    message = await _moving(job_pool, job_store, "runner-bad", "runner-good")
    assert await _try_and_fail(job_store, message, "runner-bad")
    await age_restore_failure(job_pool, _wait(1))

    # It is free again first, and asks first.
    assert await claim_on_host(job_store, "runner-bad", RESTORE_HOST) is None
    taken = await _take(job_store, message, "runner-good")
    assert taken is not None
    claim, sandbox = taken
    assert await job_store.sandbox.mark_thread_sandbox_running(
        **sandbox_fence(message, claim, sandbox),
        container_id="container-good",
        context_status="restored",
    )
    group = await state(job_pool)
    assert (group["state"], group["host"], group["restore_attempts"]) == (
        "running",
        "runner-good",
        0,
    )


async def test_the_host_that_failed_tries_again_when_no_other_takes_the_chat(
    job_pool, job_store: Storage
):
    """The others may be full, or unable to restore it: they get only a head start."""
    message = await _moving(job_pool, job_store, "runner-bad", "runner-full")
    assert await _try_and_fail(job_store, message, "runner-bad")
    await age_restore_failure(job_pool, _wait(1) + RESTORE_OTHER_HOSTS_FIRST_S - 5)
    assert not await _try_and_fail(job_store, message, "runner-bad")
    await age_restore_failure(job_pool, 5)
    assert await _try_and_fail(job_store, message, "runner-bad")


@pytest.mark.parametrize("gone", ["silent", "never enrolled"])
async def test_the_only_host_keeps_trying_and_the_chat_is_never_lost(
    job_pool, job_store: Storage, gone: str
):
    message = await _moving(job_pool, job_store, "runner-only")
    if gone == "silent":
        await enrol_host(job_store, "runner-silent", RESTORE_HOST)
        await job_pool.execute(
            "UPDATE agent_runner_hosts SET last_heartbeat_at = NOW() - INTERVAL '10 minutes' "
            "WHERE host = 'runner-silent'"
        )
    failures = MAX_RESTORE_ATTEMPTS + 3
    for failed in range(1, failures + 1):
        assert await _try_and_fail(job_store, message, "runner-only")
        await age_restore_failure(job_pool, _wait(failed) - 5)
        assert not await _try_and_fail(job_store, message, "runner-only")
        await age_restore_failure(job_pool, 5)
    group = await state(job_pool)
    assert (group["state"], group["restore_attempts"]) == ("cold", failures)
    turn = await job_store.conversation_queries.get_job(message["id"])
    assert turn is not None and turn["state"] == "queued"

    # Whatever was wrong with it is repaired.
    taken = await _take(job_store, message, "runner-only")
    assert taken is not None and taken[1]["restore"]["checkpoint_id"] == "c" * 32


async def test_only_an_invalid_checkpoint_loses_the_chat(job_pool, job_store: Storage):
    message = await _moving(job_pool, job_store, "runner-only")
    for failed in range(1, MAX_RESTORE_ATTEMPTS + 1):
        # The first tries say so too, and are not believed yet.
        assert await _try_and_fail(
            job_store, message, "runner-only", checkpoint_invalid=failed != MAX_RESTORE_ATTEMPTS
        )
        assert (await state(job_pool))["state"] == "cold"
        await age_restore_failure(job_pool, _wait(failed))
    assert await _try_and_fail(job_store, message, "runner-only", checkpoint_invalid=True)
    assert (await state(job_pool))["state"] == "lost"


async def test_a_chat_whose_restores_keep_failing_is_shown_and_reported(
    job_pool, job_store: Storage
):
    """The owner reads it at the first failure; the operator's alert waits for several."""
    message = await _moving(job_pool, job_store, "runner-only")

    async def owner_is_told() -> bool:
        return await job_store.conversation_queries.sandbox_restore_failed(
            job_id=message["id"], user_id="user-1"
        )

    async def shown() -> AdminSandbox:
        async with job_pool.acquire() as conn:
            [row] = await inventory_rows(conn, state="all", include_archived=False)
        return AdminSandbox.model_validate(
            {key: row[key] for key in AdminSandbox.model_fields if key in row}
        )

    assert not await owner_is_told()
    for failed in range(1, RESTORE_ALERT_FAILURES + 1):
        assert (await _health(job_store))["restore_failing"] == 0
        await age_restore_failure(job_pool, 5)
        assert await _try_and_fail(job_store, message, "runner-only")
        assert await owner_is_told()
        view = await shown()
        assert (view.state, view.restore_failures, view.host) == ("cold", failed, "runner-only")
        await age_restore_failure(job_pool, _wait(failed) - 5)
    assert not await job_store.conversation_queries.sandbox_restore_failed(
        job_id=message["id"], user_id="someone-else"
    )
    # Its wait is on purpose, so it is no sign of a stalled queue.
    await job_pool.execute(
        "UPDATE agent_jobs SET updated_at = NOW() - INTERVAL '1 hour' WHERE id = $1", message["id"]
    )
    waiting = {"queued": 0, "unavailable": 0, "restore_failing": 1, "running": 0}
    assert await _health(job_store) == waiting
    assert queue_alarm(waiting) == "sandbox_restore_failing"

    # The next try does not clear the alert before its end.
    await age_restore_failure(job_pool, 5)
    assert await _take(job_store, message, "runner-only") is not None
    assert (await _health(job_store))["restore_failing"] == 1
    assert (await shown()).restore_failures == RESTORE_ALERT_FAILURES

    # A message taken back leaves nobody waiting.
    await job_pool.execute("UPDATE agent_jobs SET state = 'cancelled' WHERE id = $1", message["id"])
    assert (await _health(job_store))["restore_failing"] == 0


async def test_a_failing_chat_no_host_can_take_is_still_reported_as_that(
    job_pool, job_store: Storage
):
    message = await _moving(job_pool, job_store, "runner-only")
    assert await _try_and_fail(job_store, message, "runner-only")
    await job_pool.execute(
        "UPDATE agent_jobs SET updated_at = NOW() - INTERVAL '1 hour' WHERE id = $1", message["id"]
    )
    await job_pool.execute(
        "UPDATE agent_runner_hosts SET last_heartbeat_at = NOW() - INTERVAL '10 minutes'"
    )
    assert queue_alarm(await _health(job_store)) == "queued_without_host"

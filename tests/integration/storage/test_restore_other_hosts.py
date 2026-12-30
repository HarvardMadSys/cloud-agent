"""A chat whose restore fails on one host is offered to the others, and kept while none can."""

from __future__ import annotations

import asyncio
import json
from datetime import UTC, datetime
from typing import TYPE_CHECKING

import pytest
from tests.support.audit import BY_ADMIN
from tests.support.db import settle_task, waiting_on
from tests.support.follow_ups import append_follow_up
from tests.support.host_pool import archive_settings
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
from cloud_agent.domain.errors import Refused
from cloud_agent.schemas.admin_sandboxes import AdminSandbox
from cloud_agent.storage._sql.admin_sandbox_inventory import inventory_rows
from cloud_agent_shared.sandbox_restore import (
    INVALID_REPORTS_COUNT_FOR_S,
    INVALID_REPORTS_OF_ONE_HOST,
    INVALID_REPORTS_WITHOUT_ANOTHER,
    INVALID_REPORTS_WITHOUT_ANOTHER_S,
    RESTORE_ALERT_FAILURES,
    RESTORE_OTHER_HOSTS_FIRST_S,
    RESTORE_RETRY_DELAYS_S,
    SECOND_HOST_CONFIRMS_AFTER_S,
)

if TYPE_CHECKING:
    from typing import Any

    from cloud_agent.storage.assembly import Storage

pytestmark = [pytest.mark.dbtest, pytest.mark.asyncio]

ACCOUNT = "01ARZ3NDEKTSV4RRFFQ69G5FAV"


async def _moving(pool: Any, store: Storage, *hosts: str, user_id: str = "user-1") -> dict:
    """A message to a chat whose host was removed, with ``hosts`` left to restore it."""
    job, _ = await covered(pool, store, user_id=user_id)
    message = await append_follow_up(
        pool, parent_job_id=job["id"], user_id=user_id, prompt="continue"
    )
    assert message is not None
    assert await store.host_pool.remove_host(host="runner-a", allow_unmoved=True) == "ok"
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
    store: Storage, message: dict, host: str, *, checkpoint_valid: bool | None = None
) -> bool:
    """One restore that ``host`` reports as failed; whether it was given one to try."""
    taken = await _take(store, message, host)
    if taken is None:
        return False
    claim, sandbox = taken
    left = await store.sandbox.abandon_thread_sandbox(
        **sandbox_fence(message, claim, sandbox),
        lost=False,
        checkpoint_valid=checkpoint_valid,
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
                "sandbox_checkpoint_invalid"
                if checkpoint_valid is False
                else "sandbox_restore_failed"
            ),
            retry_after_seconds=0,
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
    failures = INVALID_REPORTS_OF_ONE_HOST + 3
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
    """Alone, a host has to find it invalid several times. Its other failures count for nothing."""
    message = await _moving(job_pool, job_store, "runner-only")
    reports = [True, False, True, False, False, True, True]
    assert reports.count(True) == INVALID_REPORTS_OF_ONE_HOST
    for failed, invalid in enumerate(reports, start=1):
        assert (await state(job_pool))["state"] == "cold"
        assert await _try_and_fail(
            job_store, message, "runner-only", checkpoint_valid=False if invalid else None
        )
        await age_restore_failure(job_pool, _wait(failed))
    assert (await state(job_pool))["state"] == "lost"


@pytest.mark.parametrize("reported_by", ["abandon", "release"])
async def test_one_hosts_word_does_not_lose_a_chat_another_host_can_still_try(
    job_pool, job_store: Storage, reported_by: str
):
    message = await _moving(job_pool, job_store, "runner-bad", "runner-other")

    async def reports_invalid(host: str) -> bool:
        if reported_by == "abandon":
            return await _try_and_fail(job_store, message, host, checkpoint_valid=False)
        taken = await _take(job_store, message, host)
        if taken is None:
            return False
        return await job_store.attempt_commands.release_claim(
            job_id=message["id"],
            attempt_id=taken[0]["attempt_id"],
            lease_generation=taken[0]["lease_generation"],
            reason="sandbox_checkpoint_invalid",
            retry_after_seconds=0,
        )

    for failed in range(1, INVALID_REPORTS_OF_ONE_HOST + 2):
        assert await reports_invalid("runner-bad")
        assert (await state(job_pool))["state"] == "cold"
        await age_restore_failure(job_pool, _wait(failed) + RESTORE_OTHER_HOSTS_FIRST_S)
    # The other one fails for a reason of its own first, and only then agrees.
    assert await _try_and_fail(job_store, message, "runner-other")
    assert (await state(job_pool))["state"] == "cold"
    await age_restore_failure(job_pool, _wait(9) + RESTORE_OTHER_HOSTS_FIRST_S)
    assert await reports_invalid("runner-other")
    assert (await state(job_pool))["state"] == "lost"
    if reported_by == "release":
        # After an abandon the runner itself still reports how the turn ended.
        turn = await job_store.conversation_queries.get_job(message["id"])
        assert turn is not None and turn["state"] == "failed"


async def _reports(pool: Any) -> dict[str, int]:
    """How often each host found the checkpoint invalid."""
    rows = await pool.fetch(
        "SELECT r.key, (r.value ->> 'count')::int AS count FROM agent_sandboxes g, "
        "jsonb_each(g.checkpoint_invalid_reports) r WHERE g.id = 'asbx_restore'"
    )
    return {row["key"]: row["count"] for row in rows}


async def test_a_store_that_loses_sight_of_its_objects_for_a_while_loses_no_chat(
    job_pool, job_store: Storage
):
    """Two hosts asked it within a minute, so the second says no more than the first."""
    message = await _moving(job_pool, job_store, "runner-1", "runner-2")
    assert await _try_and_fail(job_store, message, "runner-1", checkpoint_valid=False)
    await age_restore_failure(job_pool, _wait(1))
    assert await _try_and_fail(job_store, message, "runner-2", checkpoint_valid=False)
    assert (await state(job_pool))["state"] == "cold"
    await age_restore_failure(job_pool, _wait(2) + RESTORE_OTHER_HOSTS_FIRST_S)
    assert await _take(job_store, message, "runner-2") is not None


@pytest.mark.parametrize("early", [True, False])
async def test_a_second_host_confirms_only_some_time_after_the_first(
    job_pool, job_store: Storage, early: bool
):
    message = await _moving(job_pool, job_store, "runner-1", "runner-2")
    assert await _try_and_fail(job_store, message, "runner-1", checkpoint_valid=False)
    await age_restore_failure(job_pool, SECOND_HOST_CONFIRMS_AFTER_S - (60 if early else 0))
    assert await _try_and_fail(job_store, message, "runner-2", checkpoint_valid=False)
    assert (await state(job_pool))["state"] == ("cold" if early else "lost")


async def test_a_host_that_nobody_can_relieve_is_believed_in_the_end(job_pool, job_store: Storage):
    """The other host is online and never takes the chat: it may be full or set up otherwise."""
    message = await _moving(job_pool, job_store, "runner-only", "runner-full")
    waited = 0.0
    for failed in range(1, 40):
        assert await _try_and_fail(job_store, message, "runner-only", checkpoint_valid=False)
        if (await state(job_pool))["state"] == "lost":
            break
        # Both the number and the time have to be reached.
        assert (
            failed < INVALID_REPORTS_WITHOUT_ANOTHER or waited < INVALID_REPORTS_WITHOUT_ANOTHER_S
        )
        await age_restore_failure(job_pool, _wait(failed) + RESTORE_OTHER_HOSTS_FIRST_S)
        waited += _wait(failed) + RESTORE_OTHER_HOSTS_FIRST_S
    assert failed >= INVALID_REPORTS_WITHOUT_ANOTHER
    assert waited >= INVALID_REPORTS_WITHOUT_ANOTHER_S


async def test_eight_reports_in_a_short_time_are_not_enough(job_pool, job_store: Storage):
    message = await _moving(job_pool, job_store, "runner-only", "runner-full")
    for _ in range(INVALID_REPORTS_WITHOUT_ANOTHER + 1):
        assert await _try_and_fail(job_store, message, "runner-only", checkpoint_valid=False)
        assert (await state(job_pool))["state"] == "cold"
        await job_pool.execute(
            "UPDATE agent_sandboxes SET last_activity_at = NOW() - INTERVAL '1 hour' "
            "WHERE id = 'asbx_restore'"
        )
    assert await _reports(job_pool) == {"runner-only": INVALID_REPORTS_WITHOUT_ANOTHER + 1}


@pytest.mark.parametrize("restored", [True, False])
async def test_a_checkpoint_that_could_be_read_clears_the_reports_against_it(
    job_pool, job_store: Storage, restored: bool
):
    """By a restore that works, and by one that read it whole and failed after that."""
    message = await _moving(job_pool, job_store, "runner-bad", "runner-good")
    assert await _try_and_fail(job_store, message, "runner-bad", checkpoint_valid=False)
    await age_restore_failure(job_pool, _wait(1))
    assert await _reports(job_pool) == {"runner-bad": 1}
    if restored:
        taken = await _take(job_store, message, "runner-good")
        assert taken is not None
        assert await job_store.sandbox.mark_thread_sandbox_running(
            **sandbox_fence(message, *taken),
            container_id="container-good",
            context_status="restored",
        )
    else:
        assert await _try_and_fail(job_store, message, "runner-good", checkpoint_valid=True)
        assert (await state(job_pool))["state"] == "cold"
    assert await _reports(job_pool) == {}


async def test_reports_from_before_the_chat_last_ran_do_not_count(job_pool, job_store: Storage):
    """The release before this one records a run without emptying them."""
    message = await _moving(job_pool, job_store, "runner-1", "runner-2")
    await job_pool.execute(
        "UPDATE agent_sandboxes SET restore_attempts = 0, checkpoint_invalid_reports = "
        """jsonb_build_object('runner-old', jsonb_build_object('first', 0, 'count', 3, """
        """'last', extract(epoch FROM NOW()))) WHERE id = 'asbx_restore'"""
    )
    assert await _try_and_fail(job_store, message, "runner-1", checkpoint_valid=False)
    assert (await state(job_pool))["state"] == "cold"
    assert await _reports(job_pool) == {"runner-1": 1}


@pytest.mark.parametrize("second", ["runner-2", "runner-1"])
async def test_reports_that_lie_days_apart_do_not_add_up(job_pool, job_store: Storage, second: str):
    """By another host, and by the same one, whose reports then begin again."""
    message = await _moving(job_pool, job_store, "runner-1", "runner-2")
    for failed in range(1, INVALID_REPORTS_WITHOUT_ANOTHER):
        assert await _try_and_fail(job_store, message, "runner-1", checkpoint_valid=False)
        await age_restore_failure(job_pool, _wait(failed) + RESTORE_OTHER_HOSTS_FIRST_S)
    await age_restore_failure(job_pool, INVALID_REPORTS_COUNT_FOR_S)
    assert await _try_and_fail(job_store, message, second, checkpoint_valid=False)
    assert (await state(job_pool))["state"] == "cold"
    assert (await _reports(job_pool))[second] == 1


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
    waiting = {
        "queued": 0,
        "unavailable": 0,
        "storage_low": 0,
        "restore_failing": 1,
        "host_removed": 0,
        "running": 0,
    }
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


async def _lost(pool: Any, store: Storage, **owner: str) -> dict:
    """A chat given up on after the only host reported its checkpoint invalid; its message."""
    message = await _moving(pool, store, "runner-only", **owner)
    for failed in range(1, INVALID_REPORTS_OF_ONE_HOST + 1):
        assert await _try_and_fail(store, message, "runner-only", checkpoint_valid=False)
        await age_restore_failure(pool, _wait(failed))
    assert (await state(pool))["state"] == "lost"
    # The runner reports how the turn ended.
    attempt = await pool.fetchrow(
        "SELECT id, lease_generation FROM agent_attempts WHERE status = 'running'"
    )
    assert await store.attempt_commands.transition(
        job_id=message["id"],
        attempt_id=attempt["id"],
        lease_generation=attempt["lease_generation"],
        to_state="failed",
    )
    return message


async def _return(pool: Any, store: Storage, **changes: Any) -> str:
    """An administrator lets the group be restored again, as reviewed just now."""
    group = await pool.fetchrow("SELECT * FROM agent_sandboxes WHERE id = 'asbx_restore'")
    return await store.sandbox.return_lost_to_checkpoint(
        **{
            "sandbox_id": "asbx_restore",
            "checkpoint_id": group["restore_checkpoint_id"],
            "generation": group["generation"],
            "container_id": group["container_id"],
            "last_activity_at": group["last_activity_at"],
            "actor_id": "admin:operator",
            "admin_ip": "127.0.0.1",
            **changes,
        }
    )


async def _next_message(pool: Any, message: dict) -> dict:
    following = await append_follow_up(
        pool, parent_job_id=message["id"], user_id="user-1", prompt="still there?"
    )
    assert following is not None
    return following


async def test_an_administrator_lets_a_lost_chat_be_restored_again(job_pool, job_store: Storage):
    message = await _lost(job_pool, job_store)
    with pytest.raises(Refused) as refused:
        await _next_message(job_pool, message)
    assert refused.value.type == "sandbox_context_lost"

    point = await job_store.sandbox.lost_restore_point(sandbox_id="asbx_restore")
    assert point is not None
    assert (point.checkpoint_id, point.version_id, point.size_bytes) == (
        "c" * 32,
        "version-1",
        4096,
    )
    assert await _return(job_pool, job_store) == "accepted"
    group = await state(job_pool)
    assert (group["state"], group["restore_attempts"]) == ("cold", 0)
    assert await _reports(job_pool) == {}
    assert await job_store.sandbox.lost_restore_point(sandbox_id="asbx_restore") is None

    # The next message restores it at once, on the host that had given up on it too.
    following = await _next_message(job_pool, message)
    taken = await _take(job_store, following, "runner-only")
    assert taken is not None
    assert await job_store.sandbox.mark_thread_sandbox_running(
        **sandbox_fence(following, *taken),
        container_id="container-again",
        context_status="restored",
    )
    assert (await state(job_pool))["state"] == "running"

    event = await job_pool.fetchrow(
        "SELECT source, actor_id, from_state, to_state FROM agent_sandbox_events "
        "WHERE event_type = 'admin_restore_allowed'"
    )
    assert tuple(event) == ("admin", "admin:operator", "lost", "cold")
    audit = await job_pool.fetchrow(
        "SELECT actor_id, target_user_id, details FROM agent_admin_audit_log "
        "WHERE action = 'agent.sandbox.restore_checkpoint'"
    )
    assert (audit["actor_id"], audit["target_user_id"]) == ("admin:operator", "user-1")
    assert json.loads(audit["details"])["checkpoint_id"] == "c" * 32


@pytest.mark.parametrize(
    ("change", "reviewed", "answer"),
    [
        ("SET state = 'cold'", {}, "not_lost"),
        ("SET deletion_state = 'pending'", {}, "deletion"),
        (
            "SET deletion_state = 'archived', deletion_archive_key = 'k', "
            "deletion_sha256 = repeat('a', 64), deletion_size_bytes = 1",
            {},
            "deletion",
        ),
        ("SET deletion_state = 'deleted', deletion_discard = TRUE", {}, "deletion"),
        ("SET deletion_state = 'failed'", {}, "accepted"),
        ("SET last_error = NULL", {"generation": 77}, "stale"),
        ("SET last_error = NULL", {"container_id": "container-new"}, "stale"),
        ("SET last_error = NULL", {"last_activity_at": datetime(2026, 1, 1, tzinfo=UTC)}, "stale"),
        ("SET last_error = NULL", {"checkpoint_id": "d" * 32}, "stale"),
        ("SET last_error = NULL", {"sandbox_id": "asbx_unknown"}, "not_found"),
        ("SET restore_checkpoint_id = NULL", {}, "no_checkpoint"),
        ("SET container_id = 'container-back'", {}, "no_checkpoint"),
    ],
)
async def test_only_a_lost_sandbox_as_reviewed_is_restored_again(
    job_pool, job_store: Storage, change: str, reviewed: dict, answer: str
):
    await _lost(job_pool, job_store)
    await job_pool.execute(f"UPDATE agent_sandboxes {change} WHERE id = 'asbx_restore'")
    before = await state(job_pool)
    assert await _return(job_pool, job_store, **reviewed) == answer
    if answer != "accepted":
        assert await state(job_pool) == before
        assert not await job_pool.fetchval(
            "SELECT COUNT(*) FROM agent_admin_audit_log "
            "WHERE action = 'agent.sandbox.restore_checkpoint'"
        )


@pytest.mark.parametrize(
    "change",
    [
        "SET state = 'superseded'",
        # Neither could be read back: no host is given a request for it.
        "SET object_key = 'cloud-agent/sandbox/v2/another.oci.tar'",
        "SET base_image = 'sandbox:local'",
    ],
)
async def test_a_checkpoint_no_host_could_restore_is_not_one(
    job_pool, job_store: Storage, change: str
):
    await _lost(job_pool, job_store)
    await job_pool.execute(f"UPDATE agent_sandbox_checkpoints {change}")
    assert await job_store.sandbox.lost_restore_point(sandbox_id="asbx_restore") is None
    assert await _return(job_pool, job_store) == "no_checkpoint"


@pytest.mark.parametrize(
    "ended",
    [
        "UPDATE agent_thread_sandbox_memberships SET context_status = 'lost'",
        "UPDATE agent_thread_sandbox_memberships SET native_state = 'lost'",
        "UPDATE agent_threads SET deleted_at = NOW()",
        "INSERT INTO agent_local_accounts (id, status, deleted_at) "
        f"VALUES ('{ACCOUNT}', 'deleted', NOW())",
    ],
)
async def test_a_sandbox_that_no_message_can_continue_is_not_restored(
    job_pool, job_store: Storage, ended: str
):
    """It would stay in its checkpoint for good, so it neither offers a restore nor holds the bucket."""
    await _lost(job_pool, job_store, user_id=ACCOUNT)
    settings = await job_store.host_pool.sandbox_archive_settings()
    seen = await job_store.admin_sandboxes.detail("asbx_restore")
    assert seen is not None and seen.sandbox.restorable
    await job_pool.execute(ended)

    seen = await job_store.admin_sandboxes.detail("asbx_restore")
    assert seen is not None and not seen.sandbox.restorable
    assert await _return(job_pool, job_store) == "no_session"
    assert (await state(job_pool))["state"] == "lost"
    assert await job_store.host_pool.set_sandbox_archive_settings(
        expected_revision=settings["revision"],
        settings=archive_settings(s3_uri="s3://example-archives/cloud-agent/sandbox"),
        **BY_ADMIN,
    )


@pytest.mark.parametrize("first", ["return", "delete"])
async def test_a_return_and_a_deletion_at_the_same_moment(job_pool, job_store: Storage, first: str):
    """The one that locks the sandbox first decides, and the other changes nothing."""
    await _lost(job_pool, job_store)
    group = await job_pool.fetchrow("SELECT * FROM agent_sandboxes WHERE id = 'asbx_restore'")
    calls = {
        "return": lambda: _return(job_pool, job_store),
        "delete": lambda: job_store.sandbox.request_admin_delete(
            sandbox_id="asbx_restore",
            generation=group["generation"],
            container_id=None,
            last_activity_at=group["last_activity_at"],
            actor_id="admin:operator",
            admin_ip="127.0.0.1",
            discard=True,
        ),
    }
    second = "delete" if first == "return" else "return"
    tasks: dict[str, asyncio.Task[str]] = {}
    async with job_pool.acquire() as blocker:
        try:
            async with blocker.transaction():
                await blocker.execute(
                    "SELECT id FROM agent_sandboxes WHERE id = 'asbx_restore' FOR UPDATE"
                )
                tasks[first] = asyncio.create_task(calls[first]())
                ahead = await waiting_on(
                    job_pool, await blocker.fetchval("SELECT pg_backend_pid()")
                )
                tasks[second] = asyncio.create_task(calls[second]())
                await waiting_on(job_pool, ahead)
            answers = {
                name: await asyncio.wait_for(task, timeout=10) for name, task in tasks.items()
            }
        finally:
            for task in tasks.values():
                await settle_task(task)

    after = await job_pool.fetchrow("SELECT * FROM agent_sandboxes WHERE id = 'asbx_restore'")
    if first == "return":
        assert answers == {"return": "accepted", "delete": "stale"}
        assert (after["state"], after["deletion_state"]) == ("cold", "none")
    else:
        assert answers == {"delete": "accepted", "return": "deletion"}
        assert (after["state"], after["deletion_state"]) == ("lost", "pending")

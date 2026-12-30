"""Why one turn waits, against real rows and the real claim.

Every cause is checked beside the claim it speaks for: while a host keeps a turn waiting, that host's
claim finds nothing, and once the cause is gone it takes the turn.
"""

from __future__ import annotations

from dataclasses import asdict
from datetime import timedelta
from typing import TYPE_CHECKING

import pytest
from tests.support.agent_jobs import create_job
from tests.support.follow_ups import append_follow_up
from tests.support.local_accounts import LOCAL_SECRET, make_account
from tests.support.sandbox_restores import (
    RESTORE_HOST,
    claim_on_host,
    covered,
    enable_archives,
    enrol_host,
    reserve,
    sandbox_fence,
    settled_stopped_group,
)

from cloud_agent.application.turns.turn_wait import its_server_is_full
from cloud_agent.domain.turn_wait import why_turn_waits
from cloud_agent_shared.sandbox_restore import RESTORE_FAILED_RELEASE_REASON
from cloud_agent_shared.shared_protocol import (
    DISK_FULL_RELEASE_REASON,
    SANDBOX_MANAGER_UNAVAILABLE,
    SANDBOX_STOPPED,
)

if TYPE_CHECKING:
    from typing import Any

    from cloud_agent.storage.assembly import Storage

pytestmark = [pytest.mark.dbtest, pytest.mark.asyncio]

#: The sandbox that the helpers make for a chat.
SANDBOX = "asbx_restore"
LOW = "new sandbox allocation declined: 900 MiB available"

ON_A = {"host": "runner-a", "physical_host": "runner-a"}
ONLY_A = {"said_of": "only", **ON_A}
NEAREST_A = {"said_of": "nearest", **ON_A}


async def _message(pool: Any, job: dict[str, Any]) -> dict[str, Any]:
    message = await append_follow_up(
        pool, parent_job_id=job["id"], user_id=job["user_id"], prompt="go on"
    )
    assert message is not None
    return message


async def _wait(
    store: Storage, job: dict[str, Any], *, cap: int = 0, release: str = ""
) -> dict[str, Any] | None:
    """The turn's cause and what is said about it, without what is not."""
    turn = await store.host_pool.waiting_turn(
        job_id=job["id"], expected_deployment_sha=release, max_running_turns_per_user=cap
    )
    assert turn is not None
    wait = why_turn_waits(turn)
    if wait is None:
        return None
    return {name: value for name, value in asdict(wait).items() if value is not None}


async def _sql(pool: Any, statement: str) -> None:
    await pool.execute(statement)


_ON_A = "WHERE host = 'runner-a'"

#: What keeps the one host of a chat from its next turn, and how it is put right.
_OF_ITS_SERVER = {
    "server_offline": (
        f"UPDATE agent_runner_hosts SET last_heartbeat_at = NOW() - INTERVAL '1 hour', "
        f"status = 'offline' {_ON_A}",
        f"UPDATE agent_runner_hosts SET last_heartbeat_at = NOW(), status = 'online' {_ON_A}",
    ),
    "server_draining": (
        f"UPDATE agent_runner_hosts SET status = 'draining' {_ON_A}",
        f"UPDATE agent_runner_hosts SET status = 'online' {_ON_A}",
    ),
    "server_held": (
        "INSERT INTO agent_compute_allocations (id, name, provider_id, mode, management_mode, "
        "configuration, deployment_profile, policy) "
        "VALUES ('one', 'one', 'cloudlab', 'provision', 'manage', '{}', '{}', '{}'); "
        "INSERT INTO agent_host_admission_holds (host, allocation_id, purpose, source_id, scope) "
        "VALUES ('runner-a', 'one', 'retirement', 'one', 'all_claims')",
        "DELETE FROM agent_host_admission_holds",
    ),
    "server_not_ready": (
        f"UPDATE agent_runner_hosts SET sandbox_archive_settings_applied_revision = 0 {_ON_A}",
        f"UPDATE agent_runner_hosts SET sandbox_archive_settings_applied_revision = 1 {_ON_A}",
    ),
    "server_full": (
        f"UPDATE agent_runner_hosts SET slots_used = 8 {_ON_A}",
        f"UPDATE agent_runner_hosts SET slots_used = 0 {_ON_A}",
    ),
    "sandbox_busy": (
        "UPDATE agent_sandboxes SET stop_requested_at = NOW()",
        "UPDATE agent_sandboxes SET stop_requested_at = NULL",
    ),
}


@pytest.mark.parametrize("cause", list(_OF_ITS_SERVER))
async def test_a_chat_waits_for_its_own_server(job_pool, job_store: Storage, cause: str):
    """Another server with room is no help, and the claim agrees before and after."""
    job, _ = await settled_stopped_group(job_pool, job_store)
    await enrol_host(job_store, "runner-b", RESTORE_HOST)
    message = await _message(job_pool, job)
    happens, ends = _OF_ITS_SERVER[cause]

    async def told_that_it_is_full(user_id: str) -> bool:
        return await its_server_is_full(job_store, job_id=message["id"], user_id=user_id)

    await _sql(job_pool, happens)
    assert await told_that_it_is_full(message["user_id"]) is (cause == "server_full")
    assert not await told_that_it_is_full("someone-else")
    said = {"cause": cause}
    if cause == "sandbox_busy":
        said |= {"sandbox_id": SANDBOX}
    else:
        said |= ONLY_A
    if cause == "server_full":
        said |= {"slots_used": 8, "slots": 8}
    assert await _wait(job_store, message) == said
    for host in ("runner-a", "runner-b"):
        assert await claim_on_host(job_store, host, RESTORE_HOST) is None

    await _sql(job_pool, ends)
    assert await _wait(job_store, message) == {"cause": "unknown"}
    assert not await told_that_it_is_full(message["user_id"])
    claim = await claim_on_host(job_store, "runner-a", RESTORE_HOST)
    assert claim is not None and claim["id"] == message["id"]


async def test_a_server_that_was_removed_or_forgotten_is_named(job_pool, job_store: Storage):
    job, _ = await settled_stopped_group(job_pool, job_store)
    message = await _message(job_pool, job)

    async def told_to_its_owner() -> bool:
        return await job_store.host_pool.waits_for_removed_host(
            job_id=message["id"], user_id=message["user_id"]
        )

    assert not await told_to_its_owner()
    await _sql(job_pool, f"UPDATE agent_runner_hosts SET status = 'disabled' {_ON_A}")
    assert await told_to_its_owner()
    assert await _wait(job_store, message) == {"cause": "server_removed", **ONLY_A}
    await _sql(job_pool, "DELETE FROM agent_runner_hosts")
    assert await _wait(job_store, message) == {
        "cause": "server_removed",
        "said_of": "only",
        "host": "runner-a",
    }
    assert await told_to_its_owner()


async def test_a_new_task_waits_for_the_server_nearest_to_taking_it(job_pool, job_store: Storage):
    """Each step brings one of three servers nearer, and the cause follows it."""
    await enable_archives(job_store)
    task = await create_job(job_store)
    none_online = {"cause": "server_offline", "said_of": "every"}
    assert await _wait(job_store, task) == none_online, "there is none"
    for host in ("runner-a", "runner-b", "runner-c"):
        await enrol_host(job_store, host, RESTORE_HOST)
    await _sql(
        job_pool,
        "UPDATE agent_runner_hosts SET status = 'offline', last_heartbeat_at = NULL",
    )
    assert await _wait(job_store, task) == none_online

    async def at_a(change: str) -> dict[str, Any] | None:
        await _sql(job_pool, f"UPDATE agent_runner_hosts SET {change} {_ON_A}")
        return await _wait(job_store, task)

    assert await at_a("status = 'draining', last_heartbeat_at = NOW()") == {
        "cause": "server_draining",
        **NEAREST_A,
    }
    # The room decides before the slots do, as at a claim.
    short = f"status = 'online', slots_used = 8, new_sandbox_error = '{LOW}'"
    assert await at_a(short) == {"cause": "server_short_of_room", **NEAREST_A}
    assert await claim_on_host(job_store, "runner-a", RESTORE_HOST, storage_low=True) is None
    full = {"cause": "server_full", "slots_used": 8, "slots": 8}
    assert await at_a("new_sandbox_error = NULL") == {**full, **NEAREST_A}
    assert await claim_on_host(job_store, "runner-a", RESTORE_HOST) is None
    # Every one of them is full, one of them past a limit that was lowered.
    await _sql(
        job_pool,
        "UPDATE agent_runner_hosts SET status = 'online', last_heartbeat_at = NOW(), "
        "slots_used = 3, slots_desired = 2 WHERE host = 'runner-b'; "
        "UPDATE agent_runner_hosts SET status = 'disabled' WHERE host = 'runner-c'",
    )
    assert await _wait(job_store, task) == {
        **full,
        "said_of": "every",
        "slots_used": 11,
        "slots": 10,
    }

    assert await at_a("slots_used = 7") == {"cause": "unknown"}
    claim = await claim_on_host(job_store, "runner-a", RESTORE_HOST)
    assert claim is not None and claim["id"] == task["id"]


async def test_a_new_task_needs_a_server_of_this_release(job_pool, job_store: Storage):
    job, _ = await settled_stopped_group(job_pool, job_store)
    message = await _message(job_pool, job)
    task = await create_job(job_store, task_prompt="another")

    assert await _wait(job_store, task, release="newer") == {
        "cause": "server_outdated",
        "said_of": "every",
    }
    assert await _wait(job_store, task, release="test-deployment") == {"cause": "unknown"}
    assert await _wait(job_store, message, release="newer") == {"cause": "unknown"}, (
        "a chat goes on where it is"
    )


async def test_a_new_task_waits_for_the_server_new_tasks_are_pinned_to(
    job_pool, job_store: Storage
):
    await enable_archives(job_store)
    for host in ("runner-a", "runner-b"):
        await enrol_host(job_store, host, RESTORE_HOST)
    task = await create_job(job_store)
    await _sql(job_pool, "UPDATE agent_runner_policy SET active_host = 'runner-a' WHERE id")
    await _sql(job_pool, f"UPDATE agent_runner_hosts SET new_sandbox_error = '{LOW}' {_ON_A}")

    assert await _wait(job_store, task) == {"cause": "server_short_of_room", **ONLY_A}
    assert await claim_on_host(job_store, "runner-b", RESTORE_HOST) is None


async def test_a_task_that_no_server_may_isolate_waits_for_one(job_pool, job_store: Storage):
    await enable_archives(job_store)
    await enrol_host(job_store, "runner-a", RESTORE_HOST)
    task = await create_job(job_store, execution_profile="untrusted-kata-v1")
    without = {"cause": "server_without_isolation"}
    assert await _wait(job_store, task) == {**without, "said_of": "every"}
    assert await claim_on_host(job_store, "runner-a", RESTORE_HOST) is None

    await _sql(job_pool, "UPDATE agent_runner_policy SET active_host = 'runner-a' WHERE id")
    assert await _wait(job_store, task) == {**without, **ONLY_A}


async def test_a_turn_waits_for_the_server_that_could_take_its_sandbox_from_a_silent_one(
    job_pool, job_store: Storage
):
    """Another server may restore the sandbox by now, so its own is not the only one."""
    job, _ = await covered(job_pool, job_store)
    message = await _message(job_pool, job)
    await enrol_host(job_store, "runner-b", RESTORE_HOST)
    await _sql(job_pool, "UPDATE agent_runner_hosts SET slots_used = 8 WHERE host = 'runner-b'")

    async def silent_for(minutes: int) -> dict[str, Any] | None:
        await _sql(
            job_pool,
            "UPDATE agent_runner_hosts SET status = 'offline', "
            f"last_heartbeat_at = NOW() - INTERVAL '{minutes} minutes' {_ON_A}",
        )
        return await _wait(job_store, message)

    assert await silent_for(29) == {"cause": "server_offline", **ONLY_A}
    # Without archives nothing is restored, so it stays the only one.
    archives = (
        "UPDATE agent_runner_policy SET sandbox_archive_settings = "
        "jsonb_set(sandbox_archive_settings, '{{enabled}}', '{}') WHERE id"
    )
    await _sql(job_pool, archives.format("false"))
    assert await silent_for(31) == {"cause": "server_offline", **ONLY_A}
    await _sql(job_pool, archives.format("true"))
    assert await silent_for(31) == {
        "cause": "server_full",
        "said_of": "nearest",
        "host": "runner-b",
        "physical_host": "runner-b",
        "slots_used": 8,
        "slots": 8,
    }
    assert await claim_on_host(job_store, "runner-b", RESTORE_HOST) is None

    await _sql(job_pool, "UPDATE agent_runner_hosts SET slots_used = 0")
    assert await _wait(job_store, message) == {"cause": "unknown"}
    claim = await claim_on_host(job_store, "runner-b", RESTORE_HOST)
    assert claim is not None and claim["id"] == message["id"]


async def test_a_saved_sandbox_waits_for_its_next_restore(job_pool, job_store: Storage):
    job, _ = await covered(job_pool, job_store)
    message = await _message(job_pool, job)
    await enrol_host(job_store, "runner-b", RESTORE_HOST)
    await _sql(
        job_pool,
        "UPDATE agent_sandboxes SET state = 'cold', container_id = NULL, restore_attempts = 1, "
        "last_activity_at = NOW()",
    )
    assert await _wait(job_store, message) == {
        "cause": "restore_failed",
        "sandbox_id": SANDBOX,
    }
    assert await claim_on_host(job_store, "runner-b", RESTORE_HOST) is None

    # Due again, but the server it failed on leaves it to another for a while.
    await _sql(job_pool, "UPDATE agent_sandboxes SET last_activity_at = NOW() - INTERVAL '1m'")
    await _sql(
        job_pool, "UPDATE agent_runner_hosts SET status = 'draining' WHERE host <> 'runner-a'"
    )
    assert await _wait(job_store, message) == {"cause": "unknown"}, "there is no other"
    await _sql(
        job_pool,
        "UPDATE agent_runner_hosts SET status = 'online', "
        "sandbox_archive_settings_applied_revision = 0 WHERE host <> 'runner-a'",
    )
    assert await _wait(job_store, message) == {
        "cause": "restore_failed",
        "sandbox_id": SANDBOX,
        **NEAREST_A,
    }
    assert await claim_on_host(job_store, "runner-a", RESTORE_HOST) is None

    await _sql(job_pool, "UPDATE agent_sandboxes SET last_activity_at = NOW() - INTERVAL '1 day'")
    await _sql(
        job_pool,
        f"UPDATE agent_runner_hosts SET new_sandbox_error = '{LOW}', "
        "sandbox_archive_settings_applied_revision = 1",
    )
    assert await _wait(job_store, message) == {"cause": "server_short_of_room", "said_of": "every"}
    await _sql(
        job_pool,
        "UPDATE agent_runner_policy SET sandbox_archive_settings = "
        "jsonb_set(sandbox_archive_settings, '{enabled}', 'false') WHERE id",
    )
    assert await _wait(job_store, message) == {"cause": "archives_off", "sandbox_id": SANDBOX}
    assert await claim_on_host(job_store, "runner-b", RESTORE_HOST) is None


async def test_the_earlier_turn_comes_before_the_account_and_the_server(
    job_pool, job_store: Storage
):
    """Which of several causes is said: what holds on every server, then the server."""
    job, _ = await settled_stopped_group(job_pool, job_store)
    first = await _message(job_pool, job)
    second = await _message(job_pool, first)
    third = await _message(job_pool, second)
    running = await create_job(job_store, task_prompt="another task")
    await job_pool.execute("UPDATE agent_jobs SET state = 'running' WHERE id = $1", running["id"])
    await _sql(job_pool, f"UPDATE agent_runner_hosts SET status = 'draining' {_ON_A}")

    earlier = {"id": first["id"], "turn_no": first["turn_no"], "state": "queued"}
    for later in (second, third):
        assert await _wait(job_store, later, cap=1) == {
            "cause": "earlier_turn",
            "earlier": earlier,
        }
    limited = {"cause": "account_limit", "running_turns": 1, "turn_limit": 1, "own_limit": False}
    assert await _wait(job_store, first, cap=1) == limited
    assert (await _wait(job_store, first, cap=2) or {})["cause"] == "server_draining"
    # Another account's turns are no part of it.
    await job_pool.execute("UPDATE agent_jobs SET state = 'cancelled' WHERE id = $1", running["id"])
    other = await create_job(job_store, user_id="user-2")
    await job_pool.execute("UPDATE agent_jobs SET state = 'running' WHERE id = $1", other["id"])
    assert (await _wait(job_store, first, cap=1) or {})["cause"] == "server_draining"


async def test_an_accounts_own_limit_is_told_from_the_deployments(
    job_pool, job_store: Storage, monkeypatch
):
    monkeypatch.setenv("AGENT_LOCAL_SESSION_SECRET", LOCAL_SECRET)
    await enable_archives(job_store)
    await enrol_host(job_store, "runner-a", RESTORE_HOST)
    ada = await make_account(job_store, "ada@example.edu", admission="approved")
    running, waiting = [await create_job(job_store, user_id=ada) for _ in range(2)]
    await job_pool.execute("UPDATE agent_jobs SET state = 'running' WHERE id = $1", running["id"])
    await _sql(job_pool, "UPDATE agent_local_accounts SET max_running_turns = 1")
    assert await _wait(job_store, waiting, cap=5) == {
        "cause": "account_limit",
        "running_turns": 1,
        "turn_limit": 1,
        "own_limit": True,
    }


async def test_a_turn_that_was_given_back_says_by_whom_and_why(job_pool, job_store: Storage):
    await enable_archives(job_store)
    await enrol_host(job_store, "runner-a", RESTORE_HOST)
    await enrol_host(job_store, "runner-b", RESTORE_HOST)
    task = await create_job(job_store)
    # By one server first, and then by the other, which is the one that counts.
    for host, reason in (("runner-b", "sandbox_busy"), ("runner-a", DISK_FULL_RELEASE_REASON)):
        await _sql(job_pool, "UPDATE agent_jobs SET claim_retry_at = NULL")
        claim = await claim_on_host(job_store, host, RESTORE_HOST)
        assert claim is not None
        assert await job_store.attempt_commands.release_claim(
            job_id=task["id"],
            attempt_id=claim["attempt_id"],
            lease_generation=claim["lease_generation"],
            reason=reason,
            retry_after_seconds=30,
        )
    given_back = {"cause": "handed_back", **ON_A, "reason": DISK_FULL_RELEASE_REASON}
    waited = await _wait(job_store, task)
    assert waited is not None and waited.pop("retry_at") is not None
    assert waited == given_back
    assert await claim_on_host(job_store, "runner-a", RESTORE_HOST) is None

    # Offered again: no longer until when, and only while nothing else keeps it.
    await _sql(job_pool, "UPDATE agent_jobs SET claim_retry_at = NOW() - INTERVAL '1 second'")
    assert await _wait(job_store, task) == given_back
    await _sql(job_pool, "UPDATE agent_runner_hosts SET status = 'draining'")
    assert await _wait(job_store, task) == {"cause": "server_draining", "said_of": "every"}


async def _cannot_start(
    pool: Any, store: Storage, task: dict[str, Any], reason: str
) -> dict[str, Any] | None:
    """The turn's cause once ``runner-a`` took it and gave it back, for as long as the rules say.

    ``retry_at`` is given as the time since then.
    """
    await _sql(pool, "UPDATE agent_jobs SET claim_retry_at = NULL")
    claim = await claim_on_host(store, "runner-a", RESTORE_HOST)
    assert claim is not None and claim["id"] == task["id"]
    assert await store.attempt_commands.release_claim(
        job_id=task["id"],
        attempt_id=claim["attempt_id"],
        lease_generation=claim["lease_generation"],
        reason=reason,
    )
    wait = await _wait(store, task)
    if wait is not None and "retry_at" in wait:
        wait["retry_at"] -= await pool.fetchval(
            "SELECT finished_at FROM agent_attempts WHERE id = $1", claim["attempt_id"]
        )
    return wait


def _after(seconds: float) -> Any:
    return pytest.approx(timedelta(seconds=seconds), abs=timedelta(seconds=2))


async def test_a_turn_that_could_not_start_says_when_it_is_tried_again(
    job_pool, job_store: Storage
):
    """As the control plane decides, which waits longer for a sandbox manager that stays away."""
    await enable_archives(job_store)
    await enrol_host(job_store, "runner-a", RESTORE_HOST)
    task = await create_job(job_store)
    given_back = {"cause": "handed_back", **ON_A}
    for reason, wait_s in (
        *((SANDBOX_MANAGER_UNAVAILABLE, wait_s) for wait_s in (30, 60, 120, 240, 240)),
        (SANDBOX_STOPPED, 30),
        ("credential_unavailable", 30),
    ):
        wait = await _cannot_start(job_pool, job_store, task, reason)
        assert wait == {**given_back, "reason": reason, "retry_at": _after(wait_s)}
    # Refused its place there, it is offered at once, and a claim asks what the refusal asked.
    assert await _cannot_start(job_pool, job_store, task, "host_not_online") == {"cause": "unknown"}

    # On its last attempt it fails instead, and waits no more.
    claim = await claim_on_host(job_store, "runner-a", RESTORE_HOST)
    assert claim is not None
    assert await job_store.attempt_commands.transition(
        job_id=task["id"],
        attempt_id=claim["attempt_id"],
        lease_generation=claim["lease_generation"],
        to_state="failed",
        detail="The sandbox stopped.",
    )
    assert await _wait(job_store, task) is None


async def test_a_turn_whose_restore_failed_is_tried_again_once_the_next_one_is_due(
    job_pool, job_store: Storage
):
    job, _ = await covered(job_pool, job_store)
    message = await _message(job_pool, job)
    await _sql(job_pool, "UPDATE agent_sandboxes SET state = 'cold', container_id = NULL")
    for wait_s in (30, 300, 1800, 1800):
        wait = await _cannot_start(job_pool, job_store, message, RESTORE_FAILED_RELEASE_REASON)
        assert wait == {
            "cause": "handed_back",
            **ON_A,
            "reason": RESTORE_FAILED_RELEASE_REASON,
            "retry_at": _after(wait_s),
        }
        # Offered again by the turn's own wait, it still waits for the restore.
        await _sql(job_pool, "UPDATE agent_jobs SET claim_retry_at = NOW()")
        assert await claim_on_host(job_store, "runner-a", RESTORE_HOST) is None
        await _sql(
            job_pool,
            "UPDATE agent_sandboxes SET last_activity_at = NOW() - INTERVAL '1 hour'",
        )


async def test_a_turn_waits_until_its_agent_has_the_message(job_pool, job_store: Storage):
    await enable_archives(job_store)
    await enrol_host(job_store, "runner-a", RESTORE_HOST)
    task = await create_job(job_store)
    claim = await claim_on_host(job_store, "runner-a", RESTORE_HOST)
    assert claim is not None
    assert await _wait(job_store, task) == {"cause": "starting", **ON_A}
    # Stopped before it began, it starts no more.
    await _sql(job_pool, "UPDATE agent_jobs SET cancel_requested = TRUE")
    assert await _wait(job_store, task) is None
    await _sql(job_pool, "UPDATE agent_jobs SET cancel_requested = FALSE")

    await _sql(job_pool, "UPDATE agent_attempts SET waiting_for_sign_in = TRUE")
    assert await _wait(job_store, task) == {"cause": "sign_in"}
    await _sql(job_pool, "UPDATE agent_attempts SET waiting_for_sign_in = FALSE")

    sandbox = await reserve(job_store, task, claim, "runner-a")
    assert await _wait(job_store, task) == {"cause": "starting", **ON_A}
    residency = await job_store.residency.establish_residency(
        thread_id=task["thread_id"],
        attempt_id=claim["attempt_id"],
        lease_generation=claim["lease_generation"],
        host="runner-a",
        sandbox_id=sandbox["sandbox_id"],
        ttl_seconds=1800,
    )
    assert residency is not None
    fence = sandbox_fence(task, claim, sandbox)
    assert await job_store.sandbox.mark_thread_sandbox_running(
        **fence, container_id="container-aa", context_status="new"
    )
    assert await job_store.sandbox.admit_thread_sandbox_turn(
        **fence, residency_generation=residency["generation"], job_id=task["id"]
    )
    assert await _wait(job_store, task) is None

    # Its agent has answered, and the turn is saved before it ends.
    assert await job_store.sandbox.settle_thread_sandbox(
        **fence,
        residency_generation=residency["generation"],
        job_id=task["id"],
        context_status="live",
        native_session_id="native",
        idle_timeout_seconds=15,
        base_sha=task["base_sha"],
    )
    assert await _wait(job_store, task) is None


async def test_a_restore_is_told_from_a_start(job_pool, job_store: Storage):
    job, _ = await covered(job_pool, job_store)
    message = await _message(job_pool, job)
    await _sql(job_pool, "UPDATE agent_sandboxes SET state = 'cold', container_id = NULL")
    claim = await claim_on_host(job_store, "runner-a", RESTORE_HOST)
    assert claim is not None and claim["id"] == message["id"]
    restoring = {"cause": "restoring", **ON_A, "sandbox_id": SANDBOX}
    assert await _wait(job_store, message) == restoring
    # Another chat's turn restores it.
    await _sql(job_pool, "UPDATE agent_sandboxes SET restore_attempt_id = NULL")
    assert await _wait(job_store, message) == {"cause": "starting", **ON_A}


async def test_a_turn_waits_while_its_sandbox_is_restored_for_another_chat(
    job_pool, job_store: Storage
):
    job, _ = await covered(job_pool, job_store)
    message = await _message(job_pool, job)
    await _sql(
        job_pool,
        "UPDATE agent_sandboxes SET state = 'restoring', container_id = NULL",
    )
    assert await _wait(job_store, message) == {"cause": "sandbox_busy", "sandbox_id": SANDBOX}
    assert await claim_on_host(job_store, "runner-a", RESTORE_HOST) is None


async def test_a_later_turn_of_a_task_without_a_sandbox_has_no_known_cause(
    job_pool, job_store: Storage
):
    """Its context is gone, so no claim starts it anew, and no server is what it waits for."""
    parent, _ = await settled_stopped_group(job_pool, job_store)
    task = await _message(job_pool, parent)
    await _sql(job_pool, "DELETE FROM agent_thread_sandbox_memberships")
    await _sql(job_pool, f"UPDATE agent_runner_hosts SET slots_used = 8 {_ON_A}")
    assert await _wait(job_store, task) == {"cause": "unknown"}
    await _sql(job_pool, f"UPDATE agent_runner_hosts SET slots_used = 0 {_ON_A}")
    assert await claim_on_host(job_store, "runner-a", RESTORE_HOST) is None

    # One that never began leaves nothing behind.
    await job_pool.execute("UPDATE agent_jobs SET state = 'failed' WHERE id = $1", parent["id"])
    await _sql(job_pool, f"UPDATE agent_runner_hosts SET slots_used = 8 {_ON_A}")
    assert (await _wait(job_store, task) or {})["cause"] == "server_full"


async def test_a_turn_that_no_server_will_be_handed_has_no_known_cause(
    job_pool, job_store: Storage
):
    """A sweep ends it, so what keeps the servers is not why it waits."""
    job, _ = await settled_stopped_group(job_pool, job_store)
    message = await _message(job_pool, job)
    await _sql(job_pool, f"UPDATE agent_runner_hosts SET slots_used = 8 {_ON_A}")
    await _sql(job_pool, "UPDATE agent_thread_sandbox_memberships SET context_status = 'lost'")
    assert await _wait(job_store, message) == {"cause": "unknown"}


async def test_a_turn_that_ended_or_is_not_there_waits_for_nothing(job_pool, job_store: Storage):
    job, _ = await settled_stopped_group(job_pool, job_store)
    assert await _wait(job_store, job) is None
    assert (
        await job_store.host_pool.waiting_turn(
            job_id="none", expected_deployment_sha="", max_running_turns_per_user=0
        )
        is None
    )

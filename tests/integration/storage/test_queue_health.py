"""Real queue/host rows distinguish a stranded queue from normal ordering."""

from __future__ import annotations

import asyncio
from contextlib import asynccontextmanager
from typing import Any

import pytest
from tests.support.agent_jobs import (
    SHARED_HOST_CAPABILITIES as _SHARED_HOST_CAPABILITIES,
    create_job as _create_job,
    reserve_shared_chat as _reserve_shared_chat,
    shared_claim_attestation as _shared_claim_attestation,
)
from tests.support.audit import BY_ADMIN
from tests.support.follow_ups import append_follow_up
from tests.support.queue_health import enrol_host as _host, owned_host as _owned_host
from tests.support.sandbox_restores import covered

from cloud_agent.schemas.goals import GoalInput
from cloud_agent.settings import number_setting
from cloud_agent.storage.repositories.host_pool import PostgresHostPoolRepository
from cloud_agent_host.container.sandbox import KATA_RUNTIME

pytestmark = [pytest.mark.dbtest, pytest.mark.asyncio]

#: The queue age the queue monitor reads and hands the health query.
QUEUE_ALERT_AFTER_S = number_setting("queue_alert_after_s")

# AWS's documented example key pair, which no account accepts.
_ACCESS_KEY_ID = "AKIAIOSFODNN7EXAMPLE"
_SECRET_ACCESS_KEY = "wJalrXUtnFEMI/K7MDENG/bPxRfiCYEXAMPLEKEY"


async def _age(pool):
    await pool.execute("UPDATE agent_jobs SET updated_at = NOW() - INTERVAL '11 minutes'")


class _PauseAfterAutoscalingJobsConnection:
    """Pause one observation after its job query has established a snapshot."""

    def __init__(self, conn: Any, *, jobs_read: asyncio.Event, resume: asyncio.Event) -> None:
        self._conn = conn
        self._jobs_read = jobs_read
        self._resume = resume

    def __getattr__(self, name: str) -> Any:
        return getattr(self._conn, name)

    async def fetch(self, query: str, *args: Any, **kwargs: Any) -> Any:
        rows = await self._conn.fetch(query, *args, **kwargs)
        if "SELECT t.execution_profile" in query:
            self._jobs_read.set()
            await self._resume.wait()
        return rows


class _AutoscalingObservationBarrierPool:
    """Delegate to the real pool while wrapping only the observation connection."""

    def __init__(self, pool: Any, *, jobs_read: asyncio.Event, resume: asyncio.Event) -> None:
        self._pool = pool
        self._jobs_read = jobs_read
        self._resume = resume

    @asynccontextmanager
    async def acquire(self):
        async with self._pool.acquire() as conn:
            yield _PauseAfterAutoscalingJobsConnection(
                conn,
                jobs_read=self._jobs_read,
                resume=self._resume,
            )


async def test_queue_health_ignores_new_jobs_and_blocked_followups(job_pool, job_store):
    parent = await _create_job(job_store)
    await append_follow_up(
        job_pool,
        parent_job_id=parent["id"],
        user_id=parent["user_id"],
        prompt="Later",
    )
    assert (
        await job_store.host_pool.queue_health(
            expected_deployment_sha="test-deployment", queue_alert_after_s=QUEUE_ALERT_AFTER_S
        )
    )["queued"] == 0
    await _age(job_pool)
    assert await job_store.host_pool.queue_health(
        expected_deployment_sha="test-deployment", queue_alert_after_s=QUEUE_ALERT_AFTER_S
    ) == {
        "queued": 1,
        "unavailable": 1,
        "storage_low": 0,
        "restore_failing": 0,
        "host_removed": 0,
        "running": 0,
    }
    await job_pool.execute(
        "UPDATE agent_jobs SET cancel_requested = TRUE WHERE id = $1", parent["id"]
    )
    assert (
        await job_store.host_pool.queue_health(
            expected_deployment_sha="test-deployment", queue_alert_after_s=QUEUE_ALERT_AFTER_S
        )
    )["queued"] == 0


async def test_missing_stale_wrong_generation_and_wrong_pin_are_not_serving(job_pool, job_store):
    await _create_job(job_store, execution_profile="untrusted-kata-v1")
    await _age(job_pool)
    await _host(job_store)
    assert (
        await job_store.host_pool.queue_health(
            expected_deployment_sha="test-deployment", queue_alert_after_s=QUEUE_ALERT_AFTER_S
        )
    )["unavailable"] == 0
    assert (
        await job_store.host_pool.queue_health(
            expected_deployment_sha="different", queue_alert_after_s=QUEUE_ALERT_AFTER_S
        )
    )["unavailable"] == 1
    await job_store.host_pool.register_host(
        host="other", credential_hash="other-test", slots_total=3
    )
    await job_pool.execute("UPDATE agent_runner_policy SET active_host = 'other' WHERE id")
    assert (
        await job_store.host_pool.queue_health(
            expected_deployment_sha="test-deployment", queue_alert_after_s=QUEUE_ALERT_AFTER_S
        )
    )["unavailable"] == 1


async def test_archive_policy_revision_is_part_of_queue_health_serving_capacity(
    job_pool, job_store
):
    await _create_job(job_store)
    await _age(job_pool)
    await _host(job_store)
    policy = {
        "enabled": True,
        "region": "us-east-1",
        "kms_key_arn": (
            "arn:aws:kms:us-east-1:123456789012:key/00000000-0000-0000-0000-000000000000"
        ),
        "expected_bucket_owner": "123456789012",
        "max_archive_bytes": 2 * 1024**3,
        "multipart_threshold_bytes": 8 * 1024**2,
        "multipart_part_bytes": 8 * 1024**2,
    }
    first = await job_store.host_pool.set_sandbox_archive_settings(
        expected_revision=0, settings=policy, **BY_ADMIN
    )
    assert first is not None and first["revision"] == 1
    assert (
        await job_store.host_pool.queue_health(
            expected_deployment_sha="test-deployment", queue_alert_after_s=QUEUE_ALERT_AFTER_S
        )
    )["unavailable"] == 1

    await job_store.host_pool.record_host_heartbeat(
        host="runner-a",
        credential_hash="test",
        capabilities=[*_SHARED_HOST_CAPABILITIES],
        sandbox_archive_settings_applied_revision=1,
    )
    assert (
        await job_store.host_pool.queue_health(
            expected_deployment_sha="test-deployment", queue_alert_after_s=QUEUE_ALERT_AFTER_S
        )
    )["unavailable"] == 0

    second = await job_store.host_pool.set_sandbox_archive_settings(
        expected_revision=1, settings={**policy, "max_archive_bytes": 1024**3}, **BY_ADMIN
    )
    assert second is not None and second["revision"] == 2
    assert (
        await job_store.host_pool.queue_health(
            expected_deployment_sha="test-deployment", queue_alert_after_s=QUEUE_ALERT_AFTER_S
        )
    )["unavailable"] == 1

    await job_pool.execute(
        "UPDATE agent_runner_policy SET sandbox_archive_settings = '{\"enabled\": true}'::jsonb"
    )
    await job_store.host_pool.record_host_heartbeat(
        host="runner-a",
        credential_hash="test",
        sandbox_archive_settings_applied_revision=2,
    )
    assert (
        await job_store.host_pool.queue_health(
            expected_deployment_sha="test-deployment", queue_alert_after_s=QUEUE_ALERT_AFTER_S
        )
    )["unavailable"] == 1
    await job_pool.execute("UPDATE agent_runner_policy SET active_host = NULL WHERE id")
    await job_pool.execute(
        "UPDATE agent_runner_hosts SET last_heartbeat_at = NOW() - INTERVAL '2 minutes'"
    )
    assert (
        await job_store.host_pool.queue_health(
            expected_deployment_sha="test-deployment", queue_alert_after_s=QUEUE_ALERT_AFTER_S
        )
    )["unavailable"] == 1


async def test_retained_owner_is_used_even_when_new_chats_are_pinned_elsewhere(job_pool, job_store):
    parent, _, _ = await _reserve_shared_chat(job_store)
    # The task is queued again on its retained owner, as after a lease retry.
    await job_pool.execute("UPDATE agent_jobs SET state = 'queued' WHERE id = $1", parent["id"])
    # Its retained owner runs it, so it is never autoscaling pressure.
    pressure = await job_store.host_pool.autoscaling_observation(
        expected_deployment_sha="test-deployment"
    )
    assert pressure["runnable_new_group_jobs"] == 0
    assert pressure["unmatched_new_group_jobs"] == 0
    await _age(job_pool)
    await job_store.host_pool.register_host(host="new-host", credential_hash="new", slots_total=3)
    await job_pool.execute("UPDATE agent_runner_policy SET active_host = 'new-host' WHERE id")
    snapshot = await job_store.host_pool.queue_health(
        expected_deployment_sha="new-generation", queue_alert_after_s=QUEUE_ALERT_AFTER_S
    )
    assert snapshot["queued"] == 1
    assert snapshot["unavailable"] == 0
    await job_pool.execute(
        "UPDATE agent_runner_hosts SET status = 'offline', "
        "last_heartbeat_at = NOW() - INTERVAL '11 minutes' WHERE host = 'shared-runner'"
    )
    assert (
        await job_store.host_pool.queue_health(
            expected_deployment_sha="new-generation", queue_alert_after_s=QUEUE_ALERT_AFTER_S
        )
    )["unavailable"] == 1


async def test_a_turn_of_a_removed_host_is_no_fault_of_the_pool(job_pool, job_store):
    """Its chat's files are on that host alone, and every other turn can start."""
    parent, _, _ = await _reserve_shared_chat(job_store)
    await job_pool.execute(
        "UPDATE agent_sandboxes SET state = 'stopped', container_id = 'container-aa'"
    )
    await job_pool.execute("UPDATE agent_jobs SET state = 'queued' WHERE id = $1", parent["id"])
    await _age(job_pool)
    await _host(job_store)

    async def counts() -> tuple[int, int, int]:
        health = await job_store.host_pool.queue_health(
            expected_deployment_sha="test-deployment", queue_alert_after_s=QUEUE_ALERT_AFTER_S
        )
        return health["queued"], health["unavailable"], health["host_removed"]

    async def named() -> list[str]:
        return await job_store.host_pool.removed_hosts_waited_for(
            queue_alert_after_s=QUEUE_ALERT_AFTER_S
        )

    async def told(user_id: str) -> bool:
        return await job_store.host_pool.waits_for_removed_host(
            job_id=parent["id"], user_id=user_id
        )

    # A silent host may come back, so the turn waits for it as before.
    await job_pool.execute(
        "UPDATE agent_runner_hosts SET status = 'offline', "
        "last_heartbeat_at = NOW() - INTERVAL '11 minutes' WHERE host = 'shared-runner'"
    )
    assert (await counts(), await told("user-1")) == ((1, 1, 0), False)
    assert await named() == []

    assert await job_store.host_pool.remove_host(host="shared-runner", force=True) == "ok"
    assert (await counts(), await told("user-1")) == ((0, 0, 1), True)
    assert not await told("user-2")
    assert await named() == ["shared-runner"]

    # A turn that is being stopped waits for nothing.
    await job_pool.execute(
        "UPDATE agent_jobs SET cancel_requested = TRUE WHERE id = $1", parent["id"]
    )
    assert (await counts(), await told("user-1"), await named()) == ((0, 0, 0), False, [])
    await job_pool.execute(
        "UPDATE agent_jobs SET cancel_requested = FALSE, updated_at = NOW() WHERE id = $1",
        parent["id"],
    )
    # Too short a time for an alarm, and its owner is told already.
    assert (await counts(), await told("user-1"), await named()) == ((0, 0, 0), True, [])


async def test_a_removed_host_leaves_the_turn_of_a_saved_sandbox_to_the_pool(job_pool, job_store):
    job, _ = await covered(job_pool, job_store)
    turn = await append_follow_up(
        job_pool, parent_job_id=job["id"], user_id=job["user_id"], prompt="Later"
    )
    assert turn is not None
    await _age(job_pool)
    await job_pool.execute(
        "UPDATE agent_runner_hosts SET last_heartbeat_at = NOW() - INTERVAL '11 minutes' "
        "WHERE host = 'runner-a'"
    )
    assert await job_store.host_pool.remove_host(host="runner-a", force=True) == "ok"

    health = await job_store.host_pool.queue_health(
        expected_deployment_sha="test-deployment", queue_alert_after_s=QUEUE_ALERT_AFTER_S
    )
    assert (health["unavailable"], health["host_removed"]) == (1, 0)
    assert not await job_store.host_pool.waits_for_removed_host(
        job_id=turn["id"], user_id=job["user_id"]
    )


async def test_autoscaling_observes_only_new_groups_and_effective_free_slots(job_pool, job_store):
    await _create_job(job_store)
    await _host(job_store)
    initial = await job_store.host_pool.autoscaling_observation(
        expected_deployment_sha="test-deployment"
    )
    assert initial["active_host"] is None
    assert initial["runnable_new_group_jobs"] == 1
    assert initial["fresh_effective_free_slots"] == 3
    assert initial["fresh_effective_slots"] == 3
    assert initial["placeable_new_group_jobs"] == 1
    assert initial["unmatched_new_group_jobs"] == 0
    assert initial["autoscaling_template_hosts"] == []
    assert initial["observed_at"] is not None
    assert [row["host"] for row in initial["hosts"]] == ["runner-a"]

    await job_store.host_pool.set_host_slots_desired(host="runner-a", slots=2, **BY_ADMIN)
    await job_pool.execute("UPDATE agent_runner_hosts SET slots_used=1 WHERE host='runner-a'")
    limited = await job_store.host_pool.autoscaling_observation(
        expected_deployment_sha="test-deployment"
    )
    assert limited["fresh_effective_free_slots"] == 1
    # A host with no slot free still counts in what the pool holds.
    assert limited["fresh_effective_slots"] == 2
    await job_pool.execute("UPDATE agent_runner_hosts SET slots_used=2 WHERE host='runner-a'")
    taken = await job_store.host_pool.autoscaling_observation(
        expected_deployment_sha="test-deployment"
    )
    assert (taken["fresh_effective_slots"], taken["fresh_effective_free_slots"]) == (2, 0)
    assert taken["placeable_new_group_jobs"] == 0

    await job_pool.execute(
        "UPDATE agent_runner_hosts SET last_heartbeat_at=NOW() - INTERVAL '91 seconds' "
        "WHERE host='runner-a'"
    )
    stale = await job_store.host_pool.autoscaling_observation(
        expected_deployment_sha="test-deployment"
    )
    assert stale["fresh_effective_free_slots"] == 0
    assert stale["fresh_effective_slots"] == 0
    # The turn still waits, and takes no slot of a pool that has none for it.
    assert (stale["runnable_new_group_jobs"], stale["placeable_new_group_jobs"]) == (1, 0)
    assert stale["unmatched_new_group_jobs"] == 1
    assert stale["autoscaling_template_hosts"] == []


async def test_autoscaling_counts_a_host_that_applied_a_policy_with_an_access_key(
    job_pool, job_store, monkeypatch
):
    """The stored key is sealed, and the observation opens it as the claim does (#984)."""
    monkeypatch.setenv(
        "AGENT_SETTINGS_ENCRYPTION_KEY", "test-settings-root-key-over-thirty-two-bytes"
    )
    await _create_job(job_store, execution_profile="trusted-v1")
    await _host(job_store, slots=2, capabilities=[*_SHARED_HOST_CAPABILITIES])
    saved = await job_store.host_pool.set_sandbox_archive_settings(
        expected_revision=0,
        settings={
            "enabled": True,
            "region": "us-east-1",
            "aws_access_key_id": _ACCESS_KEY_ID,
            "aws_secret_access_key": _SECRET_ACCESS_KEY,
        },
        **BY_ADMIN,
    )
    assert saved is not None and saved["revision"] == 1
    sealed = await job_pool.fetchval(
        "SELECT jsonb_typeof(sandbox_archive_settings->'aws_secret_access_key') "
        "FROM agent_runner_policy WHERE id"
    )
    assert sealed == "object"
    behind = await job_store.host_pool.autoscaling_observation(
        expected_deployment_sha="test-deployment"
    )
    assert behind["fresh_effective_free_slots"] == 0
    assert behind["unmatched_new_group_jobs"] == 1

    await job_store.host_pool.record_host_heartbeat(
        host="runner-a",
        credential_hash="test",
        sandbox_archive_settings_applied_revision=1,
    )
    applied = await job_store.host_pool.autoscaling_observation(
        expected_deployment_sha="test-deployment"
    )
    assert applied["fresh_effective_free_slots"] == 2
    assert applied["unmatched_new_group_jobs"] == 0


async def test_autoscaling_observation_keeps_queue_and_slots_in_one_snapshot(job_pool, job_store):
    job = await _create_job(job_store)
    await _host(job_store, slots=1)
    jobs_read = asyncio.Event()
    resume = asyncio.Event()
    observation_repository = PostgresHostPoolRepository(
        _AutoscalingObservationBarrierPool(job_pool, jobs_read=jobs_read, resume=resume)
    )
    observation_task = asyncio.create_task(
        observation_repository.autoscaling_observation(expected_deployment_sha="test-deployment")
    )

    await asyncio.wait_for(jobs_read.wait(), timeout=10)
    claim = None
    committed = None
    try:
        claim = await job_store.attempt_commands.claim_job(
            worker_id="snapshot-race-worker",
            lease_ttl_seconds=60,
            host="runner-a",
            host_credential_hash="test",
            claim_attestation=_shared_claim_attestation(),
            expected_deployment_sha="test-deployment",
        )
        committed = await job_pool.fetchrow(
            """SELECT j.state, h.slots_used
               FROM agent_jobs j CROSS JOIN agent_runner_hosts h
               WHERE j.id=$1 AND h.host='runner-a'""",
            job["id"],
        )
    finally:
        resume.set()

    snapshot = await asyncio.wait_for(observation_task, timeout=10)
    assert claim is not None
    assert committed is not None
    assert committed["state"] == "running"
    assert committed["slots_used"] == 1
    # READ COMMITTED would combine the pre-claim job with post-claim capacity,
    # inventing one unmatched job even though no such database state existed.
    assert snapshot["runnable_new_group_jobs"] == 1
    assert snapshot["fresh_effective_free_slots"] == 1
    assert snapshot["unmatched_new_group_jobs"] == 0


async def test_autoscaling_demand_is_only_what_a_claim_would_hand_out(job_pool, job_store):
    """A turn waiting out its claim backoff, or a goal round in a deleted chat, is no demand.

    No claim hands either one out, so a new Host would only sit idle beside it.
    The turn in backoff still waits for a Host and is counted apart; the round
    in the deleted chat never runs, so it is counted nowhere.
    """
    backoff = await _create_job(job_store, execution_profile="trusted-v1")
    await job_pool.execute(
        "UPDATE agent_jobs SET claim_retry_at = clock_timestamp() + INTERVAL '1 hour' "
        "WHERE id = $1",
        backoff["id"],
    )
    deleted = await _create_job(job_store, execution_profile="trusted-v1")
    assert await job_store.goals.set_goal(
        thread_id=deleted["thread_id"],
        user_id=deleted["user_id"],
        goal=GoalInput(objective="ship it", max_rounds=5),
    )
    await job_pool.execute(
        """UPDATE agent_jobs j
           SET turn_source = 'goal', goal_id = t.goal_id, goal_revision = t.goal_revision
           FROM agent_threads t WHERE j.id = $1 AND t.id = j.thread_id""",
        deleted["id"],
    )
    await job_pool.execute(
        "UPDATE agent_threads SET deleted_at = NOW() WHERE id = $1", deleted["thread_id"]
    )

    snapshot = await job_store.host_pool.autoscaling_observation(
        expected_deployment_sha="test-deployment"
    )
    assert snapshot["runnable_new_group_jobs"] == 0
    assert snapshot["backoff_new_group_jobs"] == 1

    await job_pool.execute(
        "UPDATE agent_jobs SET claim_retry_at = NULL WHERE id = $1", backoff["id"]
    )
    snapshot = await job_store.host_pool.autoscaling_observation(
        expected_deployment_sha="test-deployment"
    )
    assert snapshot["runnable_new_group_jobs"] == 1
    assert snapshot["backoff_new_group_jobs"] == 0


async def test_autoscaling_requires_kata_for_untrusted_work(job_store):
    await _create_job(job_store, execution_profile="untrusted-kata-v1")
    await _host(job_store, slots=1, sandbox_runtime="runc")

    docker = await job_store.host_pool.autoscaling_observation(
        expected_deployment_sha="test-deployment"
    )
    assert docker["fresh_effective_free_slots"] == 1
    assert docker["unmatched_new_group_jobs"] == 1
    assert docker["autoscaling_template_hosts"] == []

    await job_store.host_pool.record_host_heartbeat(
        host="runner-a",
        capabilities=_SHARED_HOST_CAPABILITIES,
        sandbox_runtime=KATA_RUNTIME,
    )
    kata = await job_store.host_pool.autoscaling_observation(
        expected_deployment_sha="test-deployment"
    )
    assert kata["unmatched_new_group_jobs"] == 0


async def test_autoscaling_matches_capacity_not_just_host_presence(job_store):
    await _create_job(job_store, execution_profile="trusted-v1")
    await _create_job(job_store, execution_profile="trusted-v1")
    await _host(job_store, slots=1)

    snapshot = await job_store.host_pool.autoscaling_observation(
        expected_deployment_sha="test-deployment"
    )

    assert snapshot["runnable_new_group_jobs"] == 2
    assert snapshot["fresh_effective_free_slots"] == 1
    assert snapshot["unmatched_new_group_jobs"] == 1


async def test_autoscaling_uses_maximum_matching_for_generic_and_constrained_work(job_store):
    # The trusted turn runs anywhere; the Kata one only on the Kata host.
    await _create_job(job_store, execution_profile="trusted-v1")
    await _create_job(job_store, execution_profile="untrusted-kata-v1")
    await _host(job_store, host="flexible", slots=1, sandbox_runtime=KATA_RUNTIME)
    await _host(job_store, host="runc-only", slots=1, sandbox_runtime="runc")

    snapshot = await job_store.host_pool.autoscaling_observation(
        expected_deployment_sha="test-deployment"
    )

    assert snapshot["runnable_new_group_jobs"] == 2
    assert snapshot["fresh_effective_free_slots"] == 2
    assert snapshot["unmatched_new_group_jobs"] == 0


async def test_owned_template_filters_demand_that_identical_nodes_cannot_run(job_pool, job_store):
    await _create_job(job_store, execution_profile="untrusted-kata-v1")
    await _owned_host(job_pool, job_store, sandbox_runtime="runc")

    snapshot = await job_store.host_pool.autoscaling_observation(
        expected_deployment_sha="test-deployment"
    )

    assert snapshot["runnable_new_group_jobs"] == 1
    assert snapshot["autoscaling_template_hosts"] == ["autoscaled-a"]
    assert snapshot["unmatched_new_group_jobs"] == 0


async def test_launch_failing_owned_host_is_not_capacity_or_template(job_pool, job_store):
    await _create_job(job_store, execution_profile="trusted-v1")
    await _owned_host(job_pool, job_store, slots=1)
    await job_store.host_pool.record_host_heartbeat(
        host="autoscaled-a",
        launch_error="executor launch failed",
    )

    snapshot = await job_store.host_pool.autoscaling_observation(
        expected_deployment_sha="test-deployment"
    )

    assert snapshot["fresh_effective_free_slots"] == 0
    assert snapshot["autoscaling_template_hosts"] == []
    assert snapshot["unmatched_new_group_jobs"] == 1


async def test_stale_and_held_owned_hosts_are_not_capacity_or_templates(job_pool, job_store):
    await _create_job(job_store, execution_profile="trusted-v1")
    allocation_id = await _owned_host(job_pool, job_store, slots=1)
    await job_pool.execute(
        "UPDATE agent_runner_hosts SET last_heartbeat_at=NOW() - INTERVAL '91 seconds' "
        "WHERE host='autoscaled-a'"
    )

    stale = await job_store.host_pool.autoscaling_observation(
        expected_deployment_sha="test-deployment"
    )
    assert stale["fresh_effective_free_slots"] == 0
    assert stale["autoscaling_template_hosts"] == []
    assert stale["unmatched_new_group_jobs"] == 1

    await job_store.host_pool.record_host_heartbeat(
        host="autoscaled-a",
        capabilities=_SHARED_HOST_CAPABILITIES,
        sandbox_runtime=KATA_RUNTIME,
    )
    await job_pool.execute(
        """INSERT INTO agent_host_admission_holds
               (host,allocation_id,purpose,source_id,scope)
           VALUES ('autoscaled-a',$1,'autoscaling_slots','test-hold','all_claims')""",
        allocation_id,
    )
    held = await job_store.host_pool.autoscaling_observation(
        expected_deployment_sha="test-deployment"
    )
    assert held["fresh_effective_free_slots"] == 0
    assert held["autoscaling_template_hosts"] == []
    assert held["unmatched_new_group_jobs"] == 1

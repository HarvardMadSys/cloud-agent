"""Forcing out a server whose provider cannot confirm its machine gone, on a real database."""

from __future__ import annotations

from uuid import uuid4

import pytest
from tests.support.admin_sandboxes import seed
from tests.support.attempt_ledger import seed_attempt
from tests.support.compute_resources import (
    audit_results,
    autoscale_acquisition,
    operation,
    record_request,
    resource,
)
from tests.support.follow_ups import append_follow_up
from tests.support.sandbox_restores import (
    RESTORE_HOST,
    claim_on_host,
    covered,
    enrol_host,
    receipt,
    settled_stopped_group,
    state,
)

from cloud_agent.application.compute_resources import ComputeCommands
from cloud_agent.domain.compute import ADMINISTRATOR_STATED_GONE, RECLAIMED_QUIET_SECONDS
from cloud_agent.ports.errors import ConflictCode
from cloud_agent.providers.compute.compute_config import ComputeConfiguration
from cloud_agent.providers.compute.compute_registry import ComputeProviderRegistry
from cloud_agent.providers.compute.compute_secrets import ComputeSecretStore

pytestmark = [pytest.mark.dbtest, pytest.mark.asyncio]


def _commands(store) -> ComputeCommands:
    """The command service over the real store, with no provider to ask."""
    repo = store.compute_resources
    return ComputeCommands(
        repository=repo,
        registry=ComputeProviderRegistry([]),
        secrets=ComputeSecretStore(repo, key="x" * 32),
        configuration=ComputeConfiguration(),
    )


async def _silent(pool, host: str, minutes: int = 20) -> None:
    async with pool.acquire() as conn:
        await conn.execute(
            "UPDATE agent_runner_hosts "
            "SET last_heartbeat_at = NOW() - make_interval(mins => $2) WHERE host = $1",
            host,
            minutes,
        )


async def _server_of_runner_a(pool, store) -> dict:
    """A ready server whose node ``runner-a`` serves, silent for 20 minutes."""
    allocation_id, node, _ = await resource(store, name="gone")
    async with pool.acquire() as conn:
        await conn.execute(
            "UPDATE agent_runner_hosts SET compute_node_id=$1 WHERE host='runner-a'", node["id"]
        )
    await _silent(pool, "runner-a")
    allocation = await store.compute_resources.get_allocation(allocation_id)
    assert allocation is not None
    return allocation


async def _pending(repo, allocation_id: str, kind: str) -> dict:
    request = str(uuid4())
    return await repo.create_operation(
        request_id=request,
        fingerprint=request,
        kind=kind,
        allocation_id=allocation_id,
        parameters={},
        requested_by="admin",
    )


async def test_a_silent_servers_records_go_and_what_only_its_machine_held_is_lost(
    job_pool, job_store
):
    """The removal a provider that refuses the account's credential would never let finish."""
    job, group = await settled_stopped_group(job_pool, job_store)
    follow_up = await append_follow_up(
        job_pool, parent_job_id=job["id"], user_id="user-1", prompt="continue"
    )
    assert follow_up is not None
    server = await _server_of_runner_a(job_pool, job_store)
    blocked = await _pending(job_store.compute_resources, server["id"], "retire")
    async with job_pool.acquire() as conn:
        await conn.execute(
            "UPDATE agent_compute_operations SET state='blocked' WHERE id=$1", blocked["id"]
        )
    ended: list[str] = []

    async def on_ended() -> None:
        ended.append(server["id"])

    kept_by = await _commands(job_store).force_remove_server(
        server["id"], expected_revision=server["revision"], on_ended=on_ended
    )

    assert kept_by is None
    assert ended == [server["id"]]
    assert await job_store.compute_resources.get_allocation(server["id"]) is None
    assert await job_store.host_pool.get_host(host="runner-a") is None
    # The group's row stays, as a lost group's does; its chat and turns stay too.
    assert (await state(job_pool, group["sandbox_id"]))["state"] == "lost"
    async with job_pool.acquire() as conn:
        queued = await conn.fetchrow(
            "SELECT state, detail FROM agent_jobs WHERE id = $1", follow_up["id"]
        )
        history = await conn.fetchval("SELECT count(*) FROM agent_jobs WHERE id = $1", job["id"])
    assert queued["state"] == "failed"
    assert "reclaimed by its provider" in queued["detail"]
    assert history == 1


async def test_a_removed_servers_late_checkpoint_still_restores_its_chat(job_pool, job_store):
    """Recorded after the end was observed, and still there once the server's records are gone."""
    job, group = await settled_stopped_group(job_pool, job_store)
    follow_up = await append_follow_up(
        job_pool, parent_job_id=job["id"], user_id="user-1", prompt="continue"
    )
    assert follow_up is not None
    server = await _server_of_runner_a(job_pool, job_store)
    repo = job_store.compute_resources
    await repo.observe_allocation(
        allocation_id=server["id"],
        observation={"observed_state": "terminated", "scope_complete": True},
    )
    assert await job_store.sandbox.record_sandbox_checkpoint(
        host="runner-a", thread_id=job["thread_id"], checkpoint=receipt(group, job)
    )
    ended = await repo.get_allocation(server["id"])
    assert ended is not None

    async def on_ended() -> None:
        raise AssertionError("the provider had already confirmed the end")

    kept_by = await _commands(job_store).force_remove_server(
        server["id"], expected_revision=ended["revision"], on_ended=on_ended
    )

    assert kept_by is None
    assert await repo.get_allocation(server["id"]) is None
    assert await job_store.host_pool.get_host(host="runner-a") is None
    assert (await state(job_pool, group["sandbox_id"]))["state"] == "cold"
    await enrol_host(job_store, "runner-c", RESTORE_HOST)
    claim = await claim_on_host(job_store, "runner-c", RESTORE_HOST)
    assert claim is not None and claim["id"] == follow_up["id"]
    restoring = await state(job_pool, group["sandbox_id"])
    assert (restoring["state"], restoring["host"]) == ("restoring", "runner-c")


@pytest.mark.parametrize("state", ["pending", "blocked"])
async def test_a_release_the_statement_overtook_does_not_read_as_done(
    host_pool_db, host_pool_store, hosts, state
):
    """Nobody saw the machine go: the administrator only stated it."""
    allocation_id, _, _ = await resource(host_pool_store, hosts, name="removed")
    await _silent(host_pool_db, "removed")
    retire = await _pending(host_pool_store.compute_resources, allocation_id, "retire")
    async with host_pool_db.acquire() as conn:
        await conn.execute(
            "UPDATE agent_compute_operations SET state=$2 WHERE id=$1", retire["id"], state
        )
    released = await record_request(host_pool_store, "allocation.retire", retire["id"])
    server = await host_pool_store.compute_resources.get_allocation(allocation_id)
    assert server is not None

    async def on_ended() -> None:
        return None

    kept_by = await _commands(host_pool_store).force_remove_server(
        allocation_id, expected_revision=server["revision"], on_ended=on_ended
    )

    assert kept_by is None
    assert await host_pool_store.compute_resources.get_allocation(allocation_id) is None
    result, result_at = (await audit_results(host_pool_store))[released]
    assert result == "cancelled" and result_at is not None


async def test_the_statement_ends_a_server_as_its_providers_terminal_answer_would(
    job_pool, job_store
):
    """Covered groups move to their checkpoints, and nothing asks the provider again."""
    _, group = await covered(job_pool, job_store)
    server = await _server_of_runner_a(job_pool, job_store)
    repo = job_store.compute_resources
    extend = await _pending(repo, server["id"], "extend")
    async with job_pool.acquire() as conn:
        await conn.execute(
            """INSERT INTO agent_compute_node_registrations
               (id, allocation_id, operation_id, token_hash, expires_at)
               VALUES ('open-registration', $1, $2, 'token-hash', NOW() + INTERVAL '1 hour')""",
            server["id"],
            extend["id"],
        )

    revision = await repo.record_allocation_gone(
        allocation_id=server["id"],
        expected_revision=server["revision"],
        quiet_seconds=RECLAIMED_QUIET_SECONDS,
    )

    assert revision == server["revision"] + 1
    ended = await repo.get_allocation(server["id"])
    assert ended is not None
    assert (
        ended["observed_state"],
        ended["desired_state"],
        ended["provider_state"],
        ended["observation_error"],
        ended["revision"],
    ) == ("terminated", "absent", ADMINISTRATOR_STATED_GONE, None, revision)
    assert (await state(job_pool, group["sandbox_id"]))["state"] == "cold"
    cancelled = await repo.get_operation(extend["id"])
    assert cancelled is not None and cancelled["state"] == "cancelled"
    assert "without its provider's confirmation" in cancelled["message"]
    async with job_pool.acquire() as conn:
        assert not await conn.fetchval(
            "SELECT 1 FROM agent_compute_node_registrations WHERE allocation_id=$1", server["id"]
        )
    # A later read of the provider never reopens it.
    await repo.observe_allocation(
        allocation_id=server["id"],
        observation={"external_id": ended["external_id"], "observed_state": "ready"},
    )
    reread = await repo.get_allocation(server["id"])
    assert reread is not None
    assert (reread["observed_state"], reread["provider_state"]) == (
        "terminated",
        ADMINISTRATOR_STATED_GONE,
    )


async def test_records_a_settling_group_holds_stay_with_the_ended_server(
    host_pool_db, host_pool_store, hosts
):
    """The server stays recorded as gone, and an ordinary removal finishes once it settles."""
    allocation_id, _, _ = await resource(host_pool_store, hosts, name="removed")
    await _silent(host_pool_db, "removed")
    await seed(host_pool_db, host_pool_store, "deleting", state="stopped", host="removed")
    async with host_pool_db.acquire() as conn:
        await conn.execute(
            "UPDATE agent_sandboxes SET deletion_state='pending' WHERE id='deleting'"
        )
    repo = host_pool_store.compute_resources
    server = await repo.get_allocation(allocation_id)
    assert server is not None
    ended: list[str] = []

    async def on_ended() -> None:
        ended.append(allocation_id)

    commands = _commands(host_pool_store)
    kept_by = await commands.force_remove_server(
        allocation_id, expected_revision=server["revision"], on_ended=on_ended
    )

    assert kept_by is ConflictCode.RETAINED_GROUPS_PRESENT
    assert ended == [allocation_id]
    stated = await repo.get_allocation(allocation_id)
    assert stated is not None
    assert (stated["observed_state"], stated["provider_state"]) == (
        "terminated",
        ADMINISTRATOR_STATED_GONE,
    )
    # Forcing again states nothing new: the removal's own refusal answers.
    with pytest.raises(ValueError, match=r"^retained_groups_present$"):
        await commands.force_remove_server(
            allocation_id, expected_revision=stated["revision"], on_ended=on_ended
        )
    assert ended == [allocation_id]
    assert await repo.get_allocation(allocation_id) == stated

    # The deletion settles without its archive, and the reconciler's next pass
    # loses the group with its machine.
    async with host_pool_db.acquire() as conn:
        await conn.execute("UPDATE agent_sandboxes SET deletion_state='none' WHERE id='deleting'")
    assert await repo.lose_reclaimed_groups(
        allocation_id=allocation_id, quiet_seconds=RECLAIMED_QUIET_SECONDS
    ) == ["deleting"]
    await repo.remove_allocation(allocation_id=allocation_id, expected_revision=stated["revision"])
    assert await repo.get_allocation(allocation_id) is None


async def test_an_autoscaled_server_forced_out_is_removed_in_the_same_request(
    host_pool_db, host_pool_store, hosts
):
    """Ending it commits its release, which moves its revision once more."""
    allocation_id, _, _ = await resource(host_pool_store, hosts, name="removed")
    await _silent(host_pool_db, "removed")
    async with host_pool_db.acquire() as conn:
        await conn.execute(
            """INSERT INTO agent_cloudlab_autoscaling_members
               (allocation_id,deployment_profile,state) VALUES ($1,'pool-profile','active')""",
            allocation_id,
        )
        await conn.execute(
            """INSERT INTO agent_cloudlab_autoscaling_profile_reservations
               (deployment_profile,profile_snapshot,allocation_id)
               VALUES ('pool-profile','{"id":"pool-profile"}',$1)""",
            allocation_id,
        )
    repo = host_pool_store.compute_resources
    server = await repo.get_allocation(allocation_id)
    assert server is not None and server["autoscaling_owned"]
    ended: list[str] = []

    async def on_ended() -> None:
        ended.append(allocation_id)

    kept_by = await _commands(host_pool_store).force_remove_server(
        allocation_id, expected_revision=server["revision"], on_ended=on_ended
    )

    assert kept_by is None
    assert ended == [allocation_id]
    assert await repo.get_allocation(allocation_id) is None
    async with host_pool_db.acquire() as conn:
        assert not await conn.fetchval(
            "SELECT 1 FROM agent_cloudlab_autoscaling_members WHERE allocation_id=$1",
            allocation_id,
        )


@pytest.mark.parametrize("autoscaled", [False, True])
@pytest.mark.parametrize("state", ["waiting", "blocked", "unknown", "running"])
async def test_a_server_never_created_goes_although_its_discard_never_finishes(
    host_pool_db, host_pool_store, state, autoscaled
):
    """Its provider no longer answers, so nothing frees what the acquisition set aside."""
    repo = host_pool_store.compute_resources
    allocation_id, discard = await _discarding(host_pool_db, host_pool_store, autoscaled)
    async with host_pool_db.acquire() as conn:
        await conn.execute(
            "UPDATE agent_compute_operations SET state=$2 WHERE id=$1", discard["id"], state
        )
    server = await repo.get_allocation(allocation_id)
    assert server is not None
    assert (server["observed_state"], bool(server.get("autoscaling_owned"))) == (
        "absent",
        autoscaled,
    )
    ended: list[str] = []

    async def on_ended() -> None:
        ended.append(allocation_id)

    async def force() -> ConflictCode | None:
        return await _commands(host_pool_store).force_remove_server(
            allocation_id, expected_revision=server["revision"], on_ended=on_ended
        )

    # An ordinary removal never gives it up.
    with pytest.raises(ValueError, match=r"^external_operation_unresolved$"):
        await repo.remove_allocation(
            allocation_id=allocation_id, expected_revision=server["revision"]
        )

    if state == "running":
        with pytest.raises(ValueError, match=r"^operation_in_flight$"):
            await force()
        assert ended == []
        assert (await repo.get_operation(discard["id"]))["state"] == "running"
        assert await repo.get_allocation(allocation_id) == server
        return

    assert await force() is None
    assert ended == [allocation_id]
    assert await repo.get_allocation(allocation_id) is None
    assert await repo.get_operation(discard["id"]) is None


async def _discarding(pool, store, autoscaled: bool) -> tuple[str, dict]:
    """A server whose acquisition was given up before its provider made a resource."""
    repo = store.compute_resources
    if autoscaled:
        allocation_id, acquire = await autoscale_acquisition(
            pool, store, request_id="given-up", result={"external_pending": False}
        )
        await repo.cancel_operation(acquire["id"])
    else:
        acquire = await repo.create_allocation_operation(
            request_id="unanswered",
            fingerprint="unanswered",
            kind="acquire",
            allocation={
                "name": "never-created",
                "provider_id": "chameleon",
                "mode": "provision",
                "management_mode": "manage",
                "release_supported": True,
            },
            parameters={},
            requested_by="admin",
        )
        allocation_id = acquire["allocation_id"]
        async with pool.acquire() as conn:
            await conn.execute(
                "UPDATE agent_compute_operations SET state='unknown',step='acquiring' WHERE id=$1",
                acquire["id"],
            )
        await repo.confirm_acquisition_absent(operation_id=acquire["id"])
    [discard] = await repo.list_operations(allocation_id=allocation_id, kinds=["discard"])
    return allocation_id, discard


@pytest.mark.parametrize(
    "blocker",
    [
        "host_still_reporting",
        "operation_in_flight",
        "rotation_in_progress",
        "placement_pinned",
        "active_attempts_present",
        "deployment_drain_active",
    ],
)
async def test_a_machine_that_reports_or_a_server_in_use_is_not_stated_gone(
    host_pool_db, host_pool_store, hosts, blocker
):
    allocation_id, _, _ = await resource(host_pool_store, hosts, name="removed")
    repo = host_pool_store.compute_resources
    if blocker != "host_still_reporting":
        await _silent(host_pool_db, "removed")
    if blocker == "operation_in_flight":
        await operation(repo, allocation_id, kind="extend")
    elif blocker == "rotation_in_progress":
        await _pending(repo, allocation_id, "rotate")
    elif blocker == "placement_pinned":
        async with host_pool_db.acquire() as conn:
            await conn.execute("UPDATE agent_runner_policy SET active_host='removed' WHERE id")
    elif blocker == "active_attempts_present":
        _, attempt_id = await seed_attempt(host_pool_db, host_pool_store)
        async with host_pool_db.acquire() as conn:
            await conn.execute(
                "UPDATE agent_attempts SET host_id='removed' WHERE id=$1", attempt_id
            )
    elif blocker == "deployment_drain_active":
        host = await hosts.get_host(host="removed")
        outcome, _, _ = await hosts.acquire_host_drain_fence(
            host="removed",
            expected_fence_token=None,
            expected_fence_epoch=host["drain_fence_epoch"],
            fence_token=uuid4(),
        )
        assert outcome == "ok"
    before = await repo.get_allocation(allocation_id)
    assert before is not None

    with pytest.raises(ValueError, match=rf"^{blocker}$"):
        await repo.record_allocation_gone(
            allocation_id=allocation_id,
            expected_revision=before["revision"],
            quiet_seconds=RECLAIMED_QUIET_SECONDS,
        )

    assert await repo.get_allocation(allocation_id) == before


async def test_a_replacement_node_is_not_stated_gone_while_its_move_runs(
    host_pool_db, host_pool_store, hosts
):
    source_id, _, _ = await resource(host_pool_store, hosts, name="source")
    candidate_id, _, _ = await resource(host_pool_store, name="candidate")
    repo = host_pool_store.compute_resources
    rotation = await _pending(repo, source_id, "rotate")
    async with host_pool_db.acquire() as conn:
        await conn.execute(
            "UPDATE agent_compute_operations "
            "SET result=jsonb_build_object('candidate',jsonb_build_object('id',$2::text)) "
            "WHERE id=$1",
            rotation["id"],
            candidate_id,
        )
    candidate = await repo.get_allocation(candidate_id)
    assert candidate is not None

    with pytest.raises(ValueError, match=r"^rotation_in_progress$"):
        await repo.record_allocation_gone(
            allocation_id=candidate_id,
            expected_revision=candidate["revision"],
            quiet_seconds=RECLAIMED_QUIET_SECONDS,
        )

    assert await repo.get_allocation(candidate_id) == candidate


async def test_a_stale_missing_or_ended_server_is_left_as_it_is(
    host_pool_db, host_pool_store, hosts
):
    allocation_id, _, _ = await resource(host_pool_store, hosts, name="removed")
    await _silent(host_pool_db, "removed")
    repo = host_pool_store.compute_resources
    current = await repo.get_allocation(allocation_id)
    assert current is not None

    with pytest.raises(ValueError, match=r"^revision_conflict$"):
        await repo.record_allocation_gone(
            allocation_id=allocation_id,
            expected_revision=current["revision"] - 1,
            quiet_seconds=RECLAIMED_QUIET_SECONDS,
        )
    with pytest.raises(ValueError, match=r"^allocation_not_found$"):
        await repo.record_allocation_gone(
            allocation_id="missing", expected_revision=1, quiet_seconds=RECLAIMED_QUIET_SECONDS
        )
    assert await repo.get_allocation(allocation_id) == current

    # Its provider answered first: that proof stands, and the statement adds nothing.
    await repo.observe_allocation(
        allocation_id=allocation_id,
        observation={"observed_state": "terminated", "scope_complete": True},
    )
    ended = await repo.get_allocation(allocation_id)
    assert ended is not None
    assert (
        await repo.record_allocation_gone(
            allocation_id=allocation_id,
            expected_revision=ended["revision"],
            quiet_seconds=RECLAIMED_QUIET_SECONDS,
        )
        is None
    )
    assert await repo.get_allocation(allocation_id) == ended

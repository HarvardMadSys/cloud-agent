"""Every refusal of an autoscaling slot target, and what each leaves on the Host."""

from __future__ import annotations

import json
from datetime import timedelta

import pytest
from tests.support.compute_resources import SLOT_CAPACITY, autoscaling_slot_member

pytestmark = [pytest.mark.dbtest, pytest.mark.asyncio]

HOST = "slot-target"
APPLIED = {"slots_desired": 6, "slots_total": 6}


async def _member(db, store, hosts):
    """A sized member without its hold, so that a test sees whether the call takes it."""
    allocation_id, sampled_at = await autoscaling_slot_member(db, store, hosts, name=HOST)
    async with db.acquire() as conn:
        await conn.execute("DELETE FROM agent_host_admission_holds")
    return allocation_id, sampled_at


async def _apply(store, allocation_id, sampled_at, **changes):
    values = {
        "expected_revision": 0,
        "expected_generation": 0,
        "allocation_id": allocation_id,
        "host": HOST,
        "target_slots": 4,
        "capacity_sampled_at": sampled_at,
        "capacity_snapshot": SLOT_CAPACITY,
    }
    return await store.compute_resources.apply_cloudlab_autoscaling_slot_target(
        **{**values, **changes}
    )


async def _left(db) -> tuple[list[tuple[str, str]], int | None]:
    """The holds and the desired slots that the call left behind."""
    async with db.acquire() as conn:
        holds = await conn.fetch("SELECT purpose,scope FROM agent_host_admission_holds")
        desired = await conn.fetchval(
            "SELECT slots_desired FROM agent_runner_hosts WHERE host=$1", HOST
        )
    return [(hold["purpose"], hold["scope"]) for hold in holds], desired


HELD = [("autoscaling_slots", "all_claims")]


@pytest.mark.parametrize(
    ("statements", "changes", "blocker"),
    [
        pytest.param(
            ["DELETE FROM agent_cloudlab_autoscaling_policy"],
            {},
            "autoscaling_revision_conflict",
            id="no-policy",
        ),
        pytest.param(
            # Every later check would refuse too: the revision is compared first.
            [
                "UPDATE agent_cloudlab_autoscaling_policy SET enabled=FALSE",
                "UPDATE agent_runner_policy SET active_host='slot-target'",
            ],
            {"expected_revision": 1, "expected_generation": 1},
            "autoscaling_revision_conflict",
            id="revision-first",
        ),
        pytest.param(
            [
                "UPDATE agent_cloudlab_autoscaling_policy SET enabled=FALSE",
                "UPDATE agent_runner_policy SET active_host='slot-target'",
            ],
            {"expected_generation": 1},
            "autoscaling_runtime_conflict",
            id="generation-second",
        ),
        pytest.param(
            [
                "UPDATE agent_cloudlab_autoscaling_policy SET enabled=FALSE",
                "UPDATE agent_runner_policy SET active_host='slot-target'",
            ],
            {},
            "autoscaling_placement_pinned",
            id="pinned-while-off",
        ),
        pytest.param(
            ["UPDATE agent_runner_policy SET active_host='slot-target'"],
            {},
            "autoscaling_placement_pinned",
            id="pinned-last",
        ),
    ],
)
async def test_a_refused_policy_fence_takes_no_hold(
    host_pool_db, host_pool_store, hosts, statements, changes, blocker
):
    allocation_id, sampled_at = await _member(host_pool_db, host_pool_store, hosts)
    async with host_pool_db.acquire() as conn:
        for statement in statements:
            await conn.execute(statement)

    refused = await _apply(host_pool_store, allocation_id, sampled_at, **changes)

    assert refused == {"outcome": "refused", "blocker_code": blocker}
    assert await _left(host_pool_db) == ([], 6)


@pytest.mark.parametrize(
    "statement",
    [
        "DELETE FROM agent_cloudlab_autoscaling_members",
        "UPDATE agent_cloudlab_autoscaling_members SET state='retiring'",
        "UPDATE agent_cloudlab_autoscaling_members SET state='released'",
        "UPDATE agent_compute_allocations SET desired_state='absent'",
        "UPDATE agent_compute_allocations SET observed_state='terminated'",
        "UPDATE agent_compute_allocations SET observed_state='absent'",
        "UPDATE agent_compute_allocations SET observed_state='failed'",
        "UPDATE agent_compute_allocations SET release_committed_at=NOW()",
    ],
)
async def test_a_member_that_is_ending_takes_no_hold(
    host_pool_db, host_pool_store, hosts, statement
):
    allocation_id, sampled_at = await _member(host_pool_db, host_pool_store, hosts)
    async with host_pool_db.acquire() as conn:
        await conn.execute(statement)

    refused = await _apply(host_pool_store, allocation_id, sampled_at)

    assert refused == {
        "outcome": "refused",
        "blocker_code": "autoscaling_member_not_live",
        **APPLIED,
    }
    assert await _left(host_pool_db) == ([], 6)


@pytest.mark.parametrize(
    ("statement", "blocker"),
    [
        (
            "UPDATE agent_compute_allocations SET observed_state='provisioning'",
            "autoscaling_member_not_ready",
        ),
        (
            "UPDATE agent_compute_allocations SET scope_complete=FALSE",
            "autoscaling_member_not_ready",
        ),
        ("UPDATE agent_runner_hosts SET status='draining'", "autoscaling_host_not_ready"),
        ("UPDATE agent_runner_hosts SET credential_hash=NULL", "autoscaling_host_not_ready"),
        ("UPDATE agent_runner_hosts SET launch_error='boom'", "autoscaling_host_not_ready"),
        ("UPDATE agent_runner_hosts SET last_heartbeat_at=NULL", "autoscaling_host_not_ready"),
        (
            "UPDATE agent_runner_hosts SET last_heartbeat_at=NOW()-INTERVAL '91 seconds'",
            "autoscaling_host_not_ready",
        ),
        (
            "UPDATE agent_runner_hosts SET capacity_sampled_at=NULL",
            "autoscaling_capacity_changed",
        ),
        (
            """UPDATE agent_runner_hosts
               SET capacity_sampled_at=capacity_sampled_at+INTERVAL '1 microsecond'""",
            "autoscaling_capacity_changed",
        ),
        (
            "UPDATE agent_runner_hosts SET capacity_snapshot='{\"cpu_logical_count\":8}'",
            "autoscaling_capacity_changed",
        ),
    ],
)
async def test_a_live_member_that_is_not_ready_is_held_and_keeps_its_slots(
    host_pool_db, host_pool_store, hosts, statement, blocker
):
    allocation_id, sampled_at = await _member(host_pool_db, host_pool_store, hosts)
    async with host_pool_db.acquire() as conn:
        await conn.execute(statement)

    refused = await _apply(host_pool_store, allocation_id, sampled_at)

    assert refused == {"outcome": "refused", "blocker_code": blocker, **APPLIED}
    assert await _left(host_pool_db) == (HELD, 6)


async def test_an_unchanged_but_old_capacity_sample_is_stale(host_pool_db, host_pool_store, hosts):
    allocation_id, sampled_at = await _member(host_pool_db, host_pool_store, hosts)
    old = sampled_at - timedelta(seconds=91)
    async with host_pool_db.acquire() as conn:
        await conn.execute("UPDATE agent_runner_hosts SET capacity_sampled_at=$1", old)

    refused = await _apply(host_pool_store, allocation_id, old)

    assert refused == {
        "outcome": "refused",
        "blocker_code": "autoscaling_capacity_stale",
        **APPLIED,
    }
    assert await _left(host_pool_db) == (HELD, 6)


@pytest.mark.parametrize(
    ("changes", "expected"),
    [
        pytest.param({"host": None}, {"outcome": "held", "blocker_code": None}, id="no-host"),
        pytest.param(
            {"host": "another-host"},
            {"outcome": "refused", "blocker_code": "autoscaling_host_binding_changed"},
            id="unbound-host",
        ),
        pytest.param(
            {"target_slots": None},
            {"outcome": "held", "blocker_code": None, **APPLIED},
            id="no-target",
        ),
    ],
)
async def test_a_call_without_a_usable_target_only_holds_the_member(
    host_pool_db, host_pool_store, hosts, changes, expected
):
    allocation_id, sampled_at = await _member(host_pool_db, host_pool_store, hosts)
    if changes.get("target_slots", 4) is None:
        # Without a target the Host's readiness is not looked at.
        async with host_pool_db.acquire() as conn:
            await conn.execute("UPDATE agent_runner_hosts SET status='draining'")

    assert await _apply(host_pool_store, allocation_id, sampled_at, **changes) == expected
    assert await _left(host_pool_db) == (HELD, 6)


async def test_a_new_target_waits_for_the_host_and_reports_the_new_desired_slots(
    host_pool_db, host_pool_store, hosts
):
    allocation_id, sampled_at = await _member(host_pool_db, host_pool_store, hosts)

    awaiting = await _apply(host_pool_store, allocation_id, sampled_at)

    assert awaiting == {
        "outcome": "awaiting_host_apply",
        "blocker_code": None,
        "slots_desired": 4,
        "slots_total": 6,
    }
    assert await _left(host_pool_db) == (HELD, 4)


async def test_a_ready_host_loses_only_its_sizing_hold(host_pool_db, host_pool_store, hosts):
    allocation_id, sampled_at = await _member(host_pool_db, host_pool_store, hosts)
    async with host_pool_db.acquire() as conn:
        await conn.execute(
            """INSERT INTO agent_host_admission_holds
               (host,allocation_id,purpose,source_id,scope)
               VALUES ($1,$2,'move_out',$2,'new_groups')""",
            HOST,
            allocation_id,
        )

    ready = await _apply(host_pool_store, allocation_id, sampled_at, target_slots=6)

    assert ready == {"outcome": "ready", "blocker_code": None, **APPLIED}
    assert await _left(host_pool_db) == ([("move_out", "new_groups")], 6)


OTHER_HOLDS = ["bootstrap", "lease_deadline", "move_out", "retirement", "rotation"]


async def _turn_off(db) -> None:
    async with db.acquire() as conn:
        await conn.execute("UPDATE agent_cloudlab_autoscaling_policy SET enabled=FALSE")


async def test_a_pool_that_is_off_opens_a_server_once_its_limit_is_applied(
    host_pool_db, host_pool_store, hosts
):
    allocation_id, sampled_at = await autoscaling_slot_member(
        host_pool_db, host_pool_store, hosts, name=HOST
    )
    await _turn_off(host_pool_db)
    async with host_pool_db.acquire() as conn:
        for purpose in OTHER_HOLDS:
            await conn.execute(
                """INSERT INTO agent_host_admission_holds
                   (host,allocation_id,purpose,source_id,scope)
                   VALUES ($1,$2,$3,$2,'all_claims')""",
                HOST,
                allocation_id,
                purpose,
            )

    awaiting = await _apply(host_pool_store, allocation_id, sampled_at)
    assert awaiting["outcome"] == "awaiting_host_apply"
    holds, desired = await _left(host_pool_db)
    assert HELD[0] in holds and desired == 4

    async with host_pool_db.acquire() as conn:
        await conn.execute("UPDATE agent_runner_hosts SET slots_total=4")
    assert (await _apply(host_pool_store, allocation_id, sampled_at))["outcome"] == "ready"
    holds, _ = await _left(host_pool_db)
    assert sorted(purpose for purpose, _ in holds) == OTHER_HOLDS


@pytest.mark.parametrize(
    ("statement", "changes"),
    [
        (None, {"target_slots": None}),
        (None, {"host": None}),
        ("UPDATE agent_runner_hosts SET capacity_sampled_at=NULL", {}),
        ("UPDATE agent_runner_hosts SET status='draining'", {}),
    ],
)
@pytest.mark.parametrize("held", [True, False])
async def test_a_pool_that_is_off_neither_opens_nor_closes_an_unconfirmed_server(
    host_pool_db, host_pool_store, hosts, statement, changes, held
):
    allocation_id, sampled_at = await autoscaling_slot_member(
        host_pool_db, host_pool_store, hosts, name=HOST
    )
    await _turn_off(host_pool_db)
    async with host_pool_db.acquire() as conn:
        if not held:
            await conn.execute("DELETE FROM agent_host_admission_holds")
        if statement:
            await conn.execute(statement)

    answer = await _apply(host_pool_store, allocation_id, sampled_at, **changes)

    assert answer["outcome"] in {"held", "refused"}
    assert await _left(host_pool_db) == (HELD if held else [], 6)


async def test_only_a_hold_that_differs_is_written_again(host_pool_db, host_pool_store, hosts):
    allocation_id, sampled_at = await _member(host_pool_db, host_pool_store, hosts)
    async with host_pool_db.acquire() as conn:
        await conn.execute(
            """INSERT INTO agent_host_admission_holds
               (host,allocation_id,purpose,source_id,scope)
               VALUES ($1,$2,'autoscaling_slots',$2,'new_groups')""",
            HOST,
            allocation_id,
        )
        revisions = [await conn.fetchval("SELECT revision FROM agent_host_admission_holds")]
        for _ in range(2):
            await _apply(host_pool_store, allocation_id, sampled_at, target_slots=None)
            revisions.append(await conn.fetchval("SELECT revision FROM agent_host_admission_holds"))

    assert revisions[1] == revisions[2] == revisions[0] + 1
    assert (await _left(host_pool_db))[0] == HELD


@pytest.mark.parametrize(
    ("memory", "outcome", "held"),
    [
        pytest.param(64, "ready", [], id="same-capacity"),
        pytest.param(65, "ready", [], id="same-limit"),
        pytest.param(16, "refused", HELD, id="smaller"),
        pytest.param(None, "refused", HELD, id="incomplete"),
    ],
)
async def test_a_heartbeat_during_the_check_closes_the_server_only_if_its_limit_changed(
    host_pool_db, host_pool_store, hosts, memory, outcome, held
):
    """The pool sized the Host from the sample before."""
    allocation_id, sampled_at = await _member(host_pool_db, host_pool_store, hosts)
    async with host_pool_db.acquire() as conn:
        await conn.execute(
            """UPDATE agent_runner_hosts
               SET capacity_sampled_at=capacity_sampled_at+INTERVAL '1 second',
                   capacity_snapshot=jsonb_build_object(
                       'cpu_logical_count',16,'memory_total_bytes',$1::bigint)""",
            memory and memory * 1024**3,
        )

    result = await _apply(host_pool_store, allocation_id, sampled_at, target_slots=6)

    assert (result["outcome"], result["blocker_code"]) == (
        outcome,
        None if outcome == "ready" else "autoscaling_capacity_changed",
    )
    assert await _left(host_pool_db) == (held, 6)


async def test_a_new_target_raises_the_revision_of_the_servers_settings(
    host_pool_db, host_pool_store, hosts
):
    """A review from before autoscaling had the server can outlast it."""
    allocation_id, sampled_at = await _member(host_pool_db, host_pool_store, hosts)
    before = (await hosts.get_host(host=HOST))["settings_revision"]

    for _ in range(2):
        await _apply(host_pool_store, allocation_id, sampled_at)

    async with host_pool_db.acquire() as conn:
        records = await conn.fetch(
            "SELECT actor_id, details::text FROM agent_admin_audit_log WHERE action = $1",
            "agent.runner_host.set_slots",
        )
    assert (await hosts.get_host(host=HOST))["settings_revision"] == before + 1
    assert [(row["actor_id"], json.loads(row["details"])) for row in records] == [
        (
            "service:cloudlab-autoscaling",
            {
                "host": HOST,
                "revision": before + 1,
                "changes": {"slots": {"previous": 6, "value": 4}},
                "reported": 6,
            },
        )
    ]

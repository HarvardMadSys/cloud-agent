"""A replaced server stays as an administrator left it: paused, or on its way out."""

from __future__ import annotations

import pytest
from tests.support.compute_rotation import ready_slot, rig, rotation_of, run_all

from cloud_agent.schemas.compute import RotateComputeRequest

pytestmark = [pytest.mark.dbtest, pytest.mark.asyncio]


@pytest.fixture
async def server(host_pool_db, host_pool_store, hosts, monkeypatch):
    r = await rig(host_pool_store, hosts, monkeypatch)
    source, host = await ready_slot(r, host_pool_db)

    async def move() -> dict:
        await r.commands.rotate(
            r.allocation_id,
            RotateComputeRequest(request_id="move", expected_revision=source["revision"]),
            actor="admin",
        )
        await run_all(r, host_pool_db)
        return await rotation_of(r, r.allocation_id)

    r.host, r.move = host, move
    return r


def during(r, step: str, act) -> None:
    """Run ``act`` once, when the move comes to ``step`` on a node."""
    original, done = getattr(r.nodes, step), []

    async def acts_first(*args, **kwargs):
        if not done:
            done.append(step)
            await act()
        return await original(*args, **kwargs)

    setattr(r.nodes, step, acts_first)


@pytest.mark.parametrize("copy_fails", [False, True], ids=["moves", "goes-back-first"])
async def test_a_paused_server_is_still_paused_on_its_new_node(server, hosts, copy_fails):
    assert await hosts.set_host_status(host=server.host, status="draining") == "ok"
    server.nodes.fail_final_copy = copy_fails

    assert (await server.move())["state"] == "succeeded"
    assert (await hosts.get_host(host=server.host))["status"] == "draining"


async def test_a_paused_server_whose_new_node_does_not_start_goes_back_paused(server, hosts):
    assert await hosts.set_host_status(host=server.host, status="draining") == "ok"
    takeovers = []
    deploy = server.nodes.deploy

    async def no_new_node_starts(node, profile, intent, token, **kwargs):
        if token is not None and not kwargs.get("reenroll"):
            takeovers.append(node.display_name)
            server.nodes.fail_start_on.add(node.display_name)
        return await deploy(node, profile, intent, token, **kwargs)

    server.nodes.deploy = no_new_node_starts
    rotation = await server.move()

    assert takeovers
    codes = [reason["code"] for reason in rotation["result"].get("blocked_reasons") or []]
    assert "rotation_rollback_failed" not in codes
    assert (await hosts.get_host(host=server.host))["status"] == "draining"


@pytest.mark.parametrize(("before", "change"), [("online", "draining"), ("draining", "online")])
async def test_what_an_administrator_changes_during_the_move_wins(server, hosts, before, change):
    if before != "online":
        await hosts.set_host_status(host=server.host, status=before)

    async def act():
        assert await hosts.set_host_status(host=server.host, status=change) == "ok"

    during(server, "transfer", act)
    assert (await server.move())["state"] == "succeeded"
    assert (await hosts.get_host(host=server.host))["status"] == change


async def test_a_removal_that_waits_when_the_move_begins_is_finished_after_it(
    server, hosts, host_pool_db
):
    async with host_pool_db.acquire() as conn:
        await conn.execute(
            "UPDATE agent_runner_hosts SET status='draining',removal_requested_at=NOW() "
            "WHERE host=$1",
            server.host,
        )
    assert (await server.move())["state"] == "succeeded"
    assert (await hosts.get_host(host=server.host))["status"] == "draining"
    assert await hosts.finish_host_removals() == [server.host]


async def test_a_removed_server_is_not_replaced(server, hosts):
    before = list(server.cloud.created)
    assert await hosts.remove_host(host=server.host) == "ok"
    rotation = await server.move()
    assert (rotation["state"], rotation["step"]) == ("cancelled", "host_removed")
    assert server.cloud.created == before
    assert (await hosts.get_host(host=server.host))["status"] == "disabled"


# When the administrator acts, as the node's step that he acts just before: while the replacement
# is prepared, with claims paused, with the Host stopped, before the new node enrolls it, after
# that but before its first heartbeat, and after that.
PHASES = ("transfer", "stop", "final", "deploy", "heartbeat", "readiness", "wipe")
#: Where the first replacement fails: not at all, before the Host is bound to it, or after.
FAILURES = ("none", "final copy", "start")


def _act_during(server, hosts, phase: str, act) -> None:
    if phase == "final":
        transfer = server.nodes.transfer

        async def final_only(*args, final, **kwargs):
            if final:
                await act()
            return await transfer(*args, final=final, **kwargs)

        server.nodes.transfer = final_only
    elif phase == "heartbeat":
        beat = hosts.record_host_heartbeat

        class Beats:
            """The pool the nodes see, whose first heartbeat after an enrollment is late."""

            register_host = staticmethod(hosts.register_host)

            @staticmethod
            async def record_host_heartbeat(**kwargs):
                await act()
                return await beat(**kwargs)

        server.nodes.hosts = Beats
    else:
        step = getattr(server.nodes, phase)

        async def acts_first(*args, **kwargs):
            await act()
            return await step(*args, **kwargs)

        setattr(server.nodes, phase, acts_first)


async def fall_silent(db, host: str) -> None:
    """Only a Host that has not reported for ten minutes can be forced out."""
    await db.execute(
        "UPDATE agent_runner_hosts SET last_heartbeat_at=NOW() - INTERVAL '11 minutes' "
        "WHERE host=$1",
        host,
    )


@pytest.mark.parametrize("fails", FAILURES)
@pytest.mark.parametrize("phase", PHASES)
@pytest.mark.parametrize("action", ["remove", "force", "pause", "resume"])
@pytest.mark.parametrize("before", ["online", "draining", "offline"])
async def test_a_server_ends_as_the_administrator_left_it(
    server, hosts, host_pool_db, before, action, phase, fails
):
    """Offline is set at the moment of the action: a stopped Host turns offline by itself."""
    if before == "draining":
        await hosts.set_host_status(host=server.host, status="draining")
    server.nodes.fail_final_copy = fails == "final copy"
    if fails == "start":
        deploy, failed = server.nodes.deploy, []

        async def first_new_node_fails(node, profile, intent, token, **kwargs):
            if token is not None and not failed:
                failed.append(node.display_name)
                server.nodes.fail_start_on.add(node.display_name)
            return await deploy(node, profile, intent, token, **kwargs)

        server.nodes.deploy = first_new_node_fails
    accepted: list[bool] = []

    async def act():
        if accepted:
            return
        accepted.append(False)
        if before == "offline":
            async with host_pool_db.acquire() as conn:
                await conn.execute(
                    "UPDATE agent_runner_hosts SET status='offline' WHERE host=$1", server.host
                )
        if action in ("remove", "force"):
            if action == "force":
                await fall_silent(host_pool_db, server.host)
            outcome = await hosts.remove_host(host=server.host, force=action == "force")
            accepted[0] = outcome in ("ok", "draining")
            assert accepted[0], outcome
            # The maintenance runs all the time.
            await hosts.finish_host_removals()
        else:
            status = "draining" if action == "pause" else "online"
            accepted[0] = await hosts.set_host_status(host=server.host, status=status) == "ok"
            assert accepted[0]

    _act_during(server, hosts, phase, act)
    rotation = await server.move()

    assert accepted, "the move never came to this phase"
    assert rotation["state"] in ("succeeded", "cancelled"), rotation
    async with host_pool_db.acquire() as conn:
        assert await conn.fetchval("SELECT count(*) FROM agent_host_admission_holds") == 0
    await hosts.finish_host_removals()
    row = await hosts.get_host(host=server.host)
    ends = {
        "remove": ("disabled", False),
        "force": ("disabled", False),
        "pause": ("draining", True),
        "resume": ("online", True),
    }
    if action == "resume" and phase == "wipe" and before == "offline":
        assert row["status"] in ("online", "offline")
        return
    assert (row["status"], row["enrolled"]) == ends[action]
    if rotation["state"] == "cancelled":
        assert row["status"] == "disabled"
        kept = await server.repo.get_allocation(server.allocation_id)
        assert kept["desired_state"] == "present"


async def test_a_server_removed_while_its_replacement_is_prepared_is_not_moved(server, hosts):
    async def act():
        assert await hosts.remove_host(host=server.host) == "ok"

    during(server, "transfer", act)
    rotation = await server.move()

    assert (rotation["state"], rotation["step"]) == ("cancelled", "host_removed")
    assert "stop" not in [step for step, _node in server.nodes.calls]
    # The replacement is released, the old server is not.
    kept = await server.repo.get_allocation(server.allocation_id)
    assert kept["desired_state"] == "present"
    assert len(server.cloud.created) == 2
    assert len(server.cloud.released) == 1
    assert kept["external_id"] not in server.cloud.released


async def test_a_forced_removal_cannot_be_resumed_during_the_move(server, hosts, host_pool_db):
    async def act():
        await fall_silent(host_pool_db, server.host)
        assert await hosts.remove_host(host=server.host, force=True, reason="gone") == "ok"
        assert await hosts.set_host_status(host=server.host, status="online") == "invalid"

    during(server, "stop", act)
    assert (await server.move())["state"] == "succeeded"

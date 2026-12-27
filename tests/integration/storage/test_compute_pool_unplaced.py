"""A pool whose setup names one node type, when CloudLab cannot place its first server."""

from __future__ import annotations

import pytest
from tests.support.compute_world import World

pytestmark = [pytest.mark.dbtest, pytest.mark.asyncio]


async def _pass(world, hours: float) -> None:
    end = world.clock.t + hours * 3600
    tick = 0
    while world.clock.t < end:
        await world.tick(15)
        if tick % 2 == 0:
            await world.control()
            await world.reap()
        await world.consume()
        tick += 1


@pytest.mark.parametrize("delete_refused", [False, True], ids=["delete-ok", "delete-400"])
@pytest.mark.parametrize("removed_after", [5, 45], ids=["gone-at-once", "failure-shown-45s"])
@pytest.mark.parametrize("listed", [True, False], ids=["default-type-list", "pinned-type"])
async def test_the_pool_adds_another_server_after_one_cloudlab_could_not_place(
    storage_db, monkeypatch, listed, removed_after, delete_refused
):
    world = World(1)
    configuration = {} if listed else {"node_types": [], "bindings": {"phystype": "t1"}}
    await world.set_up(
        storage_db,
        monkeypatch,
        {"min_hosts": 1, "max_hosts": 2, "configuration": configuration},
    )
    try:
        world.portal.delete_refused = delete_refused
        world.portal.capacity = False
        world.rng.random = lambda: 0.9  # accepted, then failed: a reservation violation
        world.rng.uniform = lambda low, high: removed_after if (low, high) == (5, 120) else 65
        await _pass(world, 0.1)
        assert sum(e[1] == "created" for e in world.events) >= 1
        world.portal.capacity = True
        await _pass(world, 2)
        state = await world.dump()
        assert [status for _, status in state["alive"]] == ["ready"]
        assert state["runtime"]["blocker_code"] is None
    finally:
        await world.tear_down()

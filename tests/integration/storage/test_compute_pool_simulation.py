"""The server pool under a slow, silent, refusing or wrong provider, in virtual time.

A few short runs with fixed seeds. For a long one set ``SIM_FIRST``, ``SIM_SEEDS`` and the hours,
and run it with several workers.
"""

from __future__ import annotations

import json
import os

import pytest
from tests.support.compute_world import World

pytestmark = [pytest.mark.dbtest, pytest.mark.asyncio, pytest.mark.timeout(900)]

FAULTY_HOURS = float(os.environ.get("SIM_FAULTY_HOURS", "1"))
CALM_HOURS = float(os.environ.get("SIM_CALM_HOURS", "1.5"))
IDLE_HOURS = float(os.environ.get("SIM_IDLE_HOURS", "0.5"))
FIRST = int(os.environ.get("SIM_FIRST", "5"))
SEEDS = range(FIRST, FIRST + int(os.environ.get("SIM_SEEDS", "1")))


async def drive(world: World, hours: float, *, faulty: bool, arrivals_per_hour: float) -> None:
    rng, clock = world.rng, world.clock
    end = clock.t + hours * 3600
    outage_ends = 0.0
    tick = 0
    while clock.t < end:
        world.faulty = faulty
        if faulty:
            world.slow = True
            world.portal.fault_rate = 0.05
            world.ssh_fault_rate = 0.05
            if clock.t >= outage_ends:
                world.portal.outage = None
                if rng.random() < 15 / 3600:  # about one an hour
                    world.portal.outage = rng.choice(["500", "timeout", "refused", "429"])
                    outage_ends = clock.t + rng.uniform(60, 2400)
                    world.note("outage", world.portal.outage, f"until {outage_ends:.0f}")
            world.portal.capacity = rng.random() > 0.2
            if world.runs and rng.random() < 15 / 7200:
                world.note("restart", "control plane")
                world.restart()
            for host in world.sim_hosts.values():
                if host.up and rng.random() < 15 / (6 * 3600):
                    host.silent_until = clock.t + rng.uniform(60, 2400)
                    world.note("silent", host.name, f"until {host.silent_until:.0f}")
            for experiment in world.portal.alive():
                if rng.random() < 15 / (6 * 3600):
                    experiment.incomplete_until = clock.t + rng.uniform(60, 1200)
        else:
            world.slow = False
            world.portal.fault_rate = world.ssh_fault_rate = 0.0
            world.portal.outage = None
            world.portal.capacity = True
        await world.tick(15)
        if rng.random() < arrivals_per_hour * 15 / 3600:
            for _ in range(rng.choice([1, 1, 2, 8])):
                await world.submit()
        if tick % 2 == 0:
            await world.control()
            await world.renew()
            await world.reap()
        await world.consume()
        tick += 1


async def untracked(world: World) -> list[str]:
    """The experiments that exist, and cost money, while no record says so."""
    known = {
        row["external_id"]
        for row in await world.repo.list_allocations()
        if row["observed_state"] not in {"terminated", "absent"}
    }
    unanswered = []
    for operation in await world.repo.list_operations(kinds=["acquire"]):
        if operation["state"] in {"running", "waiting", "blocked", "unknown"}:
            known.add((operation["result"].get("resource_ref") or {}).get("external_id"))
        if operation["state"] == "unknown":
            # It stopped with an alert, for an administrator to find what its create made.
            unanswered.append("ca-" + operation["allocation_id"].replace("-", "")[:10])
    return [
        experiment.name
        for experiment in world.portal.alive()
        if experiment.id not in known and not experiment.name.startswith(tuple(unanswered))
    ]


def report(world: World, seed: int, state: dict, problems: list) -> None:
    longest = [round(waited) for waited in sorted(world.started.values())[-5:]]
    print("SIMULATION", seed, problems, dict(world.alerts), "longest waits", longest)
    if problems:
        print("STATE", json.dumps(state, default=str, indent=1))
        print("EVENTS", *world.events[-300:], sep="\n  ")


@pytest.mark.parametrize("seed", SEEDS)
async def test_the_pool_goes_on_after_faults_stop(storage_db, monkeypatch, seed):
    world = World(seed)
    policy = {"min_hosts": seed % 3, "max_hosts": 3 + seed % 2}
    await world.set_up(storage_db, monkeypatch, policy)
    try:
        await drive(world, FAULTY_HOURS, faulty=True, arrivals_per_hour=6)
        await drive(world, CALM_HOURS, faulty=False, arrivals_per_hour=6)
        problems = [
            f"turn {job} waits for {world.clock.t - since:.0f} s"
            for job, since in world.waits.items()
            if world.clock.t - since > 3600
        ]
        await drive(world, IDLE_HOURS, faulty=False, arrivals_per_hour=0)
        state = await world.dump()
        problems += [f"nobody tracks {name}" for name in await untracked(world)]
        if world.waits:
            problems.append(f"{len(world.waits)} turns still wait")
        # The pool takes about an hour to release each server that the chats made it add.
        if len(world.portal.alive()) != policy["min_hosts"] and IDLE_HOURS >= 5:
            problems.append(f"{len(world.portal.alive())} servers, minimum {policy['min_hosts']}")
        # A refused renewal ends blocked and is asked again under a new operation.
        problems += [
            f"stopped: {operation}"
            for operation in state["operations"]
            if operation[1] in {"blocked", "unknown"} and operation[0] != "extend"
        ]
        problems += world.violations
        report(world, seed, state, problems)
        assert not problems
    finally:
        await world.tear_down()


@pytest.mark.parametrize("seed", SEEDS)
async def test_a_wrong_404_leaves_no_server_that_nobody_tracks(storage_db, monkeypatch, seed):
    """Half of the new experiments answer some reads with 404 and refuse to be deleted at first."""
    world = World(seed)
    world.portal.misreads = 0.5
    await world.set_up(storage_db, monkeypatch, {"min_hosts": 1, "max_hosts": 3})
    try:
        await drive(world, FAULTY_HOURS, faulty=True, arrivals_per_hour=6)
        await drive(world, IDLE_HOURS, faulty=False, arrivals_per_hour=0)
        lost = await untracked(world)
        report(world, seed, await world.dump(), lost)
        assert not lost
    finally:
        await world.tear_down()

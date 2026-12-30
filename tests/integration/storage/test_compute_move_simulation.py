"""Random faults and control-plane deaths at every step of a node move, against the real store.

A few fixed seeds. For a long run set ``SIM_FIRST`` and ``SIM_SEEDS`` and use several workers.
"""

from __future__ import annotations

import os
import random
from collections import Counter
from datetime import UTC, datetime, timedelta

import pytest
from tests.integration.storage.test_compute_rotation_capacity import move, rig, wake

from cloud_agent.ports.external.compute_provider import (
    AcquisitionResolution,
    ProviderError,
    ProviderReceipt,
)
from cloud_agent.storage._sql.compute_admission import host_compute_admission, lock_compute_entry

pytestmark = [pytest.mark.dbtest, pytest.mark.asyncio]

FIRST, SEEDS = int(os.environ.get("SIM_FIRST", 0)), int(os.environ.get("SIM_SEEDS", 8))
EFFECTS = (
    "stage",
    "transfer",
    "stop",
    "deploy",
    "readiness",
    "wipe",
    "revoke_transfer",
    "quiesce",
    "inventory",
)


class Died(BaseException):
    """The control plane's process ended here; nothing after this line of it ran."""


@pytest.mark.parametrize("misreads", [0, 0.3], ids=["right-404", "wrong-404"])
@pytest.mark.parametrize("seed", range(FIRST, FIRST + SEEDS))
async def test_a_move_under_faults(
    host_pool_db, host_pool_store, hosts, monkeypatch, seed, misreads
):
    """``misreads``: how often CloudLab answers 404 for an experiment that lives."""
    rng = random.Random(seed)
    r = await rig(host_pool_db, host_pool_store, hosts, monkeypatch, node_types=("t1", "t2", "t3"))
    source = (await r.repo.get_allocation(r.allocation_id))["nodes"][0]["name"]
    running, latest, trace, problems, faults = {source}, [0], [], [], [True]
    r.nodes.data[source] = 0
    receipts = {}
    rate = rng.choice([0.05, 0.15, 0.3])

    def fault(where, kinds=("ssh", "ssh", "unknown", "slow", "bug", "died", "died")):
        if not faults[0] or rng.random() > rate:
            return
        kind = rng.choice(kinds)
        trace.append(f"  FAULT {kind} {where}")
        if kind == "died":
            raise Died
        if kind == "bug":
            raise RuntimeError("synthetic")
        code = {"ssh": "ssh_connection_failed", "unknown": "result_unknown"}.get(
            kind, "temporarily_unavailable"
        )
        raise ProviderError(code, "synthetic", retryable=kind == "slow")

    def wrap(name):
        original = getattr(r.nodes, name)

        async def effect(node, *args, **kwargs):
            fault(f"before {name}")
            shown = getattr(node, "display_name", None)
            other = [n for n in running if n != shown]
            if name == "deploy" and other:
                problems.append(f"deployed on {shown} while {other} runs")
            if name == "wipe":
                keeps = [d for n, d in r.nodes.data.items() if n != shown]
                if latest[0] not in keeps:
                    problems.append(f"wiped {shown}, the only copy of {latest[0]}: {r.nodes.data}")
            result = await original(node, *args, **kwargs)
            trace.append(
                f"  {name} {shown} { ({k: v for k, v in kwargs.items() if k == 'final'}) }"
            )
            if name == "deploy" and result.ready:
                running.add(shown)
            if name in ("stop", "wipe", "quiesce"):
                running.discard(shown)
            fault(f"after {name}")
            return result

        monkeypatch.setattr(r.nodes, name, effect)

    for name in EFFECTS:
        wrap(name)
    for name in ("acquire", "inspect", "release"):
        original = getattr(r.cloud, name)

        async def call(*args, _original=original, _name=name):
            # Recovery finds every create here. One that it cannot resolve stops by design.
            if _name != "acquire":
                fault(f"before {_name}", ("slow", "slow", "bug", "died"))
            if _name in ("inspect", "release") and faults[0] and rng.random() < misreads:
                # A 404 for an experiment that lives.
                trace.append(f"  FAULT misread {_name} {args[0].external_id}")
                if _name == "inspect":
                    raise ProviderError("resource_visibility_unknown", "404")
                return ProviderReceipt(outcome="unknown", resource=args[0])
            result = await _original(*args)
            if _name == "acquire":
                receipts[args[1].allocation_id] = result
                fault("after acquire", ("bug", "died"))
            if _name == "release":
                fault("after release", ("died",))
            if _name == "inspect":
                fault(f"after {_name}", ("slow", "bug", "died"))
            return result

        monkeypatch.setattr(r.cloud, name, call)

    async def recover(intent):
        receipt = receipts.get(intent.allocation_id)
        if receipt is None:
            return AcquisitionResolution(outcome="not_created")
        return AcquisitionResolution(outcome="confirmed", receipt=receipt)

    monkeypatch.setattr(r.cloud, "recover_acquire", recover)
    for name in (
        "checkpoint_operation",
        "finish_operation",
        "rebind_slot_host",
        "set_rotation_hold",
        "create_rotation_candidate",
        "abandon_candidate",
    ):
        original = getattr(r.repo, name, None)
        if original is None:
            continue

        async def stored(*args, _original=original, _name=name, **kwargs):
            if faults[0] and rng.random() < rate / 4:
                trace.append(f"  FAULT died before {_name}")
                raise Died
            result = await _original(*args, **kwargs)
            if faults[0] and rng.random() < rate / 4:
                trace.append(f"  FAULT died after {_name}")
                raise Died
            return result

        monkeypatch.setattr(r.repo, name, stored)

    async def claims_open():
        async with host_pool_db.acquire() as conn, conn.transaction():
            await lock_compute_entry(conn)
            return (await host_compute_admission(conn, r.host))[1]

    async def serve():
        """Turns write on the node the Host runs on while claims are open."""
        if await claims_open():
            for node in running:
                latest[0] += 1
                r.nodes.data[node] = latest[0]

    async def beat():
        async with host_pool_db.acquire() as conn:
            if running:
                await conn.execute(
                    "UPDATE agent_runner_hosts SET last_heartbeat_at=clock_timestamp(),"
                    "status=CASE WHEN status='offline' THEN 'online' ELSE status END"
                )

    async def step():
        claimed = await r.repo.claim_operation(worker_id=f"w{rng.random()}")
        if claimed is None:
            await beat()
            await serve()
            return await wake(host_pool_db)
        trace.append(f"{claimed['kind']} {claimed['step']}")
        try:
            await r.worker.execute_claimed(claimed)
        except Died:
            async with host_pool_db.acquire() as conn:
                await conn.execute(
                    "UPDATE agent_compute_operations SET lease_expires_at=NOW()-interval '1 s' "
                    "WHERE state='running'"
                )
        await serve()
        return 1

    async def retry_blocked():
        count = 0
        for op in await r.repo.list_operations():
            if op["state"] in ("blocked", "unknown"):
                reasons = [x["code"] for x in op["result"].get("blocked_reasons") or []]
                stops[f"{op['kind']}:{op['state']}:{op['step']}:{','.join(reasons)}"] += 1
                try:
                    await r.repo.retry_operation(op["id"])
                    count += 1
                except Exception as exc:
                    trace.append(f"retry of {op['kind']} refused: {getattr(exc, 'code', exc)}")
        return count

    async def look():
        """What the scheduler does every 30 seconds for servers taken as gone."""
        snapshot = await r.repo.scheduling_inventory()
        await r.worker.reconciler.gone.queue_looks(snapshot, datetime.now(UTC))

    monkeypatch.setattr("cloud_agent.application.compute.compute_gone._FIRST_LOOK", timedelta(0))
    monkeypatch.setattr("cloud_agent.application.compute.compute_gone._LOOK_SECONDS", 1e-3)
    # Waits are ended at once here, so the time after which a DELETE is sent again must be over.
    monkeypatch.setattr("cloud_agent.application.compute.compute_release._ASK_AGAIN", timedelta(0))
    alerts = []

    async def alert(event, details=None, **more):
        alerts.append(str(details or more))

    monkeypatch.setattr("cloud_agent.application.compute.compute_steps.deliver_event", alert)
    stops: Counter[str] = Counter()
    await move(r)
    for i in range(400):
        if i == 60:
            faults[0] = False
        if not await step():
            if faults[0]:
                faults[0] = False
            if not await retry_blocked() or sum(stops.values()) > 12:
                break
    else:
        problems.append("does not settle")
    faults[0] = False
    await look()
    for _ in range(20):
        await step()

    operations = await r.repo.list_operations()
    rotation = next(op for op in operations if op["kind"] == "rotate")
    alive = set(r.cloud.experiments) - r.cloud.deleted
    rows = {a["external_id"]: a for a in await r.repo.list_allocations()}
    if len(running) != 1:
        problems.append(f"the Host runs on {sorted(running)}")
    elif r.nodes.data.get(next(iter(running))) != latest[0]:
        problems.append(f"serves old files: {r.nodes.data}, last written {latest[0]}")
    if not await claims_open():
        problems.append("claims stay closed")
    if rotation["state"] not in ("succeeded", "failed", "cancelled"):
        problems.append(f"the move ends as {rotation['state']} at {rotation['step']}")
    if len(alive) != 1:
        problems.append(f"{len(alive)} servers left")
    for external_id in alive:
        row = rows.get(external_id)
        if row is None or row["observed_state"] in ("terminated", "absent"):
            problems.append(f"untracked server {external_id}")
    print("FOUND", sum("lists a server again" in a for a in alerts))
    print("MOVE", seed, rate, rotation["state"], rotation["step"], "STOPS", dict(stops))
    if problems:
        print("\n".join(trace[-150:]))
    assert not problems, problems

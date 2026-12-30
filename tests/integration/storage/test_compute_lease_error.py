"""A server whose lease Blazar put in ``ERROR`` when an update of it failed; its instance runs on."""

from __future__ import annotations

from unittest.mock import AsyncMock

import pytest
from tests.support.compute_workflow import rig, run_next
from tests.support.storage import partial_storage
from tests.unit.test_compute_chameleon import provider, running, site  # noqa: F401

from cloud_agent.application.compute import compute_steps
from cloud_agent.application.compute.compute_reconcile import ComputeReconciler
from cloud_agent.storage._sql.compute_admission import host_compute_admission
from cloud_agent.workers.compute_resources import ComputeResourceWorker

pytestmark = [pytest.mark.dbtest, pytest.mark.asyncio]


@pytest.mark.parametrize(
    ("instance", "admission"),
    [("ACTIVE", (False, True)), ("ERROR", (False, False)), (None, (False, False))],
)
async def test_only_the_new_chats_stop_while_the_instance_runs(
    instance,
    admission,
    site,  # noqa: F811
    provider,  # noqa: F811
    host_pool_db,
    host_pool_store,
    hosts,
    monkeypatch,
):
    ref = await running(site, provider)
    site.leases[ref.external_id]["status"] = "ERROR"
    if instance is None:
        site.servers.clear()
    else:
        next(iter(site.servers.values()))["status"] = instance
    seen = await provider.inspect(ref)
    r = await rig(host_pool_store, hosts, monkeypatch)
    assert (await run_next(r))["state"] == "succeeded"
    row = await r.repo.get_allocation(r.op["allocation_id"])
    host = row["hosts"][0]["host"]
    async with host_pool_db.acquire() as conn:
        assert await host_compute_admission(conn, host) == (True, True)

    r.provider.inspect.return_value = r.observation.model_copy(
        update={
            "state": seen.state,
            "raw_state": seen.raw_state,
            "nodes": r.observation.nodes if seen.nodes else (),
            "scope_complete": seen.scope_complete,
        }
    )
    await r.commands.queue_inspection(row, request_key="inspect:error")
    assert (await run_next(r))["state"] == "succeeded"

    async with host_pool_db.acquire() as conn:
        # Whether it may take a new chat, and any claim at all.
        assert await host_compute_admission(conn, host) == admission


class Lease:
    """A serving server whose provider state a test sets, and the alerts about it."""

    def __init__(self, r, monkeypatch) -> None:
        self.r, self.alerts, self.reads = r, [], 0

        async def deliver(event, details):
            self.alerts.append((event, details["host"]))

        monkeypatch.setattr(compute_steps, "deliver_event", deliver)

    async def reads_as(self, state: str, raw_state: str) -> None:
        self.r.provider.inspect.return_value = self.r.observation.model_copy(
            update={"state": state, "raw_state": raw_state}
        )
        row = await self.r.repo.get_allocation(self.r.op["allocation_id"])
        self.reads += 1
        await self.r.commands.queue_inspection(row, request_key=f"inspect:{self.reads}")
        assert (await run_next(self.r))["state"] == "succeeded"

    def restart_worker(self, hosts) -> None:
        reconciler = ComputeReconciler(
            commands=self.r.commands,
            store=partial_storage(compute_resources=self.r.repo, host_pool=hosts),
            bootstrap=self.r.bootstrap,
        )
        self.r.worker = ComputeResourceWorker(reconciler, autoscaler=AsyncMock())


async def test_an_administrator_hears_once_of_a_failed_lease_until_it_recovers(
    host_pool_store, hosts, monkeypatch
):
    r = await rig(host_pool_store, hosts, monkeypatch)
    assert (await run_next(r))["state"] == "succeeded"
    host = (await r.repo.get_allocation(r.op["allocation_id"]))["hosts"][0]["host"]
    lease = Lease(r, monkeypatch)
    alert = ("compute_lease_error", host)

    await lease.reads_as("ready", "ready")
    assert lease.alerts == []
    await lease.reads_as("unknown", "lease_error")
    assert lease.alerts == [alert]
    # Neither the next reads, nor another update that fails too, nor a new worker repeat it.
    await lease.reads_as("unknown", "lease_error")
    await lease.reads_as("pending", "lease_updating")
    await lease.reads_as("unknown", "lease_error")
    lease.restart_worker(hosts)
    await lease.reads_as("unknown", "lease_error")
    assert lease.alerts == [alert]

    await lease.reads_as("ready", "ready")
    await lease.reads_as("unknown", "lease_error")
    assert lease.alerts == [alert, alert]

"""A server whose lease Blazar put in ``ERROR`` when an update of it failed; its instance runs on."""

from __future__ import annotations

import pytest
from tests.support.compute_workflow import rig, run_next
from tests.unit.test_compute_chameleon import provider, running, site  # noqa: F401

from cloud_agent.storage._sql.compute_admission import host_compute_admission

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

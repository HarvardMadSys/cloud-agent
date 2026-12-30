"""How many sandboxes the Servers page says that a host has."""

from __future__ import annotations

import pytest
from tests.support.admin_sandboxes import seed
from tests.support.compute_resources import resource

pytestmark = [pytest.mark.dbtest, pytest.mark.asyncio]


async def test_a_host_counts_the_sandboxes_that_the_sandboxes_page_lists_on_it(
    host_pool_db, host_pool_store, hosts
):
    await resource(host_pool_store, hosts)
    kept = ("running", "running", "stopped", "provisioning", "lost")
    for index, state in enumerate(kept):
        await seed(host_pool_db, host_pool_store, f"kept-{index}", state=state, host="machine")
    for state in ("running", "stopped"):
        await seed(host_pool_db, host_pool_store, f"hidden-{state}", state=state, host="machine")
    async with host_pool_db.acquire() as conn:
        await conn.execute(
            "UPDATE agent_sandboxes SET archived_at=NOW() WHERE starts_with(id,'hidden-')"
        )
    inventory = await host_pool_store.compute_resources.server_inventory()
    [host] = inventory["hosts"]
    for state, count in (("running", 2), ("stopped", 1)):
        page = await host_pool_store.admin_sandboxes.list_sandboxes(
            cursor=None, limit=10, state=state
        )
        assert host[f"{state}_sandboxes"] == page.total_count == count

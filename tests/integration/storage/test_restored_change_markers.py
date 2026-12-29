"""After a dump is restored into another cluster, whose transaction ids start low again.

``pg_dump`` keeps the xid8 values that the old cluster wrote. Here they are written ahead of this
cluster's counter, which is what a new cluster sees.
"""

from __future__ import annotations

import asyncio
from typing import Any

import pytest

from cloud_agent.domain.cursors import LONGEST_SNAPSHOT_CURSOR, decode_cursor, encode_cursor
from cloud_agent.schemas.admin_sandbox_inventory import (
    AdminSandboxInventoryPage,
    SandboxInventoryCursor,
    inventory_scope,
)
from cloud_agent.schemas.notification_state import NotificationStateCursor, notification_scope
from cloud_agent.storage.notification_state import read_notification_state
from cloud_agent.storage.repositories.admin.sandbox_inventory import PostgresAdminSandboxInventory
from cloud_agent.storage.repositories.notification_maintenance import (
    PostgresNotificationMaintenanceRepository,
)

pytestmark = [pytest.mark.dbtest, pytest.mark.asyncio]

_AHEAD = "(pg_current_xact_id()::text::numeric + 1000000)::text::xid8"
_SCOPE = inventory_scope("running", False, 200)
#: Every marker and floor, by where it is.
_IDS = """
    SELECT 'admin' AS place,entity_id AS id,change_xid::text AS xid FROM agent_admin_sandbox_changes
    UNION ALL SELECT 'admin floor','',floor_xid::text FROM agent_admin_sandbox_change_floor
    UNION ALL SELECT 'owner',entity_id,change_xid::text FROM agent_notification_changes
    UNION ALL SELECT 'owner floor',user_id,floor_xid::text FROM agent_notification_change_floors
    ORDER BY 1,2
"""


async def _write_markers(pool: Any, xid: str) -> None:
    async with pool.acquire() as conn:
        await conn.execute(
            f"""
            INSERT INTO agent_admin_sandbox_change_floor (id,floor_xid) VALUES (TRUE,{xid})
            ON CONFLICT (id) DO UPDATE SET floor_xid=EXCLUDED.floor_xid;
            INSERT INTO agent_admin_sandbox_changes (kind,entity_id,change_xid)
            VALUES ('host','a-host',{xid});
            INSERT INTO agent_notification_change_floors (user_id,floor_xid) VALUES ('owner',{xid});
            INSERT INTO agent_notification_changes (kind,entity_id,user_id,change_xid,changed_at)
            VALUES ('thread','a-thread','owner',{xid},NOW());
            """
        )


async def _inventory(pool: Any, cursor: str | None = None) -> AdminSandboxInventoryPage:
    return await PostgresAdminSandboxInventory(pool).read(
        cursor=decode_cursor(
            cursor, SandboxInventoryCursor, _SCOPE, longest=LONGEST_SNAPSHOT_CURSOR
        ),
        state="running",
        include_archived=False,
        limit=200,
    )


async def _notifications(pool: Any, cursor: str | None = None) -> dict[str, Any]:
    page = await read_notification_state(pool, user_id="owner", cursor_value=cursor, limit=100)
    while page["next_cursor"]:
        page = await read_notification_state(
            pool, user_id="owner", cursor_value=page["next_cursor"], limit=100
        )
    return page


async def test_pages_read_on_after_a_restore(host_pool_db):
    await _write_markers(host_pool_db, _AHEAD)
    maintenance = PostgresNotificationMaintenanceRepository(host_pool_db)

    assert await maintenance.adopt_restored_markers() == 4

    # What both readers in the web app do: a snapshot, then the changes since.
    inventory = await _inventory(host_pool_db)
    changes = await _inventory(host_pool_db, inventory.change_cursor)
    assert not changes.reset_required
    assert changes.hosts == [], "a change from before the snapshot was sent again"
    notifications = await _notifications(host_pool_db)
    assert not (await _notifications(host_pool_db, notifications["change_cursor"]))[
        "reset_required"
    ]
    assert await maintenance.adopt_restored_markers() == 0


async def test_a_new_inventory_cursor_is_good_while_an_older_transaction_runs(host_pool_db):
    """Its xmin is that transaction's id, which the floor may not pass."""
    await _write_markers(host_pool_db, _AHEAD)
    async with host_pool_db.acquire() as conn, conn.transaction():
        await conn.fetchval("SELECT pg_current_xact_id()::text")
        await PostgresNotificationMaintenanceRepository(host_pool_db).adopt_restored_markers()

        inventory = await _inventory(host_pool_db)
        assert not (await _inventory(host_pool_db, inventory.change_cursor)).reset_required


async def test_a_cursor_from_before_the_restore_starts_again(host_pool_db):
    """Also where nothing was ever pruned, so that there is no floor to refuse it."""
    ahead = "9000000000:9000000000:"
    changes = await _inventory(
        host_pool_db,
        encode_cursor(SandboxInventoryCursor(scope=_SCOPE, database_snapshot=ahead)),
    )
    assert changes.reset_required
    notifications = await _notifications(
        host_pool_db,
        encode_cursor(
            NotificationStateCursor(scope=notification_scope("owner", 100), database_snapshot=ahead)
        ),
    )
    assert notifications["reset_required"]


async def test_markers_of_this_cluster_are_never_touched(host_pool_db):
    """Not the newest one either, nor one that another transaction is about to commit."""
    await _write_markers(host_pool_db, "pg_current_xact_id()")
    before = await host_pool_db.fetch(_IDS)
    maintenance = PostgresNotificationMaintenanceRepository(host_pool_db)

    async with host_pool_db.acquire() as conn, conn.transaction():
        await conn.execute("SELECT agent_mark_admin_sandbox_change('host','a-new-host')")
        assert await maintenance.adopt_restored_markers() == 0

    after = await host_pool_db.fetch(_IDS)
    assert [row for row in after if row["id"] != "a-new-host"] == before


async def test_a_change_made_while_the_markers_are_adopted_keeps_its_own_id(host_pool_db):
    await _write_markers(host_pool_db, _AHEAD)
    maintenance = PostgresNotificationMaintenanceRepository(host_pool_db)
    async with host_pool_db.acquire() as conn:
        async with conn.transaction():
            await conn.execute("SELECT agent_mark_admin_sandbox_change('host','a-host')")
            written = await conn.fetchval("SELECT pg_current_xact_id()::text")
            adoption = asyncio.create_task(maintenance.adopt_restored_markers())
            async with asyncio.timeout(5), host_pool_db.acquire() as watcher:
                while not await watcher.fetchval(
                    "SELECT count(*) FROM pg_locks WHERE NOT granted AND transactionid::text=$1",
                    written,
                ):
                    await asyncio.sleep(0.01)
        assert await adoption == 3
    ids = {(row["place"], row["id"]): row["xid"] for row in await host_pool_db.fetch(_IDS)}
    assert ids[("admin", "a-host")] == written


async def test_two_control_planes_adopt_the_markers_once(host_pool_db):
    await _write_markers(host_pool_db, _AHEAD)
    maintenance = PostgresNotificationMaintenanceRepository(host_pool_db)

    adopted = await asyncio.gather(*(maintenance.adopt_restored_markers() for _ in range(2)))

    assert sum(adopted) == 4

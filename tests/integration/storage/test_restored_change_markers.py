"""After a dump is restored into another cluster, whose transaction ids start low again.

``pg_dump`` keeps the xid8 values that the old cluster wrote. Here they are written ahead of this
cluster's counter, which is what a new cluster sees.
"""

from __future__ import annotations

import asyncio
from typing import Any

import asyncpg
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

    assert await maintenance.adopt_restored_markers()

    # What both readers in the web app do: a snapshot, then the changes since.
    inventory = await _inventory(host_pool_db)
    changes = await _inventory(host_pool_db, inventory.change_cursor)
    assert not changes.reset_required
    assert changes.hosts == [], "a change from before the snapshot was sent again"
    notifications = await _notifications(host_pool_db)
    assert not (await _notifications(host_pool_db, notifications["change_cursor"]))[
        "reset_required"
    ]
    stamped = await host_pool_db.fetch(_IDS)
    assert await maintenance.adopt_restored_markers()
    assert await host_pool_db.fetch(_IDS) == stamped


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
        assert await maintenance.adopt_restored_markers()

    after = await host_pool_db.fetch(_IDS)
    assert [row for row in after if row["id"] != "a-new-host"] == before


async def test_a_user_who_writes_a_marker_meanwhile_is_never_waited_for(host_pool_db):
    """Waiting for one held marker while holding others could be a deadlock with its writer."""
    await _write_markers(host_pool_db, _AHEAD)
    maintenance = PostgresNotificationMaintenanceRepository(host_pool_db)
    async with host_pool_db.acquire() as conn, conn.transaction():
        await conn.execute("SELECT agent_mark_admin_sandbox_change('host','a-host')")
        written = await conn.fetchval("SELECT pg_current_xact_id()::text")

        async with asyncio.timeout(5):
            assert not await maintenance.adopt_restored_markers()
        # The other tables are done and hold nothing: this write needs no turn.
        await conn.execute("SET LOCAL lock_timeout = '1s'")
        await conn.execute("UPDATE agent_notification_changes SET changed_at=NOW()")

    ids = {(row["place"], row["id"]): row["xid"] for row in await host_pool_db.fetch(_IDS)}
    assert ids[("admin", "a-host")] == written
    assert await maintenance.adopt_restored_markers()


async def test_a_marker_whose_writer_gave_up_is_adopted_next_time(host_pool_db):
    await _write_markers(host_pool_db, _AHEAD)
    maintenance = PostgresNotificationMaintenanceRepository(host_pool_db)
    async with host_pool_db.acquire() as conn:
        transaction = conn.transaction()
        await transaction.start()
        await conn.execute("SELECT agent_mark_admin_sandbox_change('host','a-host')")
        assert not await maintenance.adopt_restored_markers()
        await transaction.rollback()

    before = await host_pool_db.fetch(_IDS)
    assert await maintenance.adopt_restored_markers()
    after = await host_pool_db.fetch(_IDS)
    assert [row["place"] for row, old in zip(after, before, strict=True) if row != old] == ["admin"]


async def test_a_table_that_fails_undoes_no_other(host_pool_db):
    """The sandbox floor's update is refused; the owners' tables come before it."""
    await _write_markers(host_pool_db, _AHEAD)
    before = await host_pool_db.fetch(_IDS)
    maintenance = PostgresNotificationMaintenanceRepository(host_pool_db)
    floor = next(row["xid"] for row in before if row["place"] == "admin floor")
    await host_pool_db.execute(
        "ALTER TABLE agent_admin_sandbox_change_floor "
        f"ADD CONSTRAINT refused CHECK (floor_xid='{floor}'::xid8)"
    )
    try:
        with pytest.raises(asyncpg.CheckViolationError):
            await maintenance.adopt_restored_markers()
    finally:
        await host_pool_db.execute(
            "ALTER TABLE agent_admin_sandbox_change_floor DROP CONSTRAINT refused"
        )
    after = await host_pool_db.fetch(_IDS)
    unchanged = [row["place"] for row, old in zip(after, before, strict=True) if row == old]
    assert unchanged == ["admin floor"]


async def test_two_control_planes_leave_no_marker_behind(host_pool_db):
    await _write_markers(host_pool_db, _AHEAD)
    maintenance = PostgresNotificationMaintenanceRepository(host_pool_db)

    await asyncio.gather(*(maintenance.adopt_restored_markers() for _ in range(2)))

    stamped = await host_pool_db.fetch(_IDS)
    assert await maintenance.adopt_restored_markers()
    assert await host_pool_db.fetch(_IDS) == stamped

"""Real-PostgreSQL snapshot/delta consistency and fleet-independent idle reads."""

import asyncio
import json
from contextlib import asynccontextmanager

import pytest
from tests.support.db import assert_pool_idle

from cloud_agent.domain.cursors import LONGEST_SNAPSHOT_CURSOR, decode_cursor, encode_cursor
from cloud_agent.schemas.admin_sandbox_inventory import (
    SandboxInventoryCursor,
    inventory_scope,
)
from cloud_agent.schemas.admin_sandboxes import SandboxCursor, sandbox_cursor_scope
from cloud_agent.storage.repositories.admin.sandbox_inventory import (
    PostgresAdminSandboxInventory,
    _capture_pages,
    _prune,
)
from cloud_agent.storage.repositories.admin.sandboxes import PostgresAdminSandboxQueries

pytestmark = [pytest.mark.dbtest, pytest.mark.asyncio]


class CountedPool:
    def __init__(self, pool):
        self.pool, self.reads = pool, []

    @asynccontextmanager
    async def acquire(self):
        async with self.pool.acquire() as conn:
            yield CountedConnection(conn, self.reads)


class CountedConnection:
    def __init__(self, conn, reads):
        self.conn, self.reads = conn, reads

    def __getattr__(self, name):
        return getattr(self.conn, name)

    async def fetch(self, sql, *args):
        self.reads.append((sql, args))
        return await self.conn.fetch(sql, *args)

    async def fetchrow(self, sql, *args):
        self.reads.append((sql, args))
        return await self.conn.fetchrow(sql, *args)

    async def fetchval(self, sql, *args):
        self.reads.append((sql, args))
        return await self.conn.fetchval(sql, *args)


async def seed(pool, count):
    async with pool.acquire() as conn:
        await conn.execute(
            """
            INSERT INTO agent_threads(id,user_id,repo,title,execution_profile)
            SELECT 'thread-'||lpad(n::text,6,'0'),'owner','org/repo','Public title','trusted-v1'
            FROM generate_series(1,$1::integer) n
        """,
            count,
        )
        await conn.execute(
            """
            INSERT INTO agent_sandboxes(id,user_id,origin_thread_id,host,container_name,
                runtime_id,execution_profile,state,last_error)
            SELECT 'sandbox-'||lpad(n::text,6,'0'),'owner','thread-'||lpad(n::text,6,'0'),
                'host-one','container-'||n,'codex','trusted-v1','running','PRIVATE error'
            FROM generate_series(1,$1::integer) n
        """,
            count,
        )
        await conn.execute("ANALYZE agent_admin_sandbox_changes")


async def read(pool, cursor=None, *, limit=200, state="running", include_archived=False):
    return await PostgresAdminSandboxInventory(pool).read(
        cursor=decode_cursor(
            cursor,
            SandboxInventoryCursor,
            inventory_scope(state, include_archived, limit),
            longest=LONGEST_SNAPSHOT_CURSOR,
        ),
        state=state,
        include_archived=include_archived,
        limit=limit,
    )


def alone(cursor):
    """The change cursor, as if no other test run shared the database server.

    It lists the open transactions of the whole server, whatever database they are in.
    """
    changes = decode_cursor(
        cursor,
        SandboxInventoryCursor,
        inventory_scope("running", False, 200),
        longest=LONGEST_SNAPSHOT_CURSOR,
    )
    xmin, xmax, _open = changes.database_snapshot.split(":")
    return encode_cursor(changes.model_copy(update={"database_snapshot": f"{xmin}:{xmax}:"}))


def page_bytes(page):
    """The size of a page of changes."""
    return len(
        page.model_copy(update={"change_cursor": alone(page.change_cursor)}).model_dump_json()
    )


async def complete(pool, *, limit=200):
    page = await read(pool, limit=limit)
    rows = list(page.sandboxes)
    while page.next_cursor:
        page = await read(pool, page.next_cursor, limit=limit)
        rows.extend(page.sandboxes)
    return rows, page.change_cursor


@pytest.mark.parametrize("count", [0, 1000])
async def test_unchanged_reads_and_bytes_do_not_scale_with_fleet(host_pool_db, count):
    await seed(host_pool_db, count)
    rows, cursor = await complete(host_pool_db)
    assert len(rows) == count
    assert "PRIVATE" not in json.dumps([row.model_dump(mode="json") for row in rows])
    baseline = CountedPool(host_pool_db)
    legacy_rows, legacy_cursor, legacy_bytes = [], None, 0
    while True:
        legacy = await PostgresAdminSandboxQueries(baseline).list_sandboxes(
            cursor=decode_cursor(legacy_cursor, SandboxCursor, sandbox_cursor_scope("running")),
            limit=200,
            state="running",
        )
        legacy_rows.extend(legacy.sandboxes)
        legacy_bytes += len(legacy.model_dump_json())
        legacy_cursor = legacy.next_cursor
        if not legacy_cursor:
            break
    assert rows == legacy_rows
    assert len(baseline.reads) == 3 * max(1, (count + 199) // 200)
    counted = CountedPool(host_pool_db)
    result = await read(counted, cursor)
    assert result.mode == "delta"
    assert result.sandboxes == result.deleted_ids == result.hosts == []
    assert result.next_cursor is None
    assert len(counted.reads) == 2
    assert page_bytes(result) < 1000
    assert not any("COUNT(*)" in sql or "FROM agent_sandboxes" in sql for sql, _ in counted.reads)
    async with host_pool_db.acquire() as conn:
        sql, args = counted.reads[-1]
        plan = json.loads(
            await conn.fetchval("EXPLAIN (ANALYZE,BUFFERS,FORMAT JSON) " + sql, *args)
        )[0]
    blocks = plan["Plan"].get("Shared Hit Blocks", 0) + plan["Plan"].get("Shared Read Blocks", 0)
    assert blocks < 40
    await assert_pool_idle(host_pool_db)
    print(
        f"N={count}: legacy_queries={len(baseline.reads)}, legacy_bytes={legacy_bytes}, "
        f"idle_queries={len(counted.reads)}, idle_bytes={page_bytes(result)}, shared_blocks={blocks}"
    )


async def test_large_fleet_initial_pages_are_one_snapshot_with_bounded_source_reads(host_pool_db):
    await seed(host_pool_db, 1000)
    counted = CountedPool(host_pool_db)
    page = await read(counted)
    rows, observed = list(page.sandboxes), page.observed_at
    source_reads = [(sql, args) for sql, args in counted.reads if "WITH page AS" in sql]
    assert len(source_reads) == 5
    assert all(args[1] == 201 for _, args in source_reads)
    async with host_pool_db.acquire() as conn:
        await conn.execute("UPDATE agent_threads SET title='New title' WHERE id='thread-000500'")
        await conn.execute("UPDATE agent_sandboxes SET archived_at=NOW() WHERE id='sandbox-000800'")
    while page.next_cursor:
        page = await read(host_pool_db, page.next_cursor)
        assert page.observed_at == observed
        assert page.total_count == 1000
        rows.extend(page.sandboxes)
    assert len(rows) == 1000
    assert rows[499].title == "Public title"
    assert rows[799].archived_at is None
    changes = await read(host_pool_db, page.change_cursor)
    assert [(row.id, row.title) for row in changes.sandboxes] == [("sandbox-000500", "New title")]
    assert changes.deleted_ids == ["sandbox-000800"]


async def test_snapshot_pages_stay_consistent_and_deltas_repair_changes_between_pages(host_pool_db):
    await seed(host_pool_db, 3)
    first = await read(host_pool_db, limit=1)
    async with host_pool_db.acquire() as conn:
        await conn.execute(
            "UPDATE agent_threads SET title='Changed title' WHERE id='thread-000002'"
        )
        # Production deletion retains the immutable history and archives the row.
        await conn.execute("UPDATE agent_sandboxes SET archived_at=NOW() WHERE id='sandbox-000003'")
    second = await read(host_pool_db, first.next_cursor, limit=1)
    third = await read(host_pool_db, second.next_cursor, limit=1)
    assert second.sandboxes[0].title == "Public title"
    assert third.sandboxes[0].id == "sandbox-000003"
    assert first.observed_at == second.observed_at == third.observed_at
    assert first.total_count == second.total_count == third.total_count == 3
    updated = await read(host_pool_db, third.change_cursor, limit=1)
    assert updated.sandboxes[0].title == "Changed title"
    removed = await read(host_pool_db, updated.next_cursor, limit=1)
    assert removed.deleted_ids == ["sandbox-000003"]
    assert removed.change_cursor


async def test_snapshot_expiry_begins_after_capture_is_complete(host_pool_db):
    await seed(host_pool_db, 1)
    async with host_pool_db.acquire() as conn, conn.transaction(isolation="repeatable_read"):
        observed_at, snapshot = await conn.fetchrow("SELECT NOW(),pg_current_snapshot()::text")
        identity = "delayed-inventory-capture"
        await conn.execute(
            """INSERT INTO agent_admin_sandbox_inventory_snapshots
               (id,scope,observed_at,expires_at,database_snapshot,total_count)
               VALUES ($1,$2,$3,clock_timestamp()-interval '1 second',$4::text::pg_snapshot,0)""",
            identity,
            inventory_scope("running", False, 200),
            observed_at,
            snapshot,
        )
        await _capture_pages(conn, identity, observed_at, "running", False, 200)
        assert await conn.fetchval(
            """SELECT expires_at>clock_timestamp()+interval '4 minutes 59 seconds'
               FROM agent_admin_sandbox_inventory_snapshots WHERE id=$1""",
            identity,
        )


async def test_delayed_commit_is_not_skipped_after_a_newer_transaction_commits(host_pool_db):
    await seed(host_pool_db, 2)
    _, initial = await complete(host_pool_db)
    async with host_pool_db.acquire() as slow:
        transaction = slow.transaction()
        await transaction.start()
        try:
            await slow.execute(
                "UPDATE agent_sandboxes SET memory_limit='9g' WHERE id='sandbox-000001'"
            )
            async with host_pool_db.acquire() as fast:
                await fast.execute(
                    "UPDATE agent_sandboxes SET memory_limit='10g' WHERE id='sandbox-000002'"
                )
            first = await read(host_pool_db, initial)
            assert [row.id for row in first.sandboxes] == ["sandbox-000002"]
            await transaction.commit()
        except BaseException:
            await transaction.rollback()
            raise
    later = await read(host_pool_db, first.change_cursor)
    assert [(row.id, row.memory_limit) for row in later.sandboxes] == [("sandbox-000001", "9g")]
    assert not (await read(host_pool_db, later.change_cursor)).sandboxes


async def test_membership_filter_transitions_and_host_deletion_are_delivered(host_pool_db):
    await seed(host_pool_db, 3)
    async with host_pool_db.acquire() as conn:
        await conn.execute(
            "INSERT INTO agent_runner_hosts(host,credential_hash) VALUES ('host-one','test')"
        )
    _, cursor = await complete(host_pool_db)
    async with host_pool_db.acquire() as conn:
        await conn.execute("""INSERT INTO agent_thread_sandbox_memberships
            (thread_id,user_id,sandbox_id,resident_slot_id) VALUES
            ('thread-000001','owner','sandbox-000001',0)""")
        await conn.execute("UPDATE agent_sandboxes SET state='stopped' WHERE id='sandbox-000002'")
        await conn.execute("UPDATE agent_sandboxes SET archived_at=NOW() WHERE id='sandbox-000003'")
        await conn.execute("DELETE FROM agent_runner_hosts WHERE host='host-one'")
    page = await read(host_pool_db, cursor)
    assert [(row.id, row.member_count) for row in page.sandboxes] == [("sandbox-000001", 1)]
    assert page.deleted_ids == ["sandbox-000002", "sandbox-000003"]
    assert [(row.host, row.last_heartbeat_at) for row in page.hosts] == [("host-one", None)]


async def test_changes_behind_a_delta_page_are_caught_on_the_next_round(host_pool_db):
    await seed(host_pool_db, 2)
    _, cursor = await complete(host_pool_db, limit=1)
    async with host_pool_db.acquire() as conn:
        await conn.execute("UPDATE agent_sandboxes SET memory_limit='8g'")
    first = await read(host_pool_db, cursor, limit=1)
    async with host_pool_db.acquire() as conn:
        await conn.execute(
            "UPDATE agent_sandboxes SET memory_limit='12g' WHERE id='sandbox-000001'"
        )
    last = await read(host_pool_db, first.next_cursor, limit=1)
    next_round = await read(host_pool_db, last.change_cursor, limit=1)
    assert [(row.id, row.memory_limit) for row in next_round.sandboxes] == [
        ("sandbox-000001", "12g")
    ]


async def test_expired_snapshot_and_pruned_receipts_require_explicit_resync(host_pool_db):
    await seed(host_pool_db, 2)
    first = await read(host_pool_db, limit=1)
    async with host_pool_db.acquire() as conn:
        await conn.execute(
            "UPDATE agent_admin_sandbox_inventory_snapshots SET expires_at=NOW()-interval '1 second'"
        )
    assert (await read(host_pool_db, first.next_cursor, limit=1)).reset_required
    _, cursor = await complete(host_pool_db)
    async with host_pool_db.acquire() as conn:
        await conn.execute("UPDATE agent_sandboxes SET memory_limit='20g'")
        # Simulate genuinely old receipts, not just old wall-clock timestamps:
        # pg_snapshot_xmin includes active transactions in other worker databases.
        await conn.execute(
            "UPDATE agent_admin_sandbox_changes SET changed_at=NOW()-interval '2 days',change_xid='1'"
        )
        await _prune(conn)
        assert await conn.fetchval("SELECT count(*) FROM agent_admin_sandbox_changes") == 0
    cursor = encode_cursor(
        SandboxInventoryCursor(
            scope=inventory_scope("running", False, 200), database_snapshot="1:1:"
        )
    )
    assert (await read(host_pool_db, cursor)).reset_required
    rows, fresh = await complete(host_pool_db)
    assert all(row.memory_limit == "20g" for row in rows)
    assert not (await read(host_pool_db, fresh)).reset_required


async def _marker(conn):
    """The version of sandbox-000001's change marker, and the transaction it names."""
    return await conn.fetchrow(
        "SELECT ctid::text AS version, change_xid::text AS xid FROM agent_admin_sandbox_changes "
        "WHERE kind='sandbox' AND entity_id='sandbox-000001'"
    )


async def test_writes_in_one_transaction_mark_their_group_once(host_pool_db):
    """A heartbeat writes a running group two or three times in one transaction."""
    await seed(host_pool_db, 1)
    _, cursor = await complete(host_pool_db)
    async with host_pool_db.acquire() as conn:
        async with conn.transaction():
            xid = await conn.fetchval("SELECT pg_current_xact_id()::text")
            await conn.execute("UPDATE agent_sandboxes SET terminal_count=0")
            first = await _marker(conn)
            await conn.execute("UPDATE agent_sandboxes SET memory_limit='10g'")
            await conn.execute("UPDATE agent_sandboxes SET cpu_limit='3'")
            assert await _marker(conn) == first
        assert first["xid"] == xid
        async with conn.transaction():
            later = await conn.fetchval("SELECT pg_current_xact_id()::text")
            await conn.execute("UPDATE agent_sandboxes SET memory_limit='11g'")
        assert (await _marker(conn))["xid"] == later
    page = await read(host_pool_db, cursor)
    assert [(row.id, row.memory_limit, row.cpu_limit) for row in page.sandboxes] == [
        ("sandbox-000001", "11g", "3")
    ]


class _RolledBack(Exception):
    pass


async def test_a_write_rolled_back_to_a_savepoint_takes_its_marker_with_it(host_pool_db):
    """The next write in the transaction marks the group again, under the transaction."""
    await seed(host_pool_db, 1)
    async with host_pool_db.acquire() as conn, conn.transaction():
        xid = await conn.fetchval("SELECT pg_current_xact_id()::text")
        with pytest.raises(_RolledBack):
            async with conn.transaction():
                await conn.execute("UPDATE agent_sandboxes SET terminal_count=1")
                raise _RolledBack
        assert (await _marker(conn))["xid"] != xid
        await conn.execute("UPDATE agent_sandboxes SET terminal_count=2")
        assert (await _marker(conn))["xid"] == xid


async def test_older_transaction_updating_same_entity_after_newer_commit_is_not_lost(host_pool_db):
    await seed(host_pool_db, 1)
    async with host_pool_db.acquire() as slow:
        transaction = slow.transaction()
        await transaction.start()
        try:
            await slow.fetchval("SELECT pg_current_xact_id()")
            async with host_pool_db.acquire() as fast:
                await fast.execute("UPDATE agent_sandboxes SET memory_limit='10g'")
            _, cursor = await complete(host_pool_db)
            await slow.execute("UPDATE agent_sandboxes SET memory_limit='20g'")
            await transaction.commit()
        except BaseException:
            await transaction.rollback()
            raise
    page = await read(host_pool_db, cursor)
    assert [(row.id, row.memory_limit) for row in page.sandboxes] == [("sandbox-000001", "20g")]


async def test_repeated_heartbeats_coalesce_without_per_sandbox_fanout(host_pool_db):
    # Any sandbox on the host would surface in the delta if a heartbeat fanned out.
    await seed(host_pool_db, 3)
    async with host_pool_db.acquire() as conn:
        await conn.execute(
            "INSERT INTO agent_runner_hosts(host,credential_hash) VALUES ('host-one','test')"
        )
    _, cursor = await complete(host_pool_db)
    async with host_pool_db.acquire() as conn:
        for _ in range(10):
            await conn.execute(
                "UPDATE agent_runner_hosts SET last_heartbeat_at=clock_timestamp() WHERE host='host-one'"
            )
        assert (
            await conn.fetchval(
                "SELECT count(*) FROM agent_admin_sandbox_changes WHERE kind='host'"
            )
            == 1
        )
    counted = CountedPool(host_pool_db)
    page = await read(counted, cursor)
    assert len(page.hosts) == 1
    assert page.sandboxes == page.deleted_ids == []
    assert len(counted.reads) == 3
    assert page_bytes(page) < 1000


async def test_concurrent_resyncs_prune_without_serialization_failures(host_pool_db):
    await seed(host_pool_db, 1000)
    async with host_pool_db.acquire() as conn:
        await conn.execute(
            "UPDATE agent_admin_sandbox_changes SET changed_at=NOW()-interval '2 days',change_xid='1'"
        )
    snapshots = await asyncio.gather(*(complete(host_pool_db) for _ in range(4)))
    assert all(len(rows) == 1000 for rows, _ in snapshots)


async def test_retention_preserves_markers_behind_an_active_transaction(host_pool_db):
    await seed(host_pool_db, 1)
    _, cursor = await complete(host_pool_db)
    async with host_pool_db.acquire() as slow, slow.transaction():
        await slow.fetchval("SELECT pg_current_xact_id()")
        async with host_pool_db.acquire() as writer:
            await writer.execute("UPDATE agent_sandboxes SET memory_limit='20g'")
            await writer.execute(
                "UPDATE agent_admin_sandbox_changes SET changed_at=NOW()-interval '2 days'"
            )
            await _prune(writer)
            assert await writer.fetchval("SELECT count(*) FROM agent_admin_sandbox_changes") == 1
        page = await read(host_pool_db, cursor)
        assert not page.reset_required
        assert page.sandboxes[0].memory_limit == "20g"

"""Bulk inventory parity, snapshot isolation, and round trips on real PostgreSQL."""

from contextlib import asynccontextmanager
from time import perf_counter

import pytest
from tests.support.db import assert_pool_idle

from cloud_agent.storage._sql.compute_admission import host_compute_admission
from cloud_agent.storage.repositories.compute import PostgresComputeResourceRepository

pytestmark = [pytest.mark.dbtest, pytest.mark.asyncio]


class CountedPool:
    def __init__(self, pool, after_first_fetch=None):
        self.pool = pool
        self.calls = 0
        self.acquisitions = 0
        self.held_seconds = 0.0
        self.after_first_fetch = after_first_fetch

    @asynccontextmanager
    async def acquire(self):
        self.acquisitions += 1
        async with self.pool.acquire() as conn:
            start = perf_counter()
            yield CountedConnection(conn, self)
            self.held_seconds += perf_counter() - start


class CountedConnection:
    def __init__(self, conn, owner):
        self.conn, self.owner = conn, owner

    def transaction(self, **kwargs):
        assert kwargs == {"isolation": "repeatable_read", "readonly": True}
        return self.conn.transaction(**kwargs)

    async def fetch(self, query, *args):
        self.owner.calls += 1
        result = await self.conn.fetch(query, *args)
        if self.owner.calls == 1 and self.owner.after_first_fetch:
            await self.owner.after_first_fetch()
        return result

    async def fetchrow(self, query, *args):
        self.owner.calls += 1
        return await self.conn.fetchrow(query, *args)

    async def fetchval(self, query, *args):
        self.owner.calls += 1
        return await self.conn.fetchval(query, *args)


async def seed_inventory(db, count):
    async with db.acquire() as conn:
        await conn.execute(
            """
            INSERT INTO agent_compute_allocations
                (id,name,provider_id,mode,observed_state,scope_complete,observed_at,created_at)
            SELECT 'allocation-'||n,'machine-'||n,'cloudlab','attach','ready',true,NOW(),
                   NOW()+n*interval '1 millisecond'
            FROM generate_series(1,$1::integer) n
        """,
            count,
        )
        await conn.execute(
            """
            INSERT INTO agent_compute_nodes (id,allocation_id,provider_node_id,instance_identity,name)
            SELECT 'node-'||n,'allocation-'||n,'provider-'||n,'instance-'||n,'node-'||n
            FROM generate_series(1,$1::integer) n
        """,
            count,
        )
        await conn.execute(
            """
            INSERT INTO agent_runner_hosts(host,credential_hash,compute_node_id)
            SELECT 'host-'||n,'test-credential','node-'||n FROM generate_series(1,$1::integer) n
        """,
            count,
        )
        await conn.execute(
            """
            INSERT INTO agent_host_admission_holds(host,allocation_id,purpose,source_id,scope)
            SELECT 'host-'||n,'allocation-'||n,'retirement','source-'||n,'new_groups'
            FROM generate_series(1,$1::integer) n WHERE n%2=0
        """,
            count,
        )
        await conn.execute(
            """
            INSERT INTO agent_cloudlab_autoscaling_members(allocation_id,deployment_profile,state)
            SELECT 'allocation-'||n,'profile-'||n,'active'
            FROM generate_series(1,$1::integer) n WHERE n%3=0
        """,
            count,
        )


@pytest.mark.parametrize("count", [0, 100])
async def test_inventory_query_count_is_constant_and_payload_matches_single_reads(
    host_pool_db, count
):
    await seed_inventory(host_pool_db, count)
    legacy_pool = CountedPool(host_pool_db)
    legacy_repo = PostgresComputeResourceRepository(legacy_pool)
    async with (
        legacy_pool.acquire() as conn,
        conn.transaction(isolation="repeatable_read", readonly=True),
    ):
        ids = await conn.fetch("SELECT id FROM agent_compute_allocations ORDER BY created_at")
        expected = [await legacy_repo._allocation(conn, row["id"]) for row in ids]
    assert legacy_pool.calls == 1 + 6 * count
    for method, queries in (
        ("list_allocations", 5),
        ("server_inventory", 7),
        ("scheduling_inventory", 9),
    ):
        pool = CountedPool(host_pool_db)
        result = await getattr(PostgresComputeResourceRepository(pool), method)()
        allocations = (
            result
            if method == "list_allocations"
            else (result["allocations"] if method == "server_inventory" else result.allocations)
        )
        assert allocations == expected
        assert pool.calls == queries
        assert pool.acquisitions == 1
        await assert_pool_idle(host_pool_db)
        print(
            f"{method} N={count}: queries={pool.calls}, pool_hold_ms={pool.held_seconds * 1000:.3f}; "
            f"legacy_queries={legacy_pool.calls}, legacy_pool_hold_ms={legacy_pool.held_seconds * 1000:.3f}"
        )


async def test_a_server_carries_its_newest_creation_beside_its_newest_move(host_pool_db):
    await seed_inventory(host_pool_db, 2)
    async with host_pool_db.acquire() as conn:
        await conn.execute("""
            INSERT INTO agent_compute_operations(id,request_id,fingerprint,allocation_id,kind,state,created_at)
            SELECT id,id,'f','allocation-1',kind,state,NOW()-hours*interval '1 hour'
            FROM (VALUES ('first','acquire','failed',9),('again','import','blocked',8),
                         ('moved','rotate','failed',7),('moving','rotate','waiting',6),
                         ('checked','inspect','failed',5)) AS o(id,kind,state,hours)
        """)
    repository = PostgresComputeResourceRepository(host_pool_db)
    with_both, without = await repository.list_allocations()
    assert (with_both["creation"]["id"], with_both["creation"]["kind"]) == ("again", "import")
    assert (with_both["rotation"]["id"], with_both["rotation"]["state"]) == ("moving", "waiting")
    assert (without["creation"], without["rotation"]) == (None, None)
    assert await repository.get_allocation("allocation-1") == with_both


async def test_bulk_operation_windows_match_per_allocation_queries(host_pool_db):
    await seed_inventory(host_pool_db, 2)
    async with host_pool_db.acquire() as conn:
        await conn.execute("""
            INSERT INTO agent_compute_operations(id,request_id,fingerprint,allocation_id,kind,state,created_at)
            SELECT 'op-'||a||'-'||n,'request-'||a||'-'||n,'fingerprint','allocation-'||a,
                   CASE WHEN n<=220 THEN 'retire' WHEN n<=440 THEN 'extend' ELSE 'rotate' END,
                   'succeeded',NOW()-n*interval '1 minute'
            FROM generate_series(1,2) a CROSS JOIN generate_series(1,450) n
        """)
        await conn.execute("""
            INSERT INTO agent_compute_operations(id,request_id,fingerprint,allocation_id,kind,state,created_at)
            VALUES ('old-acquire','old-acquire','f','allocation-1','acquire','blocked',NOW()-interval '2 days'),
                   ('old-renew','old-renew','f','allocation-1','extend','unknown',NOW()-interval '3 days'),
                   ('old-inspect','old-inspect','f','allocation-2','inspect','waiting',NOW()-interval '4 days')
        """)
    repository = PostgresComputeResourceRepository(host_pool_db)
    snapshot = await repository.scheduling_inventory()
    for allocation in snapshot.allocations:
        allocation_id = allocation["id"]
        listed = await repository.list_operations(allocation_id=allocation_id)
        # The list also keeps the newest renewal, which a pass has among the renewals and moves.
        renewal = snapshot.lifecycle_operations[allocation_id][0]
        assert (renewal["id"], listed.count(renewal)) == (f"op-{allocation_id[-1]}-221", 1)
        assert snapshot.operations[allocation_id] == [op for op in listed if op != renewal]
        assert snapshot.lifecycle_operations[allocation_id] == await repository.list_operations(
            allocation_id=allocation_id, kinds=["extend", "rotate"]
        )
    assert "old-acquire" in {row["id"] for row in snapshot.operations["allocation-1"]}
    assert "old-renew" in {row["id"] for row in snapshot.lifecycle_operations["allocation-1"]}


async def test_a_scheduling_pass_reads_no_ended_inspection(host_pool_db):
    """A server has a day of them, and only its open ones hold back the next."""
    await seed_inventory(host_pool_db, 1)
    still_open = ["pending", "running", "waiting", "unknown"]
    ended = ["succeeded", "failed", "blocked", "cancelled"]
    async with host_pool_db.acquire() as conn:
        await conn.execute(
            """
            INSERT INTO agent_compute_operations(id,request_id,fingerprint,allocation_id,kind,state)
            SELECT state,state,'f','allocation-1','inspect',state FROM unnest($1::text[]) state
        """,
            still_open + ended,
        )
    snapshot = await PostgresComputeResourceRepository(host_pool_db).scheduling_inventory()
    assert {row["id"] for row in snapshot.operations["allocation-1"]} == set(still_open)


async def test_later_operations_do_not_hide_the_newest_upgrade(host_pool_db):
    await seed_inventory(host_pool_db, 1)
    async with host_pool_db.acquire() as conn:
        await conn.execute("""
            INSERT INTO agent_compute_operations(id,request_id,fingerprint,allocation_id,kind,state,created_at)
            SELECT 'op-'||n,'request-'||n,'f','allocation-1',
                   CASE WHEN n<=220 THEN 'extend' ELSE 'upgrade' END,
                   'succeeded',NOW()-n*interval '1 minute'
            FROM generate_series(1,222) n
        """)
    snapshot = await PostgresComputeResourceRepository(host_pool_db).scheduling_inventory()
    operations = snapshot.operations["allocation-1"]
    assert [row["id"] for row in operations if row["kind"] == "upgrade"] == ["op-221"]
    assert len(operations) == 201


async def test_a_new_inspection_forgets_its_servers_ended_ones_after_a_day(host_pool_db):
    await seed_inventory(host_pool_db, 2)
    async with host_pool_db.acquire() as conn:
        await conn.execute("""
            INSERT INTO agent_compute_operations(id,request_id,fingerprint,allocation_id,kind,state,created_at)
            SELECT 'old-'||state,'old-'||state,'f','allocation-1','inspect',state,
                   NOW()-interval '25 hours'
            FROM unnest(ARRAY['pending','running','waiting','unknown',
                              'succeeded','failed','blocked','cancelled']) state
        """)
        await conn.execute("""
            INSERT INTO agent_compute_operations(id,request_id,fingerprint,allocation_id,kind,state,created_at)
            VALUES ('recent','recent','f','allocation-1','inspect','blocked',NOW()-interval '23 hours'),
                   ('retried','retried','f','allocation-1','inspect','succeeded',NOW()-interval '25 hours'),
                   ('upgrade','upgrade','f','allocation-1','upgrade','succeeded',NOW()-interval '25 hours'),
                   ('other-server','other-server','f','allocation-2','inspect','succeeded',NOW()-interval '25 hours')
        """)
        # The audit log reads the result of this request from the operation.
        await conn.execute("""
            INSERT INTO agent_admin_audit_log
                (action,admin_ip,actor_id,target_type,target_id,outcome,correlation_id)
            VALUES ('agent.compute.operation.retry','127.0.0.1','admin:one','compute_operation',
                    'retried','requested','retried')
        """)
    await PostgresComputeResourceRepository(host_pool_db).create_operation(
        request_id="next",
        fingerprint="f",
        kind="inspect",
        allocation_id="allocation-1",
        parameters={},
        requested_by=None,
    )
    async with host_pool_db.acquire() as conn:
        rows = await conn.fetch("SELECT request_id FROM agent_compute_operations")
    assert {row["request_id"] for row in rows} == {
        "old-pending",
        "old-running",
        "old-waiting",
        "old-unknown",
        "recent",
        "retried",
        "upgrade",
        "other-server",
        "next",
    }


async def test_bulk_children_and_operations_use_the_allocation_snapshot(host_pool_db):
    await seed_inventory(host_pool_db, 1)

    async def change_after_allocation_read():
        async with host_pool_db.acquire() as conn:
            await conn.execute("UPDATE agent_compute_nodes SET name='changed'")
            await conn.execute("""
                INSERT INTO agent_compute_operations(id,request_id,fingerprint,allocation_id,kind)
                VALUES ('later','later','f','allocation-1','extend')
            """)

    pool = CountedPool(host_pool_db, after_first_fetch=change_after_allocation_read)
    snapshot = await PostgresComputeResourceRepository(pool).scheduling_inventory()
    assert snapshot.allocations[0]["nodes"][0]["name"] == "node-1"
    assert snapshot.operations == {}
    later = await PostgresComputeResourceRepository(host_pool_db).scheduling_inventory()
    assert later.allocations[0]["nodes"][0]["name"] == "changed"
    assert later.operations["allocation-1"][0]["id"] == "later"


async def test_bulk_host_admission_matches_single_host_deadlines_and_holds(host_pool_db):
    await seed_inventory(host_pool_db, 8)
    async with host_pool_db.acquire() as conn:
        await conn.execute(
            "INSERT INTO agent_runner_hosts(host,credential_hash) VALUES ('legacy','test')"
        )
        await conn.execute(
            "UPDATE agent_compute_allocations SET observed_state='failed' WHERE id='allocation-3'"
        )
        await conn.execute(
            "UPDATE agent_compute_allocations SET observed_at=NOW()-interval '1 hour' WHERE id='allocation-4'"
        )
        await conn.execute(
            "UPDATE agent_compute_allocations SET expires_at=NOW()-interval '1 hour' WHERE id='allocation-5'"
        )
        await conn.execute(
            "UPDATE agent_compute_allocations SET release_committed_at=NOW() WHERE id='allocation-6'"
        )
        await conn.execute(
            "UPDATE agent_compute_allocations SET lease_managed=true,expiration_known=false WHERE id='allocation-7'"
        )
        await conn.execute(
            "UPDATE agent_host_admission_holds SET scope='all_claims' WHERE host='host-8'"
        )
    inventory = await PostgresComputeResourceRepository(host_pool_db).server_inventory()
    async with host_pool_db.acquire() as conn:
        for host in inventory["hosts"]:
            assert (
                host["allows_new_groups"],
                host["allows_claims"],
            ) == await host_compute_admission(conn, host["host"])

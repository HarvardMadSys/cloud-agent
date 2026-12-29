"""Sandbox groups and hosts against Postgres: the event ledger, memberships and leases.

The sandbox event ledger is append-only, a membership's native session
locator is never blank, lease renewals update their rows in place, and the
reapers read the live sets rather than the history.
"""

from __future__ import annotations

import json
from typing import TYPE_CHECKING, Any

import asyncpg
import pytest
from tests.support.agent_jobs import (
    reserve_retained_chat as _reserve_retained_chat,
    reserve_shared_chat as _reserve_shared_chat,
)
from tests.support.db import db_config
from tests.support.host_pool import enrol as _enrol, resident_chat as _resident_chat

from cloud_agent.storage._sql.local_erasure import ERASING_SETTING
from cloud_agent.storage.assembly import Storage

if TYPE_CHECKING:
    from cloud_agent.storage.repositories.host_pool import PostgresHostPoolRepository

pytestmark = [pytest.mark.dbtest, pytest.mark.asyncio]

# Each test keeps the fixtures it was written against. The storage conftest
# says what each one sets up.


# The ledger is append-only.


async def test_sandbox_events_reject_every_destructive_table_mutation(job_pool, job_store):
    """UPDATE, DELETE, and statement-level TRUNCATE all preserve the ledger."""
    _, _, sandbox = await _reserve_shared_chat(job_store)

    async with job_pool.acquire() as conn:
        event_id = await conn.fetchval(
            "SELECT id FROM agent_sandbox_events WHERE sandbox_id = $1 ORDER BY id LIMIT 1",
            sandbox["sandbox_id"],
        )
        assert event_id is not None
        original_count = await conn.fetchval("SELECT COUNT(*) FROM agent_sandbox_events")

        statements = (
            ("UPDATE agent_sandbox_events SET event_type = 'rewritten' WHERE id = $1", event_id),
            ("DELETE FROM agent_sandbox_events WHERE id = $1", event_id),
            ("TRUNCATE TABLE agent_sandbox_events",),
            ("TRUNCATE TABLE agent_sandboxes CASCADE",),
        )
        for statement, *arguments in statements:
            with pytest.raises(asyncpg.RaiseError, match="agent_sandbox_events is append-only"):
                async with conn.transaction():
                    await conn.execute(statement, *arguments)

        assert await conn.fetchval("SELECT COUNT(*) FROM agent_sandbox_events") == original_count
        assert (
            await conn.fetchval(
                "SELECT event_type FROM agent_sandbox_events WHERE id = $1", event_id
            )
            != "rewritten"
        )


async def test_forgetting_a_sandbox_deletes_only_what_triggers_wrote_of_it(job_pool, job_store):
    """An administrator's or a host's entry stays, and so does another sandbox's history."""
    _, _, sandbox = await _reserve_shared_chat(job_store)
    async with job_pool.acquire() as conn:
        await conn.execute(
            "INSERT INTO agent_sandbox_events (sandbox_id, generation, event_type, source) "
            "VALUES ($1, 1, 'reported', 'host')",
            sandbox["sandbox_id"],
        )

        async def delete(named: str, source: str) -> str:
            async with conn.transaction():
                await conn.execute("SELECT set_config('agent.forgetting_sandbox', $1, true)", named)
                return await conn.execute(
                    "DELETE FROM agent_sandbox_events WHERE source = $1", source
                )

        for named, source in (
            ("another", "system"),
            ("", "system"),
            (sandbox["sandbox_id"], "host"),
        ):
            with pytest.raises(asyncpg.RaiseError, match="agent_sandbox_events is append-only"):
                await delete(named, source)
        assert await delete(sandbox["sandbox_id"], "system") != "DELETE 0"
        assert await conn.fetchval("SELECT count(*) FROM agent_sandbox_events") == 1


async def test_only_the_erasure_of_its_owner_deletes_a_sandboxes_events(job_pool, job_store):
    """The exception covers one account's deletes and ends with the transaction."""
    job, _, _ = await _reserve_shared_chat(job_store)
    delete = "DELETE FROM agent_sandbox_events"

    async with job_pool.acquire() as conn:

        async def erasing(account_id: str, statement: str) -> str:
            async with conn.transaction():
                await conn.execute("SELECT set_config($1, $2, true)", ERASING_SETTING, account_id)
                return await conn.execute(statement)

        for account_id, statement in (
            ("someone-else", delete),
            ("", delete),
            (job["user_id"], "UPDATE agent_sandbox_events SET event_type = 'rewritten'"),
            (job["user_id"], "TRUNCATE TABLE agent_sandbox_events"),
        ):
            with pytest.raises(asyncpg.RaiseError, match="agent_sandbox_events is append-only"):
                await erasing(account_id, statement)

        kept = await conn.fetchval("SELECT COUNT(*) FROM agent_sandbox_events")
        assert kept > 0
        assert await erasing(job["user_id"], delete) == f"DELETE {kept}"
        # The same connection, once that transaction has ended: a new event stays.
        await conn.execute("UPDATE agent_sandboxes SET archived_at = NOW()")
        with pytest.raises(asyncpg.RaiseError, match="agent_sandbox_events is append-only"):
            await conn.execute(delete)


async def test_a_memberships_native_session_locator_is_never_blank(job_pool, job_store):
    """A locator of only whitespace names no session, so the schema refuses it."""
    job, _, _ = await _reserve_retained_chat(job_store)
    async with job_pool.acquire() as conn:
        with pytest.raises(asyncpg.CheckViolationError) as refused:
            await conn.execute(
                """
                UPDATE agent_thread_sandbox_memberships
                SET native_session_id = E'\\t\\n'
                WHERE thread_id = $1
                """,
                job["thread_id"],
            )
    assert refused.value.constraint_name == "ck_agent_memberships_native_session_locator"


# Lease renewals update their rows in place.
#
# A running attempt renews its lease about every 30 seconds, and a host renews
# each hot residency it holds on every heartbeat. Each renewal changed the key of
# a partial index on its table, so PostgreSQL could never update the row in place
# (a HOT update): every renewal wrote a new entry into the table's indexes. The
# schema indexes the live sets by keys no renewal changes and leaves room on
# each page for the new version.
#
# The renewals here are the ones the repositories send, counted in the table's
# own statistics. The reaper plans are those of the statements the repositories
# send, captured on the wire.

_TABLES = ("agent_attempts", "agent_thread_sandbox_memberships")
#: The plan check's history: conversations, the live ones among them, and the
#: live residencies already past their lease. Below about 1,300 conversations
#: the planner scans every group even for the right statement.
_CONVERSATIONS = 3000
_LIVE = 150
_EXPIRED = 20
_REAP_PAGE = 10


async def _flushed_updates(*pools: asyncpg.Pool) -> dict[str, tuple[int, int]]:
    """Each lease table's (updates, HOT updates), after every connection's counts.

    A connection hands its counts to the shared statistics when it flushes
    them, which is otherwise up to a second after it goes idle. Forced, the
    flush happens before ``pg_stat_force_next_flush()`` returns.
    """
    for each_pool in pools:
        held = [await each_pool.acquire() for _ in range(each_pool.get_size())]
        try:
            for conn in held:
                await conn.execute("SELECT pg_stat_force_next_flush()")
        finally:
            for conn in held:
                await each_pool.release(conn)
    async with pools[0].acquire() as conn:
        rows = await conn.fetch(
            "SELECT relname, n_tup_upd, n_tup_hot_upd FROM pg_stat_user_tables "
            "WHERE relname = ANY($1::text[])",
            list(_TABLES),
        )
    return {row["relname"]: (row["n_tup_upd"], row["n_tup_hot_upd"]) for row in rows}


async def test_lease_renewals_update_their_rows_in_place(
    host_pool_db, host_pool_store: Storage, hosts: PostgresHostPoolRepository
):
    """Three renewals of each lease are three updates of its row, all in place.

    Before this revision none was: each renewal changed an indexed expiry.
    The renewals run on a connection of their own, so the counts are theirs.
    """
    await _enrol(host_pool_store, "runner-a", hosts=hosts)
    job, claim, _sandbox = await _resident_chat(host_pool_store, "runner-a", hosts)
    residency = await host_pool_store.residency.establish_residency(
        thread_id=job["thread_id"],
        attempt_id=claim["attempt_id"],
        lease_generation=claim["lease_generation"],
        host="runner-a",
        ttl_seconds=60,
    )
    assert residency is not None
    renewing = await asyncpg.create_pool(**db_config(), min_size=1, max_size=1)
    try:
        beats = Storage(renewing)
        before = await _flushed_updates(renewing, host_pool_db)
        for _ in range(3):
            beat = await beats.attempt_commands.heartbeat(
                attempt_id=claim["attempt_id"],
                lease_generation=claim["lease_generation"],
                lease_ttl_seconds=60,
            )
            assert beat["ok"] is True
            held = (job["thread_id"], residency["generation"])
            extended = await beats.residency.heartbeat_residencies(
                residencies=[held], ttl_seconds=60, host="runner-a"
            )
            assert held in extended
        after = await _flushed_updates(renewing, host_pool_db)
    finally:
        await renewing.close()
    for table in _TABLES:
        updates = after[table][0] - before[table][0]
        in_place = after[table][1] - before[table][1]
        assert (updates, in_place) == (3, 3), table


async def _seed(pool: asyncpg.Pool) -> None:
    """A history of one-turn conversations, the first ``_LIVE`` of them live.

    A live one's attempt is running under an unexpired lease, and its member
    holds a hot residency on ``runner-a``; the first ``_EXPIRED`` of those
    residencies are past their lease.
    """
    async with pool.acquire() as conn:
        await conn.execute(
            """
            INSERT INTO agent_threads
                (id, user_id, repo, title, title_source, execution_profile)
            SELECT 'athr_lease_' || g, 'user-lease', 'example-org/example-repo',
                   'lease', 'fallback', 'trusted-v1'
            FROM generate_series(1, $1) g
            """,
            _CONVERSATIONS,
        )
        await conn.execute(
            """
            INSERT INTO agent_jobs
                (id, thread_id, user_id, turn_no, task_prompt, runtime, model, state,
                 native_turn_no)
            SELECT 'ajob_lease_' || g, 'athr_lease_' || g, 'user-lease', 1, 'p',
                   'claude-code', 'glm-5.1',
                   CASE WHEN g <= $2 THEN 'running' ELSE 'succeeded' END,
                   CASE WHEN g <= $2 THEN NULL ELSE 1 END
            FROM generate_series(1, $1) g
            """,
            _CONVERSATIONS,
            _LIVE,
        )
        await conn.execute(
            """
            INSERT INTO agent_attempts
                (job_id, thread_id, attempt_no, lease_owner, lease_generation,
                 lease_expires_at, status, finished_at)
            SELECT 'ajob_lease_' || g, 'athr_lease_' || g, 1, 'runner', 1,
                   CASE WHEN g <= $2 THEN NOW() + interval '1 hour' ELSE NOW() END,
                   CASE WHEN g <= $2 THEN 'running' ELSE 'finished' END,
                   CASE WHEN g <= $2 THEN NULL ELSE NOW() END
            FROM generate_series(1, $1) g
            ORDER BY g
            """,
            _CONVERSATIONS,
            _LIVE,
        )
        await conn.execute(
            """
            INSERT INTO agent_sandboxes
                (id, user_id, origin_thread_id, host, container_name, runtime_id,
                 execution_profile, state)
            SELECT 'asbx_lease_' || g, 'user-lease', 'athr_lease_' || g, 'runner-a',
                   'lease-' || g, 'claude-code', 'trusted-v1',
                   CASE WHEN g <= $2 THEN 'running' ELSE 'stopped' END
            FROM generate_series(1, $1) g
            """,
            _CONVERSATIONS,
            _LIVE,
        )
        await conn.execute(
            """
            INSERT INTO agent_thread_sandbox_memberships
                (thread_id, user_id, sandbox_id, residency_generation, residency_status,
                 residency_lease_expires_at)
            SELECT 'athr_lease_' || g, 'user-lease', 'asbx_lease_' || g, 1,
                   CASE WHEN g <= $2 THEN 'hot' ELSE 'none' END,
                   CASE WHEN g <= $3 THEN NOW() - interval '1 minute'
                        WHEN g <= $2 THEN NOW() + interval '1 hour'
                        ELSE NOW() - interval '1 day' END
            FROM generate_series(1, $1) g
            """,
            _CONVERSATIONS,
            _LIVE,
            _EXPIRED,
        )
        for table in ("agent_attempts", "agent_sandboxes", "agent_thread_sandbox_memberships"):
            await conn.execute(f"ANALYZE {table}")


def _plan_nodes(node: dict[str, Any]) -> list[dict[str, Any]]:
    """Every node of one ``EXPLAIN (FORMAT JSON)`` plan, subplans included."""
    return [node, *(item for child in node.get("Plans", []) for item in _plan_nodes(child))]


async def _plan(pool: asyncpg.Pool, statement: Any) -> list[dict[str, Any]]:
    """The executed plan of one captured statement, in a transaction rolled back."""
    async with pool.acquire() as conn:
        transaction = conn.transaction()
        await transaction.start()
        try:
            plan = await conn.fetchval(
                f"EXPLAIN (ANALYZE, FORMAT JSON) {statement.query}", *statement.args
            )
        finally:
            await transaction.rollback()
    return _plan_nodes(json.loads(plan)[0]["Plan"])


def _rows_read(nodes: list[dict[str, Any]], table: str) -> int:
    """Rows the plan's scans read from ``table``, kept or filtered out, across all loops."""
    return sum(
        (
            node["Actual Rows"]
            + node.get("Rows Removed by Filter", 0)
            + node.get("Rows Removed by Index Recheck", 0)
        )
        * node["Actual Loops"]
        for node in nodes
        if node.get("Relation Name") == table and node["Node Type"] != "ModifyTable"
    )


async def test_the_reapers_read_the_live_sets_and_only_the_reaped_groups(host_pool_db):
    """The lapsed-lease reapers read the live leases, not the history.

    The residency reaper locks its page from the memberships alone and reads
    the group of each row on it. Joined to the groups before the page was cut,
    as it was while an index kept the hot set in expiry order, the planner
    reads every group: it assumes a third of the hot set has lapsed, since it
    cannot estimate a comparison with ``clock_timestamp()``.
    """
    await _seed(host_pool_db)
    captured: list[Any] = []

    async def capture_queries(conn: asyncpg.Connection) -> None:
        conn.add_query_logger(captured.append)

    reading = await asyncpg.create_pool(**db_config(), min_size=1, max_size=1, init=capture_queries)
    try:
        reaping = Storage(reading)
        assert await reaping.attempt_commands.reap_expired(max_attempts=3) == []
        lapsed = await reaping.residency.reap_expired_residencies(limit=_REAP_PAGE)
    finally:
        await reading.close()
    expired = {f"athr_lease_{g}" for g in range(1, _EXPIRED + 1)}
    assert len(lapsed) == _REAP_PAGE
    assert {row["thread_id"] for row in lapsed} <= expired
    assert {row["host"] for row in lapsed} == {"runner-a"}

    (scan,) = [item for item in captured if "lease_expires_at < clock_timestamp()" in item.query]
    attempts = await _plan(host_pool_db, scan)
    assert _rows_read(attempts, "agent_attempts") <= _LIVE
    assert "idx_agent_attempts_running" in {node.get("Index Name") for node in attempts}

    (reap,) = [item for item in captured if "WITH expired AS" in item.query]
    residencies = await _plan(host_pool_db, reap)
    assert _rows_read(residencies, "agent_sandboxes") <= _REAP_PAGE

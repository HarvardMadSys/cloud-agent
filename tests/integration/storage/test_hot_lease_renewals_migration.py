"""``0121_hot_lease_renewals``: lease renewals update their rows in place.

A running attempt renews its lease about every 30 seconds, and a host renews
each hot residency it holds on every heartbeat. Each renewal changed the key of
a partial index on its table, so PostgreSQL could never update the row in place
(a HOT update): every renewal wrote a new entry into the table's indexes. The
revision indexes the live sets by keys no renewal changes and leaves room on
each page for the new version.

The renewals here are the ones the repositories send, counted in the table's
own statistics. The reaper plans are those of the statements the repositories
send, captured on the wire.
"""

from __future__ import annotations

import json
from typing import Any

import asyncpg
import pytest
from alembic.config import Config
from alembic.script import ScriptDirectory
from tests.integration.storage.test_host_pool_store import (
    PostgresHostPoolRepository,
    _enrol,
    _resident_chat,
    db as db,
    hosts as hosts,
    store as store,
)
from tests.integration.storage.test_schema_upgrade import _db_config
from tests.support.migrations import REPO, apply_migrations, downgrade_to

from cloud_agent.storage.assembly import Storage

pytestmark = pytest.mark.dbtest

_BEFORE = "0120_operator_model_budgets"
_THIS = "0121_hot_lease_renewals"
_TABLES = ("agent_attempts", "agent_thread_sandbox_memberships")
#: The expiry index each renewal's write had to maintain: its table, and how
#: its definition ends.
_EXPIRY_INDEXES = {
    "idx_agent_attempts_expiry": (
        "agent_attempts",
        "USING btree (lease_expires_at) WHERE (status = 'running'::text)",
    ),
    "idx_agent_memberships_hot_residency": (
        "agent_thread_sandbox_memberships",
        "USING btree (residency_lease_expires_at) WHERE (residency_status = 'hot'::text)",
    ),
}
#: The live-set index that replaces each one, keyed by a column no renewal sets.
_LIVE_INDEXES = {
    "idx_agent_attempts_running": (
        "agent_attempts",
        "USING btree (id) WHERE (status = 'running'::text)",
    ),
    "idx_agent_memberships_hot": (
        "agent_thread_sandbox_memberships",
        "USING btree (thread_id) WHERE (residency_status = 'hot'::text)",
    ),
}
#: The plan check's history: conversations, the live ones among them, and the
#: live residencies already past their lease.
_CONVERSATIONS = 6000
_LIVE = 150
_EXPIRED = 20
_REAP_PAGE = 10


def test_the_revision_extends_the_one_migration_line() -> None:
    script = ScriptDirectory.from_config(Config(toml_file=str(REPO / "pyproject.toml")))
    assert script.get_revision(_THIS).down_revision == _BEFORE
    assert script.get_heads() == [_THIS]


async def _index(pool: asyncpg.Pool, name: str) -> asyncpg.Record | None:
    """Whether the index exists, its table, whether it is valid, and what it covers."""
    async with pool.acquire() as conn:
        return await conn.fetchrow(
            "SELECT i.indrelid::regclass::text AS table_name, i.indisvalid, "
            "pg_get_indexdef(i.indexrelid) AS definition "
            "FROM pg_index i WHERE i.indexrelid = to_regclass($1)",
            name,
        )


async def _storage_parameters(pool: asyncpg.Pool) -> dict[str, list[str] | None]:
    async with pool.acquire() as conn:
        rows = await conn.fetch(
            "SELECT relname, reloptions FROM pg_class WHERE oid = ANY($1::text[]::regclass[])",
            list(_TABLES),
        )
    return {row["relname"]: row["reloptions"] for row in rows}


async def _assert_indexes(pool: asyncpg.Pool, present: dict, absent: dict) -> None:
    for name, (table, ending) in present.items():
        index = await _index(pool, name)
        assert index is not None and index["indisvalid"] is True, name
        assert index["table_name"] == table
        assert index["definition"].endswith(ending), index["definition"]
    for name in absent:
        assert await _index(pool, name) is None, name


async def _flushed_updates(*pools: asyncpg.Pool) -> dict[str, tuple[int, int]]:
    """Each lease table's (updates, HOT updates), after every connection's counts.

    A connection hands its counts to the shared statistics when it flushes
    them, which is otherwise up to a second after it goes idle. Forced, the
    flush happens before ``pg_stat_force_next_flush()`` returns.
    """
    for pool in pools:
        held = [await pool.acquire() for _ in range(pool.get_size())]
        try:
            for conn in held:
                await conn.execute("SELECT pg_stat_force_next_flush()")
        finally:
            for conn in held:
                await pool.release(conn)
    async with pools[0].acquire() as conn:
        rows = await conn.fetch(
            "SELECT relname, n_tup_upd, n_tup_hot_upd FROM pg_stat_user_tables "
            "WHERE relname = ANY($1::text[])",
            list(_TABLES),
        )
    return {row["relname"]: (row["n_tup_upd"], row["n_tup_hot_upd"]) for row in rows}


async def test_lease_renewals_update_their_rows_in_place(
    db, store: Storage, hosts: PostgresHostPoolRepository
):
    """Three renewals of each lease are three updates of its row, all in place.

    Before this revision none was: each renewal changed an indexed expiry.
    The renewals run on a connection of their own, so the counts are theirs.
    """
    await _enrol(store, "runner-a", hosts=hosts)
    job, claim, _sandbox = await _resident_chat(store, "runner-a", hosts)
    residency = await store.residency.establish_residency(
        thread_id=job["thread_id"],
        attempt_id=claim["attempt_id"],
        lease_generation=claim["lease_generation"],
        host="runner-a",
        runtime_id="claude-code",
        runtime_version=None,
        ttl_seconds=60,
    )
    assert residency is not None
    renewing = await asyncpg.create_pool(**_db_config(), min_size=1, max_size=1)
    try:
        beats = Storage(renewing)
        before = await _flushed_updates(renewing, db)
        for _ in range(3):
            beat = await beats.attempt_commands.heartbeat(
                attempt_id=claim["attempt_id"],
                lease_generation=claim["lease_generation"],
                lease_ttl_seconds=60,
            )
            assert beat["ok"] is True
            grant = await beats.residency.heartbeat_residency(
                thread_id=job["thread_id"],
                generation=residency["generation"],
                ttl_seconds=60,
                host="runner-a",
            )
            assert grant is not None
        after = await _flushed_updates(renewing, db)
    finally:
        await renewing.close()
    for table in _TABLES:
        updates = after[table][0] - before[table][0]
        in_place = after[table][1] - before[table][1]
        assert (updates, in_place) == (3, 3), table


async def test_the_live_set_indexes_replace_the_expiry_indexes_and_back(db):
    """Upgrade swaps the indexes and sets the fillfactor; downgrade undoes both."""
    config = _db_config()
    try:
        downgrade_to(config, _BEFORE)
        await _assert_indexes(db, present=_EXPIRY_INDEXES, absent=_LIVE_INDEXES)
        previous = {name: (await _index(db, name))["definition"] for name in _EXPIRY_INDEXES}
        assert await _storage_parameters(db) == dict.fromkeys(_TABLES)

        apply_migrations(config, _THIS)
        await _assert_indexes(db, present=_LIVE_INDEXES, absent=_EXPIRY_INDEXES)
        assert await _storage_parameters(db) == {table: ["fillfactor=85"] for table in _TABLES}

        downgrade_to(config, _BEFORE)
        await _assert_indexes(db, present=_EXPIRY_INDEXES, absent=_LIVE_INDEXES)
        assert {name: (await _index(db, name))["definition"] for name in _EXPIRY_INDEXES} == (
            previous
        )
        assert await _storage_parameters(db) == dict.fromkeys(_TABLES)
    finally:
        apply_migrations(config)


async def test_an_interrupted_build_is_replaced(db, store: Storage, hosts):
    """A failed concurrent build leaves an invalid index; the upgrade rebuilds it.

    ``IF NOT EXISTS`` would keep the broken one, which the planner never uses,
    and the expiry index would be dropped with nothing serving its readers.
    """
    await _enrol(store, "runner-a", hosts=hosts, slots_total=2)
    for _ in range(2):
        await _resident_chat(store, "runner-a", hosts)
    config = _db_config()
    try:
        downgrade_to(config, _BEFORE)
        # Two attempts on one host and two memberships of one owner fail a
        # unique build part-way, which is how an interrupted CONCURRENTLY
        # build leaves its index.
        async with db.acquire() as conn:
            for name, column in (
                ("idx_agent_attempts_running", "agent_attempts (host_id)"),
                ("idx_agent_memberships_hot", "agent_thread_sandbox_memberships (user_id)"),
            ):
                with pytest.raises(asyncpg.UniqueViolationError):
                    await conn.execute(f"CREATE UNIQUE INDEX CONCURRENTLY {name} ON {column}")
                leftover = await _index(db, name)
                assert leftover is not None and leftover["indisvalid"] is False, name

        apply_migrations(config, _THIS)

        await _assert_indexes(db, present=_LIVE_INDEXES, absent=_EXPIRY_INDEXES)
    finally:
        apply_migrations(config)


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


async def test_the_reapers_read_the_live_sets_and_only_the_reaped_groups(db):
    """The lapsed-lease reapers read the live leases, not the history.

    The residency reaper locks its page from the memberships alone and reads
    the group of each row on it. Joined to the groups before the page was cut,
    as it was while an index kept the hot set in expiry order, the planner
    reads every group: it assumes a third of the hot set has lapsed, since it
    cannot estimate a comparison with ``clock_timestamp()``.
    """
    await _seed(db)
    captured: list[Any] = []

    async def capture_queries(conn: asyncpg.Connection) -> None:
        conn.add_query_logger(captured.append)

    reading = await asyncpg.create_pool(
        **_db_config(), min_size=1, max_size=1, init=capture_queries
    )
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
    attempts = await _plan(db, scan)
    assert _rows_read(attempts, "agent_attempts") <= _LIVE
    assert "idx_agent_attempts_running" in {node.get("Index Name") for node in attempts}

    (reap,) = [item for item in captured if "WITH expired AS" in item.query]
    residencies = await _plan(db, reap)
    assert _rows_read(residencies, "agent_sandboxes") <= _REAP_PAGE

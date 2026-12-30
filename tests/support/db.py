"""This worker's test database, and resetting the agent schema between tests.

:func:`db_config` names the database and refuses one not named ``*_test_*``.
:func:`emptied_database` hands a fixture a pool over it at head, emptied
before and after; the integration tests' ``db`` fixture is that pool.
:func:`migrate_to_head` runs Alembic only when the database is not at head
already, so a worker migrates once and not before every test.
:func:`database_unreachable` skips a test that cannot reach PostgreSQL, and
fails it when the run selected the dbtest tier, which needs the database.

:func:`waiting_on` and :func:`wait_for_lock_wait` return once another backend
waits on a lock, :func:`close_a_cycle` makes a waiting writer a deadlock's
victim, and :func:`settle_task` cancels a call an early assertion left behind.
"""

from __future__ import annotations

import asyncio
import contextlib
import os
import warnings
from datetime import timedelta
from typing import TYPE_CHECKING, Any, NoReturn

import asyncpg
import pytest
from tests.support.migrations import apply_migrations, head_revisions

from cloud_agent.application.messages.send_now import close_send_now_handovers

if TYPE_CHECKING:
    from collections.abc import AsyncIterator, Awaitable, Callable

#: A session mid-transaction for longer than this belongs to an interrupted
#: test, normally one pytest-timeout stopped.
LEFTOVER_SESSION_AGE = timedelta(seconds=60)


#: A table this small is emptied by deleting its rows; a larger one is truncated.
_DELETE_UP_TO_BYTES = 256 * 1024


class LeftoverSessionWarning(UserWarning):
    """The reset terminated a database session that outlived its test."""


def db_config() -> dict[str, Any]:
    """The per-worker test database; anything not named ``*_test_*`` is refused."""
    base = os.getenv("TEST_DB_NAME", "hybridinference_test_db")
    worker_id = os.environ.get("PYTEST_XDIST_WORKER", "master")
    name = base if worker_id == "master" else f"{base}_{worker_id}"
    if "_test_" not in name:
        pytest.fail(f"SAFETY: TEST_DB_NAME='{name}' is not a test database.")
    return {
        "host": os.getenv("TEST_DB_HOST", "localhost"),
        "port": int(os.getenv("TEST_DB_PORT", "5432")),
        "database": name,
        "user": os.getenv("TEST_DB_USER", "postgres"),
        "password": os.getenv("TEST_DB_PASSWORD", "postgres"),
    }


def dbtest_tier_selected(request: pytest.FixtureRequest) -> bool:
    """Whether this run chose the dbtest tier by marker, as ``make test-db`` and CI do.

    A dbtest test runs under an expression that names ``dbtest`` only when the
    expression selects it, since ``not dbtest`` would have deselected it.
    """
    markexpr = request.config.getoption("markexpr", default="") or ""
    return "dbtest" in markexpr and request.node.get_closest_marker("dbtest") is not None


def database_unreachable(request: pytest.FixtureRequest, exc: BaseException) -> NoReturn:
    """Skip a test without PostgreSQL, or fail it in the tier that exists to run it."""
    if dbtest_tier_selected(request):
        pytest.fail(f"PostgreSQL is required for the dbtest tier: {exc}")
    pytest.skip(f"PostgreSQL not available: {exc}")


async def migrate_to_head(pool: asyncpg.Pool, config: dict[str, Any]) -> None:
    """Run ``alembic upgrade head`` unless the database is at head already.

    A test that walks the schema back leaves another revision recorded, so the
    next test's fixture migrates again.
    """
    async with pool.acquire() as conn:
        if await conn.fetchval("SELECT to_regclass('alembic_version')") is None:
            recorded: set[str] = set()
        else:
            recorded = {
                row["version_num"]
                for row in await conn.fetch("SELECT version_num FROM alembic_version")
            }
    if recorded != head_revisions():
        apply_migrations(config)


@contextlib.asynccontextmanager
async def emptied_database(request: pytest.FixtureRequest) -> AsyncIterator[asyncpg.Pool]:
    """A pool of ten over this worker's test database at head, emptied before and after.

    Without PostgreSQL the test is skipped, or failed in the dbtest tier. A Send now that is
    still being delivered ends first, as at a shutdown: its reads would deadlock with the reset.
    """
    config = db_config()
    try:
        pool = await asyncpg.create_pool(**config, min_size=1, max_size=10)
    except Exception as exc:
        database_unreachable(request, exc)
    try:
        await migrate_to_head(pool, config)
        async with pool.acquire() as conn:
            await reset_agent_tables(conn)
        try:
            yield pool
        finally:
            await close_send_now_handovers()
            async with pool.acquire() as conn:
                await reset_agent_tables(conn)
    finally:
        await pool.close()


async def backdate_measurement_arrival(pool: Any, *, moment: Any) -> None:
    """Set every stored measurement's arrival to one instant.

    Here because this module is the storage boundary's exception.
    """
    async with pool.acquire() as conn:
        await conn.execute("UPDATE agent_operation_measurements SET received_at = $1", moment)


async def assert_pool_idle(pool: Any, message: str = "", *, timeout: float = 3) -> None:
    """Assert that every connection returns to the pool, allowing for asyncpg's shield.

    asyncpg shields the release, so a cancelled task can finish before its
    connection is back.
    """
    loop = asyncio.get_running_loop()
    deadline = loop.time() + timeout
    while pool.get_idle_size() != pool.get_size():
        if loop.time() >= deadline:
            missing = pool.get_size() - pool.get_idle_size()
            raise AssertionError(message or f"{missing} pool connection(s) never returned")
        await asyncio.sleep(0.005)


async def end_leftover_sessions(
    conn: Any, *, older_than: timedelta = LEFTOVER_SESSION_AGE
) -> list[int]:
    """Terminate other sessions on this database still mid-transaction, and report each.

    pytest-timeout fails a test without stopping its statement, and the next
    reset's ``TRUNCATE`` would queue behind it or deadlock with it. A session
    busy for longer than ``older_than`` is reported with what blocked it, then
    terminated. Returns the terminated process IDs.
    """
    leftovers = await conn.fetch(
        r"""
        SELECT pid, state, wait_event_type, wait_event,
               pg_blocking_pids(pid) AS blocked_by,
               date_trunc('second', clock_timestamp() - COALESCE(xact_start, query_start)) AS busy,
               left(regexp_replace(query, '\s+', ' ', 'g'), 300) AS query
        FROM pg_stat_activity
        WHERE datname = current_database()
          AND pid <> pg_backend_pid()
          AND backend_type = 'client backend'
          AND state <> 'idle'
          AND clock_timestamp() - COALESCE(xact_start, query_start) > $1
        ORDER BY pid
        """,
        older_than,
    )
    for row in leftovers:
        if row["wait_event_type"]:
            waiting = f"waiting on {row['wait_event_type']}/{row['wait_event']}"
        else:
            waiting = "not waiting"
        blockers = ", ".join(str(pid) for pid in row["blocked_by"]) or "no session"
        warnings.warn(
            LeftoverSessionWarning(
                f"reset terminated session {row['pid']}, {row['state']} for {row['busy']}, "
                f"{waiting}, blocked by {blockers}: {row['query']}"
            ),
            stacklevel=2,
        )
        await conn.fetchval("SELECT pg_terminate_backend($1, 5000)", row["pid"])
    return [row["pid"] for row in leftovers]


async def reset_agent_tables(
    conn: Any, *, leftover_after: timedelta = LEFTOVER_SESSION_AGE, new_files: bool = False
) -> None:
    """Empty every ``agent_*`` table and re-seed the policy singletons.

    With ``new_files`` every table is truncated, for a test that measures how PostgreSQL
    stores or finds its rows.

    Sessions busy for longer than ``leftover_after`` are ended first. Every table is locked
    as ``TRUNCATE`` would lock it, so a writer an earlier test left behind is waited for.
    """
    await end_leftover_sessions(conn, older_than=leftover_after)
    async with conn.transaction():
        await _empty_agent_tables(conn, new_files=new_files)
    await _seed_policies(conn)


async def _empty_agent_tables(conn: Any, *, new_files: bool) -> None:
    """Empty the tables that hold rows, by the cheapest way that leaves no trace.

    ``TRUNCATE`` gives each of some 120 tables and 650 indexes a new file, most of a second,
    for a test that wrote a few rows. Deleting them takes a millisecond, but keeps the file
    and the planner's row count. So a table that grew or was analysed (never: -1) is truncated.

    Up to :data:`_DELETE_UP_TO_BYTES` of dead rows stay in a table's file until autovacuum
    comes by. They add to what a scan of the table or of an index costs, and leave less room
    on its pages, so a test that measures either asks for ``new_files``.
    """
    names = [
        row["tablename"]
        for row in await conn.fetch(
            "SELECT tablename FROM pg_tables "
            "WHERE schemaname = 'public' AND tablename LIKE 'agent\\_%' ORDER BY tablename"
        )
    ]
    if not names:
        return
    await conn.execute(f"LOCK TABLE {', '.join(names)} IN ACCESS EXCLUSIVE MODE")
    to_truncate = new_files or await conn.fetchval(
        "SELECT EXISTS (SELECT 1 FROM pg_class WHERE oid = ANY($1::text[]::regclass[]) "
        "AND (reltuples >= 0 OR pg_relation_size(oid) > $2))",
        names,
        _DELETE_UP_TO_BYTES,
    )
    # Production has no bypass for the append-only and activity triggers. Neither do
    # foreign keys order these deletes: every table ends up empty.
    await conn.execute("SET LOCAL session_replication_role = replica")
    if to_truncate:
        await conn.execute(f"TRUNCATE TABLE {', '.join(names)} CASCADE")
        return
    probes = " UNION ALL ".join(
        f"SELECT '{name}' AS name WHERE EXISTS (SELECT 1 FROM {name})" for name in names
    )
    for row in await conn.fetch(probes):
        await conn.execute(f"DELETE FROM {row['name']}")


async def _seed_policies(conn: Any) -> None:
    """Insert the rows a migrated database starts with and every claim reads."""
    await conn.execute(
        "INSERT INTO agent_runner_policy (id, active_host, runtime_versions) "
        "VALUES (TRUE, NULL, NULL) ON CONFLICT (id) DO UPDATE "
        "SET active_host = NULL, runtime_versions = NULL, "
        "sandbox_archive_settings = "
        '\'{"enabled":false,"region":"","kms_key_arn":"",'
        '"expected_bucket_owner":"","max_archive_bytes":2147483648,'
        '"multipart_threshold_bytes":8388608,"multipart_part_bytes":8388608}\'::jsonb, '
        "sandbox_archive_revision = 0, sandbox_archive_updated_at = NOW()"
    )
    # Older migration targets lack these tables.
    if await conn.fetchval("SELECT to_regclass('agent_cloudlab_autoscaling_policy')") is not None:
        await conn.execute("INSERT INTO agent_cloudlab_autoscaling_policy (id) VALUES (TRUE)")
        await conn.execute("INSERT INTO agent_cloudlab_autoscaling_runtime (id) VALUES (TRUE)")
    # Seeded by its migration too. Not created on demand, because "there is no
    # row" is an answer production code reports.
    if await conn.fetchval("SELECT to_regclass('agent_operation_profiling_control')") is not None:
        await conn.execute(
            "INSERT INTO agent_operation_profiling_control "
            "(deployment, revision, desired_state, current_run_id, updated_at, "
            " updated_by, last_stop_revision, last_stopped_at, last_stopped_run_id) "
            "VALUES ('default', 0, 'off', NULL, NOW(), NULL, NULL, NULL, NULL), "
            "       ('', 0, 'off', NULL, NOW(), NULL, NULL, NULL, NULL) "
            "ON CONFLICT (deployment) DO UPDATE SET "
            "revision = 0, desired_state = 'off', current_run_id = NULL, "
            "updated_at = NOW(), updated_by = NULL, last_stop_revision = NULL, "
            "last_stopped_at = NULL, last_stopped_run_id = NULL"
        )


async def heartbeat_one(
    residency: Any,
    *,
    thread_id: str,
    generation: int,
    host: str | None = None,
    ttl_seconds: float = 120,
) -> bool:
    """Beat one residency through the batch heartbeat hosts send; whether it was extended."""
    extended = await residency.heartbeat_residencies(
        residencies=[(thread_id, generation)], ttl_seconds=ttl_seconds, host=host
    )
    return (thread_id, generation) in extended


async def live_session_account(pool: Any, token_hash: bytes) -> str | None:
    """The account a live, unrevoked session row belongs to, or ``None``."""
    async with pool.acquire() as conn:
        return await conn.fetchval(
            "SELECT account_id FROM agent_local_sessions "
            "WHERE token_hash = $1 AND revoked_at IS NULL AND expires_at > NOW()",
            token_hash,
        )


def due_stop(sandbox: Any) -> Callable[..., Awaitable[dict[str, Any] | None]]:
    """Check one group's due stop through the batch check host beats make.

    Answers that group's stop fence, or ``None`` when its stop is not due.
    """

    async def check(*, host: str, **observation: Any) -> dict[str, Any] | None:
        [due] = await sandbox.due_thread_sandbox_stops(host=host, observations=[observation])
        return due

    return check


async def waiting_on(pool, pid: int) -> int:
    """The backend that waits on a lock ``pid`` holds, once one does.

    Later lockers of a row wait behind the first one, not the owner.
    """
    async with asyncio.timeout(10), pool.acquire() as observer:
        while True:
            waiter = await observer.fetchval(
                "SELECT pid FROM pg_locks "
                "WHERE NOT granted AND $1 = ANY(pg_blocking_pids(pid)) LIMIT 1",
                pid,
            )
            if waiter is not None:
                return waiter
            await asyncio.sleep(0.01)


async def settle_task(task: asyncio.Task | None) -> None:
    """Do not leave a call behind when an assertion ends the test early."""
    if task is not None and not task.done():
        task.cancel()
        await asyncio.gather(task, return_exceptions=True)


async def close_a_cycle(rival, statement: str, *args) -> None:
    """Wait for a row the waiting writer holds, which makes it a deadlock's victim.

    This side checks for a cycle only after a minute, so Postgres aborts the
    writer.
    """
    await rival.execute("SET LOCAL deadlock_timeout = '60s'")
    await asyncio.wait_for(rival.execute(statement, *args), timeout=10)


async def wait_for_lock_wait(pool, sql_fragment: str) -> None:
    """Wait until a repository statement is genuinely blocked on a row/session lock."""
    async with pool.acquire() as observer:
        for _ in range(200):
            blocked = await observer.fetchval(
                """
                SELECT EXISTS (
                    SELECT 1 FROM pg_stat_activity
                    WHERE datname = current_database()
                      AND pid <> pg_backend_pid()
                      AND wait_event_type = 'Lock'
                      AND query LIKE $1
                )
                """,
                f"%{sql_fragment}%",
            )
            if blocked:
                return
            await asyncio.sleep(0.01)
    pytest.fail(f"statement never waited on its lock: {sql_fragment}")

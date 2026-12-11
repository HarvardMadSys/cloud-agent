"""This worker's test database, and resetting the agent schema between tests.

:func:`db_config` names the database and refuses one not named ``*_test_*``.
The ``db`` fixture hands a test a pool over it at head, emptied before and
after; :func:`emptied_database` is the same for a fixture of another name.

One ``TRUNCATE ... CASCADE`` rather than a hand-ordered list of ``DELETE``s:
the schema now has circular references (a job names its current attempt, an
attempt names its job; a snapshot names its anchor through the membership
table that names the snapshot), so no linear order deletes cleanly, and a
list that has to be kept in step with every new foreign key is a list that
will be wrong. ``CASCADE`` empties whatever references the named tables.

For tests that interleave writers on real locks, :func:`waiting_on` and
:func:`wait_for_lock_wait` return once another backend waits on a lock,
:func:`close_a_cycle` makes a waiting writer a deadlock's victim, and
:func:`settle_task` cancels a call that an early assertion left behind.
"""

from __future__ import annotations

import asyncio
import contextlib
import os
import warnings
from datetime import timedelta
from typing import TYPE_CHECKING, Any

import asyncpg
import pytest
import pytest_asyncio
from tests.support.migrations import apply_migrations

if TYPE_CHECKING:
    from collections.abc import AsyncIterator, Awaitable, Callable

#: How long another session may stay mid-transaction before the reset treats it
#: as left over. Statements in this suite take well under a second; one this old
#: belongs to a test that was interrupted, normally by pytest-timeout (300s).
LEFTOVER_SESSION_AGE = timedelta(seconds=60)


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


@contextlib.asynccontextmanager
async def emptied_database() -> AsyncIterator[asyncpg.Pool]:
    """A pool of five over this worker's test database at head, emptied before and after.

    The test is skipped when PostgreSQL cannot be reached; ``make test-db-local``
    fails a run that skipped a database test.
    """
    config = db_config()
    try:
        pool = await asyncpg.create_pool(**config, min_size=1, max_size=5)
    except Exception as exc:
        pytest.skip(f"PostgreSQL not available: {exc}")
    try:
        apply_migrations(config)
        async with pool.acquire() as conn:
            await reset_agent_tables(conn)
        try:
            yield pool
        finally:
            async with pool.acquire() as conn:
                await reset_agent_tables(conn)
    finally:
        await pool.close()


@pytest_asyncio.fixture
async def db() -> AsyncIterator[asyncpg.Pool]:
    """A pool over this worker's emptied test database (:func:`emptied_database`)."""
    async with emptied_database() as pool:
        yield pool


async def backdate_measurement_arrival(pool: Any, *, moment: Any) -> None:
    """Set every stored measurement's arrival to one instant.

    The page key is ``(received_at, measurement_id)``, so a test of the
    tiebreaker has to make ``received_at`` collide. It lives here rather than
    in the test because touching a pool past its owner is what the storage
    boundary forbids, and this module is the exception the boundary names.
    """
    async with pool.acquire() as conn:
        await conn.execute("UPDATE agent_operation_measurements SET received_at = $1", moment)


async def assert_pool_idle(pool: Any, message: str = "", *, timeout: float = 3) -> None:
    """Assert that every connection returns to the pool, allowing for asyncpg's shield.

    asyncpg returns a connection under ``asyncio.shield``, so a task cancelled
    while it releases one finishes before the release does, and the connection
    reaches the idle queue a moment later. Checking the pool the instant the
    task is awaited races that release and fails as ``1 == 2``. A connection
    that never comes back still fails, once ``timeout`` seconds have passed.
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

    pytest-timeout fails a test without stopping the statement it was waiting
    for: the test's task stays pending on the event loop, and PostgreSQL goes
    on executing. The reset that runs next then queues its ``TRUNCATE`` behind
    that statement, or deadlocks with it. In CI on 2026-11-13 a 100,000-row
    ``INSERT`` that was still running when its test timed out did the latter,
    which turned one failure into a failure and a teardown error, and left no
    trace of why the ``INSERT`` had run for five minutes.

    So a session that has been busy for longer than ``older_than`` is reported
    first, with what it was waiting on and which sessions blocked it, and then
    terminated, which releases its locks. Idle sessions hold none and are left
    alone, as are younger ones: a statement that is merely slow finishes, and
    the ``TRUNCATE`` waits for it as before. Returns the terminated process IDs.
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
    conn: Any, *, leftover_after: timedelta = LEFTOVER_SESSION_AGE
) -> None:
    """Empty every ``agent_*`` table and re-seed the policy singleton.

    Sessions busy for longer than ``leftover_after`` are ended first; see
    :func:`end_leftover_sessions`.
    """
    await end_leftover_sessions(conn, older_than=leftover_after)
    rows = await conn.fetch(
        "SELECT tablename FROM pg_tables WHERE schemaname = 'public' AND tablename LIKE 'agent\\_%'"
    )
    names = ", ".join(sorted(row["tablename"] for row in rows))
    if names:
        protects_sandbox_events = await conn.fetchval(
            """
            SELECT EXISTS (
                SELECT 1
                FROM pg_trigger AS trigger
                JOIN pg_class AS relation ON relation.oid = trigger.tgrelid
                JOIN pg_namespace AS namespace ON namespace.oid = relation.relnamespace
                WHERE namespace.nspname = 'public'
                  AND relation.relname = 'agent_sandbox_events'
                  AND trigger.tgname = 'trg_agent_sandbox_events_no_truncate'
                  AND NOT trigger.tgisinternal
            )
            """
        )
        if protects_sandbox_events:
            # Production has no bypass for the append-only trigger. Test reset
            # owns the migrated schema, so disable only this named guard inside
            # one transaction; a failed TRUNCATE rolls the ALTER TABLE back.
            async with conn.transaction():
                await conn.execute(
                    "ALTER TABLE agent_sandbox_events "
                    "DISABLE TRIGGER trg_agent_sandbox_events_no_truncate"
                )
                await conn.execute(f"TRUNCATE TABLE {names} CASCADE")
                await conn.execute(
                    "ALTER TABLE agent_sandbox_events "
                    "ENABLE TRIGGER trg_agent_sandbox_events_no_truncate"
                )
        else:
            await conn.execute(f"TRUNCATE TABLE {names} CASCADE")
    # The baseline seeds this row; every claim reads it, and a test that left
    # a host pinned would otherwise gate every later claim.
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
    # Autoscaling uses the same singleton/CAS shape. Keep older migration
    # targets usable by checking for the additive tables before reseeding.
    if await conn.fetchval("SELECT to_regclass('agent_cloudlab_autoscaling_policy')") is not None:
        await conn.execute("INSERT INTO agent_cloudlab_autoscaling_policy (id) VALUES (TRUE)")
        await conn.execute("INSERT INTO agent_cloudlab_autoscaling_runtime (id) VALUES (TRUE)")
    # The profiling control row is seeded by its migration for the same reason:
    # every Start, Stop and policy read takes it, so a truncate that left it out
    # would make a correct deployment look like one that was never configured.
    # Re-inserted here rather than created on demand, because "there is no row"
    # is a real answer that must stay available to the code that reports it.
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

    ``due_stop(store.sandbox)(host=..., thread_id=..., sandbox_id=...,
    container_id=..., sandbox_generation=...)`` answers that group's stop
    fence, or ``None`` when its stop is not due.
    """

    async def check(*, host: str, **observation: Any) -> dict[str, Any] | None:
        [due] = await sandbox.due_thread_sandbox_stops(host=host, observations=[observation])
        return due

    return check


async def waiting_on(pool, pid: int) -> int:
    """The backend that waits on a lock ``pid`` holds, once one does.

    Postgres queues a row's lockers: the first one holds the row's tuple lock
    while it waits for the owner, and the next waits behind that first one
    rather than behind the owner.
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

    The writer is already waiting for a row ``rival`` holds. This side checks
    for a cycle only after a minute, so Postgres finds it from the writer's side
    and aborts the writer; this statement then gets its row.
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

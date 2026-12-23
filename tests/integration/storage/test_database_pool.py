"""The control plane's pool hands a connection back without a reset query.

asyncpg's default reset costs a round trip on every release, and every
repository call acquires a connection of its own. Skipping it is safe only
because nothing leaves session state on a pooled connection, and these tests
pin both halves of that: a release runs no reset, so session state would
survive it (which is why none may be left), and a transaction left open is
still rolled back.
"""

from __future__ import annotations

from urllib.parse import quote

import pytest
from tests.support.db import database_unreachable, db_config

from cloud_agent.bootstrap.lifespan import DATABASE_POOL_SIZE, create_database_pool

pytestmark = [pytest.mark.dbtest, pytest.mark.asyncio]


def _dsn() -> str:
    config = db_config()
    user = quote(config["user"], safe="")
    password = quote(config["password"], safe="")
    return f"postgresql://{user}:{password}@{config['host']}:{config['port']}/{config['database']}"


async def test_a_released_connection_is_not_reset_but_its_transaction_is_rolled_back(request):
    try:
        pool = await create_database_pool(_dsn())
    except OSError as exc:
        database_unreachable(request, exc)
    try:
        assert pool.get_max_size() == DATABASE_POOL_SIZE
        async with pool.acquire() as conn:
            backend = await conn.fetchval("SELECT pg_backend_pid()")
            await conn.execute("SET application_name = 'left behind'")
        async with pool.acquire() as conn:
            # The pool hands back the connection released last.
            assert await conn.fetchval("SELECT pg_backend_pid()") == backend
            assert await conn.fetchval("SHOW application_name") == "left behind"
            assert await conn.fetchval("SHOW jit") == "off"

        conn = await pool.acquire()
        await conn.execute("BEGIN")
        assert await conn.fetchval("SELECT txid_current_if_assigned() IS NULL") is True
        await conn.fetchval("SELECT txid_current()")
        await pool.release(conn)
        async with pool.acquire() as conn:
            assert await conn.fetchval("SELECT pg_backend_pid()") == backend
            assert not conn.is_in_transaction()
            assert await conn.fetchval("SELECT txid_current_if_assigned()") is None
    finally:
        await pool.close()

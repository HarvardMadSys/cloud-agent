"""The fixtures that more than one storage test module uses, each under its own name.

A fixture one module uses stays in that module. One that several use lives
here, named in its decorator, so its name does not depend on the attribute a
module binds it to, and no test module imports a fixture from another. Each
store asks for its own database fixture by a name nothing else uses, so a
module that defines or renames a fixture of its own cannot change which
database a shared store is built on.

They come in families, one per database fixture, each set up as it was in the
module it came from:

- ``job_pool`` and ``job_store``, from the job store's tests: the worker's test
  database, emptied before and after.
- ``upgrade_store``, from the schema upgrade tests, for tests that walk the
  schema back: it leaves the database at head whatever the test did.
- ``host_pool_db``, ``host_pool_store`` and ``hosts``, from the host pool's
  tests: the same database over a pool of ten connections.
- ``conversation_db``, ``conversation_store`` and ``conversation_queries``, from
  the conversation reads' tests, and ``credential_db``, ``credential_store`` and
  ``credentials``, from the credential reads' tests: set up as ``job_pool`` is.
- ``ledger_db`` and ``ledger_store``, from the attempt ledger's tests: a database
  of its own unless ``TEST_DB_NAME`` names one.
- ``mcp_pool`` and ``mcp_store``, from the MCP connections' tests, which also
  walk the schema back.

A test that asks for two families fails before either sets up. Each family
empties its database when it sets up, and they can all be the same database,
so a test's second family would delete what its first set up.
"""

from __future__ import annotations

import os

import asyncpg
import pytest
import pytest_asyncio
from tests.support.db import db_config, emptied_database, reset_agent_tables
from tests.support.migrations import apply_migrations

from cloud_agent.storage.assembly import Storage
from cloud_agent.storage.repositories.conversation_queries import PostgresConversationQueries
from cloud_agent.storage.repositories.credential_queries import PostgresCredentialQueries
from cloud_agent.storage.repositories.host_pool import PostgresHostPoolRepository

# The fixture each family is built on. A test's fixturenames is its whole
# fixture closure, so asking for ``hosts`` counts as ``host_pool_db``.
_FAMILY_ROOTS = frozenset(
    {
        "job_pool",
        "upgrade_store",
        "host_pool_db",
        "conversation_db",
        "credential_db",
        "ledger_db",
        "mcp_pool",
    }
)


def pytest_runtest_setup(item: pytest.Item) -> None:
    """Fail a test that asks for two families, before either sets up."""
    roots = _FAMILY_ROOTS.intersection(getattr(item, "fixturenames", ()))
    if len(roots) > 1:
        pytest.fail(
            f"{item.nodeid} uses more than one storage fixture family: {', '.join(sorted(roots))}",
            pytrace=False,
        )


@pytest_asyncio.fixture(name="job_pool")
async def _job_pool():
    """The connection pool the job-store tests arrange and assert over directly.

    Separate from ``job_store`` because it is a separate thing: the assembly owns
    its pool and does not hand it out, so a test that needs raw SQL for its
    arrange or its assertion asks for the pool it created, rather than
    reaching past a repository into one. Schema and backfills come from the
    migrations: ``alembic upgrade head`` on a fresh database has to leave
    every one of these tests passing.
    """
    async with emptied_database() as created:
        yield created


@pytest_asyncio.fixture(name="job_store")
async def _job_store(job_pool):
    """The whole storage layer, assembled the way the service assembles it."""
    return Storage(job_pool)


@pytest_asyncio.fixture(name="upgrade_store")
async def _upgrade_store():
    """A store over the test database, always left at head for the next test."""
    config = db_config()
    try:
        pool = await asyncpg.create_pool(**config, min_size=1, max_size=5)
    except Exception as exc:
        pytest.skip(f"PostgreSQL not available: {exc}")
        return  # unreachable

    apply_migrations(config)
    async with pool.acquire() as conn:
        await reset_agent_tables(conn)
    try:
        yield Storage(pool)
    finally:
        # These tests walk the schema backwards. Whatever happened, the shared
        # per-worker database is expected at head by every other test.
        apply_migrations(config)
        async with pool.acquire() as conn:
            await reset_agent_tables(conn)
        await pool.close()


@pytest_asyncio.fixture(name="host_pool_db")
async def _host_pool_db():
    """A clean store over the shared test database."""
    config = db_config()
    try:
        pool = await asyncpg.create_pool(**config, min_size=1, max_size=10)
    except Exception as exc:
        pytest.skip(f"PostgreSQL not available: {exc}")
        return  # unreachable

    apply_migrations(config)

    async def _reset() -> None:
        async with pool.acquire() as conn:
            await reset_agent_tables(conn)

    await _reset()
    try:
        yield pool
    finally:
        await _reset()
        await pool.close()


@pytest_asyncio.fixture(name="host_pool_store")
async def _host_pool_store(host_pool_db):
    """Everything else the host-pool tests need, to claim and settle work."""
    return Storage(host_pool_db)


@pytest_asyncio.fixture(name="hosts")
async def _hosts(host_pool_db):
    """The capability under test, on the repository that now owns it."""
    return PostgresHostPoolRepository(host_pool_db)


@pytest_asyncio.fixture(name="conversation_db")
async def _conversation_db():
    """A pool over this worker's emptied test database, for the conversation reads."""
    async with emptied_database() as pool:
        yield pool


@pytest_asyncio.fixture(name="conversation_store")
async def _conversation_store(conversation_db):
    """Everything a conversation-read test needs, to create a job."""
    return Storage(conversation_db)


@pytest_asyncio.fixture(name="conversation_queries")
async def _conversation_queries(conversation_db):
    """The capability under test, on the repository that owns it."""
    return PostgresConversationQueries(conversation_db)


@pytest_asyncio.fixture(name="credential_db")
async def _credential_db():
    """A pool over this worker's emptied test database, for the credential reads."""
    async with emptied_database() as pool:
        yield pool


@pytest_asyncio.fixture(name="credential_store")
async def _credential_store(credential_db):
    """Everything a credential-read test needs, to set a live claim up."""
    return Storage(credential_db)


@pytest_asyncio.fixture(name="credentials")
async def _credentials(credential_db):
    """The capability under test, on the repository that owns it."""
    return PostgresCredentialQueries(credential_db)


@pytest_asyncio.fixture(name="ledger_db")
async def _ledger_db(monkeypatch):
    """Migrate a dedicated test database and clean only its Agent tables."""
    name = os.getenv("TEST_DB_NAME", "cloud_agent_ledger_test_db")
    worker = os.getenv("PYTEST_XDIST_WORKER", "master")
    if worker != "master":
        name = f"{name}_{worker}"
    if "_test_" not in name:
        pytest.fail("Refusing to clean a database whose name does not contain _test_")
    config = {
        "host": os.getenv("TEST_DB_HOST", "localhost"),
        "port": int(os.getenv("TEST_DB_PORT", "5432")),
        "database": name,
        "user": os.getenv("TEST_DB_USER", "postgres"),
        "password": os.getenv("TEST_DB_PASSWORD", "postgres"),
    }
    try:
        pool = await asyncpg.create_pool(**config, min_size=1, max_size=5)
    except (OSError, asyncpg.PostgresError) as exc:
        pytest.skip(f"PostgreSQL test database unavailable: {exc}")
    # Migration helpers normally respect this deployment variable; this
    # fixture must exclusively migrate the explicitly guarded test database.
    monkeypatch.delenv("AGENT_DATABASE_URL", raising=False)
    apply_migrations(config)

    async def clean():
        async with pool.acquire() as conn:
            await reset_agent_tables(conn)

    await clean()
    try:
        yield pool
    finally:
        await clean()
        await pool.close()


@pytest_asyncio.fixture(name="ledger_store")
async def _ledger_store(ledger_db):
    """Everything else a ledger test needs, to set a claim up."""
    return Storage(ledger_db)


@pytest_asyncio.fixture(name="mcp_pool")
async def _mcp_pool():
    """A store over the test database, always left empty at head afterwards."""
    config = db_config()
    try:
        pool = await asyncpg.create_pool(**config, min_size=1, max_size=5)
    except Exception as exc:
        pytest.skip(f"PostgreSQL not available: {exc}")
        return  # unreachable

    apply_migrations(config)
    async with pool.acquire() as conn:
        await reset_agent_tables(conn)
    try:
        yield pool
    finally:
        # These tests walk the schema backwards. Whatever happened, the shared
        # per-worker database is expected at head by every other test.
        apply_migrations(config)
        async with pool.acquire() as conn:
            await reset_agent_tables(conn)
        await pool.close()


@pytest.fixture(name="mcp_store")
def _mcp_store(mcp_pool):
    """Assemble the storage ports over the test-owned pool."""
    return Storage(mcp_pool)

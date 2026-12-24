"""The fixtures that more than one storage test module uses.

Every database fixture here is one pool over this worker's emptied test
database (``storage_db``), under the names the modules know it by. A fixture
one module uses stays in that module.
"""

from __future__ import annotations

import pytest
import pytest_asyncio
from tests.support.db import db_config, emptied_database, reset_agent_tables
from tests.support.migrations import apply_migrations

from cloud_agent.storage.assembly import Storage
from cloud_agent.storage.repositories.conversation_queries import PostgresConversationQueries
from cloud_agent.storage.repositories.credential_queries import PostgresCredentialQueries
from cloud_agent.storage.repositories.host_pool import PostgresHostPoolRepository


@pytest_asyncio.fixture(name="storage_db")
async def _storage_db(monkeypatch, request):
    # Migrations respect this deployment variable; tests migrate only their own database.
    monkeypatch.delenv("AGENT_DATABASE_URL", raising=False)
    async with emptied_database(request) as pool:
        yield pool


@pytest_asyncio.fixture(name="new_table_files")
async def _new_table_files(storage_db):
    """For tests that check a plan's choice or an update in place: no earlier test's dead rows."""
    async with storage_db.acquire() as conn:
        await reset_agent_tables(conn, new_files=True)


@pytest.fixture(name="job_pool")
def _job_pool(storage_db):
    return storage_db


@pytest.fixture(name="host_pool_db")
def _host_pool_db(storage_db):
    return storage_db


@pytest.fixture(name="conversation_db")
def _conversation_db(storage_db):
    return storage_db


@pytest.fixture(name="credential_db")
def _credential_db(storage_db):
    return storage_db


@pytest.fixture(name="ledger_db")
def _ledger_db(storage_db):
    return storage_db


@pytest.fixture(name="mcp_pool")
def _mcp_pool(storage_db):
    """For tests that walk the schema back: at head again for the next test."""
    yield storage_db
    apply_migrations(db_config())


@pytest.fixture(name="job_store")
def _job_store(storage_db):
    return Storage(storage_db)


@pytest.fixture(name="upgrade_store")
def _upgrade_store(mcp_pool):
    """For tests that walk the schema back, as ``mcp_pool`` is."""
    return Storage(mcp_pool)


@pytest.fixture(name="host_pool_store")
def _host_pool_store(storage_db):
    return Storage(storage_db)


@pytest.fixture(name="conversation_store")
def _conversation_store(storage_db):
    return Storage(storage_db)


@pytest.fixture(name="credential_store")
def _credential_store(storage_db):
    return Storage(storage_db)


@pytest.fixture(name="ledger_store")
def _ledger_store(storage_db):
    return Storage(storage_db)


@pytest.fixture(name="mcp_store")
def _mcp_store(mcp_pool):
    return Storage(mcp_pool)


@pytest.fixture(name="hosts")
def _hosts(storage_db):
    return PostgresHostPoolRepository(storage_db)


@pytest.fixture(name="conversation_queries")
def _conversation_queries(storage_db):
    return PostgresConversationQueries(storage_db)


@pytest.fixture(name="credentials")
def _credentials(storage_db):
    return PostgresCredentialQueries(storage_db)

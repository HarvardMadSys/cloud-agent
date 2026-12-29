"""A migration adds a column to the servers' table while a control plane goes on working on it.

PostgreSQL refuses a cached ``SELECT *`` once its columns changed, and inside a transaction
asyncpg cannot prepare it again.
"""

from __future__ import annotations

from contextlib import asynccontextmanager
from typing import TYPE_CHECKING

import asyncpg
import pytest
import pytest_asyncio
from tests.support.compute_resources import resource
from tests.support.db import db_config
from tests.support.environments import save as save_environment
from tests.support.host_pool import enrol, shared_attestation

from cloud_agent.domain.host_pool import hash_secret
from cloud_agent.storage.assembly import Storage

if TYPE_CHECKING:
    from collections.abc import AsyncIterator

pytestmark = [pytest.mark.dbtest, pytest.mark.asyncio]


@pytest_asyncio.fixture(name="serving")
async def _serving(host_pool_db) -> AsyncIterator[Storage]:
    """A storage on one connection, so that what it runs twice is cached."""
    async with asyncpg.create_pool(**db_config(), min_size=1, max_size=1) as pool:
        yield Storage(pool)


@asynccontextmanager
async def _added_column(db) -> AsyncIterator[None]:
    async with db.acquire() as conn:
        await conn.execute("ALTER TABLE agent_runner_hosts ADD COLUMN added_by_test INT")
    try:
        yield
    finally:
        async with db.acquire() as conn:
            await conn.execute("ALTER TABLE agent_runner_hosts DROP COLUMN added_by_test")


async def test_a_server_still_claims_an_environment_run(
    host_pool_db, host_pool_store, hosts, serving, monkeypatch
):
    monkeypatch.setenv("AGENT_SOURCE_CONTROL_ENCRYPTION_KEY", "environment-test-key")
    await enrol(host_pool_store, "runner-a", hosts, slots_total=2)
    environment = await save_environment(host_pool_store)
    await host_pool_store.environments.create_environment_run(
        "alice",
        repo="org/repo",
        base_sha="a" * 40,
        selection={"environment_id": environment["id"], "environment_id_provided": True},
        key=None,
    )

    async def claim(credential: str) -> dict | None:
        return await serving.environments.claim_environment_run(
            "runner-a", hash_secret(credential), shared_attestation()
        )

    assert await claim("another-credential") is None
    async with _added_column(host_pool_db):
        assert await claim("cred-runner-a") is not None


async def test_a_server_is_still_bound_to_its_node(host_pool_db, host_pool_store, serving):
    _allocation, node, operation = await resource(host_pool_store)

    async def bind() -> dict:
        return await serving.compute_resources.prepare_bootstrap_binding(
            node_id=node["id"], host="machine", operation_id=operation["id"]
        )

    before = await bind()
    async with _added_column(host_pool_db):
        assert await bind() == before

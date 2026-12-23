"""The PostgreSQL fixtures the integration tests share.

Each hands one test a pool over this worker's test database at head, emptied
before and after, and migrated only when not at head already. ``db`` skips
the test when PostgreSQL is out of reach, unless the run selected the dbtest
tier; ``pool`` always fails it. ``storage`` is the storage assembly over ``pool``.

A module that needs something else defines a fixture of the same name, which
takes precedence over these.
"""

from __future__ import annotations

from typing import TYPE_CHECKING

import pytest_asyncio
from tests.support.db import emptied_database
from tests.support.local_accounts import close_pool, open_pool

from cloud_agent.storage.assembly import Storage

if TYPE_CHECKING:
    from collections.abc import AsyncIterator

    import asyncpg
    import pytest


@pytest_asyncio.fixture
async def db(request: pytest.FixtureRequest) -> AsyncIterator[asyncpg.Pool]:
    """A pool of ten over the emptied database; skipped without PostgreSQL."""
    async with emptied_database(request) as pool:
        yield pool


@pytest_asyncio.fixture
async def pool() -> AsyncIterator[asyncpg.Pool]:
    """A pool of eight over the emptied database; failed without PostgreSQL."""
    created = await open_pool()
    try:
        yield created
    finally:
        await close_pool(created)


@pytest_asyncio.fixture
async def storage(pool: asyncpg.Pool) -> Storage:
    """The storage assembly over ``pool``."""
    return Storage(pool)

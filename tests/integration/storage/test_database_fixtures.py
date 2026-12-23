"""A worker migrates its database once, and again only after a test walked it back."""

from __future__ import annotations

import pytest
from tests.support import db
from tests.support.migrations import downgrade_to, head_revisions

pytestmark = [pytest.mark.dbtest, pytest.mark.asyncio]


async def _recorded(pool) -> set[str]:
    async with pool.acquire() as conn:
        return {
            row["version_num"]
            for row in await conn.fetch("SELECT version_num FROM alembic_version")
        }


async def test_a_database_at_head_is_not_migrated_again(request, monkeypatch):
    async with db.emptied_database(request):
        pass
    runs: list[object] = []
    monkeypatch.setattr(db, "apply_migrations", runs.append)

    async with db.emptied_database(request) as pool:
        assert await _recorded(pool) == head_revisions()
    assert runs == []


async def test_a_database_walked_back_is_at_head_for_the_next_test(request):
    async with db.emptied_database(request) as pool:
        downgrade_to(db.db_config(), "-1")
        assert await _recorded(pool) != head_revisions()

    async with db.emptied_database(request) as pool:
        assert await _recorded(pool) == head_revisions()

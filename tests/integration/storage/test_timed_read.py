"""A read that takes too long is given up, and its connection serves the next one."""

from __future__ import annotations

from typing import Any

import pytest

from cloud_agent.domain.errors import Unavailable
from cloud_agent.storage._sql.timed_read import timed_read

pytestmark = [pytest.mark.dbtest, pytest.mark.asyncio]


@pytest.mark.parametrize(
    "statement",
    [
        "SELECT pg_sleep(30)",
        # The server's own limit, before that of the whole read.
        "SET LOCAL statement_timeout = 1; SELECT pg_sleep(30)",
    ],
)
async def test_a_read_that_takes_too_long_is_unavailable(ledger_db: Any, statement: str) -> None:
    with pytest.raises(Unavailable, match="too long"):
        async with timed_read(ledger_db, seconds=0.3) as conn:
            await conn.execute(statement)

    async with timed_read(ledger_db, seconds=5) as conn:
        assert await conn.fetchval("SELECT 1") == 1
    left = await ledger_db.fetchval("SHOW statement_timeout")
    assert left != "5s", "nothing stays on a pooled connection"

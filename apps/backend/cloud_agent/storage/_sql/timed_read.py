"""Reads of an owner's page that can take in very many rows: they end at a deadline."""

from __future__ import annotations

import asyncio
from contextlib import asynccontextmanager
from typing import TYPE_CHECKING, Final

import asyncpg

from cloud_agent.domain.errors import Unavailable
from cloud_agent.logging_utils import get_logger
from cloud_agent.storage._sql.plans import CUSTOM_PLANS_SQL

if TYPE_CHECKING:
    from collections.abc import AsyncIterator

logger = get_logger(__name__)

#: Each statement is planned for its own parameters: a plan for any of them ran for seconds. None is
#: compiled, which took longer than running it.
_SETTINGS_SQL: Final = f"""
    SET LOCAL statement_timeout = {{milliseconds}}; {CUSTOM_PLANS_SQL}; SET LOCAL jit = off
"""


@asynccontextmanager
async def timed_read(pool: asyncpg.Pool, *, seconds: float) -> AsyncIterator[asyncpg.Connection]:
    """A connection whose statements see one moment and have ``seconds`` together.

    The wait for the connection counts too. :class:`Unavailable` is raised once they are over.
    """
    try:
        async with (
            asyncio.timeout(seconds),
            pool.acquire() as conn,
            conn.transaction(isolation="repeatable_read", readonly=True),
        ):
            # The server stops by itself where the cancellation does not reach it.
            await conn.execute(_SETTINGS_SQL.format(milliseconds=round(seconds * 1000)))
            yield conn
    except (TimeoutError, asyncpg.QueryCanceledError) as error:
        logger.warning("agent_read_timed_out", extra={"seconds": seconds})
        raise Unavailable(
            "read_timed_out", "This took too long to read. Please try again."
        ) from error

"""Revision 0162: a provided model's listed context size, beside its prices."""

from __future__ import annotations

from typing import TYPE_CHECKING

import asyncpg
import pytest
from tests.support.db import db_config
from tests.support.migrations import apply_migrations, downgrade_to

if TYPE_CHECKING:
    from cloud_agent.storage.assembly import Storage

pytestmark = [pytest.mark.dbtest, pytest.mark.asyncio]

_BEFORE = "0161_pending_native_memories"
_REVISION = "0162_provided_model_context"
_ID = "oconn_" + "c" * 32


async def test_the_upgrade_guesses_no_size_and_the_downgrade_keeps_the_prices(
    upgrade_store: Storage,
) -> None:
    config = db_config()
    downgrade_to(config, _BEFORE)
    conn = await asyncpg.connect(**config)
    try:
        await conn.execute(
            """
            INSERT INTO agent_operator_model_connections
                (id, name, base_url, models, api_key_ciphertext, model_checks)
            VALUES ($1, 'Provider', 'https://provider.example/v1', ARRAY['m1'], 'ciphertext', '{}')
            """,
            _ID,
        )
        await conn.execute(
            """
            INSERT INTO agent_operator_model_limits
                (operator_connection_id, model, input_price, output_price)
            VALUES ($1, 'm1', 300000, 1200000)
            """,
            _ID,
        )
    finally:
        await conn.close()

    apply_migrations(config, _REVISION)
    conn = await asyncpg.connect(**config)
    try:
        row = await conn.fetchrow("SELECT * FROM agent_operator_model_limits")
        assert row is not None
        assert row["context_length"] is None
        assert (row["input_price"], row["output_price"]) == (300_000, 1_200_000)
        with pytest.raises(asyncpg.CheckViolationError):
            await conn.execute("UPDATE agent_operator_model_limits SET context_length = 0")
        await conn.execute("UPDATE agent_operator_model_limits SET context_length = 200000")
    finally:
        await conn.close()

    downgrade_to(config, _BEFORE)
    conn = await asyncpg.connect(**config)
    try:
        row = await conn.fetchrow("SELECT * FROM agent_operator_model_limits")
    finally:
        await conn.close()
    assert row is not None and "context_length" not in dict(row)
    assert (row["input_price"], row["output_price"]) == (300_000, 1_200_000)

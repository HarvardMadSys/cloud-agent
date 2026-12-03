"""Erasing an account takes its use of provided models with it."""

from __future__ import annotations

import pytest
from tests.integration.storage.test_local_account_parity_store import _stopped
from tests.support.local_accounts import (
    LOCAL_SECRET,
    act,
    make_account,
    pool as pool,
    storage as storage,
)

from cloud_agent.accounts import config
from cloud_agent.domain.operator_models import ModelPrices

pytestmark = [pytest.mark.dbtest, pytest.mark.asyncio]

_ID = "oconn_" + "f" * 32


@pytest.fixture(autouse=True)
def _secret(monkeypatch):
    monkeypatch.setenv(config.ENV_LOCAL_SESSION_SECRET, LOCAL_SECRET)
    config._derived.cache_clear()


async def test_an_erased_account_leaves_no_usage_row_of_its_own(storage, pool) -> None:
    models = storage.operator_models
    await models.create_operator_connection(
        values={
            "id": _ID,
            "name": "Provider",
            "base_url": "https://provider.example/v1",
            "models": ["m1"],
            "api_key_ciphertext": "ciphertext",
            "model_checks": {"m1": {"protocols": {"chat_completions": {"status": "supported"}}}},
        }
    )
    prices = ModelPrices(input=2_800_000, output=8_800_000)
    await models.set_operator_prices(connection_id=_ID, prices={"m1": prices})
    gone = await make_account(storage, "gone@example.edu")
    stays = await make_account(storage, "stays@example.edu")
    for account in (gone, stays):
        await models.record_operator_request(
            connection_id=_ID,
            user_id=account,
            model="m1",
            cost_microusd=1_000,
            input_tokens=100,
            cache_read_tokens=0,
            cache_write_tokens=0,
            output_tokens=10,
            estimated=False,
        )
    await act(storage, gone, "delete")
    await _stopped(storage, gone)
    await storage.local_accounts.erase_account(
        account_id=gone, actor_id="admin-token", actor_account_id=None, admin_ip="t"
    )

    async with pool.acquire() as conn:
        owners = await conn.fetch("SELECT user_id FROM agent_operator_model_usage")
    assert [row["user_id"] for row in owners] == [stays]
    # The connection and the model's prices are the deployment's, and stay.
    assert [row["id"] for row in await models.list_operator_connections()] == [_ID]
    assert (await models.operator_prices(connection_ids=[_ID]))[_ID] == {"m1": prices}

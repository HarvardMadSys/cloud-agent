"""A provider sign-in identity against Postgres: the issuer, then exactly its subject."""

from __future__ import annotations

import asyncpg
import pytest
from tests.support.local_accounts import LOCAL_SECRET, make_account, pool as pool

from cloud_agent.accounts import config, tokens
from cloud_agent.storage.assembly import Storage

pytestmark = [pytest.mark.dbtest, pytest.mark.asyncio]

_ISSUER = "https://gateway.example"
_INSERT_IDENTITY = (
    "INSERT INTO agent_local_login_identities "
    "(account_id, kind, value, value_normalized, verified_at, verified_by) "
    "VALUES ($1, 'provider', $2, $3, NOW(), $4)"
)


@pytest.fixture(autouse=True)
def _secret(monkeypatch):
    monkeypatch.setenv(config.ENV_LOCAL_SESSION_SECRET, LOCAL_SECRET)


async def _provider_account(storage: Storage, subject: str) -> str:
    account_id = tokens.new_account_id()
    assert await storage.local_accounts.create_provider_account(
        account_id=account_id, subject=subject, identity_key=f"{_ISSUER} {subject}"
    )
    return account_id


async def test_a_provider_identity_holds_the_issuer_and_then_exactly_its_subject(pool):
    storage = Storage(pool)
    await _provider_account(storage, "user 1 with spaces")
    other = await make_account(storage, "other@example.org")
    async with pool.acquire() as conn:
        for value, normalized, verified_by in [
            ("user-2", "user-2", "provider"),
            ("user-2", f"{_ISSUER} user-3", "provider"),
            ("user-2", " user-2", "provider"),
            ("user-2", f"{_ISSUER} user-2", "operator"),
            ("user-2", f"{_ISSUER} {'x' * 1020} user-2", "provider"),
        ]:
            with pytest.raises(asyncpg.CheckViolationError):
                await conn.execute(_INSERT_IDENTITY, other, value, normalized, verified_by)
        await conn.execute(_INSERT_IDENTITY, other, "user-2", f"{_ISSUER} user-2", "provider")
        access = await conn.fetchrow(
            "SELECT identity_verified, may_sign_in FROM agent_local_account_access "
            "WHERE account_id = $1",
            await _provider_account(storage, "user-4"),
        )
    assert dict(access) == {"identity_verified": True, "may_sign_in": True}

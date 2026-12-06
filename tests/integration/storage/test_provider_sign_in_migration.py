"""``0140_provider_sign_in`` against Postgres: what it admits, and what its downgrade removes."""

from __future__ import annotations

import hashlib
from datetime import UTC, datetime, timedelta

import asyncpg
import pytest
from tests.support.db import db_config
from tests.support.local_accounts import LOCAL_SECRET, make_account, pool as pool
from tests.support.migrations import apply_migrations, downgrade_to

from cloud_agent.accounts import config, tokens
from cloud_agent.storage.assembly import Storage

pytestmark = [pytest.mark.dbtest, pytest.mark.asyncio]

_BEFORE = "0139_owner_wake_after_commit"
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


async def _link_code(conn: asyncpg.Connection) -> None:
    await conn.execute(
        "INSERT INTO agent_local_phone_codes "
        "(phone_hash, purpose, challenge_id, code_hash, expires_at) "
        "VALUES ($1, 'link_provider', 'challenge', $2, $3)",
        hashlib.sha256(b"+15555550100").digest(),
        hashlib.sha256(b"123456").digest(),
        datetime.now(UTC) + timedelta(minutes=5),
    )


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


async def test_the_downgrade_refuses_to_leave_an_account_with_no_way_in(pool):
    storage = Storage(pool)
    await _provider_account(storage, "user-1")
    config = db_config()
    try:
        with pytest.raises(Exception, match="refusing to downgrade"):
            downgrade_to(config, _BEFORE)
    finally:
        apply_migrations(config)
    async with pool.acquire() as conn:
        assert (
            await conn.fetchval(
                "SELECT count(*) FROM agent_local_login_identities WHERE kind = 'provider'"
            )
            == 1
        )


async def test_the_downgrade_removes_what_only_provider_sign_in_writes(pool):
    storage = Storage(pool)
    kept = await make_account(storage, "kept@example.org")
    assert await storage.local_accounts.link_provider(
        account_id=kept, subject="user-1", identity_key=f"{_ISSUER} user-1"
    )
    await storage.local_accounts.record_login_event(
        account_id=kept,
        method="provider",
        identifier="provider:user-1",
        outcome="success",
        failure_reason=None,
        ip="203.0.113.9",
        user_agent=None,
    )
    async with pool.acquire() as conn:
        await _link_code(conn)

    config = db_config()
    downgrade_to(config, _BEFORE)
    try:
        conn = await asyncpg.connect(**config)
        try:
            kinds = await conn.fetch("SELECT account_id, kind FROM agent_local_login_identities")
            assert [(row["account_id"], row["kind"]) for row in kinds] == [(kept, "email")]
            assert (
                await conn.fetchval(
                    "SELECT count(*) FROM agent_local_login_events WHERE method = 'provider'"
                )
                == 0
            )
            assert (
                await conn.fetchval(
                    "SELECT count(*) FROM agent_local_phone_codes WHERE purpose = 'link_provider'"
                )
                == 0
            )
            # It still signs in with its email and password.
            assert (
                await conn.fetchval(
                    "SELECT may_sign_in FROM agent_local_account_access WHERE account_id = $1", kept
                )
                is True
            )
            with pytest.raises(asyncpg.CheckViolationError):
                await conn.execute(
                    _INSERT_IDENTITY, kept, "user-1", f"{_ISSUER} user-1", "provider"
                )
            with pytest.raises(asyncpg.CheckViolationError):
                await _link_code(conn)
        finally:
            await conn.close()
    finally:
        apply_migrations(config)

    async with pool.acquire() as conn:
        await conn.execute(_INSERT_IDENTITY, kept, "user-1", f"{_ISSUER} user-1", "provider")
        await _link_code(conn)

"""Shared setup for local-account database tests: a pool and ready-made accounts.

:func:`open_pool` opens a pool over the emptied per-worker database and
:func:`close_pool` empties and closes it; the integration tests' ``pool``
fixture is the two around one test.

:func:`finish_termination` runs the real termination pass until an account's
open record closes, and :func:`termination_open` says whether one still
waits for its cleanup.
"""

from __future__ import annotations

from typing import TYPE_CHECKING, Any

import asyncpg
import pytest
from tests.support.db import db_config, migrate_to_head, reset_agent_tables

from cloud_agent.accounts import tokens
from cloud_agent.accounts.passwords import hash_password
from cloud_agent.application.detached_work import finish_detached_work
from cloud_agent.application.messages.send_now import close_send_now_handovers

if TYPE_CHECKING:
    from cloud_agent.storage.assembly import Storage

LOCAL_SECRET = "local-session-secret-for-tests-0123456789"
PASSWORD = "Correct1Horse"


async def open_pool(max_size: int = 8) -> asyncpg.Pool:
    """A pool over the emptied per-worker database at head."""
    config = db_config()
    try:
        pool = await asyncpg.create_pool(**config, min_size=1, max_size=max_size)
    except Exception as exc:  # pragma: no cover - the tier's precondition
        pytest.fail(f"PostgreSQL is required for the dbtest tier: {exc}")
    try:
        await migrate_to_head(pool, config)
        async with pool.acquire() as conn:
            await reset_agent_tables(conn)
    except BaseException:
        await pool.close()
        raise
    return pool


async def close_pool(pool: asyncpg.Pool) -> None:
    """End what requests have left running, empty the database again and close."""
    await close_send_now_handovers()
    await finish_detached_work(30)
    async with pool.acquire() as conn:
        await reset_agent_tables(conn)
    await pool.close()


async def make_account(
    storage: Storage,
    email: str,
    *,
    verified: bool = True,
    admission: str | None = None,
    admin: bool = False,
    password: str = PASSWORD,
    account_id: str | None = None,
) -> str:
    """Create an account in the state a test needs, through the repository where it can."""
    account_id = account_id or tokens.new_account_id()
    created = await storage.local_accounts.create_account(
        account_id=account_id,
        email=email,
        email_normalized=email.lower(),
        password_hash=await hash_password(password),
    )
    assert created
    if verified:
        token = tokens.new_email_token()
        await storage.local_accounts.issue_email_token(
            account_id=account_id,
            purpose="verify_email",
            token_hash=tokens.email_token_hash(token),
            ttl_s=60,
        )
        assert await storage.local_accounts.verify_email(token_hash=tokens.email_token_hash(token))
    if admission in ("pending", "approved"):
        await storage.local_accounts.submit_application(account_id=account_id, purpose="test")
    if admission == "approved":
        record = await storage.local_accounts.get_account(account_id)
        assert record is not None
        await storage.local_accounts.apply_admin_action(
            account_id=account_id,
            action="approve",
            reason=None,
            expected_version=record.version,
            actor_id="admin-token",
            actor_account_id=None,
            admin_ip="test",
        )
    if admin:
        record = await storage.local_accounts.get_account(account_id)
        assert record is not None
        await storage.local_accounts.apply_admin_action(
            account_id=account_id,
            action="grant_admin",
            reason=None,
            expected_version=record.version,
            actor_id="admin-token",
            actor_account_id=None,
            admin_ip="test",
        )
    return account_id


async def act(storage: Storage, account_id: str, action: str, **kwargs: Any) -> Any:
    """Apply an administrator action at the account's current version."""
    record = await storage.local_accounts.get_account(account_id)
    assert record is not None
    return await storage.local_accounts.apply_admin_action(
        account_id=account_id,
        action=action,
        reason=kwargs.pop("reason", None),
        expected_version=kwargs.pop("expected_version", record.version),
        actor_id=kwargs.pop("actor_id", "admin-token"),
        actor_account_id=kwargs.pop("actor_account_id", None),
        admin_ip="test",
    )


async def finish_termination(storage: Storage, account_id: str) -> None:
    """Run the real termination pass for the account's open record until it closes."""
    from cloud_agent.application.accounts.owner_termination import terminate_owner_access

    for account, generation in await storage.local_accounts.open_terminations(limit=50):
        if account == account_id:
            assert await terminate_owner_access(storage, account_id, generation)
    assert not await termination_open(storage, account_id)


async def termination_open(storage: Storage, account_id: str) -> bool:
    """Whether a termination of the account still waits for its cleanup."""
    pending = await storage.local_accounts.open_terminations(limit=1000)
    return any(account == account_id for account, _generation in pending)

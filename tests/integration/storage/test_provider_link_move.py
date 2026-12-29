"""A provider link moving from an account its owner closed to another account."""

from __future__ import annotations

import asyncio
from typing import Any

import pytest
import pytest_asyncio
from tests.support.local_accounts import LOCAL_SECRET, act, finish_termination, make_account
from tests.support.teams import new_team

from cloud_agent.accounts import config
from cloud_agent.domain.accounts import AccountTransitionRefused, ProviderLinkTaken
from cloud_agent.storage._sql.local_erasure import _NO_WORK_TABLES, owner_tables
from cloud_agent.storage.assembly import Storage

pytestmark = [pytest.mark.dbtest, pytest.mark.asyncio]

_KEY = "https://idp.example person"
_HOLDER = "01J0000000000000000000000M"


@pytest_asyncio.fixture
async def storage(pool, monkeypatch) -> Storage:
    monkeypatch.setenv(config.ENV_LOCAL_SESSION_SECRET, LOCAL_SECRET)
    config._derived.cache_clear()
    return Storage(pool)


async def _close(storage: Storage, account_id: str) -> None:
    record = await storage.local_accounts.get_account(account_id)
    assert record is not None
    await storage.local_accounts.delete_own_account(
        account_id=account_id, expected_version=record.version, admin_ip="test"
    )


async def _holder(storage: Storage) -> str:
    assert await storage.local_accounts.create_provider_account(
        account_id=_HOLDER, subject="person", identity_key=_KEY
    )
    return _HOLDER


async def _link(storage: Storage, account_id: str) -> bool:
    return await storage.local_accounts.link_provider(
        account_id=account_id, subject="person", identity_key=_KEY
    )


async def _kept(storage: Storage, account_id: str) -> str:
    with pytest.raises(ProviderLinkTaken) as refused:
        await _link(storage, account_id)
    return refused.value.reason


async def _linked_to(pool: Any) -> list[str]:
    async with pool.acquire() as conn:
        rows = await conn.fetch(
            "SELECT account_id FROM agent_local_login_identities WHERE kind = 'provider'"
        )
    return [row["account_id"] for row in rows]


async def test_the_link_leaves_the_account_its_owner_closed(storage, pool):
    holder = await _holder(storage)
    account_id = await make_account(storage, "ada@example.org")
    assert await _kept(storage, account_id) == "until_deleted"
    await _close(storage, holder)
    before = await storage.local_accounts.get_account(holder)
    assert await _link(storage, account_id)
    assert await _linked_to(pool) == [account_id]

    left = await storage.local_accounts.get_account(holder)
    assert before is not None and left is not None
    assert (left.status, left.provider_key) == ("deleted", None)
    assert left.version == before.version + 1
    async with pool.acquire() as conn:
        actors = await conn.fetch(
            "SELECT actor_id FROM agent_admin_audit_log WHERE target_user_id = $1 "
            "AND action = 'agent.local_account.unlink_provider'",
            holder,
        )
    assert [row["actor_id"] for row in actors] == [f"self:{account_id}"]
    await finish_termination(storage, holder)
    with pytest.raises(AccountTransitionRefused, match="no way to sign in"):
        await act(storage, holder, "resume")


@pytest.mark.parametrize("ending", ["closed", "suspended", "reopened and closed", "revoked"])
async def test_what_an_administrator_ended_keeps_its_link(storage, pool, ending):
    holder = await _holder(storage)
    if ending == "suspended":
        await act(storage, holder, "suspend")
    elif ending == "revoked":
        await act(storage, holder, "approve")
        await act(storage, holder, "revoke")
        await finish_termination(storage, holder)
        await _close(storage, holder)
    else:
        if ending == "reopened and closed":
            await _close(storage, holder)
            await finish_termination(storage, holder)
            await act(storage, holder, "resume")
        await act(storage, holder, "delete")
    account_id = await make_account(storage, "ada@example.org")
    assert await _kept(storage, account_id) == "out_of_use"
    assert await _linked_to(pool) == [holder]


async def _chat(storage: Storage, pool: Any, owner: str) -> None:
    job = await storage.conversation_commands.create_job(
        user_id=owner,
        repo="org/app",
        task_prompt="p",
        runtime="codex",
        model="m",
        environment_selection={},
    )
    async with pool.acquire() as conn:
        await conn.execute("UPDATE agent_jobs SET state = 'cancelled' WHERE id = $1", job["id"])


async def _team(storage: Storage, _pool: Any, owner: str) -> None:
    await new_team(storage, owner)


@pytest.mark.parametrize("make", [_chat, _team])
async def test_an_account_with_work_keeps_its_link_and_can_be_reopened(storage, pool, make):
    """Without the link nobody could reach the work again, not even after a restore."""
    holder = await _holder(storage)
    await make(storage, pool, holder)
    account_id = await make_account(storage, "ada@example.org")
    assert await _kept(storage, account_id) == "in_use"
    await _close(storage, holder)
    assert await _kept(storage, account_id) == "out_of_use"
    await finish_termination(storage, holder)
    await act(storage, holder, "resume")
    restored = await storage.local_accounts.get_account(holder)
    assert restored is not None
    assert (restored.status, restored.provider_key) == ("active", _KEY)


async def test_a_name_and_a_model_connection_are_no_work(storage, pool):
    holder = await _holder(storage)
    async with pool.acquire() as conn:
        await conn.execute(
            "INSERT INTO agent_user_profiles (user_id, first_name) VALUES ($1, 'Ada')", holder
        )
        # A new account that may use Agent is sent on to set up models.
        await conn.execute(
            "INSERT INTO agent_model_connections "
            "(id, user_id, name, base_url, models, api_key_ciphertext) "
            "VALUES ($1, $2, 'Models', 'https://models.example/v1', '{m}', 'x')",
            f"mconn_{'0' * 32}",
            holder,
        )
        assert await owner_tables(conn) >= _NO_WORK_TABLES
    await _close(storage, holder)
    assert await _link(storage, await make_account(storage, "ada@example.org"))


async def test_a_refused_move_changes_nothing(storage, pool):
    """The linking account already has a provider account, or is not active."""
    holder = await _holder(storage)
    await _close(storage, holder)
    linked = await make_account(storage, "ada@example.org")
    assert await storage.local_accounts.link_provider(
        account_id=linked, subject="other", identity_key="https://idp.example other"
    )
    suspended = await make_account(storage, "bea@example.org")
    await act(storage, suspended, "suspend")
    assert not await _link(storage, linked)
    assert not await _link(storage, suspended)
    assert sorted(await _linked_to(pool)) == sorted([holder, linked])


async def _waiting_for_locks(pool: Any, count: int) -> None:
    async with asyncio.timeout(10):
        while True:
            async with pool.acquire() as conn:
                waiting = await conn.fetchval(
                    "SELECT count(*) FROM pg_stat_activity WHERE datname = current_database() "
                    "AND wait_event_type = 'Lock'"
                )
            if waiting >= count:
                return
            await asyncio.sleep(0.01)


async def test_two_accounts_linking_at_once_leave_one_link(storage, pool):
    holder = await _holder(storage)
    await _close(storage, holder)
    first = await make_account(storage, "ada@example.org")
    second = await make_account(storage, "bea@example.org")
    async with pool.acquire() as conn:
        async with conn.transaction():
            # Both have read who holds the link and wait for its row.
            await conn.execute(
                "SELECT 1 FROM agent_local_accounts WHERE id = $1 FOR UPDATE", holder
            )
            links = [asyncio.create_task(_link(storage, each)) for each in (first, second)]
            await _waiting_for_locks(pool, 2)
        answers = await asyncio.gather(*links, return_exceptions=True)
    assert sorted(type(answer).__name__ for answer in answers) == ["IdentifierTaken", "bool"]
    winner = first if answers[0] is True else second
    assert await _linked_to(pool) == [winner]


async def test_an_erasure_that_commits_first_leaves_the_link_free(storage, pool):
    holder = await _holder(storage)
    await _close(storage, holder)
    await finish_termination(storage, holder)
    account_id = await make_account(storage, "ada@example.org")
    async with pool.acquire() as conn:
        async with conn.transaction():
            await conn.execute(
                "SELECT 1 FROM agent_local_accounts WHERE id = $1 FOR UPDATE", holder
            )
            erasing = asyncio.create_task(
                storage.local_accounts.erase_account(
                    account_id=holder,
                    actor_id="admin-token",
                    actor_account_id=None,
                    admin_ip="test",
                )
            )
            await _waiting_for_locks(pool, 1)
            linking = asyncio.create_task(_link(storage, account_id))
            await _waiting_for_locks(pool, 2)
        await erasing
        assert await linking
    assert await _linked_to(pool) == [account_id]


async def test_an_erasure_after_the_move_leaves_the_link_where_it_went(storage, pool):
    holder = await _holder(storage)
    await _close(storage, holder)
    await finish_termination(storage, holder)
    account_id = await make_account(storage, "ada@example.org")
    assert await _link(storage, account_id)
    await storage.local_accounts.erase_account(
        account_id=holder, actor_id="admin-token", actor_account_id=None, admin_ip="test"
    )
    assert await _linked_to(pool) == [account_id]

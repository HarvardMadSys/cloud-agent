"""Named admin tokens and the shared token's record, against a real database.

The routes and the door are pinned with fakes in
``tests/servers/test_admin_tokens_api.py`` and
``tests/unit/test_admin_token_access.py``. What only Postgres can settle:

- **The secret is never stored**, only its 32-byte keyed hash and the 8-byte
  fingerprint of the key that hash was made with, and a token is found by
  that hash.
- **A live name is taken once**, ignoring case; a revoked token frees it.
- **Creating and revoking each write their audit row** in the same
  transaction, and revoking twice records once. When the row cannot be
  written, the change rolls back with it.
- **A token's last use is written only when stale**, or from another address.
- **A use of the shared token is recorded once per client per window**, even
  when two control planes record it at the same moment. A client is its
  address, and the User-Agent hash where the caller gives one. A row that
  cannot be written is told apart from one that already covers the use.
- **The Audit log reads a token's row with its name and owner**, the row
  carries the owner's name as the actor's, and a search finds it by the
  token's name.
"""

from __future__ import annotations

import asyncio
import json
from datetime import timedelta
from typing import TYPE_CHECKING

import asyncpg
import pytest
from tests.support.local_accounts import (
    LOCAL_SECRET,
    make_account,
    pool as pool,
    storage as storage,
)

from cloud_agent.accounts import config
from cloud_agent.accounts.tokens import (
    admin_token_hash,
    admin_token_key_fingerprint,
    new_admin_token,
)
from cloud_agent.domain.admin_tokens import token_actor
from cloud_agent.ports.admin_tokens import AdminTokenAuditFailed, AdminTokenNameTaken
from cloud_agent.storage._sql import admin_audit

if TYPE_CHECKING:
    from cloud_agent.storage.assembly import Storage

pytestmark = [pytest.mark.dbtest, pytest.mark.asyncio]


@pytest.fixture(autouse=True)
def _secret(monkeypatch):
    monkeypatch.setenv(config.ENV_LOCAL_SESSION_SECRET, LOCAL_SECRET)
    config._derived.cache_clear()


async def _create(
    storage: Storage, owner: str, *, name: str = "deploy-bot", days: int = 90, token_id=None
) -> tuple[str, dict]:
    secret = new_admin_token()
    token_hash = admin_token_hash(secret)
    assert token_hash is not None
    row = await storage.admin_tokens.create_token(
        token_id=token_id or f"atk_{name}",
        name=name,
        purpose="Holds the host fence during deploys.",
        scope="deploy",
        owner_account_id=owner,
        token_hash=token_hash,
        key_fingerprint=admin_token_key_fingerprint(),
        expires_in_days=days,
        actor_id=f"admin:{owner}",
        admin_ip="203.0.113.9",
    )
    return secret, row


async def _audit(pool: asyncpg.Pool, action: str) -> list[asyncpg.Record]:
    async with pool.acquire() as conn:
        return await conn.fetch(
            "SELECT * FROM agent_admin_audit_log WHERE action = $1 ORDER BY id", action
        )


def _break_audit_writes(monkeypatch) -> None:
    """Every audit row's insert fails in the database, as a missing table would."""
    monkeypatch.setattr(
        admin_audit,
        "INSERT_SQL",
        admin_audit.INSERT_SQL.replace("agent_admin_audit_log", "agent_admin_audit_log_gone"),
    )


async def _count(pool: asyncpg.Pool, table: str) -> int:
    async with pool.acquire() as conn:
        return await conn.fetchval(f"SELECT count(*) FROM {table}")


async def test_a_token_is_kept_by_its_hash_and_found_by_it(storage: Storage, pool) -> None:
    owner = await make_account(storage, "ada@example.edu", admission="approved", admin=True)

    secret, row = await _create(storage, owner)

    async with pool.acquire() as conn:
        stored = await conn.fetchrow("SELECT * FROM agent_admin_tokens WHERE id = $1", row["id"])
    assert stored["token_hash"] == admin_token_hash(secret)
    assert stored["key_fingerprint"] == admin_token_key_fingerprint()
    assert len(stored["key_fingerprint"]) == 8
    assert row["key_fingerprint"] == admin_token_key_fingerprint()
    assert secret not in repr(dict(stored))
    assert row["owner_label"] == "ada@example.edu"
    assert row["expires_at"] - row["created_at"] == timedelta(days=90)
    found = await storage.admin_tokens.token_by_hash(admin_token_hash(secret))
    assert found is not None
    assert (found["id"], found["scope"], found["owner_account_id"]) == (
        "atk_deploy-bot",
        "deploy",
        owner,
    )
    assert found["revoked_at"] is None
    assert await storage.admin_tokens.token_by_hash(admin_token_hash(new_admin_token())) is None


async def test_creating_a_token_writes_its_audit_row(storage: Storage, pool) -> None:
    owner = await make_account(storage, "ada@example.edu", admission="approved", admin=True)

    _, row = await _create(storage, owner)

    [audit] = await _audit(pool, "agent.admin_token.create")
    assert audit["actor_id"] == f"admin:{owner}"
    assert audit["target_type"] == "admin_token"
    assert audit["target_id"] == row["id"]
    assert audit["target_user_id"] == owner


async def test_a_token_is_not_kept_when_its_audit_row_cannot_be_written(
    storage: Storage, pool, monkeypatch
) -> None:
    owner = await make_account(storage, "ada@example.edu", admission="approved", admin=True)
    _break_audit_writes(monkeypatch)

    with pytest.raises(AdminTokenAuditFailed):
        await _create(storage, owner)

    assert await _count(pool, "agent_admin_tokens") == 0
    assert await storage.admin_tokens.list_tokens() == []


async def test_a_token_stays_live_when_its_revocation_cannot_be_recorded(
    storage: Storage, pool, monkeypatch
) -> None:
    owner = await make_account(storage, "ada@example.edu", admission="approved", admin=True)
    secret, row = await _create(storage, owner)
    _break_audit_writes(monkeypatch)

    with pytest.raises(AdminTokenAuditFailed):
        await storage.admin_tokens.revoke_token(
            token_id=row["id"], actor_id=f"admin:{owner}", admin_ip="203.0.113.9"
        )

    found = await storage.admin_tokens.token_by_hash(admin_token_hash(secret))
    assert found is not None
    assert found["revoked_at"] is None
    assert await _audit(pool, "agent.admin_token.revoke") == []
    monkeypatch.undo()
    revoked = await storage.admin_tokens.revoke_token(
        token_id=row["id"], actor_id=f"admin:{owner}", admin_ip="203.0.113.9"
    )
    assert revoked is not None and revoked["revoked_at"] is not None
    assert len(await _audit(pool, "agent.admin_token.revoke")) == 1


async def test_a_live_name_is_taken_once_ignoring_case(storage: Storage) -> None:
    owner = await make_account(storage, "ada@example.edu", admission="approved", admin=True)
    await _create(storage, owner, name="deploy-bot", token_id="atk_1")

    with pytest.raises(AdminTokenNameTaken):
        await _create(storage, owner, name="Deploy-Bot", token_id="atk_2")

    await storage.admin_tokens.revoke_token(token_id="atk_1", actor_id="admin-token", admin_ip="x")
    _, row = await _create(storage, owner, name="Deploy-Bot", token_id="atk_3")
    assert row["name"] == "Deploy-Bot"


async def test_the_database_refuses_an_expiry_past_the_longest(storage: Storage) -> None:
    owner = await make_account(storage, "ada@example.edu", admission="approved", admin=True)

    with pytest.raises(asyncpg.CheckViolationError):
        await _create(storage, owner, days=366)


async def test_revoking_records_once_and_keeps_the_token_listed(storage: Storage, pool) -> None:
    owner = await make_account(storage, "ada@example.edu", admission="approved", admin=True)
    secret, row = await _create(storage, owner)

    first = await storage.admin_tokens.revoke_token(
        token_id=row["id"], actor_id=f"admin:{owner}", admin_ip="203.0.113.9"
    )
    second = await storage.admin_tokens.revoke_token(
        token_id=row["id"], actor_id="admin-token", admin_ip="203.0.113.9"
    )
    missing = await storage.admin_tokens.revoke_token(
        token_id="atk_none", actor_id="admin-token", admin_ip="203.0.113.9"
    )

    assert first is not None and second is not None
    assert first["revoked_at"] is not None
    assert second["revoked_at"] == first["revoked_at"]
    assert second["revoked_by"] == f"admin:{owner}"
    assert missing is None
    assert len(await _audit(pool, "agent.admin_token.revoke")) == 1
    found = await storage.admin_tokens.token_by_hash(admin_token_hash(secret))
    assert found is not None and found["revoked_at"] is not None
    assert [token["id"] for token in await storage.admin_tokens.list_tokens()] == [row["id"]]


async def test_the_list_is_newest_first(storage: Storage) -> None:
    owner = await make_account(storage, "ada@example.edu", admission="approved", admin=True)
    for name in ("first", "second", "third"):
        await _create(storage, owner, name=name)

    listed = await storage.admin_tokens.list_tokens()

    assert [token["name"] for token in listed] == ["third", "second", "first"]
    assert all(token["owner_label"] == "ada@example.edu" for token in listed)
    assert all(token["owner_deleted"] is False for token in listed)


async def test_a_last_use_is_written_only_when_stale(storage: Storage, pool) -> None:
    owner = await make_account(storage, "ada@example.edu", admission="approved", admin=True)
    secret, row = await _create(storage, owner)
    tokens = storage.admin_tokens

    async def last_use() -> tuple:
        found = await tokens.token_by_hash(admin_token_hash(secret))
        assert found is not None
        return found["last_used_at"], found["last_used_ip"]

    now = row["created_at"]
    await tokens.note_token_use(token_id=row["id"], address="203.0.113.9", since=now)
    first = await last_use()
    await tokens.note_token_use(
        token_id=row["id"], address="203.0.113.9", since=now - timedelta(minutes=1)
    )
    assert await last_use() == first
    await tokens.note_token_use(
        token_id=row["id"], address="198.51.100.4", since=now - timedelta(minutes=1)
    )
    assert (await last_use())[1] == "198.51.100.4"


async def test_the_shared_token_is_recorded_once_per_address_per_window(
    storage: Storage, pool
) -> None:
    tokens = storage.admin_tokens
    details = {"method": "GET", "route": "/admin/agent/runner-hosts", "window_s": 3600}

    first = await tokens.record_shared_token_use(
        admin_ip="203.0.113.9", user_agent_hash=None, details=details, window_s=3600
    )
    again = await tokens.record_shared_token_use(
        admin_ip="203.0.113.9", user_agent_hash=None, details=details, window_s=3600
    )
    elsewhere = await tokens.record_shared_token_use(
        admin_ip="198.51.100.4", user_agent_hash=None, details=details, window_s=3600
    )

    assert (first, again, elsewhere) == ("recorded", "covered", "recorded")
    rows = await _audit(pool, "agent.admin_token.shared_use")
    assert [(row["actor_id"], row["actor_type"], row["admin_ip"]) for row in rows] == [
        ("admin-token", "break_glass", "203.0.113.9"),
        ("admin-token", "break_glass", "198.51.100.4"),
    ]
    async with pool.acquire() as conn:
        await conn.execute(
            "UPDATE agent_admin_audit_log SET created_at = created_at - interval '2 hours'"
        )
    assert (
        await tokens.record_shared_token_use(
            admin_ip="203.0.113.9", user_agent_hash=None, details=details, window_s=3600
        )
        == "recorded"
    )


async def test_behind_a_proxy_each_user_agent_is_recorded(storage: Storage, pool) -> None:
    tokens = storage.admin_tokens
    details = {"method": "GET", "route": "/admin/agent/runner-hosts", "window_s": 3600}

    async def record(agent_hash: str | None) -> str | None:
        return await tokens.record_shared_token_use(
            admin_ip="10.0.0.5", user_agent_hash=agent_hash, details=details, window_s=3600
        )

    results = [await record(agent) for agent in ("aaaa", "aaaa", "bbbb", None)]

    assert results == ["recorded", "covered", "recorded", "recorded"]
    rows = await _audit(pool, "agent.admin_token.shared_use")
    assert [
        (row["admin_ip"], json.loads(row["details"]).get("user_agent_hash")) for row in rows
    ] == [
        ("10.0.0.5", "aaaa"),
        ("10.0.0.5", "bbbb"),
        ("10.0.0.5", None),
    ]


async def test_a_use_whose_row_cannot_be_written_is_not_covered(
    storage: Storage, pool, monkeypatch
) -> None:
    """``None`` says the write failed, so the next use asks again and is recorded."""
    details = {"method": "GET", "route": "/admin/agent/runner-hosts", "window_s": 3600}

    async def record() -> str | None:
        return await storage.admin_tokens.record_shared_token_use(
            admin_ip="203.0.113.9", user_agent_hash=None, details=details, window_s=3600
        )

    _break_audit_writes(monkeypatch)
    failed = await record()
    monkeypatch.undo()
    retried = await record()

    assert (failed, retried) == (None, "recorded")
    assert len(await _audit(pool, "agent.admin_token.shared_use")) == 1
    # The failure is still counted for the Audit log's warning.
    assert await _count(pool, "agent_admin_audit_write_failures") == 1


async def test_two_control_planes_record_one_use(storage: Storage, pool) -> None:
    details = {"method": "GET", "route": "/admin/agent/runner-hosts", "window_s": 3600}

    results = await asyncio.gather(
        *(
            storage.admin_tokens.record_shared_token_use(
                admin_ip="203.0.113.9", user_agent_hash=None, details=details, window_s=3600
            )
            for _ in range(6)
        )
    )

    assert sorted(results) == ["covered"] * 5 + ["recorded"]
    assert len(await _audit(pool, "agent.admin_token.shared_use")) == 1


async def test_the_audit_log_names_the_token_and_its_owner(storage: Storage, pool) -> None:
    owner = await make_account(storage, "ada@example.edu", admission="approved", admin=True)
    _, row = await _create(storage, owner)

    row_id = await storage.audit.record_admin_action(
        action="agent.runner_host.drain",
        actor_id=token_actor(row["id"]),
        admin_ip="203.0.113.9",
        target_user_id=None,
        details={"host": "runner-a"},
        success=True,
    )

    entries = await storage.audit_log.list_admin_actions(
        actions=("agent.runner_host.drain",), actor_types=("named_token",), limit=5
    )
    assert [entry["id"] for entry in entries] == [row_id]
    entry = entries[0]
    assert entry["actor_id"] == "token:atk_deploy-bot"
    assert entry["actor_type"] == "named_token"
    assert entry["actor_label"] == "ada@example.edu"
    assert entry["actor_token_name"] == "deploy-bot"
    assert entry["actor_token_owner_id"] == owner
    assert entry["actor_deleted"] is False
    # The token is found by its name, as who acted and anywhere in the row.
    by_name = await storage.audit_log.list_admin_actions(actor="deploy-bot", limit=5)
    anywhere = await storage.audit_log.list_admin_actions(
        actions=("agent.runner_host.drain",), text="DEPLOY-BOT", limit=5
    )
    assert [entry["id"] for entry in by_name] == [entry["id"] for entry in anywhere] == [row_id]


async def test_a_row_by_another_actor_has_no_token(storage: Storage) -> None:
    await storage.audit.record_admin_action(
        action="agent.runner_host.drain",
        actor_id="admin-token",
        admin_ip="203.0.113.9",
        target_user_id=None,
        details={"host": "runner-a"},
        success=True,
    )

    [entry] = await storage.audit_log.list_admin_actions(limit=5)

    assert entry["actor_token_name"] is None
    assert entry["actor_token_owner_id"] is None

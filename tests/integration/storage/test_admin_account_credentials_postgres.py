"""What one account has connected, read for its admin page against real Postgres.

The read names every kind of stored credential the account holds (model keys,
kept vendor sign-ins, GitHub and GitLab connections, MCP connections and SSH
servers) without selecting a single secret column, leaves out what was
deleted, forgotten or archived, what stores no credential (a GitHub connection
whose tokens were cleared, an MCP connection with no token, client secret or
program key) and another owner's rows, and finds the newest turn on each model
key and subscription, a Fork's copied turns left out.
"""

from __future__ import annotations

import uuid
from datetime import timedelta
from typing import Any

import pytest
from tests.support.local_accounts import (
    LOCAL_SECRET,
    make_account,
    pool as pool,
    storage as storage,
)
from tests.support.model_connections import use_test_cipher, verified_connection

from cloud_agent.accounts import config
from cloud_agent_shared.subscriptions import subscription_source_id

pytestmark = [pytest.mark.dbtest, pytest.mark.asyncio]

#: Stand-ins for what the tables keep encrypted. None may come back.
_SECRETS = (
    "gh-token-ct",
    "gh-refresh-ct",
    "gl-token-ct",
    "mcp-key-ct",
    "mcp-oauth-ct",
    "mcp-refresh-ct",
    "mcp-client-ct",
    "mcp-program-ct",
    "ssh-private-ct",
)
_DIGEST = "a" * 64
_PUBLIC = "ssh-ed25519 AAAAC3NzaC1lZDI1NTE5AAAAIAEBAQEBAQEBAQEBAQEBAQEBAQEBAQEBAQEBAQEBAQEB c"

#: The columns each kind may answer, and nothing else.
_COLUMNS = {
    "model_connections": {"id", "name", "base_url", "enabled", "created_at"},
    "kept_sign_ins": {"runtime", "updated_at"},
    "github": {"github_user_id", "login", "connected_at"},
    "gitlab": {"id", "username", "web_url", "created_at"},
    "mcp": {
        "id",
        "label",
        "url",
        "auth_kind",
        "account_label",
        "hint",
        "enabled",
        "status",
        "created_at",
    },
    "ssh_servers": {
        "id",
        "name",
        "address",
        "port",
        "username",
        "public_key",
        "status",
        "created_at",
    },
    "last_turns": {"source", "at"},
}


@pytest.fixture(autouse=True)
def _secret(monkeypatch):
    monkeypatch.setenv(config.ENV_LOCAL_SESSION_SECRET, LOCAL_SECRET)
    config._derived.cache_clear()


async def _connect_everything(pool: Any, user_id: str, *, login: str, github_id: int) -> None:
    """One row of every kind for ``user_id``, and one of each that holds nothing any more."""
    async with pool.acquire() as conn:
        await conn.execute(
            "INSERT INTO agent_subscription_logins (user_id, runtime, login_ciphertext, "
            "login_digest) VALUES ($1, 'codex', 'codex-login-ct', $2), "
            "($1, 'grok', NULL, NULL)",
            user_id,
            _DIGEST,
        )
        await conn.execute(
            "INSERT INTO agent_github_accounts (user_id, github_user_id, login, "
            "access_token_ciphertext, refresh_token_ciphertext) VALUES ($1, $2, $3, $4, $5)",
            user_id,
            github_id,
            login,
            "gh-token-ct",
            "gh-refresh-ct",
        )
        await conn.execute(
            "INSERT INTO agent_gitlab_connections (user_id, external_user_id, username, "
            "web_url, access_token_ciphertext, refresh_token_ciphertext, expires_at) "
            "VALUES ($1, 7, $2, $3, 'gl-token-ct', 'gl-token-ct', NOW())",
            user_id,
            f"{login}-gl",
            f"https://gitlab.example/{login}-gl",
        )
        await conn.execute(
            "INSERT INTO agent_mcp_connections (user_id, label, url, auth_kind, auth_config, "
            "access_token_ciphertext, status, deleted_at) VALUES "
            "($1, 'Linear', 'https://mcp.example/linear', 'static', "
            """'{"hint": "skyz", "header_name": "Authorization"}'::jsonb, 'mcp-key-ct', """
            "'active', NULL), "
            "($1, 'Gone', 'https://mcp.example/gone', 'none', '{}'::jsonb, NULL, 'disabled', "
            "NOW())",
            user_id,
        )
        # A connection is listed while it stores a token, a client secret or a
        # program's key, whatever its status, and left out when it stores none.
        await conn.execute(
            "INSERT INTO agent_mcp_connections (user_id, label, transport, location, url, "
            "launch_spec, auth_kind, auth_config, account_label, access_token_ciphertext, "
            "refresh_token_ciphertext, client_secret_ciphertext, status) VALUES "
            "($1, 'Notion', 'streamable-http', 'remote', 'https://mcp.example/notion', NULL, "
            "'oauth', '{}'::jsonb, $2, 'mcp-oauth-ct', 'mcp-refresh-ct', NULL, 'active'), "
            "($1, 'Docs', 'streamable-http', 'remote', 'https://mcp.example/docs', NULL, "
            "'none', '{}'::jsonb, NULL, NULL, NULL, NULL, 'active'), "
            "($1, 'Half signed in', 'streamable-http', 'remote', 'https://mcp.example/half', "
            "NULL, 'oauth', '{}'::jsonb, NULL, NULL, NULL, NULL, 'draft'), "
            "($1, 'Own client', 'streamable-http', 'remote', 'https://mcp.example/own', NULL, "
            """'oauth', '{"client_id": "c1"}'::jsonb, NULL, NULL, NULL, 'mcp-client-ct', """
            "'draft'), "
            "($1, 'Browser', 'stdio', 'sandbox', NULL, "
            """'{"command": "npx", "env": {"API_KEY": "secret://API_KEY"}, """
            """"env_secrets": {"API_KEY": "mcp-program-ct"}}'::jsonb, """
            "'none', '{}'::jsonb, NULL, NULL, NULL, NULL, 'draft'), "
            "($1, 'Local tools', 'stdio', 'sandbox', NULL, "
            """'{"command": "npx", "env": {}}'::jsonb, """
            "'none', '{}'::jsonb, NULL, NULL, NULL, NULL, 'active')",
            user_id,
            f"{login}@example.edu",
        )
        await conn.execute(
            "INSERT INTO agent_ssh_servers (id, user_id, name, address, port, username, "
            "public_key, private_key_ciphertext, status, archived_at) VALUES "
            "($1, $3, 'build-box', '203.0.113.5', 22, 'deploy', $4, 'ssh-private-ct', "
            "'pending', NULL), "
            "($2, $3, 'old-box', '203.0.113.6', 22, 'deploy', $4, NULL, 'pending', NOW())",
            uuid.uuid4(),
            uuid.uuid4(),
            user_id,
            _PUBLIC,
        )


async def test_the_read_names_each_kind_without_a_secret_and_skips_what_holds_none(
    storage, pool, monkeypatch
):
    use_test_cipher(monkeypatch)
    owner = await make_account(storage, "owner@example.edu", admission="approved")
    other = await make_account(storage, "other@example.edu", admission="approved")
    kept = await verified_connection(storage, owner, name="Lab key")
    gone = await verified_connection(storage, owner, name="Old key")
    await storage.model_connections.delete_model_connection(user_id=owner, connection_id=gone["id"])
    await verified_connection(storage, other, name="Not theirs")
    await _connect_everything(pool, owner, login="octo", github_id=1001)
    await _connect_everything(pool, other, login="someone", github_id=1002)

    found = await storage.admin_credentials.account_credentials(owner)

    assert set(found) == set(_COLUMNS)
    for kind, rows in found.items():
        for row in rows:
            assert set(row) == _COLUMNS[kind], kind
    shown = repr(found)
    assert not [secret for secret in (*_SECRETS, "codex-login-ct", _DIGEST) if secret in shown]
    assert [row["name"] for row in found["model_connections"]] == ["Lab key"]
    assert found["model_connections"][0]["id"] == kept["id"]
    # A forgotten sign-in keeps its row as a tombstone, with nothing in it.
    assert [row["runtime"] for row in found["kept_sign_ins"]] == ["codex"]
    assert [row["login"] for row in found["github"]] == ["octo"]
    assert [row["username"] for row in found["gitlab"]] == ["octo-gl"]
    assert [(row["label"], row["hint"], row["account_label"]) for row in found["mcp"]] == [
        ("Linear", "skyz", None),
        ("Notion", None, "octo@example.edu"),
        ("Own client", None, None),
        ("Browser", None, None),
    ]
    assert [row["name"] for row in found["ssh_servers"]] == ["build-box"]
    assert found["last_turns"] == []

    nobody = await storage.admin_credentials.account_credentials("01NOSUCHACCOUNT")
    assert all(rows == [] for rows in nobody.values())


async def test_a_github_connection_whose_token_github_refused_holds_none(storage, pool):
    owner = await make_account(storage, "owner@example.edu", admission="approved")
    await _connect_everything(pool, owner, login="octo", github_id=1001)
    found = await storage.admin_credentials.account_credentials(owner)
    assert [row["login"] for row in found["github"]] == ["octo"]

    # GitHub refused the token: both tokens are cleared and the row stays,
    # which the owner's own page reads as not connected.
    assert await storage.source_control.clear_github_tokens(
        user_id=owner, access_token_ciphertext="gh-token-ct"
    )

    found = await storage.admin_credentials.account_credentials(owner)
    assert found["github"] == []
    async with pool.acquire() as conn:
        kept = await conn.fetchval(
            "SELECT login FROM agent_github_accounts WHERE user_id = $1", owner
        )
    assert kept == "octo"


async def test_last_use_is_the_newest_turn_on_each_key_or_subscription(storage, pool, monkeypatch):
    use_test_cipher(monkeypatch)
    owner = await make_account(storage, "user@example.edu", admission="approved")
    key = await verified_connection(storage, owner, name="Lab key")

    async def turn(source: str) -> tuple[str, Any]:
        job = await storage.conversation_commands.create_job(
            user_id=owner,
            repo=None,
            task_prompt="p",
            runtime="codex",
            model="m",
            model_connection_id=source,
            environment_selection={},
        )
        async with pool.acquire() as conn:
            at = await conn.fetchval("SELECT created_at FROM agent_jobs WHERE id = $1", job["id"])
        return job["id"], at

    first, _ = await turn(key["id"])
    _second, on_key = await turn(key["id"])
    _third, on_codex = await turn(subscription_source_id("codex"))
    # A Fork's copy of a turn ran on nothing, however late it was made.
    copy, _ = await turn(key["id"])
    async with pool.acquire() as conn:
        await conn.execute(
            "UPDATE agent_jobs SET state = 'cancelled', fork_source_job_id = $2, created_at = $3 "
            "WHERE id = $1",
            copy,
            first,
            on_codex + timedelta(days=1),
        )

    found = await storage.admin_credentials.account_credentials(owner)
    assert {row["source"]: row["at"] for row in found["last_turns"]} == {
        key["id"]: on_key,
        subscription_source_id("codex"): on_codex,
    }

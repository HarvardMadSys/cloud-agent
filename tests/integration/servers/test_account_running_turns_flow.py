"""An administrator sets one account's cap on running turns, over HTTP."""

from __future__ import annotations

import json
from typing import Any

import pytest
import pytest_asyncio
from httpx import ASGITransport, AsyncClient
from tests.support.local_accounts import (
    LOCAL_SECRET,
    PASSWORD,
    make_account,
    pool as pool,
)

from cloud_agent.accounts import config
from cloud_agent.accounts.directory import LocalOwnerDirectory
from cloud_agent.application import running_turn_exceptions
from cloud_agent.storage.assembly import Storage

pytestmark = [pytest.mark.dbtest, pytest.mark.asyncio]

_ADMIN_TOKEN = "admin-token-for-tests-0123456789abcdef"
_ADMIN = {"authorization": f"Bearer {_ADMIN_TOKEN}"}


@pytest_asyncio.fixture
async def env(pool, monkeypatch):
    monkeypatch.setenv(config.ENV_LOCAL_SESSION_SECRET, LOCAL_SECRET)
    monkeypatch.setenv(config.ENV_WEB_BASE_URL, "https://agents.example/agents")
    monkeypatch.setenv("ADMIN_TOKEN", _ADMIN_TOKEN)
    config._derived.cache_clear()
    from cloud_agent.app import create_app

    app = create_app()
    app.state.storage = Storage(pool)
    app.state.owners = LocalOwnerDirectory(app.state.storage.local_accounts)
    yield app
    running_turn_exceptions.forget_running_turn_exceptions()


def _client(app: Any) -> AsyncClient:
    return AsyncClient(
        transport=ASGITransport(app=app, client=("203.0.113.9", 40001)), base_url="https://test"
    )


async def test_default_no_limit_and_a_number_are_told_apart(env):
    accounts = env.state.storage.local_accounts
    account = await make_account(env.state.storage, "owner@example.edu", admission="approved")
    await running_turn_exceptions.refresh_running_turn_exceptions(accounts)
    assert running_turn_exceptions.running_turn_exceptions_may_exist() is False
    path = f"/v1/admin/accounts/{account}"

    async with _client(env) as http:
        read = (await http.get(path, headers=_ADMIN)).json()
        assert read["running_turns"] == {"mode": "default", "limit": None, "default_limit": None}
        version = read["waitlist"]["version"]
        for body, stored in (
            ({"mode": "limited", "limit": 3}, 3),
            ({"mode": "unlimited"}, 0),
            ({"mode": "default"}, None),
        ):
            answer = await http.patch(
                f"{path}/running-turns", json={**body, "expected_version": version}, headers=_ADMIN
            )
            assert answer.status_code == 200, answer.text
            version = answer.json()["waitlist"]["version"]
            shown = {"limit": None, "default_limit": None, **body}
            assert answer.json()["running_turns"] == shown
            assert (await http.get(path, headers=_ADMIN)).json()["running_turns"] == shown
            assert (await accounts.get_account(account)).max_running_turns == stored
            # The process that saved it looks for exceptions from the next claim on.
            assert running_turn_exceptions.running_turn_exceptions_may_exist() is True

        stale = await http.patch(
            f"{path}/running-turns",
            json={"mode": "unlimited", "expected_version": 1},
            headers=_ADMIN,
        )
        assert stale.status_code == 409

    await running_turn_exceptions.refresh_running_turn_exceptions(accounts)
    assert running_turn_exceptions.running_turn_exceptions_may_exist() is False


@pytest.mark.parametrize(
    "body",
    [
        {"mode": "limited"},
        {"mode": "limited", "limit": 0},
        {"mode": "limited", "limit": -1},
        {"mode": "limited", "limit": 10_001},
        {"mode": "default", "limit": 3},
        {"mode": "unlimited", "limit": 3},
        {"limit": 3},
        {"mode": "none"},
        {"mode": "default", "cap": 3},
    ],
    ids=json.dumps,
)
async def test_an_ambiguous_cap_is_refused(env, body):
    account = await make_account(env.state.storage, "owner@example.edu", admission="approved")
    async with _client(env) as http:
        answer = await http.patch(
            f"/v1/admin/accounts/{account}/running-turns",
            json={**body, "expected_version": 1},
            headers=_ADMIN,
        )
    assert answer.status_code == 422


async def test_only_an_administrator_sets_a_cap(env, pool):
    storage = env.state.storage
    owner = await make_account(storage, "owner@example.edu", admission="approved")
    admin = await make_account(storage, "admin@example.edu", admission="approved", admin=True)
    path = f"/v1/admin/accounts/{owner}/running-turns"

    async def attempt(http: AsyncClient) -> Any:
        record = await storage.local_accounts.get_account(owner)
        return await http.patch(
            path, json={"mode": "unlimited", "expected_version": record.version}
        )

    async def signed_in(http: AsyncClient, email: str) -> None:
        answer = await http.post("/v1/auth/login", json={"identifier": email, "password": PASSWORD})
        assert answer.status_code == 200, answer.text

    async with _client(env) as http:
        assert (await attempt(http)).status_code in (401, 403)
    async with _client(env) as http:
        await signed_in(http, "owner@example.edu")
        assert (await attempt(http)).status_code == 403
    assert (await storage.local_accounts.get_account(owner)).max_running_turns is None

    async with _client(env) as http:
        await signed_in(http, "admin@example.edu")
        changed = await attempt(http)
        assert changed.status_code == 200, changed.text
    row = await pool.fetchrow(
        "SELECT actor_id, details FROM agent_admin_audit_log "
        "WHERE action = 'agent.local_account.set_running_turns' AND target_user_id = $1",
        owner,
    )
    assert row["actor_id"] == f"admin:{admin}"
    assert json.loads(row["details"])["to"] == {"running_turns": "no limit"}

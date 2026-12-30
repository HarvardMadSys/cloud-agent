"""Nobody has to connect GitHub again because of the update."""

from __future__ import annotations

import json
from types import SimpleNamespace

import asyncpg
import pytest
from tests.support.db import db_config
from tests.support.migrations import apply_migrations, downgrade_to

from cloud_agent import settings
from cloud_agent.source_control.github_app import GITHUB_API
from cloud_agent.source_control.github_user_token import connected_elsewhere

pytestmark = [pytest.mark.dbtest, pytest.mark.asyncio]

_BEFORE = "0213_sign_up_domains_setting"
_REVISION = "0214_github_token_address"
_ADDRESS = "https://github.example.org/api/v3"

#: As the release before this one connects an account, also again.
_CONNECT = """
INSERT INTO agent_github_accounts (user_id, github_user_id, login, access_token_ciphertext)
VALUES ($1, 1, 'octocat', $2)
ON CONFLICT (user_id) DO UPDATE SET
    access_token_ciphertext = EXCLUDED.access_token_ciphertext,
    refresh_generation = agent_github_accounts.refresh_generation + 1"""


@pytest.fixture
async def conn(storage):
    connection = await asyncpg.connect(**db_config())
    yield connection
    await connection.close()
    apply_migrations(db_config())


async def _update(conn, values: dict | None) -> None:
    """A connection and the saved settings of the release before, then the update."""
    downgrade_to(db_config(), _BEFORE)
    await conn.execute(_CONNECT, "ada", "token")
    await conn.execute("DELETE FROM agent_settings")
    if values is not None:
        await conn.execute(
            'INSERT INTO agent_settings (id, "values", revision) VALUES (TRUE, $1::jsonb, 1)',
            json.dumps(values),
        )
    apply_migrations(db_config(), _REVISION)


async def _connects_again(storage, user_id: str, address: str) -> bool:
    account = await storage.source_control.get_github_account(user_id=user_id)
    return connected_elsewhere(account, SimpleNamespace(api_address=address))


@pytest.mark.parametrize("saved", [_ADDRESS, f" {_ADDRESS}/ "])
async def test_a_token_is_for_the_address_that_was_saved(conn, storage, saved):
    await _update(conn, {"github_api_url": saved})
    assert not await _connects_again(storage, "ada", _ADDRESS)
    assert await _connects_again(storage, "ada", GITHUB_API)


async def test_an_address_from_the_environment_counts_as_well(conn, storage, monkeypatch):
    """The first start imports it, and nobody saved it."""
    for setting in settings.SETTINGS:
        if setting.env:
            monkeypatch.delenv(setting.env, raising=False)
    monkeypatch.setenv("AGENT_SETTINGS_ENCRYPTION_KEY", "test-settings-key-of-32-bytes-or-more")
    monkeypatch.setenv("AGENT_GITHUB_API", _ADDRESS)
    await _update(conn, settings.first_settings()[0])
    assert not await _connects_again(storage, "ada", _ADDRESS)


@pytest.mark.parametrize("values", [None, {}, {"github_api_url": ""}, {"github_api_url": None}])
async def test_without_a_saved_address_it_is_the_default(conn, storage, values):
    await _update(conn, values)
    assert not await _connects_again(storage, "ada", GITHUB_API)


async def test_the_release_before_goes_on_beside_it(conn, storage):
    await _update(conn, {"github_api_url": _ADDRESS})
    await conn.execute(_CONNECT, "ada", "another")
    await conn.execute(_CONNECT, "ben", "token")
    for user_id in ("ada", "ben"):
        assert not await _connects_again(storage, user_id, _ADDRESS)

    downgrade_to(db_config(), _BEFORE)
    await conn.execute(_CONNECT, "ada", "a third")
    apply_migrations(db_config(), _REVISION)
    assert not await _connects_again(storage, "ada", _ADDRESS)


async def test_a_new_connection_is_for_the_address_it_was_made_at(conn, storage):
    """Also where the column's default is another one."""
    await _update(conn, {"github_api_url": _ADDRESS})
    for address in (GITHUB_API, _ADDRESS):
        await storage.source_control.connect_github_account(
            user_id="ada", github_user_id=1, login="octocat", installations=[], connected_to=address
        )
        assert not await _connects_again(storage, "ada", address)

"""Every account that works before the update works after it."""

from __future__ import annotations

import json

import asyncpg
import pytest
from tests.support.db import db_config
from tests.support.migrations import apply_migrations, downgrade_to
from tests.support.saved_settings import adopt_settings

from cloud_agent import settings

pytestmark = [pytest.mark.dbtest, pytest.mark.asyncio]

_BEFORE = "0211_lease_revision"
_REVISION = "0212_account_address"
_ADDRESS = "https://portal.example.org:43794"

#: As the release before this one adds an account, renames it and replaces its token.
_ADD = """
INSERT INTO agent_compute_connections
    (id, name, provider_id, configuration, secret_ciphertext, masked_summary, status)
VALUES ($1, $1, $2, '{}'::jsonb, 'token', 'configured', $3)"""
_REPLACE = """
UPDATE agent_compute_connections
SET name = 'renamed', secret_ciphertext = 'another', status = 'unverified', revision = revision + 1
WHERE id = $1"""


@pytest.fixture
async def conn(storage):
    connection = await asyncpg.connect(**db_config())
    yield connection
    await connection.close()
    apply_migrations(db_config())


async def _update(conn, values: dict | None) -> None:
    """Accounts and saved settings of the release before, then the update."""
    downgrade_to(db_config(), _BEFORE)
    for account in (("lab", "cloudlab", "verified"), ("refused", "cloudlab", "rejected")):
        await conn.execute(_ADD, *account)
    await conn.execute(_ADD, "site", "chameleon", "verified")
    await conn.execute(_ADD, "key", "existing_ssh", "verified")
    await conn.execute("DELETE FROM agent_settings")
    if values is not None:
        await conn.execute(
            'INSERT INTO agent_settings (id, "values", revision) VALUES (TRUE, $1::jsonb, 1)',
            json.dumps(values),
        )
    apply_migrations(db_config(), _REVISION)


async def _addresses(conn) -> dict[str, str | None]:
    return dict(await conn.fetch("SELECT id, entered_for FROM agent_compute_connections"))


@pytest.fixture(name="statuses")
def _statuses(conn, storage, monkeypatch):
    async def statuses() -> dict[str, str]:
        """What a control plane says that has read the saved settings."""
        values = await conn.fetchval('SELECT "values" FROM agent_settings')
        adopt_settings(monkeypatch, json.loads(values or "{}"))
        accounts = await storage.compute_resources.list_connections()
        return {account["id"]: account["status"] for account in accounts}

    return statuses


_AS_BEFORE = {"lab": "verified", "refused": "rejected", "site": "verified", "key": "verified"}


@pytest.mark.parametrize("saved", [_ADDRESS, f" {_ADDRESS}/ "])
async def test_an_address_that_was_saved_is_the_one_of_every_token(conn, statuses, saved):
    await _update(conn, {"compute.cloudlab_api_url": saved})
    of_none = {"site": None, "key": None}
    assert await _addresses(conn) == {"lab": _ADDRESS, "refused": _ADDRESS, **of_none}
    assert await statuses() == _AS_BEFORE


async def test_an_address_from_the_environment_counts_as_well(conn, statuses, monkeypatch):
    """The first start imports it, and nobody saved it."""
    for setting in settings.SETTINGS:
        if setting.env:
            monkeypatch.delenv(setting.env, raising=False)
    monkeypatch.setenv("AGENT_SETTINGS_ENCRYPTION_KEY", "test-settings-key-of-32-bytes-or-more")
    monkeypatch.setenv("AGENT_CLOUDLAB_API_URL", _ADDRESS)
    await _update(conn, settings.first_settings()[0])
    assert (await _addresses(conn))["lab"] == _ADDRESS
    assert await statuses() == _AS_BEFORE


@pytest.mark.parametrize("values", [None, {}, {"compute.cloudlab_api_url": ""}])
async def test_while_cloudlab_is_off_no_address_is_known(conn, storage, statuses, values):
    """The default is no address. Once there is one, the accounts need their tokens."""
    await _update(conn, values)
    assert set((await _addresses(conn)).values()) == {None}
    assert await statuses() == _AS_BEFORE
    await storage.settings.seed_settings({})
    await conn.execute(
        """UPDATE agent_settings
           SET "values" = "values" || jsonb_build_object('compute.cloudlab_api_url', $1::text)""",
        _ADDRESS,
    )
    needed = {"lab": "needs_token", "refused": "needs_token"}
    assert await statuses() == {**_AS_BEFORE, **needed}


async def test_the_release_before_goes_on_beside_it(conn, statuses):
    await _update(conn, {"compute.cloudlab_api_url": _ADDRESS})
    await conn.execute(_REPLACE, "lab")
    assert (await statuses())["lab"] == "unverified"
    # Of an account that it adds nobody knows the address.
    await conn.execute(_ADD, "added", "cloudlab", "verified")
    assert (await statuses())["added"] == "needs_token"

    downgrade_to(db_config(), _BEFORE)
    await conn.execute(_REPLACE, "lab")
    apply_migrations(db_config(), _REVISION)
    assert (await _addresses(conn))["added"] == _ADDRESS

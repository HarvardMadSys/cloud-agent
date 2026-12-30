"""The admin API records the address with a token, and asks for the token after a change of it."""

from __future__ import annotations

import pytest
from tests.servers.test_admin_compute import ADMIN, compute_api as compute_api, connection
from tests.servers.test_compute_rejected_credential_api import _account, _check, _probe, _server

pytestmark = pytest.mark.asyncio

_HOME = "https://portal.example.org"
_OTHER = "https://other.example.org"


@pytest.fixture(name="lab")
async def _lab(compute_api, monkeypatch):
    """The client, the store, an account, and a function that changes the address."""
    client, repo, app = compute_api

    save, now = repo.save_connection, {}

    async def save_connection(*, entered: bool = False, **values):
        """As the store does: an address goes with a credential that is entered."""
        old = repo.connections.get(values["connection_id"])
        at = now["address"] if entered or not old else old["entered_for"]
        return await save(entered_for=at, **values)

    monkeypatch.setattr(repo, "save_connection", save_connection)

    def address(value: str) -> None:
        now["address"] = value

    address(_HOME)
    _probe(app, None)
    return client, repo, await connection(client), address


async def _change(client, connection_id: str, **changes):
    revision = (await _account(client, connection_id))["revision"]
    response = await client.patch(
        f"/admin/agent/compute-connections/{connection_id}",
        headers=ADMIN,
        json={**changes, "expected_revision": revision},
    )
    assert response.status_code == 200, response.text
    return response.json()["connection"]


async def test_only_an_entered_token_is_for_the_address_of_now(lab):
    client, repo, account, address = lab

    def row() -> dict:
        return repo.connections[account]

    assert row()["entered_for"] == _HOME
    address(_OTHER)
    await _change(client, account, name="Renamed")
    await _check(client, account)
    assert (row()["name"], row()["entered_for"]) == ("Renamed", _HOME)
    # The same token, entered again.
    ciphertext = row()["secret_ciphertext"]
    changed = await _change(client, account, secret="credential-canary")
    assert (row()["entered_for"], row()["secret_ciphertext"]) == (_OTHER, ciphertext)
    assert changed["status"] == "unverified"


async def test_nothing_is_asked_with_a_token_for_another_address(lab):
    client, repo, account, _address = lab
    repo.connections[account]["status"] = "needs_token"
    listed = await _account(client, account)
    assert listed["status"] == "needs_token"
    [reason] = listed["blocked_reasons"]
    refused = await client.post(
        "/admin/agent/servers", headers=ADMIN, json=_server(account, "request-1")
    )
    assert refused.status_code == 422
    assert refused.json()["detail"] == reason
    assert reason["code"] == "credential_address_changed"
    # A new name does not make it good.
    assert (await _change(client, account, name="Renamed"))["status"] == "needs_token"

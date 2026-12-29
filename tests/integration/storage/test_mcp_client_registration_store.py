"""Which OAuth client a connection's row says it signs in as, against a real database."""

from __future__ import annotations

from typing import TYPE_CHECKING, Any

import pytest
from tests.support.mcp_connections import OWNER as _OWNER, connect as _connect

if TYPE_CHECKING:
    from cloud_agent.storage.assembly import Storage

pytestmark = [pytest.mark.dbtest, pytest.mark.asyncio]


async def test_a_sign_in_stores_whose_client_it_used_and_only_that_clients_secret(
    mcp_store: Storage,
) -> None:
    """A sign-in replaces a client it registered itself, and never one the owner supplied."""
    connection = await _connect(mcp_store, _OWNER, auth_kind="oauth", access_token=None)

    async def signed_in(client_id: str, registration: str, secret: str | None) -> Any:
        assert await mcp_store.mcp.set_mcp_credential(
            connection_id=connection["id"],
            expected_authorization_epoch=connection["authorization_epoch"],
            access_token_ciphertext="access",
            client_secret_ciphertext=secret,
            registration=registration,
            auth_config_patch={"client_id": client_id},
        )
        return await mcp_store.mcp.get_mcp_connection(connection_id=connection["id"])

    first = await signed_in("automatic-1", "dcr", "secret-1")
    assert (first["registration"], first["client_secret_ciphertext"]) == ("dcr", "secret-1")
    # The same client again, by a flow that carries no secret, or a refresh, which names none.
    assert (await signed_in("automatic-1", "dcr", None))["client_secret_ciphertext"] == "secret-1"
    assert await mcp_store.mcp.set_mcp_credential(
        connection_id=connection["id"],
        expected_authorization_epoch=connection["authorization_epoch"],
        access_token_ciphertext="refreshed",
    )
    kept = await mcp_store.mcp.get_mcp_connection(connection_id=connection["id"])
    assert kept is not None
    assert kept["client_secret_ciphertext"] == "secret-1"
    assert (await signed_in("automatic-2", "dcr", None))["client_secret_ciphertext"] is None

    assert await mcp_store.mcp.set_mcp_client_registration(
        connection_id=connection["id"],
        user_id=_OWNER,
        issuer="https://issuer.example.com",
        client_id="the-owners",
        client_secret_ciphertext=None,
    )
    supplied = await mcp_store.mcp.get_mcp_connection(connection_id=connection["id"])
    assert supplied is not None
    assert supplied["registration"] == "preregistered"


async def test_a_client_and_its_secret_stay_with_their_issuer(mcp_store: Storage) -> None:
    """Two issuers may know the platform by one client id, and only one of them its secret."""
    connection = await _connect(mcp_store, _OWNER, auth_kind="oauth", access_token=None)

    async def supplied(issuer: str) -> bool:
        return await mcp_store.mcp.set_mcp_client_registration(
            connection_id=connection["id"],
            user_id=_OWNER,
            issuer=issuer,
            client_id="cloud-agent",
            client_secret_ciphertext="former-secret",
        )

    assert await supplied("https://issuer.example.com")
    assert not await supplied("https://new-issuer.example.com")
    assert await mcp_store.mcp.set_mcp_credential(
        connection_id=connection["id"],
        expected_authorization_epoch=connection["authorization_epoch"],
        access_token_ciphertext="access",
        issuer="https://new-issuer.example.com",
        auth_config_patch={"client_id": "cloud-agent"},
    )
    row = await mcp_store.mcp.get_mcp_connection(connection_id=connection["id"])
    assert row is not None
    assert row["issuer"] == "https://new-issuer.example.com"
    assert row["client_secret_ciphertext"] is None


async def test_a_completed_sign_in_is_told_from_a_refresh(mcp_store: Storage) -> None:
    """A session that was opened while the sign-in was pending must not get the new grant's token."""
    connection = await _connect(mcp_store, _OWNER, auth_kind="oauth", access_token=None)
    generations = []
    for clear_refresh in (True, False, True):
        assert await mcp_store.mcp.set_mcp_credential(
            connection_id=connection["id"],
            expected_authorization_epoch=connection["authorization_epoch"],
            access_token_ciphertext="access",
            clear_refresh=clear_refresh,
        )
        row = await mcp_store.mcp.get_mcp_connection(connection_id=connection["id"])
        assert row is not None
        generations.append(row["oauth_generation"] - connection["oauth_generation"])
    assert generations == [1, 1, 2]

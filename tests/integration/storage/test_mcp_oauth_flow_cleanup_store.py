"""An OAuth flow's copy of the client secret goes with the credential it was for."""

from __future__ import annotations

import base64
from datetime import UTC, datetime, timedelta
from typing import Any
from urllib.parse import parse_qs, urlsplit

import pytest
from tests.support.mcp_connections import OWNER, URL, connect

from cloud_agent.mcp import oauth, oauth_authorization
from cloud_agent.mcp.registry import oauth_cipher
from cloud_agent.outbound.addresses import EgressPolicy

pytestmark = [pytest.mark.dbtest, pytest.mark.asyncio]


async def _start(mcp_store: Any, connection: dict[str, Any], *, state_hash: str) -> None:
    assert await mcp_store.mcp.create_mcp_oauth_flow(
        state_hash=state_hash,
        user_id=OWNER,
        connection_id=connection["id"],
        config_revision=connection["config_revision"],
        authorization_epoch=connection["authorization_epoch"],
        expected_oauth_generation=connection["oauth_generation"],
        code_verifier_ciphertext="ciphertext-verifier",
        client_id="client-1",
        client_secret_ciphertext="ciphertext-client-secret",
        client_auth_method="client_secret_basic",
        registration="dcr",
        issuer="https://issuer.example.com",
        resource=URL,
        redirect_uri="https://app.example.com/callback",
        scopes=["read"],
        authorization_endpoint="https://issuer.example.com/authorize",
        token_endpoint="https://issuer.example.com/token",
        registration_endpoint=None,
        expires_at=datetime.now(UTC) + timedelta(minutes=10),
    )


@pytest.mark.parametrize("operation", ["disconnect", "move", "rename"])
async def test_a_finished_flow_goes_with_the_credential(mcp_store, mcp_pool, operation) -> None:
    """A disconnect and a new address delete it; a new name keeps it."""
    kept = await connect(mcp_store, OWNER, auth_kind="oauth", label="Another")
    row = await connect(mcp_store, OWNER, auth_kind="oauth")
    for connection in (kept, row):
        state_hash = f"finished-{connection['id']}"
        await _start(mcp_store, connection, state_hash=state_hash)
        assert await mcp_store.mcp.consume_mcp_oauth_flow(state_hash=state_hash, user_id=OWNER)

    if operation == "disconnect":
        assert await mcp_store.mcp.disconnect_mcp_connection(connection_id=row["id"], user_id=OWNER)
    else:
        assert await mcp_store.mcp.update_mcp_connection(
            connection_id=row["id"],
            user_id=OWNER,
            expected_config_revision=row["config_revision"],
            **({"label": "New name"} if operation == "rename" else {"url": f"{URL}/new"}),
        )

    async with mcp_pool.acquire() as conn:
        left = {
            item["connection_id"]
            for item in await conn.fetch("SELECT connection_id FROM agent_mcp_oauth_flows")
        }
    assert left == ({kept["id"], row["id"]} if operation == "rename" else {kept["id"]})


async def test_a_refused_flow_is_replaced_by_one_that_asks_for_less(mcp_store, monkeypatch) -> None:
    key = base64.b64encode(bytes(32)).decode()
    monkeypatch.setenv("AGENT_SOURCE_CONTROL_ENCRYPTION_KEY", key)
    created = await connect(mcp_store, OWNER, auth_kind="oauth")
    await _start(mcp_store, created, state_hash="refused")
    refused = await mcp_store.mcp.consume_mcp_oauth_flow(state_hash="refused", user_id=OWNER)
    row = await mcp_store.mcp.get_mcp_connection(connection_id=created["id"])
    metadata = oauth.AuthorizationServerMetadata(
        issuer=refused["issuer"],
        authorization_endpoint=refused["authorization_endpoint"],
        token_endpoint=refused["token_endpoint"],
        scopes_supported=("read",),
    )

    async def discover(*_: Any, **__: Any) -> tuple[None, oauth.AuthorizationServerMetadata]:
        return None, metadata

    monkeypatch.setattr(oauth_authorization, "_discover", discover)
    url = await oauth_authorization.ask_again_for_less(
        mcp_store.mcp,
        refused,
        row,
        identity=oauth.ClientIdentity(
            client_id="client-1", registration="dcr", client_secret="secret"
        ),
        error="invalid_scope",
        policy=EgressPolicy(),
    )
    query = parse_qs(urlsplit(url).query)
    assert "scope" not in query
    again = await mcp_store.mcp.consume_mcp_oauth_flow(
        state_hash=oauth.state_hash(query["state"][0]), user_id=OWNER
    )
    assert again["scopes"] == []
    assert again["redirect_uri"] == refused["redirect_uri"]
    assert again["oauth_generation"] == refused["oauth_generation"] + 1
    assert oauth_cipher().decrypt(again["client_secret_ciphertext"]) == "secret"

"""An OAuth flow's copy of the client secret goes with the credential it was for."""

from __future__ import annotations

from datetime import UTC, datetime, timedelta

import pytest
from tests.support.mcp_connections import OWNER, URL, connect

pytestmark = [pytest.mark.dbtest, pytest.mark.asyncio]


@pytest.mark.parametrize("operation", ["disconnect", "move", "rename"])
async def test_a_finished_flow_goes_with_the_credential(mcp_store, mcp_pool, operation) -> None:
    """A disconnect and a new address delete it; a new name keeps it."""
    kept = await connect(mcp_store, OWNER, auth_kind="oauth", label="Another")
    row = await connect(mcp_store, OWNER, auth_kind="oauth")
    for connection in (kept, row):
        state_hash = f"finished-{connection['id']}"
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

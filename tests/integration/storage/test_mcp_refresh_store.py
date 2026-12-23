"""What a refresh stores when its owner acts while the issuer answers, against a real database."""

from __future__ import annotations

from datetime import UTC, datetime, timedelta
from typing import TYPE_CHECKING, Any

import pytest
from tests.support.mcp_connections import OWNER as _OWNER, URL as _URL, connect as _connect

from cloud_agent.mcp import refresh
from cloud_agent.mcp.registry import mcp_cipher

if TYPE_CHECKING:
    from cloud_agent.storage.assembly import Storage

pytestmark = [pytest.mark.dbtest, pytest.mark.asyncio]

_KEY = "mcp-refresh-store-test-key"


async def _refresh_while(
    store: Storage, monkeypatch: pytest.MonkeyPatch, act: Any, *, refusal: Exception | None = None
) -> Any:
    """Refresh a connection whose owner acts after the issuer replaced its refresh token.

    With a ``refusal``, the issuer refused it instead.
    """
    monkeypatch.setenv("AGENT_SOURCE_CONTROL_ENCRYPTION_KEY", _KEY)
    cipher = mcp_cipher(_KEY)
    connection = await _connect(
        store,
        _OWNER,
        auth_kind="oauth",
        access_token=cipher.encrypt("old-access"),
        refresh_token=cipher.encrypt("old-refresh"),
        expires_at=datetime.now(UTC) + timedelta(seconds=30),
    )
    assert await store.mcp.set_mcp_credential(
        connection_id=connection["id"],
        expected_authorization_epoch=connection["authorization_epoch"],
        access_token_ciphertext=connection["access_token_ciphertext"],
        expires_at=connection["expires_at"],
        token_endpoint="https://issuer.example.com/token",
    )
    row = await store.mcp.get_mcp_connection(connection_id=connection["id"])
    assert row is not None

    async def post(request: Any, *, policy: Any) -> dict[str, Any]:
        assert request.data["refresh_token"] == "old-refresh"
        await act(row)
        if refusal is not None:
            raise refusal
        return {"access_token": "new-access", "refresh_token": "new-refresh", "expires_in": 3600}

    monkeypatch.setattr(refresh, "_post", post)
    try:
        await refresh.refresh_credential(store.mcp, row=row)
    finally:
        stored = await store.mcp.get_mcp_connection(connection_id=row["id"])
    return stored


@pytest.mark.parametrize("action", ["starts-a-sign-in", "turns-it-off", "saves-the-same-address"])
async def test_an_owner_who_keeps_the_credential_does_not_lose_it(
    mcp_store: Storage, monkeypatch: pytest.MonkeyPatch, action: str
) -> None:
    """The refresh token sent is spent, so the write is made again on the revisions they left."""

    async def act(row: Any) -> None:
        if action == "starts-a-sign-in":
            assert await mcp_store.mcp.create_mcp_oauth_flow(
                state_hash="state",
                user_id=_OWNER,
                connection_id=row["id"],
                config_revision=row["config_revision"],
                authorization_epoch=row["authorization_epoch"],
                expected_oauth_generation=row["oauth_generation"],
                code_verifier_ciphertext="verifier",
                client_id="client-1",
                client_secret_ciphertext=None,
                client_auth_method="none",
                registration="dcr",
                issuer=row["issuer"],
                resource=row["resource"],
                redirect_uri="https://agents.example.com/callback",
                scopes=[],
                authorization_endpoint="https://issuer.example.com/authorize",
                token_endpoint=row["token_endpoint"],
                registration_endpoint=None,
                expires_at=datetime.now(UTC) + timedelta(minutes=10),
            )
        elif action == "turns-it-off":
            assert await mcp_store.mcp.set_mcp_connection_enabled(
                connection_id=row["id"], user_id=_OWNER, enabled=False
            )
        else:
            assert await mcp_store.mcp.update_mcp_connection(
                connection_id=row["id"],
                user_id=_OWNER,
                expected_config_revision=row["config_revision"],
                url=_URL,
            )

    stored = await _refresh_while(mcp_store, monkeypatch, act)

    cipher = mcp_cipher(_KEY)
    assert cipher.decrypt(stored["access_token_ciphertext"]) == "new-access"
    assert cipher.decrypt(stored["refresh_token_ciphertext"]) == "new-refresh"
    assert stored["refresh_lease_expires_at"] is None
    assert stored["enabled"] is (action != "turns-it-off")


@pytest.mark.parametrize("action", ["disconnects", "changes-the-address", "finishes-a-sign-in"])
async def test_an_owner_who_replaces_the_credential_wins(
    mcp_store: Storage, monkeypatch: pytest.MonkeyPatch, action: str
) -> None:
    kept: dict[str, Any] = {}

    async def act(row: Any) -> None:
        if action == "disconnects":
            assert await mcp_store.mcp.disconnect_mcp_connection(
                connection_id=row["id"], user_id=_OWNER
            )
        elif action == "changes-the-address":
            assert await mcp_store.mcp.update_mcp_connection(
                connection_id=row["id"],
                user_id=_OWNER,
                expected_config_revision=row["config_revision"],
                url="https://other.example.com/mcp",
            )
        else:
            # This issuer gives no refresh token, so the one the refresh spent is still stored.
            assert await mcp_store.mcp.set_mcp_credential(
                connection_id=row["id"],
                expected_authorization_epoch=row["authorization_epoch"],
                access_token_ciphertext="callback-access",
            )
        current = await mcp_store.mcp.get_mcp_connection(connection_id=row["id"])
        kept.update(current or {})
        kept["id"] = row["id"]

    with pytest.raises(refresh.RefreshRefused, match="moved while"):
        await _refresh_while(mcp_store, monkeypatch, act)

    stored = await mcp_store.mcp.get_mcp_connection(connection_id=kept["id"]) or {}
    for column in ("access_token_ciphertext", "refresh_token_ciphertext", "credential_version"):
        assert stored.get(column) == kept.get(column), column


@pytest.mark.parametrize("signed_in_meanwhile", [False, True])
async def test_a_refused_grant_is_shown_unless_its_owner_replaced_it(
    mcp_store: Storage, monkeypatch: pytest.MonkeyPatch, signed_in_meanwhile: bool
) -> None:
    seen: dict[str, Any] = {}

    async def act(row: Any) -> None:
        seen.update(row)
        if signed_in_meanwhile:
            assert await mcp_store.mcp.set_mcp_credential(
                connection_id=row["id"],
                expected_authorization_epoch=row["authorization_epoch"],
                access_token_ciphertext="callback-access",
                reset_status=True,
            )

    refusal = refresh.GrantRefused("the token endpoint answered 400 (invalid_grant)")
    with pytest.raises(refresh.GrantRefused):
        await _refresh_while(mcp_store, monkeypatch, act, refusal=refusal)

    stored = await mcp_store.mcp.get_mcp_connection(connection_id=seen["id"]) or {}
    assert (stored["status"], stored["error_kind"], stored["error_detail"]) == (
        ("draft", "none", None)
        if signed_in_meanwhile
        else ("error", "needs_authorization", str(refusal))
    )
    assert stored["refresh_lease_expires_at"] is None

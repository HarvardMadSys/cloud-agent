"""The admin tokens routes: who may make one, who owns it, and what each answer carries.

The SQL is pinned against Postgres in
``tests/integration/storage/test_admin_token_store.py``. This file pins the
routes: the secret is in the answer that creates a token and in no other, a
token is its creator's, an owner must be an administrator, a live name is
taken once, the list says whether each token works now, a token made before
the session secret was rotated is listed as ended, and a token is neither
made nor revoked without its audit row.
"""

from __future__ import annotations

from datetime import UTC, datetime, timedelta
from types import SimpleNamespace
from typing import Any

import pytest
import pytest_asyncio
from fastapi import FastAPI
from httpx import ASGITransport, AsyncClient
from tests.support.owners import SESSION_SECRET, SESSIONS, FakeOwners, use_session_secret

from cloud_agent.accounts.config import LOCAL_SESSION_COOKIE
from cloud_agent.accounts.tokens import (
    ADMIN_TOKEN_PREFIX,
    admin_token_hash,
    admin_token_key_fingerprint,
)
from cloud_agent.api import admin_tokens
from cloud_agent.ports.admin_tokens import AdminTokenAuditFailed, AdminTokenNameTaken

pytestmark = pytest.mark.asyncio

NOW = datetime(2026, 12, 1, 12, 0, tzinfo=UTC)
SHARED = "shared-recovery-token-for-tests"
ADMIN = "acct_admin"


class FakeTokens:
    """Keeps tokens in memory as the repository does, and what it was handed."""

    def __init__(self) -> None:
        self.rows: list[dict[str, Any]] = []
        self.created: list[dict[str, Any]] = []
        #: The audit row cannot be written: the change rolls back with it.
        self.audit_fails = False

    async def create_token(self, **kwargs: Any) -> dict[str, Any]:
        self.created.append(kwargs)
        if self.audit_fails:
            raise AdminTokenAuditFailed("agent.admin_token.create")
        if any(
            row["name"].lower() == kwargs["name"].lower() and row["revoked_at"] is None
            for row in self.rows
        ):
            raise AdminTokenNameTaken(kwargs["name"])
        row = {
            "id": kwargs["token_id"],
            "name": kwargs["name"],
            "purpose": kwargs["purpose"],
            "scope": kwargs["scope"],
            "owner_account_id": kwargs["owner_account_id"],
            "owner_label": "Ada",
            "owner_deleted": False,
            "key_fingerprint": kwargs["key_fingerprint"],
            "created_at": NOW,
            "created_by": kwargs["actor_id"],
            "expires_at": NOW + timedelta(days=kwargs["expires_in_days"]),
            "revoked_at": None,
            "revoked_by": None,
            "last_used_at": None,
            "last_used_ip": None,
            "now": NOW,
        }
        self.rows.insert(0, row)
        return row

    async def list_tokens(self) -> list[dict[str, Any]]:
        return list(self.rows)

    async def revoke_token(
        self, *, token_id: str, actor_id: str, admin_ip: str
    ) -> dict[str, Any] | None:
        for row in self.rows:
            if row["id"] == token_id:
                if row["revoked_at"] is None:
                    if self.audit_fails:
                        raise AdminTokenAuditFailed("agent.admin_token.revoke")
                    row["revoked_at"] = NOW
                    row["revoked_by"] = actor_id
                return row
        return None

    async def record_shared_token_use(self, **kwargs: Any) -> str | None:
        return "covered"


@pytest.fixture(autouse=True)
def _env(monkeypatch):
    use_session_secret(monkeypatch)
    monkeypatch.setenv("ADMIN_TOKEN", SHARED)


@pytest_asyncio.fixture()
async def api():
    tokens = FakeTokens()
    owners = FakeOwners()
    owners.grant(ADMIN, "agent.use", "agent.admin")
    app = FastAPI()
    app.state.storage = SimpleNamespace(admin_tokens=tokens, local_accounts=SESSIONS)
    app.state.owners = owners
    app.include_router(admin_tokens.router)
    transport = ASGITransport(app=app, client=("203.0.113.9", 51234))
    async with AsyncClient(transport=transport, base_url="https://test") as client:
        yield SimpleNamespace(client=client, tokens=tokens, owners=owners, app=app)


def _as_admin(api) -> None:
    api.client.cookies.set(LOCAL_SESSION_COOKIE, SESSIONS.sign_in(ADMIN, admin=True))


_BODY = {"name": "deploy-bot", "purpose": "Holds the host fence during deploys.", "scope": "deploy"}


async def test_only_an_administrator_manages_tokens(api) -> None:
    listed = await api.client.get("/admin/agent/admin-tokens")
    created = await api.client.post("/admin/agent/admin-tokens", json=_BODY)

    assert listed.status_code in {401, 403}
    assert created.status_code in {401, 403}
    assert api.tokens.created == []


async def test_a_created_token_is_its_creators_and_its_secret_is_shown_once(api) -> None:
    _as_admin(api)

    response = await api.client.post("/admin/agent/admin-tokens", json=_BODY)

    assert response.status_code == 201
    body = response.json()
    secret = body["secret"]
    assert secret.startswith(ADMIN_TOKEN_PREFIX)
    stored = api.tokens.created[0]
    assert stored["token_hash"] == admin_token_hash(secret)
    assert secret not in repr(stored)
    assert stored["owner_account_id"] == ADMIN
    assert stored["key_fingerprint"] == admin_token_key_fingerprint()
    assert stored["actor_id"] == f"admin:{ADMIN}"
    assert stored["expires_in_days"] == 90
    assert stored["token_id"].startswith("atk_")
    assert body["token"]["state"] == "active"
    assert body["token"]["owner"] == {"account_id": ADMIN, "label": "Ada", "deleted": False}
    assert response.headers["cache-control"] == "no-store"

    listed = await api.client.get("/admin/agent/admin-tokens")
    assert secret not in listed.text
    assert listed.json()["default_expiry_days"] == 90
    assert listed.json()["max_expiry_days"] == 365


async def test_an_administrator_cannot_make_a_token_for_someone_else(api) -> None:
    _as_admin(api)

    response = await api.client.post(
        "/admin/agent/admin-tokens", json={**_BODY, "owner_account_id": "acct_other"}
    )

    assert response.status_code == 422
    assert response.json()["detail"]["error"]["type"] == "admin_token_owner"
    assert api.tokens.created == []


async def test_the_recovery_token_names_the_administrator_who_will_own_it(api) -> None:
    headers = {"Authorization": f"Bearer {SHARED}"}

    unnamed = await api.client.post("/admin/agent/admin-tokens", json=_BODY, headers=headers)
    not_admin = await api.client.post(
        "/admin/agent/admin-tokens",
        json={**_BODY, "owner_account_id": "acct_user"},
        headers=headers,
    )
    named = await api.client.post(
        "/admin/agent/admin-tokens", json={**_BODY, "owner_account_id": ADMIN}, headers=headers
    )

    assert unnamed.status_code == 422
    assert not_admin.status_code == 409
    assert not_admin.json()["detail"]["error"]["type"] == "admin_token_owner_not_admin"
    assert named.status_code == 201
    assert api.tokens.created[-1]["owner_account_id"] == ADMIN
    assert api.tokens.created[-1]["actor_id"] == "admin-token"


async def test_a_live_name_is_taken_once(api) -> None:
    _as_admin(api)
    await api.client.post("/admin/agent/admin-tokens", json=_BODY)

    again = await api.client.post("/admin/agent/admin-tokens", json={**_BODY, "name": "Deploy-Bot"})

    assert again.status_code == 409
    assert again.json()["detail"]["error"]["type"] == "admin_token_name_taken"


@pytest.mark.parametrize(
    "change",
    [
        {"name": "has space"},
        {"name": ""},
        {"purpose": "   "},
        {"scope": "everything"},
        {"expires_in_days": 0},
        {"expires_in_days": 366},
        {"unknown": True},
    ],
)
async def test_a_token_that_breaks_a_rule_is_refused(api, change: dict[str, Any]) -> None:
    _as_admin(api)

    response = await api.client.post("/admin/agent/admin-tokens", json={**_BODY, **change})

    assert response.status_code == 422
    assert api.tokens.created == []


async def test_the_list_says_whether_each_token_works_now(api) -> None:
    _as_admin(api)
    for name in ("live", "old", "gone", "orphan"):
        await api.client.post("/admin/agent/admin-tokens", json={**_BODY, "name": name})
    rows = {row["name"]: row for row in api.tokens.rows}
    rows["old"]["expires_at"] = NOW
    rows["gone"]["revoked_at"] = NOW
    rows["orphan"]["owner_account_id"] = "acct_former_admin"

    listed = await api.client.get("/admin/agent/admin-tokens")

    states = {token["name"]: token["state"] for token in listed.json()["tokens"]}
    assert states == {
        "live": "active",
        "old": "expired",
        "gone": "revoked",
        "orphan": "owner_not_admin",
    }


async def test_a_state_that_cannot_be_read_is_left_unknown(api) -> None:
    _as_admin(api)
    await api.client.post("/admin/agent/admin-tokens", json=_BODY)
    api.app.state.owners = SimpleNamespace(agent_access=_outage, user_email=None)
    headers = {"Authorization": f"Bearer {SHARED}"}

    listed = await api.client.get("/admin/agent/admin-tokens", headers=headers)

    assert listed.status_code == 200
    assert [token["state"] for token in listed.json()["tokens"]] == [None]


async def _outage(user_id: str) -> Any:
    from cloud_agent.accounts.directory import OwnerDirectoryError

    raise OwnerDirectoryError("account store unavailable")


async def test_revoking_a_token_keeps_it_listed_and_marked(api) -> None:
    _as_admin(api)
    created = (await api.client.post("/admin/agent/admin-tokens", json=_BODY)).json()
    token_id = created["token"]["id"]

    revoked = await api.client.post(f"/admin/agent/admin-tokens/{token_id}/revoke")
    again = await api.client.post(f"/admin/agent/admin-tokens/{token_id}/revoke")
    missing = await api.client.post("/admin/agent/admin-tokens/atk_none/revoke")

    assert revoked.status_code == 200
    assert revoked.json()["state"] == "revoked"
    assert revoked.json()["revoked_by"] == f"admin:{ADMIN}"
    assert again.json()["revoked_at"] == revoked.json()["revoked_at"]
    assert missing.status_code == 404
    listed = (await api.client.get("/admin/agent/admin-tokens")).json()["tokens"]
    assert [(token["id"], token["state"]) for token in listed] == [(token_id, "revoked")]


async def test_a_token_made_before_the_session_secret_was_rotated_is_listed_as_ended(
    api, monkeypatch
) -> None:
    """Its hash was made under the old key, so no request can present it any more."""
    headers = {"Authorization": f"Bearer {SHARED}"}
    body = {**_BODY, "owner_account_id": ADMIN}
    await api.client.post(
        "/admin/agent/admin-tokens", json={**body, "name": "before"}, headers=headers
    )
    monkeypatch.setenv("AGENT_LOCAL_SESSION_SECRET", SESSION_SECRET[::-1])
    after = await api.client.post(
        "/admin/agent/admin-tokens", json={**body, "name": "after"}, headers=headers
    )

    listed = await api.client.get("/admin/agent/admin-tokens", headers=headers)

    assert after.json()["token"]["state"] == "active"
    states = {token["name"]: token["state"] for token in listed.json()["tokens"]}
    assert states == {"before": "key_rotated", "after": "active"}
    assert "key_fingerprint" not in listed.text
    before = next(token for token in listed.json()["tokens"] if token["name"] == "before")
    revoked = await api.client.post(
        f"/admin/agent/admin-tokens/{before['id']}/revoke", headers=headers
    )
    assert revoked.json()["state"] == "revoked"


async def test_a_token_is_not_made_when_its_audit_row_cannot_be_written(api) -> None:
    _as_admin(api)
    api.tokens.audit_fails = True

    response = await api.client.post("/admin/agent/admin-tokens", json=_BODY)

    assert response.status_code == 500
    error = response.json()["detail"]["error"]
    assert error["type"] == "admin_token_audit_failed"
    assert error["message"].startswith("The token was not created")
    assert "secret" not in response.json()
    assert api.tokens.rows == []


async def test_a_token_is_not_revoked_when_its_audit_row_cannot_be_written(api) -> None:
    _as_admin(api)
    created = (await api.client.post("/admin/agent/admin-tokens", json=_BODY)).json()
    api.tokens.audit_fails = True

    response = await api.client.post(f"/admin/agent/admin-tokens/{created['token']['id']}/revoke")

    assert response.status_code == 500
    error = response.json()["detail"]["error"]
    assert error["type"] == "admin_token_audit_failed"
    assert error["message"].startswith("The token was not revoked")
    listed = (await api.client.get("/admin/agent/admin-tokens")).json()["tokens"]
    assert [token["state"] for token in listed] == ["active"]

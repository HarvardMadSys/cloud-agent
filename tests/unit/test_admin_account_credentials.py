"""Admin → Users → an account's page: what the account has connected, never the credential.

The list an administrator reads names each model key, kept vendor sign-in,
GitHub and GitLab connection, MCP connection and SSH server by what tells it
apart without being it, with when it was added and, where a turn records it,
last used. The route answers administrators only.
"""

from __future__ import annotations

import base64
from datetime import UTC, datetime, timedelta
from typing import Any

import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient
from tests.support.services import use_services

from cloud_agent.api import admin_accounts
from cloud_agent.api.deps import verify_admin_access
from cloud_agent.application.accounts import account_credentials
from cloud_agent.application.accounts.account_credentials import connected_credentials
from cloud_agent_shared.ssh_access import host_key_fingerprint
from cloud_agent_shared.subscriptions import subscription_source_id

_ADDED = datetime(2026, 12, 1, 9, 0, tzinfo=UTC)
_USED = datetime(2026, 12, 20, 9, 0, tzinfo=UTC)
_KEY_BLOB = base64.b64encode(b"\x00\x00\x00\x0bssh-ed25519" + b"\x01" * 36).decode()


def _rows(**kinds: list[dict[str, Any]]) -> dict[str, list[dict[str, Any]]]:
    empty: dict[str, list[dict[str, Any]]] = {
        "model_connections": [],
        "kept_sign_ins": [],
        "github": [],
        "gitlab": [],
        "mcp": [],
        "ssh_servers": [],
        "last_turns": [],
    }
    return {**empty, **kinds}


class _Store:
    def __init__(self, rows: dict[str, list[dict[str, Any]]]) -> None:
        self.rows = rows
        self.asked: list[str] = []
        self.admin_credentials = self

    async def account_credentials(self, account_id: str) -> dict[str, list[dict[str, Any]]]:
        self.asked.append(account_id)
        return self.rows


def _mcp(**row: Any) -> dict[str, Any]:
    return {
        "id": 7,
        "label": "Linear",
        "url": "https://mcp.example/linear",
        "auth_kind": "none",
        "account_label": None,
        "hint": None,
        "enabled": True,
        "status": "active",
        "created_at": _ADDED,
        **row,
    }


@pytest.fixture(autouse=True)
def _keeps_codex(monkeypatch):
    """The deployment keeps Codex sign-ins, and no other agent's."""
    monkeypatch.setattr(account_credentials, "keeps_sign_in", lambda runtime: runtime == "codex")


async def test_each_kind_says_what_it_is_where_it_goes_and_when_it_was_used():
    store = _Store(
        _rows(
            model_connections=[
                {
                    "id": "mconn_1",
                    "name": "Lab key",
                    "base_url": "https://provider.example/v1",
                    "enabled": False,
                    "created_at": _ADDED,
                }
            ],
            kept_sign_ins=[
                {"runtime": "codex", "updated_at": _ADDED},
                {"runtime": "grok", "updated_at": _ADDED},
            ],
            github=[{"github_user_id": 42, "login": "octo", "connected_at": _ADDED}],
            gitlab=[
                {
                    "id": 3,
                    "username": "octo-gl",
                    "web_url": "https://gitlab.example/octo-gl",
                    "created_at": _ADDED,
                }
            ],
            ssh_servers=[
                {
                    "id": "5d1f0000-0000-4000-8000-000000000001",
                    "name": "build-box",
                    "address": "203.0.113.5",
                    "port": 2222,
                    "username": "deploy",
                    "public_key": f"ssh-ed25519 {_KEY_BLOB} cloud-agent:build-box-5d1f0000",
                    "status": "ready",
                    "created_at": _ADDED,
                }
            ],
            last_turns=[
                {"source": "mconn_1", "at": _USED},
                {"source": subscription_source_id("codex"), "at": _USED + timedelta(hours=1)},
                {"source": "oconn_provided", "at": _USED},
            ],
        )
    )
    listed = await connected_credentials(store, account_id="01OWNER")
    assert store.asked == ["01OWNER"]
    assert [(item["kind"], item["name"], item["provider"]) for item in listed] == [
        ("model_key", "Lab key", "https://provider.example/v1"),
        ("kept_sign_in", "Codex", "ChatGPT"),
        ("kept_sign_in", "Grok Build", "Grok"),
        ("github", "octo", None),
        ("gitlab", "octo-gl", "https://gitlab.example/octo-gl"),
        ("ssh_server", "build-box", "deploy@203.0.113.5:2222"),
    ]
    key, codex, grok, github, _gitlab, ssh = listed
    # A model key is used by the turns that name it, a kept sign-in by the
    # turns on its agent's subscription; nothing records a GitHub use.
    assert (key["last_used_at"], codex["last_used_at"]) == (_USED, _USED + timedelta(hours=1))
    assert (grok["last_used_at"], github["last_used_at"]) == (None, None)
    # Turned off by its owner, or kept for an agent the deployment no longer keeps.
    assert (key["enabled"], codex["enabled"], grok["enabled"]) == (False, True, False)
    assert ssh["identifier"] == host_key_fingerprint(_KEY_BLOB)
    assert ssh["identifier"].startswith("SHA256:")
    assert (github["id"], ssh["added_at"]) == ("42", _ADDED)


async def test_an_mcp_connection_is_told_apart_by_its_hint_or_its_signed_in_account():
    store = _Store(
        _rows(
            mcp=[
                _mcp(auth_kind="static", hint="skyz"),
                _mcp(id=8, auth_kind="oauth", account_label="octo@example.test"),
                _mcp(id=9, auth_kind="none", url=None, status="disabled"),
                _mcp(id=10, auth_kind="static", hint=""),
            ]
        )
    )
    listed = await connected_credentials(store, account_id="01OWNER")
    assert [(item["id"], item["identifier"], item["enabled"]) for item in listed] == [
        ("7", "sk****yz", True),
        ("8", "octo@example.test", True),
        ("9", None, False),
        # A key too short to hint at is stored with no hint.
        ("10", None, True),
    ]


async def test_an_ssh_key_that_cannot_be_read_has_no_fingerprint():
    server = {
        "id": "5d1f0000-0000-4000-8000-000000000002",
        "name": "odd-box",
        "address": "203.0.113.6",
        "port": 22,
        "username": "root",
        "status": "pending",
        "created_at": _ADDED,
    }
    store = _Store(
        _rows(
            ssh_servers=[
                {**server, "public_key": "ssh-ed25519"},
                {**server, "public_key": "ssh-ed25519 not*base64"},
            ]
        )
    )
    listed = await connected_credentials(store, account_id="01OWNER")
    assert [item["identifier"] for item in listed] == [None, None]


class _Accounts:
    async def get_account(self, account_id: str) -> Any:
        return object() if account_id == "01OWNER" else None


def _client(store: _Store, *, admin: bool = True) -> TestClient:
    app = FastAPI()
    app.include_router(admin_accounts.router)
    use_services(app, storage=store)
    store.local_accounts = _Accounts()  # type: ignore[attr-defined]
    if admin:
        app.dependency_overrides[verify_admin_access] = lambda: "admin-token"
    return TestClient(app)


def test_the_route_answers_the_list_and_404_for_an_id_no_account_has():
    store = _Store(_rows(mcp=[_mcp(auth_kind="static", hint="skyz")]))
    client = _client(store)
    answer = client.get("/v1/admin/accounts/01OWNER/credentials")
    assert answer.status_code == 200, answer.text
    assert answer.headers["cache-control"] == "no-store"
    assert answer.json() == {
        "credentials": [
            {
                "kind": "mcp",
                "id": "7",
                "name": "Linear",
                "provider": "https://mcp.example/linear",
                "identifier": "sk****yz",
                "enabled": True,
                "added_at": "2026-12-01T09:00:00Z",
                "last_used_at": None,
            }
        ]
    }
    missing = client.get("/v1/admin/accounts/01NOBODY/credentials")
    assert missing.status_code == 404
    assert store.asked == ["01OWNER"]


def test_the_route_answers_administrators_only():
    client = _client(_Store(_rows()), admin=False)
    assert client.get("/v1/admin/accounts/01OWNER/credentials").status_code in {401, 403}

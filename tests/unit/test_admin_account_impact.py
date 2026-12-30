"""Admin → Users: the counts an action's confirmation shows, read before it is taken.

``GET /v1/admin/accounts/{id}/impact`` answers what withdrawing access,
suspending, closing or erasing the account would reach, and
``GET /v1/admin/accounts/provider-links`` how many accounts a change of the
sign-in provider's issuer would unlink, and whether the administrator asking
is one. ``GET /v1/admin/accounts/github-tokens`` answers how many users have a
GitHub token saved, and nothing about them. All answer administrators only and
change nothing.
"""

from __future__ import annotations

from typing import Any

from fastapi import FastAPI
from fastapi.testclient import TestClient
from tests.support.services import use_services

from cloud_agent.api import admin_accounts
from cloud_agent.api.deps import verify_admin_access

_COUNTS: dict[str, Any] = {
    "running_turns": 2,
    "queued_turns": 1,
    "waiting_messages": 0,
    "active_goals": 1,
    "live_sandboxes": 1,
    "resident_chats": 1,
    "environment_runs": 0,
    "environment_actions": 0,
    "sessions": 3,
    "teams_alone": 1,
    "teams_shared": 2,
    "sandboxes": 2,
    "unsettled_environment_runs": 0,
    "retained_archives": 4,
    "retained_snapshots": 3,
    "hosts_to_clear": ["gpu-4"],
    "left_on_removed_hosts": [
        {
            "host": "gpu-3",
            "sandboxes": [{"id": "asbx_1", "container_name": "chat-1", "generation": 1}],
            "environment_runs": [],
        }
    ],
    "team_environments": 1,
    "termination_open": False,
}


class _Impact:
    def __init__(self) -> None:
        self.asked: list[tuple[str, ...]] = []

    async def account_impact(self, account_id: str) -> dict[str, Any]:
        self.asked.append(("impact", account_id))
        return dict(_COUNTS)

    async def provider_links(self, issuer: str, actor_account_id: str | None) -> dict[str, Any]:
        self.asked.append(("links", issuer, actor_account_id or ""))
        return {
            "accounts": 12,
            "administrators": 3,
            "provider_only": 4,
            "includes_you": actor_account_id == "01ADMIN",
        }

    async def github_tokens(self) -> int:
        self.asked.append(("github",))
        return 12


class _Accounts:
    async def get_account(self, account_id: str) -> Any:
        return object() if account_id == "01OWNER" else None


class _Store:
    def __init__(self) -> None:
        self.admin_account_impact = _Impact()
        self.local_accounts = _Accounts()


def _client(store: _Store, admin: str | None = "admin-token") -> TestClient:
    app = FastAPI()
    app.include_router(admin_accounts.router)
    use_services(app, storage=store)
    if admin is not None:
        app.dependency_overrides[verify_admin_access] = lambda: admin
    return TestClient(app)


def test_the_impact_of_an_action_is_read_and_404_for_an_id_no_account_has():
    store = _Store()
    client = _client(store)
    answer = client.get("/v1/admin/accounts/01OWNER/impact")
    assert answer.status_code == 200, answer.text
    assert answer.headers["cache-control"] == "no-store"
    assert answer.json() == _COUNTS
    assert client.get("/v1/admin/accounts/01NOBODY/impact").status_code == 404
    assert store.admin_account_impact.asked == [("impact", "01OWNER")]


def test_the_accounts_an_issuer_change_unlinks_name_the_administrator_asking():
    store = _Store()
    answer = _client(store, "admin:01ADMIN").get(
        "/v1/admin/accounts/provider-links", params={"issuer": " https://id.example "}
    )
    assert answer.status_code == 200, answer.text
    assert answer.json() == {
        "issuer": "https://id.example",
        "accounts": 12,
        "administrators": 3,
        "provider_only": 4,
        "includes_you": True,
    }
    # The deployment's token is no account, so it is never one of them.
    token = _client(store).get(
        "/v1/admin/accounts/provider-links", params={"issuer": "https://id.example"}
    )
    assert token.json()["includes_you"] is False
    assert store.admin_account_impact.asked == [
        ("links", "https://id.example", "01ADMIN"),
        ("links", "https://id.example", ""),
    ]
    # The static path is not read as an account id.
    assert _client(store).get("/v1/admin/accounts/provider-links").status_code == 422


def test_the_saved_github_tokens_are_a_number_and_nothing_more():
    store = _Store()
    answer = _client(store).get("/v1/admin/accounts/github-tokens")
    assert answer.status_code == 200, answer.text
    assert answer.json() == {"users": 12}
    assert answer.headers["cache-control"] == "no-store"
    # The static path is not read as an account id.
    assert store.admin_account_impact.asked == [("github",)]


def test_the_reads_answer_administrators_only():
    client = _client(_Store(), admin=None)
    assert client.get("/v1/admin/accounts/01OWNER/impact").status_code in {401, 403}
    assert client.get(
        "/v1/admin/accounts/provider-links", params={"issuer": "https://id.example"}
    ).status_code in {401, 403}
    assert client.get("/v1/admin/accounts/github-tokens").status_code in {401, 403}

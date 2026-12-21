"""The admin Overview's security checklist route: each check passing and failing.

The shared token's count is pinned against Postgres in
``tests/integration/storage/test_admin_overview_store.py``. This file pins the
route: the admin gate, which setting or fact turns each check, the seven-day
window it asks the trail about, and that no secret it reads reaches the answer.
"""

from __future__ import annotations

from datetime import UTC, datetime, timedelta
from types import SimpleNamespace
from typing import Any

import pytest
from fastapi import FastAPI
from httpx import ASGITransport, AsyncClient

from cloud_agent import settings
from cloud_agent.api import admin_security_checks
from cloud_agent.api.deps import verify_admin_access
from cloud_agent.storage.repositories.admin.overview import SHARED_TOKEN_ACTOR

TOKEN = "test-security-checks-admin-token-0123456789"
ADMIN = {"Authorization": f"Bearer {TOKEN}"}
LATEST = datetime(2026, 12, 20, 9, 15, tzinfo=UTC)

#: Every environment variable a check reads, cleared before each test.
_READ = (
    "AGENT_LOCAL_SIGNUP_ENABLED",
    "AGENT_LOCAL_SIGNUP_APPROVAL",
    "AGENT_TURNSTILE_SECRET_KEY",
    "AGENT_ALERT_WEBHOOK_URL",
    "AGENT_WEB_STATUS_URL",
)


class FakeOverview:
    """Canned shared-token entries, remembering the window it was asked about."""

    def __init__(self) -> None:
        self.actions = 0
        self.latest: datetime | None = None
        self.since: list[datetime] = []

    async def shared_token_actions(self, *, since: datetime) -> tuple[int, datetime | None]:
        self.since.append(since)
        return self.actions, self.latest


class FakeAccounts:
    """A signup domain list of a chosen length."""

    def __init__(self) -> None:
        self.domains: list[str] = []

    async def list_signup_domains(self) -> list[Any]:
        return [SimpleNamespace(domain=domain, is_wildcard=False) for domain in self.domains]


@pytest.fixture
async def checks_api(monkeypatch):
    # The checks read the settings from the environment, as before the first snapshot.
    settings.reset_settings()
    for name in _READ:
        monkeypatch.delenv(name, raising=False)
    monkeypatch.setenv("ADMIN_TOKEN", TOKEN)
    monkeypatch.setattr(admin_security_checks, "offered_provider", lambda: None)
    overview = FakeOverview()
    accounts = FakeAccounts()
    app = FastAPI()
    app.state.storage = SimpleNamespace(admin_overview=overview, local_accounts=accounts)
    app.include_router(admin_security_checks.router)
    async with AsyncClient(transport=ASGITransport(app=app), base_url="http://test") as client:
        yield client, overview, accounts, app
    settings.reset_settings()


async def _checks(client: AsyncClient) -> dict[str, dict[str, Any]]:
    response = await client.get("/admin/agent/overview/security-checks", headers=ADMIN)
    assert response.status_code == 200, response.text
    return {check["id"]: check for check in response.json()["checks"]}


@pytest.mark.asyncio
async def test_only_an_admin_reads_the_checklist(checks_api) -> None:
    client, overview, _, _ = checks_api
    response = await client.get("/admin/agent/overview/security-checks")
    assert response.status_code in {401, 403}
    assert overview.since == []


@pytest.mark.asyncio
async def test_the_checks_come_in_one_order_and_are_never_cached(checks_api) -> None:
    client, _, _, _ = checks_api
    response = await client.get("/admin/agent/overview/security-checks", headers=ADMIN)
    assert response.headers["cache-control"] == "no-store"
    assert [check["id"] for check in response.json()["checks"]] == [
        "signup",
        "captcha",
        "alert_webhook",
        "status_page",
        "admin_token_use",
        "weak_credentials",
    ]


@pytest.mark.asyncio
async def test_a_deployment_with_everything_set_passes_every_check(checks_api, monkeypatch) -> None:
    client, _, _, _ = checks_api
    monkeypatch.setenv("AGENT_LOCAL_SIGNUP_ENABLED", "false")
    monkeypatch.setenv("AGENT_ALERT_WEBHOOK_URL", "https://alerts.example.com/hook")
    monkeypatch.setenv("AGENT_WEB_STATUS_URL", "https://status.example.com")

    checks = await _checks(client)

    assert {check["status"] for check in checks.values()} == {"passed"}
    assert checks["signup"]["signup_open"] is False
    # Not needed while nobody can sign up.
    assert checks["captcha"] == {
        "id": "captcha",
        "status": "passed",
        "signup_open": False,
        "configured": False,
    }
    assert checks["admin_token_use"]["token_set"] is True
    assert checks["admin_token_use"]["actions"] == 0
    assert checks["weak_credentials"]["credentials"] == []


@pytest.mark.asyncio
async def test_open_sign_up_is_a_warning_while_new_accounts_wait(checks_api) -> None:
    client, _, _, _ = checks_api
    checks = await _checks(client)
    assert checks["signup"] == {
        "id": "signup",
        "status": "warning",
        "signup_open": True,
        "approval": "manual",
        "signup_domains": 0,
        "provider_approves": False,
    }


@pytest.mark.asyncio
async def test_listed_domains_approved_at_once_are_a_warning(checks_api, monkeypatch) -> None:
    client, _, accounts, _ = checks_api
    monkeypatch.setenv("AGENT_LOCAL_SIGNUP_APPROVAL", "domains")
    accounts.domains = ["example.edu", "example.org"]
    checks = await _checks(client)
    assert checks["signup"]["status"] == "warning"
    assert (checks["signup"]["approval"], checks["signup"]["signup_domains"]) == ("domains", 2)


@pytest.mark.asyncio
async def test_open_sign_up_that_approves_everyone_fails(checks_api, monkeypatch) -> None:
    client, _, _, _ = checks_api
    # The domains policy with an empty list approves every verified account.
    monkeypatch.setenv("AGENT_LOCAL_SIGNUP_APPROVAL", "domains")
    checks = await _checks(client)
    assert checks["signup"]["status"] == "failed"
    assert (checks["signup"]["approval"], checks["signup"]["signup_domains"]) == ("domains", 0)


@pytest.mark.asyncio
async def test_a_sign_in_provider_that_approves_its_accounts_fails_open_sign_up(
    checks_api, monkeypatch
) -> None:
    client, _, _, _ = checks_api
    monkeypatch.setattr(admin_security_checks, "offered_provider", lambda: object())
    monkeypatch.setattr(admin_security_checks, "approves_new_accounts", lambda: True)

    checks = await _checks(client)
    assert checks["signup"]["status"] == "failed"
    assert checks["signup"]["provider_approves"] is True

    # With sign-up off, the provider creates no account at all.
    monkeypatch.setenv("AGENT_LOCAL_SIGNUP_ENABLED", "false")
    assert (await _checks(client))["signup"]["status"] == "passed"


@pytest.mark.asyncio
async def test_open_sign_up_without_a_captcha_fails(checks_api, monkeypatch) -> None:
    client, _, _, _ = checks_api
    assert (await _checks(client))["captcha"] == {
        "id": "captcha",
        "status": "failed",
        "signup_open": True,
        "configured": False,
    }

    monkeypatch.setenv("AGENT_TURNSTILE_SECRET_KEY", "synthetic-turnstile-secret")
    assert (await _checks(client))["captcha"]["status"] == "passed"


@pytest.mark.asyncio
async def test_a_missing_alert_webhook_or_status_page_is_a_warning(checks_api, monkeypatch) -> None:
    client, _, _, _ = checks_api
    checks = await _checks(client)
    assert checks["alert_webhook"] == {
        "id": "alert_webhook",
        "status": "warning",
        "setting": "alert_webhook_url",
        "configured": False,
    }
    assert checks["status_page"] == {
        "id": "status_page",
        "status": "warning",
        "setting": "site.status_url",
        "configured": False,
    }

    monkeypatch.setenv("AGENT_ALERT_WEBHOOK_URL", "https://alerts.example.com/hook")
    checks = await _checks(client)
    assert (checks["alert_webhook"]["status"], checks["status_page"]["status"]) == (
        "passed",
        "warning",
    )


@pytest.mark.asyncio
async def test_the_shared_token_used_in_the_last_seven_days_is_a_warning(checks_api) -> None:
    client, overview, _, _ = checks_api
    overview.actions, overview.latest = 4, LATEST

    response = await client.get("/admin/agent/overview/security-checks", headers=ADMIN)

    check = {check["id"]: check for check in response.json()["checks"]}["admin_token_use"]
    assert check["status"] == "warning"
    assert (check["actions"], check["latest_at"]) == (4, "2026-12-20T09:15:00Z")
    (since,) = overview.since
    generated = datetime.fromisoformat(response.json()["generated_at"])
    assert generated - since == timedelta(days=7)
    assert check["since"] == since.isoformat().replace("+00:00", "Z")


@pytest.mark.asyncio
async def test_a_token_used_before_it_was_removed_still_counts(checks_api, monkeypatch) -> None:
    """The entries stay unattributed after the token is gone from the environment."""
    _, overview, _, _ = checks_api
    overview.actions = 1
    monkeypatch.delenv("ADMIN_TOKEN")
    # An administrator's session, since no token is left to present.
    app = FastAPI()
    app.state.storage = SimpleNamespace(admin_overview=overview, local_accounts=FakeAccounts())
    app.include_router(admin_security_checks.router)
    app.dependency_overrides[verify_admin_access] = lambda: "admin:u-1"
    async with AsyncClient(transport=ASGITransport(app=app), base_url="http://test") as other:
        check = {
            check["id"]: check
            for check in (await other.get("/admin/agent/overview/security-checks")).json()["checks"]
        }["admin_token_use"]
    assert (check["status"], check["token_set"], check["actions"]) == ("warning", False, 1)


@pytest.mark.asyncio
async def test_a_short_admin_token_fails_by_name_only(checks_api, monkeypatch) -> None:
    client, _, _, _ = checks_api
    short = "short-admin-token"
    monkeypatch.setenv("ADMIN_TOKEN", short)

    response = await client.get(
        "/admin/agent/overview/security-checks", headers={"Authorization": f"Bearer {short}"}
    )

    check = {check["id"]: check for check in response.json()["checks"]}["weak_credentials"]
    assert check == {
        "id": "weak_credentials",
        "status": "failed",
        "credentials": ["ADMIN_TOKEN"],
        "minimum_bytes": settings.MINIMUM_CREDENTIAL_BYTES,
    }
    assert short not in response.text


@pytest.mark.asyncio
async def test_no_secret_the_checks_read_is_in_the_answer(checks_api, monkeypatch) -> None:
    client, overview, _, _ = checks_api
    secrets = {
        "AGENT_TURNSTILE_SECRET_KEY": "synthetic-turnstile-secret-value",
        "AGENT_ALERT_WEBHOOK_URL": "https://alerts.example.com/hook-path-secret-value",
        "AGENT_WEB_STATUS_URL": "https://status.example.com/status-path-value",
    }
    for name, value in secrets.items():
        monkeypatch.setenv(name, value)
    overview.actions, overview.latest = 2, LATEST

    response = await client.get("/admin/agent/overview/security-checks", headers=ADMIN)

    assert response.status_code == 200
    for value in (TOKEN, *secrets.values()):
        assert value not in response.text
    # Not even a part of one: the hosts of the two addresses stay out too.
    assert "example.com" not in response.text


@pytest.mark.asyncio
async def test_without_a_database_the_route_says_so(checks_api) -> None:
    client, _, _, app = checks_api
    app.state.storage = None
    response = await client.get("/admin/agent/overview/security-checks", headers=ADMIN)
    assert response.status_code == 503


@pytest.mark.asyncio
async def test_the_counted_actor_is_the_one_the_shared_token_acts_as(monkeypatch) -> None:
    """The store counts the actor id the admin gate gives the shared token."""
    monkeypatch.setenv("ADMIN_TOKEN", TOKEN)
    actor = await verify_admin_access(
        SimpleNamespace(), authorization=f"Bearer {TOKEN}", owners=None, storage=None
    )
    assert actor == SHARED_TOKEN_ACTOR

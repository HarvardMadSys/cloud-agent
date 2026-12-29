"""The session routes that remain: who a browser is, and signing it out."""

from __future__ import annotations

from types import SimpleNamespace

import asyncpg
import pytest
import pytest_asyncio
from fastapi import FastAPI
from httpx import ASGITransport, AsyncClient
from tests.support.owners import FakeOwners, SessionAccounts, use_session_secret
from tests.support.services import use_services

from cloud_agent.accounts.config import (
    LOCAL_SESSION_COOKIE,
    LOCAL_SESSION_COOKIE_INSECURE,
)
from cloud_agent.api import session as session_router
from cloud_agent.api._database_unavailable import RETRY_AFTER_SECONDS
from cloud_agent.api.deps import get_owner_directory, get_storage
from cloud_agent.schemas.session import SessionUserResponse

pytestmark = pytest.mark.asyncio

_USER = "01J0000000000000000000USER"


@pytest.fixture(autouse=True)
def _env(monkeypatch):
    use_session_secret(monkeypatch)
    monkeypatch.delenv("AGENT_SESSION_COOKIE_SECURE", raising=False)


@pytest.fixture
def accounts() -> SessionAccounts:
    return SessionAccounts()


@pytest.fixture
def owners() -> FakeOwners:
    return FakeOwners()


@pytest_asyncio.fixture()
async def client(accounts: SessionAccounts, owners: FakeOwners):
    app = FastAPI()
    app.include_router(session_router.router)
    use_services(app, storage=SimpleNamespace(local_accounts=accounts))
    app.dependency_overrides[get_storage] = lambda: app.state.services.storage
    app.dependency_overrides[get_owner_directory] = lambda: owners
    transport = ASGITransport(app=app)
    async with AsyncClient(transport=transport, base_url="https://test") as async_client:
        yield async_client


async def test_me_reads_access_afresh_so_a_withdrawal_shows_at_once(
    client: AsyncClient, accounts: SessionAccounts, owners: FakeOwners
):
    client.cookies.set(LOCAL_SESSION_COOKIE, accounts.sign_in(_USER))
    assert (await client.get("/v1/session/me")).json()["agent_access"]["allowed"] is True
    owners.grant(_USER)
    denied = await client.get("/v1/session/me")
    assert denied.status_code == 200, "a withdrawn account stays identifiable"
    assert denied.json()["agent_access"]["allowed"] is False
    assert "auth_mode" not in denied.json()


async def test_me_answers_what_its_schema_declares(client: AsyncClient, accounts: SessionAccounts):
    """It leaves out a field with no value, so the schema may require none of those."""
    client.cookies.set(LOCAL_SESSION_COOKIE, accounts.sign_in(_USER))
    response = await client.get("/v1/session/me")
    body = response.json()

    assert "phone" not in body["identity"]
    assert "review_reason" not in body["waitlist"]
    SessionUserResponse.model_validate_json(response.content)


async def test_me_says_503_when_the_account_cannot_be_read(
    client: AsyncClient, accounts: SessionAccounts, owners: FakeOwners
):
    client.cookies.set(LOCAL_SESSION_COOKIE, accounts.sign_in(_USER))
    owners.outage = True
    response = await client.get("/v1/session/me")
    assert response.status_code == 503
    assert response.headers["retry-after"] == str(RETRY_AFTER_SECONDS)


async def test_me_says_503_and_when_to_retry_when_the_session_cannot_be_read(
    client: AsyncClient, accounts: SessionAccounts, monkeypatch: pytest.MonkeyPatch
):
    """The database restarting under the session read: no answer, and when to ask again."""
    client.cookies.set(LOCAL_SESSION_COOKIE, accounts.sign_in(_USER))

    async def restarting(_browser_hash: bytes) -> None:
        raise asyncpg.CannotConnectNowError("the database system is starting up")

    monkeypatch.setattr(accounts, "browser_state", restarting)
    response = await client.get("/v1/session/me")
    assert response.status_code == 503
    assert response.headers["retry-after"] == str(RETRY_AFTER_SECONDS)


async def test_me_never_sets_a_cookie(
    client: AsyncClient, accounts: SessionAccounts, owners: FakeOwners
):
    """The web server also asks this, to render a page, and has no way to hand a cookie on.

    A session that this read renewed or replaced would be lost with that answer.
    """
    signed_out = await client.get("/v1/session/me")
    client.cookies.set(LOCAL_SESSION_COOKIE, accounts.sign_in(_USER))
    signed_in = await client.get("/v1/session/me")
    owners.outage = True
    unavailable = await client.get("/v1/session/me")
    accounts.revoke_all()
    ended = await client.get("/v1/session/me")
    answers = [signed_out, signed_in, unavailable, ended]
    assert [answer.status_code for answer in answers] == [401, 200, 503, 401]
    assert not [answer for answer in answers if "set-cookie" in answer.headers]


async def test_the_gateway_sign_in_cookie_is_not_read(
    client: AsyncClient, accounts: SessionAccounts
):
    """Even holding a live session's value, that name authenticates nothing."""
    client.cookies.set("__Host-cloud_agent_session", accounts.sign_in(_USER))
    assert (await client.get("/v1/session/me")).status_code == 401


async def test_the_plain_cookie_name_is_not_read_where_the_cookie_is_secure(
    client: AsyncClient, accounts: SessionAccounts
):
    """A sibling host can plant the plain name; only ``__Host-`` counts over HTTPS."""
    client.cookies.set(LOCAL_SESSION_COOKIE_INSECURE, accounts.sign_in(_USER))
    assert (await client.get("/v1/session/me")).status_code == 401


async def test_sign_out_with_no_session_still_clears_the_cookie(client: AsyncClient):
    response = await client.post("/v1/session/logout")
    assert response.status_code == 200
    assert response.json() == {"ok": True}
    assert any(
        header.startswith(f"{LOCAL_SESSION_COOKIE}=")
        for header in response.headers.get_list("set-cookie")
    )


async def test_a_malformed_cookie_needs_no_store_to_sign_out(client: AsyncClient):
    client.cookies.set(LOCAL_SESSION_COOKIE, "not-a-session")
    assert (await client.post("/v1/session/logout")).status_code == 200


async def test_a_tab_left_on_another_account_does_not_sign_the_active_one_out(
    client: AsyncClient, accounts: SessionAccounts, monkeypatch: pytest.MonkeyPatch
):
    detached: list[str] = []

    async def detach(*, browser_id: str, account_id: str) -> int:
        detached.append(account_id)
        return 1

    monkeypatch.setattr(accounts, "detach_browser_account", detach, raising=False)
    client.cookies.set(LOCAL_SESSION_COOKIE, accounts.sign_in(_USER))

    stale = await client.post("/v1/session/logout", headers={"x-agent-account": "another"})
    assert stale.status_code == 409
    assert stale.json()["detail"]["error"]["type"] == "account_switched"
    assert "set-cookie" not in stale.headers
    assert detached == []

    shown = await client.post("/v1/session/logout", headers={"x-agent-account": _USER})
    assert shown.status_code == 200
    assert detached == [_USER]

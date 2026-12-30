"""The search of the admin console finds the accounts that the list of accounts finds."""

from __future__ import annotations

from typing import TYPE_CHECKING, Any

import pytest
import pytest_asyncio
from httpx import ASGITransport, AsyncClient
from tests.support.local_accounts import LOCAL_SECRET, PASSWORD, make_account
from tests.support.services import use_services

from cloud_agent.accounts import config
from cloud_agent.accounts.passwords import hash_password
from cloud_agent.storage.assembly import Storage

if TYPE_CHECKING:
    from collections.abc import AsyncIterator

pytestmark = [pytest.mark.dbtest, pytest.mark.asyncio]

_ADMIN_TOKEN = "admin-token-for-tests-0123456789abcdef"
_ADMIN = {"authorization": f"Bearer {_ADMIN_TOKEN}"}
_LOGIN = "01JAAAAAAAAAAAAAAAAAAAAAAA"
_PHONE = "01JBBBBBBBBBBBBBBBBBBBBBBB"


@pytest_asyncio.fixture
async def http(pool: Any, monkeypatch: pytest.MonkeyPatch) -> AsyncIterator[AsyncClient]:
    monkeypatch.setenv(config.ENV_LOCAL_SESSION_SECRET, LOCAL_SECRET)
    monkeypatch.setenv(config.ENV_WEB_BASE_URL, "https://agents.example/agents")
    monkeypatch.setenv("ADMIN_TOKEN", _ADMIN_TOKEN)
    config._derived.cache_clear()
    from cloud_agent.app import create_app

    app = create_app()
    use_services(app, storage=Storage(pool))
    transport = ASGITransport(app=app, client=("203.0.113.9", 40001))
    async with AsyncClient(transport=transport, base_url="https://test") as client:
        yield client


@pytest_asyncio.fixture
async def people(pool: Any) -> dict[str, str]:
    """Accounts of every kind and state, by the name each has."""
    storage = Storage(pool)
    accounts = storage.local_accounts
    await accounts.create_login_name_account(
        account_id=_LOGIN,
        login_name="ops_lead",
        password_hash=await hash_password(PASSWORD),
        user_name="Grace Hopper",
    )
    await accounts.create_phone_account(
        account_id=_PHONE,
        phone="+8613800138000",
        user_name="100% Ada",
        tos_accepted=True,
        purpose="",
    )
    made = {
        "GRACE\tHOPPER": await make_account(storage, "Ada@Lab.edu", admission="approved"),
        "Grace  Hopkins": await make_account(storage, "grace@example.edu", admission="pending"),
        "Alan": await make_account(storage, "alan@example.edu", verified=False),
        "Closed": await make_account(storage, "closed@example.edu"),
    }
    async with pool.acquire() as conn:
        for user_name, account_id in made.items():
            await conn.execute(
                "UPDATE agent_local_accounts SET user_name = $2, status = $3 WHERE id = $1",
                account_id,
                user_name,
                "suspended" if user_name == "Closed" else "active",
            )
    return made


async def _found(http: AsyncClient, words: str, **limit: int) -> list[str]:
    answer = await http.get(
        "/v1/admin/accounts/lookup", params={"q": words, **limit}, headers=_ADMIN
    )
    assert answer.status_code == 200, answer.text
    return [account["id"] for account in answer.json()["accounts"]]


@pytest.mark.parametrize(
    ("words", "how_many"),
    [
        ("ada", 2),
        ("ADA@LAB", 1),
        ("example.edu", 3),
        ("ops_lead", 1),
        ("opsxlead", 0),
        ("grace hopper", 2),
        ("grace   hop", 3),
        ("138001", 1),
        ("100%", 1),
        ("%", 1),
        ("_", 1),
        ("\\", 0),
        ("01jaaaa", 1),
        ("jaaaa", 0),
        ("  alan ", 1),
        ("nobody", 0),
    ],
)
async def test_it_finds_whom_the_list_finds(
    http: AsyncClient, people: dict[str, str], words: str, how_many: int
) -> None:
    listed = await http.get("/v1/admin/accounts", params={"q": words}, headers=_ADMIN)
    assert listed.status_code == 200, listed.text
    ids = [account["id"] for account in listed.json()["accounts"]]
    assert len(ids) == how_many
    assert await _found(http, words) == ids
    assert await _found(http, words, limit=1) == ids[:1]


async def test_it_answers_the_account_without_what_the_list_adds(
    http: AsyncClient, people: dict[str, str], pool: Any
) -> None:
    async with pool.acquire() as conn:
        await conn.execute("UPDATE agent_local_accounts SET last_login_at = NOW()")
    listed = (await http.get("/v1/admin/accounts", params={"q": "alan"}, headers=_ADMIN)).json()
    found = (
        await http.get("/v1/admin/accounts/lookup", params={"q": "alan"}, headers=_ADMIN)
    ).json()
    assert list(found) == ["accounts"]
    [row], [account] = listed["accounts"], found["accounts"]
    assert row["last_active_at"] is not None and row["teams"] == []
    assert account == {**row, "last_active_at": None, "teams": None}


async def test_only_an_administrator_may_search(http: AsyncClient, people: dict[str, str]) -> None:
    asked = {"q": "alan"}
    statuses = {
        path: (await http.get(path, params=asked)).status_code
        for path in ("/v1/admin/accounts", "/v1/admin/accounts/lookup")
    }
    assert set(statuses.values()) == {401}
    signed_in = await http.post(
        "/v1/auth/login",
        json={"identifier": "ada@lab.edu", "password": PASSWORD},
        headers={"origin": "https://agents.example"},
    )
    assert signed_in.status_code == 200, signed_in.text
    for path in statuses:
        assert (await http.get(path, params=asked)).status_code == 403

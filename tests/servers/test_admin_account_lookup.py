"""Admin pages name the accounts behind the ids they show, checked without a database."""

from __future__ import annotations

from datetime import UTC, datetime
from types import SimpleNamespace

import pytest
from fastapi import FastAPI
from httpx import ASGITransport, AsyncClient
from tests.support.services import use_services

from cloud_agent.api import admin_accounts
from cloud_agent.domain.accounts import AccountRecord

ADMIN = {"Authorization": "Bearer test-lookup-admin"}


def _record(account_id: str, **fields: object) -> AccountRecord:
    values: dict[str, object] = {
        "id": account_id,
        "email": None,
        "email_verified": True,
        "status": "active",
        "is_admin": False,
        "version": 1,
        "created_at": datetime(2026, 12, 1, tzinfo=UTC),
        "admission_status": "approved",
        "purpose": "",
        "review_reason": None,
        "submitted_at": None,
        "reviewed_at": None,
    }
    values.update(fields)
    return AccountRecord(**values)  # type: ignore[arg-type]


class _Accounts:
    def __init__(self, *records: AccountRecord) -> None:
        self.records = {record.id: record for record in records}
        self.asked: list[list[str]] = []
        self.searched: list[tuple[str, int]] = []

    async def get_accounts(self, account_ids: list[str]) -> list[AccountRecord]:
        self.asked.append(list(account_ids))
        # The store answers in no set order; the route keeps the order asked.
        return [self.records[i] for i in reversed(account_ids) if i in self.records]

    async def find_accounts(self, *, query: str, limit: int) -> list[AccountRecord]:
        self.searched.append((query, limit))
        return list(self.records.values())[:limit]


@pytest.fixture
async def lookup(monkeypatch):
    monkeypatch.setenv("ADMIN_TOKEN", "test-lookup-admin")
    accounts = _Accounts(
        _record("01ADMIN", login_name="ops", user_name="Ops Lead", is_admin=True),
        _record("01USER", email="user@example.edu"),
    )
    app = FastAPI()
    use_services(app, storage=SimpleNamespace(local_accounts=accounts))
    app.include_router(admin_accounts.router)
    async with AsyncClient(transport=ASGITransport(app=app), base_url="http://test") as client:
        yield client, accounts


async def test_names_the_accounts_behind_ids_and_actors_in_the_order_asked(lookup):
    client, accounts = lookup
    response = await client.get(
        "/v1/admin/accounts/lookup",
        params=[("id", "01USER"), ("id", "admin:01ADMIN"), ("id", "01GONE"), ("id", "01USER")],
        headers=ADMIN,
    )
    assert response.status_code == 200
    found = response.json()["accounts"]
    assert [(entry["id"], entry["email"]) for entry in found] == [
        ("01USER", "user@example.edu"),
        ("01ADMIN", None),
    ]
    assert found[1]["identity"]["user_name"] == "Ops Lead"
    # All accounts are read at once, each id once; an id with no account is left out.
    assert accounts.asked == [["01USER", "01ADMIN", "01GONE"]]


async def test_lookup_needs_an_administrator_and_at_least_one_id(lookup):
    client, accounts = lookup
    assert (await client.get("/v1/admin/accounts/lookup", params={"id": "01USER"})).status_code in {
        401,
        403,
    }
    assert (await client.get("/v1/admin/accounts/lookup", headers=ADMIN)).status_code == 422
    assert accounts.asked == []


async def test_finds_accounts_by_words_up_to_a_small_limit(lookup):
    client, accounts = lookup

    async def answer(**params: object) -> tuple[int, list[str]]:
        response = await client.get("/v1/admin/accounts/lookup", params=params, headers=ADMIN)
        found = response.json().get("accounts", [])
        return response.status_code, [entry["id"] for entry in found]

    assert await answer(q=" ops ", limit=1) == (200, ["01ADMIN"])
    assert await answer(q="ops") == (200, ["01ADMIN", "01USER"])
    assert accounts.searched == [("ops", 1), ("ops", 20)]
    for limit in (0, 21):
        assert (await answer(q="ops", limit=limit))[0] == 422
    assert (await answer(q="x" * 321))[0] == 422
    assert len(accounts.searched) == 2


@pytest.mark.parametrize("params", [{}, {"q": ""}, {"q": "  "}, {"id": "01USER", "q": "ops"}])
async def test_the_lookup_takes_ids_or_words_and_not_both(lookup, params):
    client, accounts = lookup
    refused = await client.get("/v1/admin/accounts/lookup", params=params, headers=ADMIN)
    assert refused.status_code == 422
    assert refused.json()["detail"]["error"]["type"] == "invalid_lookup"
    assert accounts.asked == [] and accounts.searched == []

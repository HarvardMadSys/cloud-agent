"""A language choice keeps its time only when UTC can hold it, checked without a database."""

from __future__ import annotations

import os
import time
from datetime import UTC, datetime
from types import SimpleNamespace

import pytest
from fastapi import FastAPI
from httpx import ASGITransport, AsyncClient
from pydantic import ValidationError
from tests.support.owners import SessionAccounts, use_session_secret

from cloud_agent.api import auth_account
from cloud_agent.schemas.accounts import LocaleRequest

PATH = "/v1/auth/account/locale"
#: Times with an offset whose conversion to UTC fails: past the year 9999 or
#: before the year 1 there.
OUT_OF_RANGE = ["9999-12-31T23:00:00-05:00", "0001-01-01T00:30:00+05:00"]


class _Accounts(SessionAccounts):
    """Sessions, and the language each account keeps."""

    def __init__(self) -> None:
        super().__init__()
        self.saved: list[tuple[str, str, datetime]] = []

    async def set_locale(
        self, *, account_id: str, locale: str, chosen_at: datetime
    ) -> tuple[str, datetime]:
        self.saved.append((account_id, locale, chosen_at))
        return locale, chosen_at


@pytest.fixture
async def locale(monkeypatch):
    use_session_secret(monkeypatch)
    accounts = _Accounts()
    app = FastAPI()
    app.state.storage = SimpleNamespace(local_accounts=accounts)
    app.include_router(auth_account.router)
    async with AsyncClient(
        transport=ASGITransport(app=app),
        base_url="https://test",
        headers={"Authorization": f"Bearer {accounts.sign_in('owner-1')}"},
    ) as client:
        yield client, accounts


@pytest.fixture
def new_york():
    """This server's local time is New York's, not UTC."""
    before = os.environ.get("TZ")
    os.environ["TZ"] = "America/New_York"
    time.tzset()
    yield
    if before is None:
        del os.environ["TZ"]
    else:
        os.environ["TZ"] = before
    time.tzset()


@pytest.mark.parametrize("chosen_at", OUT_OF_RANGE)
def test_a_time_utc_cannot_hold_is_refused_as_the_field(chosen_at) -> None:
    with pytest.raises(ValidationError) as refused:
        LocaleRequest(locale="en", chosen_at=chosen_at)
    assert [(error["loc"], error["type"], error["msg"]) for error in refused.value.errors()] == [
        (("chosen_at",), "value_error", "Value error, This time is out of range.")
    ]


@pytest.mark.parametrize("chosen_at", OUT_OF_RANGE)
async def test_such_a_time_is_a_422_before_the_route_converts_it(locale, chosen_at) -> None:
    """The route compares the choice in UTC: converting this one was a 500."""
    client, accounts = locale
    response = await client.put(PATH, json={"locale": "zh-CN", "chosen_at": chosen_at})
    assert response.status_code == 422
    assert response.json() == {
        "detail": [
            {
                "loc": ["body", "chosen_at"],
                "msg": "Value error, This time is out of range.",
                "type": "value_error",
            }
        ]
    }
    assert accounts.saved == []


@pytest.mark.parametrize(
    ("chosen_at", "kept"),
    [
        ("2001-01-01T00:00:00Z", datetime(2001, 1, 1, tzinfo=UTC)),
        # Near either end, but UTC holds them; a time still to come is kept as now.
        ("0001-01-01T05:30:00+05:00", datetime(1, 1, 1, 0, 30, tzinfo=UTC)),
        ("9999-12-31T18:00:00-05:00", None),
        # Without an offset, read as UTC: on the first and last day too.
        ("0001-01-01T00:00:00", datetime(1, 1, 1, tzinfo=UTC)),
        ("9999-12-31T23:59:59", None),
        (None, None),
    ],
)
async def test_a_time_utc_holds_is_kept_and_never_later_than_now(locale, chosen_at, kept) -> None:
    client, accounts = locale
    before = datetime.now(UTC)
    response = await client.put(PATH, json={"locale": "zh-CN", "chosen_at": chosen_at})
    assert response.status_code == 200, response.text
    [(account_id, saved_locale, saved_at)] = accounts.saved
    assert (account_id, saved_locale) == ("owner-1", "zh-CN")
    if kept is None:
        assert before <= saved_at <= datetime.now(UTC)
    else:
        assert saved_at == kept


@pytest.mark.parametrize(
    ("chosen_at", "kept"),
    [
        # Read as New York's local time, these were kept five hours later,
        ("2026-01-01T12:00:00", datetime(2026, 1, 1, 12, tzinfo=UTC)),
        # and in the year 1 by its local mean time: at 16:56:02.
        ("0001-01-02T12:00:00", datetime(1, 1, 2, 12, tzinfo=UTC)),
    ],
)
async def test_a_time_without_an_offset_is_kept_as_utc_in_any_server_zone(
    new_york, locale, chosen_at, kept
) -> None:
    assert LocaleRequest(locale="en", chosen_at=chosen_at).chosen_at == kept
    client, accounts = locale
    response = await client.put(PATH, json={"locale": "zh-CN", "chosen_at": chosen_at})
    assert response.status_code == 200, response.text
    [(_, _, saved_at)] = accounts.saved
    assert saved_at == kept

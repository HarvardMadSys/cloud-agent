"""Mail to accounts is scheduled only for a time still to come, checked without a database."""

from __future__ import annotations

from datetime import UTC, datetime, timedelta
from types import SimpleNamespace
from typing import Any

import pytest
from fastapi import FastAPI
from httpx import ASGITransport, AsyncClient

from cloud_agent.accounts import delivery
from cloud_agent.api import admin_account_mail

ADMIN = {"Authorization": "Bearer test-mail-admin"}
MESSAGE = {
    "subject": "Upgrade tonight",
    "body_markdown": "Agent will be **down** for an hour.",
    "target_statuses": ["active"],
    "target_admissions": ["approved"],
}


class _Accounts:
    """Records the broadcasts the requests create."""

    def __init__(self) -> None:
        self.created: list[dict[str, Any]] = []

    async def create_broadcast(self, **fields: Any) -> int:
        self.created.append(fields)
        return 2

    async def broadcast_detail(self, *, broadcast_id: str, limit: int, offset: int) -> Any:
        fields = self.created[-1]
        row = {
            "id": broadcast_id,
            "subject": fields["subject"],
            "status": "scheduled",
            "recipient_count": 2,
            "scheduled_at": fields["scheduled_at"],
            "sent_at": None,
            "created_by": fields["created_by"],
            "created_at": datetime.now(UTC),
            "template_key": fields["template_key"],
            "target_statuses": fields["statuses"],
            "target_admissions": fields["admissions"],
        }
        return row, [], 2


@pytest.fixture
async def mail(monkeypatch):
    monkeypatch.setenv("ADMIN_TOKEN", "test-mail-admin")
    # Only Tencent SES refuses a message by its shape.
    monkeypatch.setattr(delivery, "text_setting", lambda key: "smtp")
    accounts = _Accounts()
    app = FastAPI()
    app.state.storage = SimpleNamespace(local_accounts=accounts)
    app.state.account_mailer = SimpleNamespace(configured=True)
    app.include_router(admin_account_mail.router)
    async with AsyncClient(transport=ASGITransport(app=app), base_url="http://test") as client:
        yield client, accounts


def _at(when: str | timedelta | None) -> str | None:
    """A literal time as given, or one ``when`` away from now."""
    if when is None or isinstance(when, str):
        return when
    return (datetime.now(UTC) + when).isoformat()


@pytest.mark.parametrize(
    "when",
    [
        "2020-01-01T10:00:00Z",
        # A past time without an offset: see the New York test below.
        timedelta(minutes=-2),
        # The first instant a datetime holds: without an offset, read as UTC.
        "0001-01-01T00:00:00",
    ],
)
async def test_a_time_already_past_is_refused_and_nothing_is_created(mail, when) -> None:
    """The next pass would send it at once, while the administrator was told it was scheduled."""
    client, accounts = mail
    response = await client.post(
        "/v1/admin/account-mail", headers=ADMIN, json={**MESSAGE, "scheduled_at": _at(when)}
    )
    assert response.status_code == 422
    assert response.json() == {
        "detail": {
            "error": {
                "type": "scheduled_in_past",
                "message": "Choose a time in the future, or leave Send at empty to send now.",
            }
        }
    }
    assert accounts.created == []


@pytest.mark.parametrize(
    ("when", "refusal"),
    [
        # After the year 9999 in UTC.
        (
            "9999-12-31T23:00:00-05:00",
            "Value error, Choose an earlier time: this one is later than the server can store.",
        ),
        # Before the year 1 in UTC: long past, but refused for the end it is at, not as past.
        (
            "0001-01-01T00:30:00+05:00",
            "Value error, Choose a later time: this one is earlier than the server can store.",
        ),
    ],
)
async def test_a_time_utc_cannot_hold_is_refused_before_the_route(mail, when, refusal) -> None:
    """Converting this time to UTC fails, as the store's encoder would: refused before the route."""
    client, accounts = mail
    response = await client.post(
        "/v1/admin/account-mail", headers=ADMIN, json={**MESSAGE, "scheduled_at": when}
    )
    assert response.status_code == 422
    assert response.json() == {
        "detail": [{"loc": ["body", "scheduled_at"], "msg": refusal, "type": "value_error"}]
    }
    assert accounts.created == []


@pytest.mark.parametrize(
    ("when", "stored"),
    [
        ("2999-01-01T12:00:00", datetime(2999, 1, 1, 12, tzinfo=UTC)),
        # Read as New York's local time, this one was after the year 9999 in UTC.
        ("9999-12-31T23:59:59", datetime(9999, 12, 31, 23, 59, 59, tzinfo=UTC)),
    ],
)
async def test_a_time_without_an_offset_is_scheduled_for_that_time_in_utc(
    new_york, mail, when, stored
) -> None:
    """An API client's time without an offset names one instant, whatever this server's zone."""
    client, accounts = mail
    response = await client.post(
        "/v1/admin/account-mail", headers=ADMIN, json={**MESSAGE, "scheduled_at": when}
    )
    assert response.status_code == 201, response.text
    assert [created["scheduled_at"] for created in accounts.created] == [stored]


async def test_a_time_without_an_offset_has_passed_by_utc_not_by_this_servers_zone(
    new_york, mail
) -> None:
    """Two hours ago in UTC has passed, though in New York's local time it is still to come."""
    client, accounts = mail
    when = (datetime.now(UTC) - timedelta(hours=2)).replace(tzinfo=None).isoformat()
    response = await client.post(
        "/v1/admin/account-mail", headers=ADMIN, json={**MESSAGE, "scheduled_at": when}
    )
    assert response.status_code == 422
    assert response.json() == {
        "detail": {
            "error": {
                "type": "scheduled_in_past",
                "message": "Choose a time in the future, or leave Send at empty to send now.",
            }
        }
    }
    assert accounts.created == []


@pytest.mark.parametrize(
    "when",
    [
        None,
        timedelta(hours=1),
        timedelta(seconds=-20),
        # The last day of the year 9999, still within it in UTC.
        "9999-12-31T18:00:00-05:00",
    ],
)
async def test_now_a_time_to_come_or_one_just_confirmed_is_created(mail, when) -> None:
    """A minute's grace covers the clocks' skew and the time spent confirming."""
    client, accounts = mail
    scheduled_at = _at(when)
    response = await client.post(
        "/v1/admin/account-mail", headers=ADMIN, json={**MESSAGE, "scheduled_at": scheduled_at}
    )
    assert response.status_code == 201, response.text
    assert [created["scheduled_at"] for created in accounts.created] == [
        scheduled_at and datetime.fromisoformat(scheduled_at)
    ]

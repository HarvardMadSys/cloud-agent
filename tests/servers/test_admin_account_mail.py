"""Mail to accounts is scheduled only for a time still to come, checked without a database."""

from __future__ import annotations

from datetime import UTC, datetime, timedelta, timezone
from types import SimpleNamespace
from typing import Any

import pytest
from fastapi import FastAPI, HTTPException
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
    monkeypatch.setattr(delivery, "_provider", lambda: "smtp")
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
        "2020-01-01T10:00:00",
        timedelta(minutes=-2),
        # Too early to convert to UTC: before the year 1 there, or local on its first day.
        "0001-01-01T00:30:00+05:00",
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
    "when",
    [
        # After the year 9999 in UTC, or local on its last day: neither converts to UTC.
        "9999-12-31T23:00:00-05:00",
        "9999-12-31T23:59:59",
    ],
)
async def test_a_time_too_late_to_store_is_refused_before_the_store(mail, when) -> None:
    """The store converts each time to UTC, which would fail on this one with a 500."""
    client, accounts = mail
    response = await client.post(
        "/v1/admin/account-mail", headers=ADMIN, json={**MESSAGE, "scheduled_at": when}
    )
    assert response.status_code == 422
    assert response.json() == {
        "detail": [
            {
                "loc": ["body", "scheduled_at"],
                "msg": "Value error, Choose an earlier time: "
                "this one is later than the server can store.",
                "type": "value_error",
            }
        ]
    }
    assert accounts.created == []


PAST = {
    "type": "scheduled_in_past",
    "message": "Choose a time in the future, or leave Send at empty to send now.",
}
TOO_LATE = {
    "type": "scheduled_too_late",
    "message": "Choose an earlier time: this one is later than the server can store.",
}


@pytest.mark.parametrize(
    ("when", "refusal"),
    [
        # Too early to convert to UTC: the year 1, long past.
        (datetime(1, 1, 1, 0, 30, tzinfo=timezone(timedelta(hours=5))), PAST),
        (datetime(1, 1, 1), PAST),
        # Too late to convert: after the year 9999 in UTC, or local on its last day.
        (datetime(9999, 12, 31, 23, tzinfo=timezone(timedelta(hours=-5))), TOO_LATE),
        (datetime(9999, 12, 31, 23, 59, 59), TOO_LATE),
    ],
)
def test_the_route_refuses_a_time_it_cannot_convert_for_the_end_it_is_at(when, refusal) -> None:
    """Behind a model without CreateBroadcastRequest's check too, a late time is not past."""
    with pytest.raises(HTTPException) as refused:
        admin_account_mail._require_to_come(when)
    assert refused.value.status_code == 422
    assert refused.value.detail == {"error": refusal}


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

"""Mail to accounts is scheduled only for a time still to come, checked without a database."""

from __future__ import annotations

from datetime import UTC, datetime, timedelta
from types import SimpleNamespace
from typing import Any

import pytest
from fastapi import FastAPI
from httpx import ASGITransport, AsyncClient
from tests.support.services import use_services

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
        #: Answers this many looks for a key as if its message were not there yet.
        self.not_seen_yet = 0

    async def create_broadcast(self, **fields: Any) -> int | None:
        key = fields["request_key"]
        if key is not None and any(made["request_key"] == key for made in self.created):
            return None
        self.created.append(fields)
        return 2

    async def broadcast_of_request(self, request_key: str) -> tuple[dict[str, Any], str] | None:
        if self.not_seen_yet:
            self.not_seen_yet -= 1
            return None
        for made in self.created:
            if made["request_key"] == request_key:
                return self._row(made), made["body_text"]
        return None

    async def broadcast_audience_counts(self) -> list[dict[str, Any]]:
        return [{"status": "active", "admission": "approved", "count": 2}]

    async def broadcast_detail(self, *, broadcast_id: str, limit: int, offset: int) -> Any:
        fields = self.created[-1]
        body = {"body_html": fields["body_html"], "body_text": fields["body_text"]}
        return {**self._row(fields), **body}, [], 2

    def _row(self, fields: dict[str, Any]) -> dict[str, Any]:
        return {
            "id": fields["broadcast_id"],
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
            "sent_count": 0,
            "failed_count": 0,
            "skipped_count": 0,
            "erased_count": 0,
        }


@pytest.fixture
async def mail(monkeypatch):
    monkeypatch.setenv("ADMIN_TOKEN", "test-mail-admin")
    # Only Tencent SES refuses a message by its shape.
    monkeypatch.setattr(delivery, "text_setting", lambda key: "smtp")
    accounts = _Accounts()
    app = FastAPI()
    use_services(
        app,
        storage=SimpleNamespace(local_accounts=accounts),
        account_mailer=SimpleNamespace(configured=True),
    )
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


async def test_a_time_without_an_offset_is_scheduled_for_that_time_in_utc(new_york, mail) -> None:
    """An API client's time without an offset names one instant, whatever this server's zone."""
    # Read as New York's local time, this one was after the year 9999 in UTC.
    when, stored = "9999-12-31T23:59:59", datetime(9999, 12, 31, 23, 59, 59, tzinfo=UTC)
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


KEY = "the-draft-of-the-test"


async def _create(client: AsyncClient, **changes: Any) -> Any:
    return await client.post(
        "/v1/admin/account-mail", headers=ADMIN, json={**MESSAGE, "request_key": KEY, **changes}
    )


async def test_a_retry_with_its_key_answers_with_the_message_that_exists(mail) -> None:
    client, accounts = mail
    first = await _create(client)
    again = await _create(client)
    assert (first.status_code, again.status_code) == (201, 201), again.text
    assert again.json()["id"] == first.json()["id"]
    assert len(accounts.created) == 1


async def test_a_retry_answers_although_a_new_message_would_be_refused(mail) -> None:
    """Its time has passed and mail is off: the message exists all the same."""
    client, accounts = mail
    assert (await _create(client)).status_code == 201
    past = datetime.now(UTC) - timedelta(hours=1)
    accounts.created[0]["scheduled_at"] = past
    use_services(client._transport.app, account_mailer=SimpleNamespace(configured=False))
    again = await _create(client, scheduled_at=past.isoformat())
    assert again.status_code == 201, again.text
    assert len(accounts.created) == 1


async def test_two_requests_at_once_with_one_key_make_one_message(mail) -> None:
    """The second looks before the first is there, and finds it as it creates."""
    client, accounts = mail
    first = await _create(client)
    accounts.not_seen_yet = 1
    second = await _create(client)
    assert second.status_code == 201, second.text
    assert second.json()["id"] == first.json()["id"]
    assert len(accounts.created) == 1


@pytest.mark.parametrize(
    "change",
    [
        {"subject": "Upgrade tomorrow"},
        {"body_markdown": "Agent will be down for two hours."},
        {
            "template_key": "maintenance",
            "template_vars": {"date": "Friday", "duration": "an hour"},
        },
        {"target_statuses": ["active", "suspended"]},
        {"target_admissions": ["pending"]},
        {"scheduled_at": "2999-01-01T10:00:00Z"},
    ],
)
async def test_a_known_key_with_other_content_is_refused(mail, change) -> None:
    client, accounts = mail
    assert (await _create(client)).status_code == 201
    refused = await _create(client, **change)
    assert refused.status_code == 409
    assert refused.json()["detail"]["error"]["type"] == "request_key_reused"
    assert len(accounts.created) == 1


async def test_the_order_of_the_choices_is_no_other_content(mail) -> None:
    client, accounts = mail
    chosen = ["approved", "pending"]
    assert (await _create(client, target_admissions=chosen)).status_code == 201
    assert (await _create(client, target_admissions=chosen[::-1])).status_code == 201
    assert len(accounts.created) == 1


async def test_a_request_without_a_key_creates_a_message_each_time(mail) -> None:
    """As a page of the release before sends it."""
    client, accounts = mail
    for _ in range(2):
        response = await client.post("/v1/admin/account-mail", headers=ADMIN, json=MESSAGE)
        assert response.status_code == 201, response.text
    assert [made["request_key"] for made in accounts.created] == [None, None]


async def test_the_audience_is_counted_and_is_not_taken_for_a_message(mail) -> None:
    client, _ = mail
    response = await client.get("/v1/admin/account-mail/audience", headers=ADMIN)
    assert response.json() == {
        "counts": [{"status": "active", "admission": "approved", "count": 2}]
    }
    assert (await client.get("/v1/admin/account-mail/audience")).status_code in (401, 403)


async def test_a_message_is_read_back_with_the_text_everybody_gets(mail) -> None:
    client, _ = mail
    made = (await _create(client)).json()
    found = (await client.get(f"/v1/admin/account-mail/{made['id']}", headers=ADMIN)).json()
    assert found["text"] == MESSAGE["body_markdown"]
    assert "<strong>down</strong>" in found["html"]


async def test_a_request_that_only_repeats_never_creates_a_message(mail) -> None:
    client, accounts = mail
    past = "2020-01-01T10:00:00Z"
    for change in ({}, {"scheduled_at": past}, {"request_key": None}):
        refused = await _create(client, repeat_only=True, **change)
        assert refused.status_code == 404, refused.text
        assert refused.json()["detail"]["error"]["type"] == "not_created"
    assert accounts.created == []
    made = await _create(client)
    again = await _create(client, repeat_only=True)
    assert (again.status_code, again.json()["id"]) == (201, made.json()["id"])
    assert len(accounts.created) == 1

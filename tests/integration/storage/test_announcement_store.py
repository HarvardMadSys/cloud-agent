"""An announcement's key, figures and text, against real Postgres."""

from __future__ import annotations

import asyncio
from datetime import UTC, datetime, timedelta
from types import SimpleNamespace
from typing import Any

import pytest
from fastapi import FastAPI
from httpx import ASGITransport, AsyncClient
from tests.support.local_accounts import LOCAL_SECRET, act, make_account
from tests.support.services import use_services

from cloud_agent.accounts import config, delivery, tokens
from cloud_agent.api import admin_account_mail
from cloud_agent.application.account_broadcasts import send_due_broadcasts
from cloud_agent.storage.assembly import Storage

pytestmark = [pytest.mark.dbtest, pytest.mark.asyncio]

ADMIN = {"Authorization": "Bearer test-mail-admin"}
KEY = "the-draft-of-the-test"
MESSAGE = {
    "subject": "Upgrade tonight",
    "body_markdown": "Agent will be **down** for an hour.",
    "target_statuses": ["active"],
    "target_admissions": ["approved"],
}


class _Mailer:
    configured = True

    def __init__(self, fail: set[str] | None = None) -> None:
        self.sent: list[str] = []
        self.fail = fail or set()

    async def send(self, mail) -> bool:
        if mail.to in self.fail:
            return False
        self.sent.append(mail.to)
        return True


@pytest.fixture(autouse=True)
def _settings(monkeypatch):
    monkeypatch.setenv(config.ENV_LOCAL_SESSION_SECRET, LOCAL_SECRET)
    config._derived.cache_clear()
    monkeypatch.setenv("ADMIN_TOKEN", "test-mail-admin")
    monkeypatch.setattr(delivery, "text_setting", lambda key: "smtp")


@pytest.fixture
def storage(pool):
    return Storage(pool)


@pytest.fixture
async def client(storage):
    app = FastAPI()
    use_services(
        app,
        storage=SimpleNamespace(local_accounts=storage.local_accounts),
        account_mailer=SimpleNamespace(configured=True),
    )
    app.include_router(admin_account_mail.router)
    async with AsyncClient(transport=ASGITransport(app=app), base_url="http://test") as client:
        yield client


async def _create(client: AsyncClient, **changes: Any) -> Any:
    return await client.post(
        "/v1/admin/account-mail", headers=ADMIN, json={**MESSAGE, "request_key": KEY, **changes}
    )


async def _stored(pool) -> tuple[int, int, int]:
    """How many messages, recipients and audit rows there are."""
    async with pool.acquire() as conn:
        row = await conn.fetchrow(
            """
            SELECT (SELECT count(*) FROM agent_local_broadcasts),
                   (SELECT count(*) FROM agent_local_broadcast_recipients),
                   (SELECT count(*) FROM agent_admin_audit_log
                    WHERE action = 'agent.local_broadcast.create')
            """
        )
    return tuple(row)


async def test_a_retry_mails_nobody_twice_even_after_the_message_went(storage, pool, client):
    await make_account(storage, "one@example.edu", admission="approved")
    first = await _create(client)
    assert first.status_code == 201, first.text
    mailer = _Mailer()
    assert await send_due_broadcasts(storage.local_accounts, mailer) == 1
    again = await _create(client)
    assert again.status_code == 201, again.text
    assert (again.json()["id"], again.json()["status"]) == (first.json()["id"], "sent")
    assert await send_due_broadcasts(storage.local_accounts, mailer) == 0
    assert mailer.sent == ["one@example.edu"]
    assert await _stored(pool) == (1, 1, 1)


async def test_requests_at_once_with_one_key_make_one_message(storage, pool, client):
    await make_account(storage, "one@example.edu", admission="approved")
    answers = await asyncio.gather(*(_create(client) for _ in range(6)))
    assert [answer.status_code for answer in answers] == [201] * 6
    assert len({answer.json()["id"] for answer in answers}) == 1
    assert await _stored(pool) == (1, 1, 1)


async def test_the_store_lets_one_of_two_open_creations_win(storage, pool):
    """Past the route's own look, where only the unique key decides."""
    await make_account(storage, "one@example.edu", admission="approved")

    async def create() -> int | None:
        return await storage.local_accounts.create_broadcast(
            broadcast_id=tokens.new_session_id(),
            subject="Hello",
            body_html="<p>Hi</p>",
            body_text="Hi",
            template_key=None,
            statuses=["active"],
            admissions=["approved"],
            scheduled_at=None,
            created_by="admin-token",
            admin_ip="t",
            request_key=KEY,
        )

    made = await asyncio.gather(*(create() for _ in range(6)))
    assert sorted(made, key=str) == [1, None, None, None, None, None]
    assert await _stored(pool) == (1, 1, 1)


async def test_a_known_key_with_other_content_is_refused(storage, pool, client):
    await make_account(storage, "one@example.edu", admission="approved")
    at = (datetime.now(UTC) + timedelta(hours=1, microseconds=7)).isoformat()
    assert (await _create(client, scheduled_at=at)).status_code == 201
    # The same time read back from the database is the same message.
    assert (await _create(client, scheduled_at=at)).status_code == 201
    for change in ({"scheduled_at": None}, {"scheduled_at": at, "subject": "Other"}):
        refused = await _create(client, **change)
        assert refused.status_code == 409, refused.text
        assert refused.json()["detail"]["error"]["type"] == "request_key_reused"
    assert await _stored(pool) == (1, 1, 1)


async def test_messages_without_a_key_do_not_stand_in_each_others_way(storage, pool, client):
    await make_account(storage, "one@example.edu", admission="approved")
    for _ in range(2):
        assert (await _create(client, request_key=None)).status_code == 201
    assert await _stored(pool) == (2, 2, 2)


async def test_what_became_of_a_message_is_counted_and_failures_come_first(storage, client):
    for name in ("a", "b", "c", "d"):
        await make_account(storage, f"{name}@example.edu", admission="approved")
    gone = await make_account(storage, "gone@example.edu", admission="approved")
    made = (await _create(client)).json()
    assert (made["sent_count"], made["failed_count"]) == (0, 0)
    await act(storage, gone, "delete")
    mailer = _Mailer(fail={"b@example.edu", "d@example.edu"})
    assert await send_due_broadcasts(storage.local_accounts, mailer) == 1

    path = "/v1/admin/account-mail"
    [listed] = (await client.get(path, headers=ADMIN)).json()["broadcasts"]
    assert (listed["skipped_count"], listed["erased_count"]) == (1, 0)
    found = (await client.get(f"{path}/{made['id']}?limit=2", headers=ADMIN)).json()
    assert listed == found["broadcast"]
    assert (listed["recipient_count"], listed["sent_count"], listed["failed_count"]) == (5, 2, 2)
    assert {row["email"] for row in found["recipients"]} == mailer.fail
    assert found["text"] == MESSAGE["body_markdown"]
    assert "<strong>down</strong>" in found["html"]


async def _figures(client: AsyncClient) -> tuple[int, ...]:
    [row] = (await client.get("/v1/admin/account-mail", headers=ADMIN)).json()["broadcasts"]
    names = ("recipient_count", "sent_count", "failed_count", "skipped_count", "erased_count")
    return tuple(row[name] for name in names)


async def _drop_recipient(pool, account: str) -> None:
    """As an erasure does."""
    async with pool.acquire() as conn:
        await conn.execute(
            "DELETE FROM agent_local_broadcast_recipients WHERE account_id = $1", account
        )


async def test_an_erased_recipient_is_told_apart_while_it_goes_out_and_after(storage, pool, client):
    people = [
        await make_account(storage, f"{name}@example.edu", admission="approved") for name in "abc"
    ]
    accounts = storage.local_accounts
    made = (await _create(client)).json()
    claimed = await accounts.claim_due_broadcast()
    claim = {"broadcast_id": made["id"], "claim_token": claimed["claim_token"]}
    await accounts.record_broadcast_results(**claim, outcomes=[(people[0], "sent", None)])
    await _drop_recipient(pool, people[2])
    assert await _figures(client) == (3, 1, 0, 0, 1)
    await accounts.record_broadcast_results(**claim, outcomes=[(people[1], "failed", "no")])
    assert await accounts.finish_broadcast(**claim) == "sent"
    # Its outcome is stored by now, and stays.
    await _drop_recipient(pool, people[0])
    assert await _figures(client) == (3, 1, 1, 0, 1)


async def test_a_message_the_previous_release_finished_is_counted_on_demand(storage, pool, client):
    await make_account(storage, "one@example.edu", admission="approved")
    await _create(client)
    assert await send_due_broadcasts(storage.local_accounts, _Mailer()) == 1
    async with pool.acquire() as conn:
        await conn.execute(
            "UPDATE agent_local_broadcasts "
            "SET sent_count = NULL, failed_count = NULL, skipped_count = NULL"
        )
    assert await _figures(client) == (1, 1, 0, 0, 0)


async def test_the_audience_is_counted_for_each_choice_as_a_message_would_reach_it(storage):
    accounts = storage.local_accounts
    await make_account(storage, "one@example.edu", admission="approved")
    await make_account(storage, "two@example.edu", admission="approved")
    held = await make_account(storage, "held@example.edu", admission="approved")
    # Which takes its access away too.
    await act(storage, held, "suspend")
    closed = await make_account(storage, "closed@example.edu", admission="approved")
    await act(storage, closed, "delete")
    await make_account(storage, "waiting@example.edu", admission="pending")
    await make_account(storage, "unverified@example.edu", verified=False)
    counts = await accounts.broadcast_audience_counts()
    assert counts == [
        {"status": "active", "admission": "approved", "count": 2},
        {"status": "active", "admission": "pending", "count": 1},
        {"status": "suspended", "admission": "revoked", "count": 1},
    ]
    for row in counts:
        reached = await accounts.broadcast_audience(
            statuses=[row["status"]], admissions=[row["admission"]]
        )
        assert reached == row["count"]

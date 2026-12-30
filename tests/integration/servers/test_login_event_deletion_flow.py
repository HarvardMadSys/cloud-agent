"""Deleting sign-in events: one account's, or everyone's from before a moment.

An account's include those recorded before the account was looked up.

An attempt a rate limit refuses, or a first sign-in while sign-up is closed, is
recorded under the identifier alone. So is a phone number typed into the
password box, which names no account there. Every sign-in route is used over
HTTP and real Postgres, so each writes the identifier in its own form.
"""

from __future__ import annotations

import json
import re
import sys
from datetime import UTC, datetime, timedelta, timezone

import pytest
from tests.integration.servers.test_account_ways_in_flow import _Texts
from tests.integration.servers.test_login_lockout import _stretch_windows
from tests.integration.servers.test_provider_sign_in_flow import (
    _ADMIN,
    _admin,
    _browser,
    _configure,
    _continue_with,
    env as env,
    provider as provider,
    signing_key as signing_key,
)
from tests.support.local_accounts import finish_termination, make_account
from tests.support.services import use_services

from cloud_agent.application.accounts.phone_accounts import normalize_phone

pytestmark = [pytest.mark.dbtest, pytest.mark.asyncio]

_EMAIL = "ada@example.org"
_NAME = "ada"
_PHONE = "+8613800138000"
_SUBJECT = "subject-ada"
_STRANGER = "stranger@example.org"


async def _refused_password(http, identifier: str, address: str) -> None:
    """Two attempts from an address of its own, the second over the limit of one."""
    for status in (401, 429):
        refused = await http.post(
            "/v1/auth/login",
            json={"identifier": identifier, "password": "Wrong1Horse"},
            headers={"x-forwarded-for": address},
        )
        assert refused.status_code == status, refused.text


async def _refused_phone(http, address: str) -> None:
    for status in (400, 429):
        refused = await http.post(
            "/v1/auth/phone/login",
            json={"phone": _PHONE, "code": "000000"},
            headers={"x-forwarded-for": address},
        )
        assert refused.status_code == status, refused.text


async def _link(pool, account: str) -> None:
    """Give the account a login name, a phone number and the provider link."""
    issuer = "https://gateway.example"
    async with pool.acquire() as conn:
        await conn.executemany(
            "INSERT INTO agent_local_login_identities "
            "(account_id, kind, value, value_normalized, verified_at, verified_by) "
            "VALUES ($1, $2, $3, $4, NOW(), $5)",
            [
                (account, "login_name", "Ada", _NAME, "operator"),
                (account, "phone", _PHONE, _PHONE, "code"),
                (account, "provider", _SUBJECT, f"{issuer} {_SUBJECT}", "provider"),
            ],
        )


async def _unnamed(pool) -> set[str]:
    """The identifiers of the events that name no account."""
    async with pool.acquire() as conn:
        rows = await conn.fetch(
            "SELECT identifier FROM agent_local_login_events WHERE account_id IS NULL"
        )
    return {row["identifier"] for row in rows}


@pytest.mark.parametrize("way", ["erase", "purge"])
async def test_events_recorded_under_an_identifier_alone_go_with_the_account(
    env, pool, provider, monkeypatch, way
):
    _stretch_windows(monkeypatch, env.state.services.storage)
    _configure(
        **{
            "trust_proxy_headers": True,
            "accounts.sms_enabled": True,
            "accounts.signup_enabled": False,
            "accounts.login_per_15min": 1,
            "accounts.sms_verify_per_ip_hour": 1,
        }
    )
    use_services(env, sms_sender=lambda texts=_Texts(): texts)
    account = await make_account(env.state.services.storage, _EMAIL)
    await make_account(env.state.services.storage, _STRANGER)
    async with _browser(env) as http:
        closed = await _continue_with(http, provider, _SUBJECT)
        assert closed.status_code == 403, closed.text
        await _link(pool, account)
        await _refused_password(http, _EMAIL, "203.0.113.1")
        await _refused_password(http, "Ada", "203.0.113.2")
        await _refused_password(http, _STRANGER, "203.0.113.3")
        await _refused_phone(http, "203.0.113.4")
        assert await _unnamed(pool) == {
            _EMAIL,
            f"raw:{_NAME}",
            f"phone:{_PHONE}",
            f"provider:{_SUBJECT}",
            _STRANGER,
        }
        if way == "purge":
            done = await http.delete(
                "/v1/admin/accounts/login-events", params={"account_id": account}, headers=_ADMIN
            )
        else:
            assert (await _admin(http, env, account, "delete")).status_code == 200
            await finish_termination(env.state.services.storage, account)
            done = await http.post(
                f"/v1/admin/accounts/{account}/erase", json={"confirm": account}, headers=_ADMIN
            )
        assert done.status_code == 200, done.text
    async with pool.acquire() as conn:
        left = await conn.fetch("SELECT identifier FROM agent_local_login_events")
    # The other account's two attempts: one names it, one was refused before the look-up.
    assert [row["identifier"] for row in left] == [_STRANGER, _STRANGER]


_TYPED = (
    "+8613800138000",
    "+86 138-0013-8000",
    "+86\u00a0138\u00a00013\u00a08000",
    "13800138000",
    "(138) 0013 8000",
)


@pytest.mark.parametrize(
    ("country", "left"),
    [
        ("86", set()),
        # Without a default country code a number typed without one is nobody's in particular.
        ("", {"raw:13800138000", "raw:(138) 0013 8000"}),
    ],
)
async def test_a_phone_number_typed_into_the_password_box_goes_with_the_account(
    env, pool, country, left
):
    _configure(**{"accounts.sms_default_country_code": country})
    storage = env.state.services.storage
    account = await make_account(storage, _EMAIL)
    await _link(pool, account)
    async with _browser(env) as http:
        for typed in (*_TYPED, "+8613800138001", "+1 380 013 8000"):
            refused = await http.post(
                "/v1/auth/login", json={"identifier": typed, "password": "Wrong1Horse"}
            )
            assert refused.status_code == 401, refused.text
    assert len(await _unnamed(pool)) == 7
    assert await storage.local_accounts.purge_login_events(account_id=account) == 5 - len(left)
    assert await _unnamed(pool) == {"raw:+8613800138001", "raw:+1 380 013 8000"} | left


async def test_any_space_a_phone_number_may_be_typed_with_is_matched(env, pool):
    """PostgreSQL's class of spaces is smaller than the one ``normalize_phone`` removes."""
    storage = env.state.services.storage
    account = await make_account(storage, _EMAIL)
    await _link(pool, account)
    spaces = [c for c in map(chr, range(1, sys.maxunicode + 1)) if re.match(r"\s", c)]
    assert "\u00a0" in spaces
    async with pool.acquire() as conn:
        await conn.executemany(
            "INSERT INTO agent_local_login_events (method, identifier, outcome, ip) "
            "VALUES ('password', $1, 'failure', '203.0.113.7')",
            [(f"raw:+86{space}13800138000",) for space in spaces],
        )
    assert all(normalize_phone(f"+86{space}13800138000") == _PHONE for space in spaces)
    await storage.local_accounts.purge_login_events(account_id=account)
    assert await _unnamed(pool) == set()


async def test_a_login_name_that_reads_as_the_accounts_phone_number_keeps_its_events(env, pool):
    _configure(**{"accounts.sms_default_country_code": "86"})
    storage = env.state.services.storage
    account = await make_account(storage, _EMAIL)
    await _link(pool, account)
    namesake = await make_account(storage, _STRANGER)
    async with pool.acquire() as conn:
        await conn.execute(
            "INSERT INTO agent_local_login_identities "
            "(account_id, kind, value, value_normalized, verified_at, verified_by) "
            "VALUES ($1, 'login_name', '13800138000', '13800138000', NOW(), 'operator')",
            namesake,
        )
    for typed in ("raw:13800138000", "raw:138 0013 8000"):
        await storage.local_accounts.record_login_event(
            account_id=None,
            method="password",
            identifier=typed,
            outcome="failure",
            failure_reason="rate_limited",
            ip="203.0.113.7",
            user_agent=None,
        )
    assert await storage.local_accounts.purge_login_events(account_id=account) == 1
    assert await _unnamed(pool) == {"raw:13800138000"}


_EVENTS = "/v1/admin/accounts/login-events"
_DAY = timedelta(days=1)


async def _record(pool, *times: datetime) -> None:
    async with pool.acquire() as conn:
        await conn.executemany(
            "INSERT INTO agent_local_login_events (method, identifier, outcome, ip, created_at) "
            "VALUES ('password', 'raw:nobody', 'failure', '203.0.113.7', $1)",
            [(time,) for time in times],
        )


async def _times(pool) -> set[datetime]:
    async with pool.acquire() as conn:
        rows = await conn.fetch("SELECT created_at FROM agent_local_login_events")
    return {row["created_at"] for row in rows}


async def _purges(pool) -> list[tuple[bool, dict]]:
    async with pool.acquire() as conn:
        rows = await conn.fetch(
            "SELECT success, details FROM agent_admin_audit_log "
            "WHERE action = 'agent.local_login_events.purge' ORDER BY id"
        )
    return [(row["success"], json.loads(row["details"])) for row in rows]


async def test_events_are_deleted_by_the_moment_they_were_counted_by(env, pool):
    """What grows old between the question and the answer stays, and so does the moment itself."""
    before = datetime.now(UTC).replace(microsecond=0) - 90 * _DAY
    account = await make_account(env.state.services.storage, _EMAIL)
    oldest, just_older = before - 300 * _DAY, before - timedelta(microseconds=1)
    kept = {before, before + timedelta(seconds=1), before + 80 * _DAY}
    await _record(pool, oldest, just_older, *kept)
    async with pool.acquire() as conn:
        await conn.execute(
            "UPDATE agent_local_login_events SET account_id = $1 WHERE created_at = $2",
            account,
            oldest,
        )
    # The browser names a midnight of its own time zone.
    asked = before.astimezone(timezone(timedelta(hours=8))).isoformat()
    async with _browser(env) as http:
        counted = await http.get(_EVENTS, params={"before": asked}, headers=_ADMIN)
        assert counted.status_code == 200, counted.text
        answer = counted.json()
        assert (answer["count"], datetime.fromisoformat(answer["oldest_at"])) == (2, oldest)
        assert datetime.fromisoformat(answer["before"]) == before
        assert await _purges(pool) == []
        await _record(pool, before + timedelta(seconds=2))
        done = await http.delete(_EVENTS, params={"before": answer["before"]}, headers=_ADMIN)
        assert (done.status_code, done.json()) == (200, {"deleted": 2})
        assert await _times(pool) == kept | {before + timedelta(seconds=2)}
        assert await _purges(pool) == [(True, {"before": before.isoformat(), "deleted": 2})]
        again = await http.get(_EVENTS, params={"before": asked}, headers=_ADMIN)
    # The oldest of all is named also where none is old enough.
    assert again.json()["count"] == 0
    assert datetime.fromisoformat(again.json()["oldest_at"]) == before


async def test_without_events_there_is_no_oldest_one(env):
    before = (datetime.now(UTC) - 2 * _DAY).isoformat()
    async with _browser(env) as http:
        counted = await http.get(_EVENTS, params={"before": before}, headers=_ADMIN)
    assert (counted.json()["count"], counted.json()["oldest_at"]) == (0, None)


async def test_a_page_opened_before_the_update_still_deletes_by_a_number_of_days(env, pool):
    now = datetime.now(UTC)
    await _record(pool, now - 31 * _DAY, now - 29 * _DAY)
    async with _browser(env) as http:
        done = await http.delete(_EVENTS, params={"older_than_days": 30}, headers=_ADMIN)
    assert (done.status_code, done.json()) == (200, {"deleted": 1})
    assert await _times(pool) == {now - 29 * _DAY}
    [(success, details)] = await _purges(pool)
    assert success and details["deleted"] == 1
    named = datetime.fromisoformat(details["before"])
    assert now - 30 * _DAY <= named <= datetime.now(UTC) - 30 * _DAY


async def test_a_day_of_23_hours_can_be_the_last_one_kept(env, pool):
    """Where the clocks change, the start of yesterday is 23 hours before the start of today."""
    now = datetime.now(UTC)
    before = now - 23 * _DAY / 24
    await _record(pool, before - _DAY / 24, before + _DAY / 24)
    params = {"before": before.isoformat()}
    async with _browser(env) as http:
        counted = await http.get(_EVENTS, params=params, headers=_ADMIN)
        assert counted.status_code == 200, counted.text
        purged = await http.delete(_EVENTS, params=params, headers=_ADMIN)
        assert purged.status_code == 200, purged.text
    assert len(await _times(pool)) == 1


async def test_a_purge_that_does_not_say_exactly_what_to_delete_is_refused(env, pool):
    now = datetime.now(UTC)
    await _record(pool, now - 400 * _DAY, now - _DAY / 2)
    ago = (now - 90 * _DAY).isoformat()
    refused = [
        ({}, 400),
        ({"before": ago, "older_than_days": 90}, 400),
        ({"before": ago, "account_id": "01NOBODY"}, 400),
        ({"older_than_days": 90, "account_id": "01NOBODY"}, 400),
        # The last day, and a day that has not come.
        ({"before": (now - _DAY / 2).isoformat()}, 400),
        ({"before": (now + 90 * _DAY).isoformat()}, 400),
        ({"before": (now - 90 * _DAY).replace(tzinfo=None).isoformat()}, 422),
        # Past the years that UTC holds.
        ({"before": "0001-01-01T00:00:00+14:00"}, 422),
        ({"older_than_days": 0}, 422),
    ]
    async with _browser(env) as http:
        for params, status in refused:
            answer = await http.delete(_EVENTS, params=params, headers=_ADMIN)
            assert answer.status_code == status, (params, answer.text)
            if status == 400:
                assert answer.json()["detail"]["error"]["type"] == "invalid_purge"
        soon = await http.get(_EVENTS, params={"before": now.isoformat()}, headers=_ADMIN)
        assert soon.status_code == 400
        assert (await http.get(_EVENTS, headers=_ADMIN)).status_code == 422
        for method in ("GET", "DELETE"):
            stranger = await http.request(method, _EVENTS, params={"before": ago})
            assert stranger.status_code in {401, 403}
    assert len(await _times(pool)) == 2
    assert await _purges(pool) == []

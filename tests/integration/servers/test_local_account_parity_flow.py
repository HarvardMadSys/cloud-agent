"""Account features end to end: HTTP, real Postgres, mail and texts in memory."""

from __future__ import annotations

import re
from typing import Any

import pytest
import pytest_asyncio
from httpx import ASGITransport, AsyncClient
from starlette.requests import Request
from tests.support.local_accounts import (
    LOCAL_SECRET,
    PASSWORD,
    make_account,
)
from tests.support.saved_settings import adopt_settings, save_settings
from tests.support.services import use_services
from tests.support.teams import join, new_team

from cloud_agent import settings
from cloud_agent.accounts import config, tokens
from cloud_agent.api import _owner_auth, auth, auth_phone
from cloud_agent.application.accounts import phone_accounts
from cloud_agent.application.accounts.account_broadcasts import send_due_broadcasts
from cloud_agent.application.accounts.owner_termination import enforce_ended_access
from cloud_agent.deployment import site_content
from cloud_agent.deployment.bootstrap_admin import create_account
from cloud_agent.storage.assembly import Storage

pytestmark = [pytest.mark.dbtest, pytest.mark.asyncio]

_ADMIN_TOKEN = "admin-token-for-tests-0123456789abcdef"
_ADMIN = {"authorization": f"Bearer {_ADMIN_TOKEN}"}
_WEB = "https://agents.example/agents"
_COOKIE = "__Host-cloud_agent_local_session"


class _Mailer:
    def __init__(self) -> None:
        self.configured = True
        self.carries_codes = True
        self.sent: list[Any] = []

    async def send(self, mail: Any) -> bool:
        self.sent.append(mail)
        return True

    def last(self, kind: str) -> Any:
        return next(mail for mail in reversed(self.sent) if mail.kind == kind)

    def token(self, kind: str) -> str:
        match = re.search(r"#token=([A-Za-z0-9_-]{43})$", self.last(kind).link)
        assert match, self.last(kind).link
        return match.group(1)


class _Texts:
    configured = True

    def __init__(self) -> None:
        self.sent: list[tuple[str, str]] = []

    def send_code(self, phone: str, code: str) -> bool:
        self.sent.append((phone, code))
        return True

    def code_for(self, phone: str) -> str:
        return next(code for number, code in reversed(self.sent) if number == phone)


@pytest_asyncio.fixture
async def env(pool, monkeypatch):
    monkeypatch.setenv(config.ENV_LOCAL_SESSION_SECRET, LOCAL_SECRET)
    monkeypatch.setenv(config.ENV_WEB_BASE_URL, _WEB)
    monkeypatch.setenv("ADMIN_TOKEN", _ADMIN_TOKEN)
    config._derived.cache_clear()
    from cloud_agent.app import create_app

    app = create_app()
    storage = Storage(pool)
    use_services(
        app, storage=storage, account_mailer=_Mailer(), sms_sender=lambda texts=_Texts(): texts
    )
    yield app


def _client(app) -> AsyncClient:
    # A browser on the internet: a loopback peer is a proxy's, and keys no
    # per-address window.
    return AsyncClient(
        transport=ASGITransport(app=app, client=("203.0.113.9", 40001)),
        base_url="https://test",
        follow_redirects=False,
    )


async def _login(http: AsyncClient, identifier: str, password: str = PASSWORD) -> Any:
    return await http.post("/v1/auth/login", json={"identifier": identifier, "password": password})


async def _version(app, account_id: str) -> int:
    record = await app.state.services.storage.local_accounts.get_account(account_id)
    assert record is not None
    return record.version


async def _admin(http: AsyncClient, app, account_id: str, action: str, **extra: Any) -> Any:
    return await http.patch(
        f"/v1/admin/accounts/{account_id}",
        json={"action": action, "expected_version": await _version(app, account_id), **extra},
        headers=_ADMIN,
    )


async def test_a_login_name_account_signs_in_without_any_email(env):
    account_id = await create_account(
        env.state.services.storage,
        email=None,
        login_name="ops",
        password=PASSWORD,
        admin=False,
    )
    async with _client(env) as http:
        wrong = await _login(http, "ops", "Wrong1Horse")
        assert wrong.status_code == 401
        signed_in = await _login(http, " OPS ")
        assert signed_in.status_code == 200, signed_in.text
        assert signed_in.json()["identity"]["label"] == "ops"
        assert signed_in.json()["agent_access"]["allowed"] is True
        account = await http.get("/v1/auth/account")
        assert account.json()["login_name"] == "ops" and account.json()["email"] is None
        assert account_id == signed_in.json()["id"]


async def test_first_run_setup_creates_the_administrator_once(env):
    accounts = env.state.services.storage.local_accounts
    async with _client(env) as http:
        assert (await http.get("/v1/auth/options")).json()["setup_required"] is True
        code = await accounts.setup_code("AAAA-BBBB-CCCC")
        body = {"setup_code": "WRONG", "login_name": "root", "password": PASSWORD}
        assert (await http.post("/v1/auth/setup/admin", json=body)).status_code == 403
        body["setup_code"] = code.lower()
        created = await http.post("/v1/auth/setup/admin", json=body)
        assert created.status_code == 200, created.text
        assert created.json()["agent_access"]["permissions"] == ["agent.use", "agent.admin"]
        listed = await http.get("/v1/admin/accounts")
        assert listed.status_code == 200
        assert (await http.post("/v1/auth/setup/admin", json=body)).status_code == 409
        assert (await http.get("/v1/auth/options")).json()["setup_required"] is False


async def test_two_accounts_share_a_browser_and_a_tab_left_on_one_never_acts_as_the_other(env):
    storage = env.state.services.storage
    first = await make_account(storage, "first@example.edu", admission="approved")
    second = await make_account(storage, "second@example.edu", admission="approved")
    async with _client(env) as http:
        assert (await _login(http, "first@example.edu")).status_code == 200
        first_cookie = http.cookies[_COOKIE]
        assert (await _login(http, "second@example.edu")).status_code == 200
        assert http.cookies[_COOKIE] != first_cookie
        chooser = (await http.get("/v1/auth/accounts")).json()
        assert [(a["id"], a["active"]) for a in chooser["accounts"]] == [
            (first, False),
            (second, True),
        ]
        # The old cookie value no longer names the browser.
        stale = await http.get("/v1/session/me", cookies={_COOKIE: first_cookie})
        assert stale.status_code == 401
        pinned = await http.get("/v1/session/me", headers={"x-agent-account": first})
        assert pinned.status_code == 409
        assert pinned.json()["detail"]["error"]["type"] == "account_switched"

        cookie = f"{_COOKIE}={http.cookies[_COOKIE]}".encode()
        stream = Request(
            {
                "type": "http",
                "method": "GET",
                "path": "/",
                "headers": [(b"cookie", cookie)],
                "app": env,
            }
        )
        _owner_auth.LOCAL_STREAM_RECHECK_S, kept = 0.0, _owner_auth.LOCAL_STREAM_RECHECK_S
        try:
            still_second = _owner_auth.owner_stream_guard(stream, second)
            assert await still_second()
            switched = await http.post("/v1/auth/switch", json={"account_id": first})
            assert switched.status_code == 200 and switched.json()["id"] == first
            # A stream opened for the second account ends; it never becomes the first's.
            assert not await still_second()
        finally:
            _owner_auth.LOCAL_STREAM_RECHECK_S = kept
        assert (await http.get("/v1/session/me")).json()["id"] == first

        removed = await http.delete(f"/v1/auth/accounts/{second}")
        assert [a["id"] for a in removed.json()["accounts"]] == [first]
        assert (await http.post("/v1/session/logout")).status_code == 200
        assert (await http.get("/v1/session/me")).status_code == 401


async def test_a_full_browser_refuses_a_sixth_account_but_not_a_member_signing_in_again(env):
    storage = env.state.services.storage
    emails = [f"member{index}@example.edu" for index in range(6)]
    for email in emails:
        await make_account(storage, email)
    async with _client(env) as http:
        for email in emails[:5]:
            assert (await _login(http, email)).status_code == 200
        sixth = await _login(http, emails[5])
        assert sixth.status_code == 409
        assert sixth.json()["detail"]["error"]["type"] == "browser_full"
        assert (await _login(http, emails[0])).status_code == 200
        assert (await http.post("/v1/auth/logout-all", json={})).status_code == 200
        assert (await http.get("/v1/auth/accounts")).json()["accounts"] == []


async def test_a_recognized_browser_signs_in_while_its_address_is_locked_by_others(env):
    await make_account(env.state.services.storage, "owner@example.edu")
    async with _client(env) as owner, _client(env) as stranger:
        assert (await _login(owner, "owner@example.edu")).status_code == 200
        assert any(name.endswith("cloud_agent_device") for name in owner.cookies)
        await owner.post("/v1/session/logout")
        for _ in range(5):
            await _login(stranger, "owner@example.edu", "Wrong1Horse")
        assert (await _login(stranger, "owner@example.edu")).status_code == 429
        # Same address, but the owner's browser has its own window.
        assert (await _login(owner, "owner@example.edu")).status_code == 200


async def test_changing_the_password_keeps_this_browser_and_signs_out_every_other(env):
    await make_account(env.state.services.storage, "change@example.edu")
    async with _client(env) as here, _client(env) as there:
        assert (await _login(here, "change@example.edu")).status_code == 200
        assert (await _login(there, "change@example.edu")).status_code == 200
        wrong = await here.post(
            "/v1/auth/account/password",
            json={"old_password": "Wrong1Horse", "new_password": "Another1Horse"},
        )
        assert wrong.json()["detail"]["error"]["type"] == "wrong_password"
        same = await here.post(
            "/v1/auth/account/password",
            json={"old_password": PASSWORD, "new_password": PASSWORD},
        )
        assert same.json()["detail"]["error"]["type"] == "same_password"
        changed = await here.post(
            "/v1/auth/account/password",
            json={"old_password": PASSWORD, "new_password": "Another1Horse"},
        )
        assert changed.status_code == 200, changed.text
        assert (await here.get("/v1/session/me")).status_code == 200
        assert (await there.get("/v1/session/me")).status_code == 401
        assert env.state.services.account_mailer.last("password_changed").to == "change@example.edu"
        assert (await _login(there, "change@example.edu", "Another1Horse")).status_code == 200


async def test_a_new_email_takes_effect_only_from_its_link_and_the_old_one_is_told(env):
    await make_account(env.state.services.storage, "old@example.edu")
    mailer = env.state.services.account_mailer
    async with _client(env) as http:
        assert (await _login(http, "old@example.edu")).status_code == 200
        unproven = await http.post(
            "/v1/auth/account/email", json={"email": "new@example.edu", "password": "Wrong1Horse"}
        )
        assert unproven.json()["detail"]["error"]["type"] == "wrong_password"
        assert not any(mail.kind == "bind_email" for mail in mailer.sent)
        blocked = await http.post(
            "/v1/auth/account/email", json={"email": "x@mailinator.com", "password": PASSWORD}
        )
        assert blocked.json()["detail"]["error"]["type"] == "email_domain_blocked"
        asked = await http.post(
            "/v1/auth/account/email", json={"email": "New@Example.edu", "password": PASSWORD}
        )
        assert asked.json() == {"email": "New@example.edu", "email_verified": False}
        assert mailer.last("bind_email").to == "New@example.edu"
        assert (await http.get("/v1/auth/account")).json()["email"] == "old@example.edu"
        token = mailer.token("bind_email")
        assert (await http.post("/v1/auth/verify-email", json={"token": token})).status_code == 200
        assert (await http.get("/v1/auth/account")).json()["email"] == "New@example.edu"
        changed = mailer.last("email_changed")
        assert (changed.to, changed.details["new_email"]) == ("old@example.edu", "New@example.edu")
        assert (await _login(http, "old@example.edu")).status_code == 401
        replay = await http.post("/v1/auth/verify-email", json={"token": token})
        assert replay.status_code == 400


async def test_a_binding_link_proves_the_address_only_for_the_account_that_asked(env):
    """AUTH-3: the holder of an address another account asked to bind never proves it for them.

    The link is refused but in a browser signed in to that account or with its
    password, and a refusal leaves it as it was.
    """
    await make_account(env.state.services.storage, "asker@example.edu")
    mailer = env.state.services.account_mailer
    async with _client(env) as asker, _client(env) as holder, _client(env) as elsewhere:
        assert (await _login(asker, "asker@example.edu")).status_code == 200
        asked = await asker.post(
            "/v1/auth/account/email", json={"email": "held@example.edu", "password": PASSWORD}
        )
        assert asked.status_code == 200, asked.text
        token = mailer.token("bind_email")
        refused = await holder.post("/v1/auth/verify-email", json={"token": token})
        assert refused.status_code == 403
        assert refused.json()["detail"]["error"]["type"] == "verification_needs_password"
        guessed = await holder.post(
            "/v1/auth/verify-email", json={"token": token, "password": "Holder1Pass"}
        )
        assert guessed.json()["detail"]["error"]["type"] == "wrong_password"
        assert (await asker.get("/v1/auth/account")).json()["email"] == "asker@example.edu"
        # The account's owner, in a browser not signed in to it, gives its password.
        bound = await elsewhere.post(
            "/v1/auth/verify-email", json={"token": token, "password": PASSWORD}
        )
        assert bound.status_code == 200, bound.text
        assert (await asker.get("/v1/auth/account")).json()["email"] == "held@example.edu"


async def test_deleting_the_account_stops_everything_and_an_administrator_can_resume_it(env):
    storage = env.state.services.storage
    account_id = await make_account(storage, "leaving@example.edu", admission="approved")
    await make_account(storage, "boss@example.edu", admission="approved", admin=True)
    async with _client(env) as http, _client(env) as boss:
        assert (await _login(boss, "boss@example.edu")).status_code == 200
        refused = await boss.post(
            "/v1/auth/account/delete", json={"confirm": "boss@example.edu", "password": PASSWORD}
        )
        assert refused.json()["detail"]["error"]["type"] == "self_delete_refused"
        assert (await _login(http, "leaving@example.edu")).status_code == 200
        mismatch = await http.post(
            "/v1/auth/account/delete", json={"confirm": "someone@example.edu", "password": PASSWORD}
        )
        assert mismatch.json()["detail"]["error"]["type"] == "confirmation_mismatch"
        deleted = await http.post(
            "/v1/auth/account/delete", json={"confirm": "LEAVING@example.edu", "password": PASSWORD}
        )
        assert deleted.status_code == 200, deleted.text
        assert (await http.get("/v1/session/me")).status_code == 401
        again = await _login(http, "leaving@example.edu")
        assert again.json()["detail"]["error"]["type"] == "account_deleted"
        assert env.state.services.account_mailer.last("account_deleted").to == "leaving@example.edu"
        await enforce_ended_access(storage)
        resumed = await _admin(http, env, account_id, "resume")
        assert resumed.status_code == 200, resumed.text
        assert (resumed.json()["status"], resumed.json()["waitlist"]["status"]) == (
            "active",
            "revoked",
        )
        back = await _login(http, "leaving@example.edu")
        assert back.status_code == 200 and back.json()["agent_access"]["allowed"] is False


async def test_both_sign_ups_need_every_statement_of_the_deployment(env, monkeypatch, tmp_path):
    monkeypatch.setenv("AGENT_LOCAL_SMS_ENABLED", "true")
    monkeypatch.setenv("AGENT_LOCAL_SIGNUP_RATE_LIMIT_PER_HOUR", "20")
    monkeypatch.setattr(site_content, "SITE_CONTENT_DIR", tmp_path)
    statements = "- {id: age, label: I am an adult.}\n- {id: research, label: I take part.}\n"
    (tmp_path / "confirmations.yaml").write_text(statements)
    phone = "+8613800138000"
    async with _client(env) as http:
        options = (await http.get("/v1/auth/options")).json()
        assert [item["id"] for item in options["signup_confirmations"]] == ["age", "research"]
        await http.post("/v1/auth/phone/code", json={"phone": phone, "purpose": "signup"})
        code = env.state.services.sms_sender().code_for(phone)
        for path, body, created in (
            ("/v1/auth/signup", {"email": "consents@example.edu", "password": PASSWORD}, 200),
            ("/v1/auth/phone/signup", {"phone": phone, "code": code}, 201),
        ):
            sent = {**body, "accepted_tos": True}
            for partial in ({}, {"accepted_confirmations": ["age"]}):
                refused = await http.post(path, json={**sent, **partial})
                assert refused.status_code == 400
                assert refused.json()["detail"]["error"]["type"] == "confirmations_required"
            sent["accepted_confirmations"] = ["age", "research"]
            assert (await http.post(path, json=sent)).status_code == created


async def test_phone_sign_up_sign_in_and_binding_through_a_fake_provider(env, pool, monkeypatch):
    monkeypatch.setenv("AGENT_LOCAL_SMS_ENABLED", "true")
    monkeypatch.setenv("AGENT_LOCAL_SMS_SEND_COOLDOWN_S", "60")
    texts = env.state.services.sms_sender()
    phone = "+8613800138000"
    async with _client(env) as http:
        options = (await http.get("/v1/auth/options")).json()
        assert options["phone"]["enabled"] is True
        sent = await http.post("/v1/auth/phone/code", json={"phone": phone, "purpose": "signup"})
        assert sent.status_code == 200
        no_terms = await http.post(
            "/v1/auth/phone/signup", json={"phone": phone, "code": texts.code_for(phone)}
        )
        assert no_terms.json()["detail"]["error"]["type"] == "tos_required"
        created = await http.post(
            "/v1/auth/phone/signup",
            json={"phone": phone, "code": texts.code_for(phone), "accepted_tos": True},
        )
        assert created.status_code == 201 and created.json()["requires_approval"] is True
        # A number that has an account and one that has none answer alike.
        for number in (phone, "+8613800138111"):
            first = await http.post(
                "/v1/auth/phone/code", json={"phone": number, "purpose": "login"}
            )
            second = await http.post(
                "/v1/auth/phone/code", json={"phone": number, "purpose": "login"}
            )
            assert (first.status_code, second.status_code) in ((200, 429), (429, 429))
        async with pool.acquire() as conn:
            await conn.execute(
                "UPDATE agent_local_phone_codes SET created_at = NOW() - INTERVAL '2 minutes'"
            )
        assert (
            await http.post("/v1/auth/phone/code", json={"phone": phone, "purpose": "login"})
        ).status_code == 200
        assert texts.sent[-1][0] == phone
        signed_in = await http.post(
            "/v1/auth/phone/login", json={"phone": phone, "code": texts.code_for(phone)}
        )
        assert signed_in.status_code == 200, signed_in.text
        assert signed_in.json()["identity"]["phone"] == phone
        replay = await http.post(
            "/v1/auth/phone/login", json={"phone": phone, "code": texts.code_for(phone)}
        )
        assert replay.json()["detail"]["error"]["type"] == "invalid_code"

    await make_account(env.state.services.storage, "binder@example.edu")
    async with _client(env) as http:
        assert (await _login(http, "binder@example.edu")).status_code == 200
        other = "+8613800138222"
        async with pool.acquire() as conn:
            await conn.execute(
                "UPDATE agent_local_phone_codes SET created_at = NOW() - INTERVAL '2 minutes'"
            )
        # Another account's number: no code is sent, and none binds it, even
        # with the owner's proof.
        before = len(texts.sent)
        await http.post("/v1/auth/phone/code", json={"phone": phone, "purpose": "bind"})
        assert len(texts.sent) == before
        taken = await http.post(
            "/v1/auth/account/phone", json={"phone": phone, "code": "123456", "password": PASSWORD}
        )
        assert taken.json()["detail"]["error"]["type"] == "invalid_code"
        await http.post("/v1/auth/phone/code", json={"phone": other, "purpose": "bind"})
        bound = await http.post(
            "/v1/auth/account/phone",
            json={"phone": other, "code": texts.code_for(other), "password": PASSWORD},
        )
        assert bound.status_code == 200 and bound.json()["phone"] == other


_NUMBER = "+8613800138000"
_NOBODY = "+8613800138999"


async def _phone_account(env, phone: str = _NUMBER) -> str:
    account_id = tokens.new_account_id()
    assert await env.state.services.storage.local_accounts.create_phone_account(
        account_id=account_id, phone=phone, user_name=None, tos_accepted=True, purpose=None
    )
    return account_id


async def _ask(http: AsyncClient, phone: str, purpose: str = "login") -> Any:
    return await http.post("/v1/auth/phone/code", json={"phone": phone, "purpose": purpose})


async def _phone_login(http: AsyncClient, phone: str, code: str) -> Any:
    return await http.post("/v1/auth/phone/login", json={"phone": phone, "code": code})


async def _cool_down(pool) -> None:
    """Move past the wait between two codes to one number."""
    async with pool.acquire() as conn:
        await conn.execute(
            "UPDATE agent_local_phone_codes SET created_at = NOW() - INTERVAL '2 minutes'"
        )


async def _phone_events(pool) -> list[tuple[str | None, str | None]]:
    async with pool.acquire() as conn:
        rows = await conn.fetch(
            "SELECT account_id, failure_reason FROM agent_local_login_events "
            "WHERE method = 'phone' ORDER BY id"
        )
    return [(row["account_id"], row["failure_reason"]) for row in rows]


@pytest.fixture
def phone_on(monkeypatch):
    monkeypatch.setenv("AGENT_LOCAL_SMS_ENABLED", "true")
    # Windows of months, so no test straddles the edge of one.
    monkeypatch.setattr(auth, "FIFTEEN_MIN", 10**7)
    monkeypatch.setattr(auth_phone, "FIFTEEN_MIN", 10**7)
    monkeypatch.setattr(phone_accounts, "HOUR_S", 10**7)
    monkeypatch.setattr(phone_accounts, "DAY_S", 10**7)


@pytest.mark.usefixtures("phone_on")
async def test_code_requests_refused_by_the_cooldown_use_up_no_send_limit(env, pool):
    await _phone_account(env)
    async with _client(env) as http:
        assert (await _ask(http, _NUMBER)).status_code == 200
        # More refusals than the number may be sent codes in a day.
        assert [(await _ask(http, _NUMBER)).status_code for _ in range(11)] == [429] * 11
        await _cool_down(pool)
        assert (await _ask(http, _NUMBER)).status_code == 200
    assert len(env.state.services.sms_sender().sent) == 2


@pytest.mark.usefixtures("phone_on")
async def test_a_number_over_its_send_limit_answers_alike_and_keeps_its_open_code(env, pool):
    await _phone_account(env)
    answers = []
    async with _client(env) as http:
        for number in (_NUMBER, _NOBODY):
            statuses = []
            for _ in range(6):
                asked = await _ask(http, number)
                statuses.append(asked.status_code)
                await _cool_down(pool)
            answers.append((statuses, asked.json()))
        assert answers[0] == answers[1]
        assert answers[0][0] == [200] * 5 + [429]
        code = env.state.services.sms_sender().code_for(_NUMBER)
        assert (await _phone_login(http, _NUMBER, code)).status_code == 200


@pytest.mark.usefixtures("phone_on")
async def test_guesses_before_any_code_was_asked_for_do_not_lock_the_number_out(env, pool):
    account_id = await _phone_account(env)
    async with _client(env) as http:
        guesses = [(await _phone_login(http, _NUMBER, "000000")).status_code for _ in range(12)]
        assert guesses == [400] * 12
        # Nor does each leave a row in the sign-in history.
        assert await _phone_events(pool) == [(account_id, "invalid_code")]
        assert (await _ask(http, _NUMBER)).status_code == 200
        code = env.state.services.sms_sender().code_for(_NUMBER)
        assert (await _phone_login(http, _NUMBER, code)).status_code == 200


@pytest.mark.usefixtures("phone_on")
async def test_guesses_once_a_code_was_asked_for_are_limited_alike_for_every_number(env):
    await _phone_account(env)
    answers = []
    async with _client(env) as http:
        for number in (_NUMBER, _NOBODY):
            assert (await _ask(http, number)).status_code == 200
            sent = [code for to, code in env.state.services.sms_sender().sent if to == number]
            wrong = "000000" if "000000" not in sent else "111111"
            answers.append(
                [(await _phone_login(http, number, wrong)).status_code for _ in range(12)]
            )
    assert answers == [[400] * 10 + [429] * 2] * 2


@pytest.mark.usefixtures("phone_on")
async def test_a_closed_accounts_number_answers_as_one_nobody_has(env):
    account_id = await _phone_account(env)
    async with _client(env) as http:
        assert (await _admin(http, env, account_id, "delete")).status_code == 200
        closed, unknown = await _ask(http, _NUMBER), await _ask(http, _NOBODY)
        assert (closed.status_code, closed.json()) == (unknown.status_code, unknown.json())
        assert closed.status_code == 200
        closed, unknown = await _ask(http, _NUMBER), await _ask(http, _NOBODY)
        assert closed.status_code == unknown.status_code == 429
        assert int(closed.headers["retry-after"]) <= 61
        guessed = [await _phone_login(http, number, "000000") for number in (_NUMBER, _NOBODY)]
        assert guessed[0].json() == guessed[1].json()
    assert env.state.services.sms_sender().sent == []


@pytest.mark.usefixtures("phone_on")
@pytest.mark.parametrize("purpose", ["login", "signup", "bind"])
async def test_every_number_is_answered_alike_before_a_text_goes_out(env, monkeypatch, purpose):
    await _phone_account(env)
    await make_account(env.state.services.storage, "binder@example.edu")
    steps: list[str] = []

    def refuse(phone: str, code: str) -> bool:
        steps.append("text")
        return False

    async def watched(scope: Any, receive: Any, send: Any) -> None:
        async def noted(message: Any) -> None:
            await send(message)
            if message.get("body"):
                steps.append("answer")

        await env(scope, receive, noted)

    monkeypatch.setattr(env.state.services.sms_sender(), "send_code", refuse)
    async with _client(watched) as http:
        assert (await _login(http, "binder@example.edu")).status_code == 200
        steps.clear()
        taken, free = await _ask(http, _NUMBER, purpose), await _ask(http, _NOBODY, purpose)
    assert (taken.status_code, taken.json()) == (free.status_code, free.json())
    assert taken.status_code == 200
    # One of the two numbers is sent a code, and only once its answer is out.
    assert steps in (["answer", "text", "answer"], ["answer", "answer", "text"])


@pytest.mark.usefixtures("phone_on")
async def test_failed_phone_sign_ins_are_in_the_accounts_history(env, pool):
    account_id = await _phone_account(env)
    async with _client(env) as http:
        assert (await _ask(http, _NUMBER)).status_code == 200
        code = env.state.services.sms_sender().code_for(_NUMBER)
        wrong = "000000" if code != "000000" else "111111"
        assert (await _phone_login(http, _NUMBER, wrong)).status_code == 400
        assert (await _admin(http, env, account_id, "suspend")).status_code == 200
        refused = await _phone_login(http, _NUMBER, code)
        assert refused.json()["detail"]["error"]["type"] == "account_suspended"
    assert await _phone_events(pool) == [
        (account_id, "invalid_code"),
        (account_id, "account_inactive"),
    ]


async def test_applying_from_the_waiting_list_tells_the_administrators_once(env, monkeypatch):
    monkeypatch.setenv("AGENT_LOCAL_SIGNUP_NOTIFY_EMAILS", "review@example.edu")
    account_id = await make_account(env.state.services.storage, "late@example.edu")

    def notices() -> list[tuple[str, str]]:
        sent = [
            mail
            for mail in env.state.services.account_mailer.sent
            if mail.kind == "new_application"
        ]
        return [(mail.to, mail.details["purpose"]) for mail in sent]

    async with _client(env) as http:
        assert (await _login(http, "late@example.edu")).status_code == 200
        for purpose in ("Thesis", "Asked again while waiting"):
            applied = await http.post("/v1/waitlist", json={"purpose": purpose})
            assert applied.json()["status"] == "pending"
        assert notices() == [("review@example.edu", "Thesis")]
        assert (await _admin(http, env, account_id, "reject")).status_code == 200
        await http.post("/v1/waitlist", json={"purpose": "Second try"})
        assert notices()[1:] == [("review@example.edu", "Second try")]


async def test_phone_sign_in_is_refused_until_switched_on(env):
    async with _client(env) as http:
        refused = await http.post(
            "/v1/auth/phone/code", json={"phone": "+8613800138000", "purpose": "signup"}
        )
        assert refused.status_code == 503
        assert refused.json()["detail"]["error"]["type"] == "phone_unavailable"


async def _sign_up(http: AsyncClient, email: str, **extra: Any) -> Any:
    return await http.post(
        "/v1/auth/signup",
        json={"email": email, "password": PASSWORD, "accepted_tos": True, **extra},
    )


async def test_the_domain_policy_approves_verified_accounts_from_listed_domains(env, monkeypatch):
    adopt_settings(monkeypatch, {})
    monkeypatch.setenv("AGENT_SETTINGS_ENCRYPTION_KEY", "settings-root-key-for-domain-tests-001")
    monkeypatch.setenv("AGENT_LOCAL_SIGNUP_APPROVAL", "domains")
    await settings.initialize_settings(env.state.services.storage.settings)
    mailer = env.state.services.account_mailer
    async with _client(env) as http:
        listed = await http.post(
            "/v1/admin/accounts/signup-domains", json={"domain": "*.lab.edu"}, headers=_ADMIN
        )
        assert listed.status_code == 201, listed.text
        assert (await _sign_up(http, "a@cs.lab.edu", use_case="Thesis")).status_code == 200
        token = mailer.token("verify_email")
        await http.post("/v1/auth/verify-email", json={"token": token})
        approved = await _login(http, "a@cs.lab.edu")
        assert approved.json()["agent_access"]["allowed"] is True
        assert (await _sign_up(http, "b@elsewhere.edu", use_case="Hobby")).status_code == 200
        await http.post("/v1/auth/verify-email", json={"token": mailer.token("verify_email")})
        waiting = await _login(http, "b@elsewhere.edu")
        assert waiting.json()["agent_access"]["allowed"] is False
        assert waiting.json()["waitlist"]["status"] == "pending"
        notices = [mail for mail in mailer.sent if mail.kind == "new_application"]
        assert len(notices) == 0  # no administrator has an address, none is configured


async def test_the_domain_policy_leaves_withdrawn_access_to_an_administrator(env, monkeypatch):
    storage, email = env.state.services.storage, "member@lab.edu"
    by_domain = {**settings.initial_settings(), "accounts.approval_policy": "domains"}
    account_id = await make_account(storage, email, admission="approved")
    await save_settings(storage, monkeypatch, by_domain)
    async with _client(env) as http:
        assert (await _admin(http, env, account_id, "revoke")).status_code == 200
        await enforce_ended_access(storage)
        assert (await _login(http, email)).status_code == 200
        applied = await http.post("/v1/waitlist", json={"purpose": "Thesis"})
        assert applied.json()["status"] == "pending"
        await http.post("/v1/auth/forgot-password", json={"email": email})
        token = env.state.services.account_mailer.token("reset_password")
        body = {"token": token, "password": "Another1Horse"}
        assert (await http.post("/v1/auth/reset-password", json=body)).status_code == 200
        waiting = await _login(http, email, "Another1Horse")
        assert waiting.json()["agent_access"]["allowed"] is False
        assert (await _admin(http, env, account_id, "approve")).status_code == 200
        assert (await http.get("/v1/session/me")).json()["agent_access"]["allowed"] is True


async def test_sign_up_requires_the_terms_a_captcha_and_an_allowed_domain(env, monkeypatch):
    async with _client(env) as http:
        terms = await http.post(
            "/v1/auth/signup", json={"email": "t@example.edu", "password": PASSWORD}
        )
        assert terms.json()["detail"]["error"]["type"] == "tos_required"
        blocked = await _sign_up(http, "t@mailinator.com")
        assert blocked.json()["detail"]["error"]["type"] == "email_domain_blocked"
        monkeypatch.setenv("AGENT_TURNSTILE_SECRET_KEY", "synthetic-secret")

        async def refuse(token: str | None, ip: str | None) -> bool:
            return False

        monkeypatch.setattr("cloud_agent.api.auth.verify_captcha", refuse)
        captcha = await _sign_up(http, "t@example.edu", turnstile_token="x")
        assert captcha.json()["detail"]["error"]["type"] == "captcha_failed"


async def test_without_smtp_sign_up_works_once_verification_is_off(env, monkeypatch):
    env.state.services.account_mailer.configured = False
    async with _client(env) as http:
        assert (await http.get("/v1/auth/config")).json()["signup_enabled"] is False
        monkeypatch.setenv("AGENT_LOCAL_SIGNUP_REQUIRE_EMAIL_VERIFICATION", "false")
        options = (await http.get("/v1/auth/options")).json()
        assert options["signup_enabled"] is True and options["email_delivery"] is False
        assert (await _sign_up(http, "nosmtp@example.edu")).status_code == 200
        assert (await _login(http, "nosmtp@example.edu")).status_code == 200
        forgot = await http.post("/v1/auth/forgot-password", json={"email": "nosmtp@example.edu"})
        assert forgot.status_code == 503


async def test_a_reclaim_takes_the_claimants_phone_so_it_no_longer_signs_in(env, pool, monkeypatch):
    """Finding 3: the claimant's phone signed in to the reclaimed, now proven, listed address."""
    monkeypatch.setenv("AGENT_LOCAL_SIGNUP_REQUIRE_EMAIL_VERIFICATION", "false")
    monkeypatch.setenv("AGENT_LOCAL_SMS_ENABLED", "true")
    monkeypatch.setenv("AGENT_LOCAL_ADMIN_EMAILS", "boss@example.edu")
    mailer = env.state.services.account_mailer
    texts = env.state.services.sms_sender()
    phone = "+8613800138333"
    async with _client(env) as claimant:
        assert (await _sign_up(claimant, "boss@example.edu")).status_code == 200
        assert (await _login(claimant, "boss@example.edu")).status_code == 200
        await claimant.post("/v1/auth/phone/code", json={"phone": phone, "purpose": "bind"})
        bound = await claimant.post(
            "/v1/auth/account/phone",
            json={"phone": phone, "code": texts.code_for(phone), "password": PASSWORD},
        )
        assert bound.status_code == 200, bound.text
    async with _client(env) as holder:
        await holder.post("/v1/auth/forgot-password", json={"email": "boss@example.edu"})
        reset = await holder.post(
            "/v1/auth/reset-password",
            json={"token": mailer.token("reset_password"), "password": "Holder1Pass"},
        )
        assert reset.json() == {"ok": True, "reclaimed": True}
    async with pool.acquire() as conn:
        # Past the wait between two codes to one number.
        await conn.execute(
            "UPDATE agent_local_phone_codes SET created_at = NOW() - INTERVAL '2 minutes'"
        )
    async with _client(env) as claimant:
        before = len(texts.sent)
        asked = await claimant.post(
            "/v1/auth/phone/code", json={"phone": phone, "purpose": "login"}
        )
        assert asked.status_code == 200
        # The number signs in to no account any more, so no code is sent to it.
        assert len(texts.sent) == before
        refused = await claimant.post(
            "/v1/auth/phone/login", json={"phone": phone, "code": texts.code_for(phone)}
        )
        assert refused.json()["detail"]["error"]["type"] == "invalid_code"
    async with _client(env) as holder:
        signed_in = await _login(holder, "boss@example.edu", "Holder1Pass")
        assert signed_in.json()["identity"].get("phone") is None
        assert signed_in.json()["agent_access"]["permissions"] == ["agent.use", "agent.admin"]


async def test_signing_up_again_with_an_unverified_address_ends_its_first_link(env):
    """Finding 3, verification on: the first sign-up's link would prove its password."""
    mailer = env.state.services.account_mailer
    async with _client(env) as http:
        assert (await _sign_up(http, "wanted@example.edu")).status_code == 200
        first_link = mailer.token("verify_email")
        again = await http.post(
            "/v1/auth/signup",
            json={"email": "wanted@example.edu", "password": "Holder1Pass", "accepted_tos": True},
        )
        assert again.json() == {"ok": True}
        refused = await http.post("/v1/auth/verify-email", json={"token": first_link})
        assert refused.json()["detail"]["error"]["type"] == "invalid_token"
        unverified = await _login(http, "wanted@example.edu")
        assert unverified.json()["detail"]["error"]["type"] == "email_not_verified"
        reset = await http.post(
            "/v1/auth/reset-password",
            json={"token": mailer.token("account_exists"), "password": "Holder1Pass"},
        )
        assert reset.status_code == 200, reset.text
        assert (await _login(http, "wanted@example.edu", "Holder1Pass")).status_code == 200


async def test_with_verification_off_a_listed_address_signed_up_by_anyone_stays_unprivileged(
    env, monkeypatch
):
    """Review N1: the no-SMTP setup and the administrator list together hand out nothing."""
    env.state.services.account_mailer.configured = False
    monkeypatch.setenv("AGENT_LOCAL_SIGNUP_REQUIRE_EMAIL_VERIFICATION", "false")
    monkeypatch.setenv("AGENT_LOCAL_ADMIN_EMAILS", "boss@example.edu")
    async with _client(env) as http:
        assert (await _sign_up(http, "boss@example.edu")).status_code == 200
        signed_in = await _login(http, "boss@example.edu")
        assert signed_in.status_code == 200
        assert signed_in.json()["agent_access"]["permissions"] == []


async def _administrators(http: AsyncClient) -> dict[str, bool]:
    """Each administrator, and whether the setting makes it one."""
    listed = await http.get("/v1/admin/accounts", params={"admin": True}, headers=_ADMIN)
    assert listed.status_code == 200, listed.text
    return {entry["id"]: entry["admin_by_setting"] for entry in listed.json()["accounts"]}


async def test_a_listed_administrator_keeps_administration_until_its_address_leaves_the_list(
    env, monkeypatch
):
    """Review N10: the list is authoritative, so withdrawing it while listed is refused."""
    monkeypatch.setenv("AGENT_LOCAL_ADMIN_EMAILS", "Lead@Example.edu")
    lead = await make_account(env.state.services.storage, "lead@example.edu")
    async with _client(env) as http:
        # Signing in promotes a listed address, whatever the case of the list.
        signed_in = await _login(http, "lead@example.edu")
        assert signed_in.status_code == 200, signed_in.text
        assert signed_in.json()["agent_access"]["permissions"] == ["agent.use", "agent.admin"]
        assert await _administrators(http) == {lead: True}
        for action in ("revoke_admin", "revoke"):
            refused = await _admin(http, env, lead, action)
            assert refused.status_code == 409, refused.text
            error = refused.json()["detail"]["error"]
            assert error["type"] == "listed_admin_address"
            assert "Remove the address from that list first" in error["message"]
        monkeypatch.setenv("AGENT_LOCAL_ADMIN_EMAILS", "")
        assert await _administrators(http) == {lead: False}
        assert (await _admin(http, env, lead, "revoke_admin")).status_code == 200
        assert await _administrators(http) == {}
        again = await _login(http, "lead@example.edu")
        assert again.json()["agent_access"]["permissions"] == ["agent.use"]


async def test_a_listed_address_is_told_of_before_its_account_is_an_administrator(env, monkeypatch):
    storage = env.state.services.storage
    boss = await make_account(storage, "boss@example.edu", admission="approved", admin=True)
    known = await make_account(storage, "known@example.edu", admission="approved")
    unproven = await make_account(storage, "unproven@example.edu", verified=False)
    left = await make_account(storage, "left@example.edu", admission="approved")
    await make_account(storage, "other@example.edu", admission="approved")
    monkeypatch.setenv(
        "AGENT_LOCAL_ADMIN_EMAILS",
        "Boss@example.edu, KNOWN@example.edu, unproven@example.edu, left@example.edu, "
        "nobody@example.edu, nobody@example.edu",
    )

    async def waiting(http: AsyncClient) -> tuple[dict[str, tuple[bool, str]], int]:
        answer = await http.get("/v1/admin/accounts/listed-administrators", headers=_ADMIN)
        assert answer.status_code == 200, answer.text
        body = answer.json()
        accounts = {a["id"]: (a["admin_by_setting"], a["status"]) for a in body["accounts"]}
        return accounts, body["without_account"]

    async with _client(env) as http:
        assert (await _admin(http, env, left, "delete")).status_code == 200
        others = {unproven: (False, "active"), left: (True, "deleted")}
        assert await waiting(http) == ({known: (True, "active"), **others}, 1)
        assert await _administrators(http) == {boss: True}
        assert (await _login(http, "known@example.edu")).status_code == 200
        assert await waiting(http) == (others, 1)
        assert await _administrators(http) == {boss: True, known: True}
        monkeypatch.setenv("AGENT_LOCAL_ADMIN_EMAILS", "")
        assert await waiting(http) == ({}, 0)
    async with _client(env) as http:
        assert (await _login(http, "other@example.edu")).status_code == 200
        refused = await http.get("/v1/admin/accounts/listed-administrators")
        assert refused.status_code == 403


async def test_administrators_search_annotate_mail_outcomes_and_erase(env):
    storage = env.state.services.storage
    mailer = env.state.services.account_mailer
    applicant = await make_account(storage, "applicant@example.edu", admission="pending")
    async with _client(env) as http:
        found = await http.get("/v1/admin/accounts", params={"q": "APPLICANT"}, headers=_ADMIN)
        assert [a["id"] for a in found.json()["accounts"]] == [applicant]
        assert found.json()["accounts"][0]["teams"] == []
        assert found.json()["counts"]["admission:pending"] == 1
        in_team = await http.get("/v1/admin/accounts", params={"team": "t-none"}, headers=_ADMIN)
        assert (in_team.status_code, in_team.json()["accounts"]) == (200, [])
        approved = await _admin(http, env, applicant, "approve")
        assert approved.status_code == 200
        assert mailer.last("approved").to == "applicant@example.edu"
        rejected_id = await make_account(storage, "rejected@example.edu", admission="pending")
        await _admin(http, env, rejected_id, "reject", reason="Not a lab member")
        assert mailer.last("rejected").details["reason"] == "Not a lab member"
        notes = await http.patch(
            f"/v1/admin/accounts/{applicant}/values",
            json={
                "admin_note": "Known collaborator",
                "suspension_message": "Contact the lab office.",
                "expected_version": await _version(env, applicant),
            },
            headers=_ADMIN,
        )
        assert notes.json()["admin_note"] == "Known collaborator"
        await _admin(http, env, applicant, "suspend")
        suspended = await _login(http, "applicant@example.edu")
        assert suspended.json()["detail"]["error"]["message"] == "Contact the lab office."
        events = await http.get(f"/v1/admin/accounts/{applicant}/login-events", headers=_ADMIN)
        assert events.json()["events"][0]["failure_reason"] == "account_inactive"
        purged = await http.delete(
            "/v1/admin/accounts/login-events", params={"account_id": applicant}, headers=_ADMIN
        )
        assert purged.json()["deleted"] >= 1
        await _admin(http, env, applicant, "delete")
        await enforce_ended_access(storage)
        mismatch = await http.post(
            f"/v1/admin/accounts/{applicant}/erase", json={"confirm": "wrong"}, headers=_ADMIN
        )
        assert mismatch.status_code == 400
        erased = await http.post(
            f"/v1/admin/accounts/{applicant}/erase", json={"confirm": applicant}, headers=_ADMIN
        )
        assert erased.status_code == 200, erased.text
        assert erased.json()["account"]["erased_at"] is not None
        assert (await _admin(http, env, applicant, "resume")).status_code == 409


async def test_an_account_has_an_address_of_its_own_with_its_last_activity(env):
    """Admin → Users: one account as the list shows it, and access withdrawn counted apart."""
    storage = env.state.services.storage
    member = await make_account(storage, "member@example.edu", admission="approved")
    async with _client(env) as http:
        assert (await _login(http, "member@example.edu")).status_code == 200
        # The member's own session is no administrator's.
        assert (await http.get(f"/v1/admin/accounts/{member}")).status_code == 403
        one = await http.get(f"/v1/admin/accounts/{member}", headers=_ADMIN)
        assert one.status_code == 200, one.text
        account = one.json()
        assert (account["id"], account["teams"]) == (member, [])
        # Signing in is all it has done.
        assert account["last_active_at"] == account["last_login_at"] is not None
        listed = await http.get("/v1/admin/accounts", params={"q": member}, headers=_ADMIN)
        assert listed.json()["accounts"] == [account]
        assert (await _admin(http, env, member, "revoke")).status_code == 200
        counts = (await http.get("/v1/admin/accounts", headers=_ADMIN)).json()["counts"]
        assert counts["admission:revoked,status:active"] == 1
        missing = await http.get("/v1/admin/accounts/01NOSUCHACCOUNT", headers=_ADMIN)
        assert missing.status_code == 404
        assert missing.json()["detail"]["error"]["type"] == "not_found"


async def test_an_account_page_lists_what_it_connected_and_suspension_keeps_it(env, monkeypatch):
    """Admin → Users → an account's page: its credentials, for administrators only, never a key."""
    from tests.support.model_connections import TEST_API_KEY, use_test_cipher, verified_connection

    use_test_cipher(monkeypatch)
    storage = env.state.services.storage
    member = await make_account(storage, "keys@example.edu", admission="approved")
    await verified_connection(storage, member, name="Lab key")
    path = f"/v1/admin/accounts/{member}/credentials"
    async with _client(env) as http:
        assert (await _login(http, "keys@example.edu")).status_code == 200
        assert (await http.get(path)).status_code == 403
        listed = await http.get(path, headers=_ADMIN)
        assert listed.status_code == 200, listed.text
        assert listed.headers["cache-control"] == "no-store"
        [key] = listed.json()["credentials"]
        assert (key["kind"], key["name"], key["provider"], key["identifier"]) == (
            "model_key",
            "Lab key",
            "https://provider.example/v1",
            None,
        )
        assert (key["enabled"], key["last_used_at"]) == (True, None)
        assert TEST_API_KEY not in listed.text
        # Suspension stops the account's work; what it connected stays stored.
        assert (await _admin(http, env, member, "suspend")).status_code == 200
        kept = await http.get(path, headers=_ADMIN)
        assert kept.json() == listed.json()
        missing = await http.get("/v1/admin/accounts/01NOSUCHACCOUNT/credentials", headers=_ADMIN)
        assert missing.status_code == 404
        assert missing.json()["detail"]["error"]["type"] == "not_found"


async def test_an_application_with_an_administrators_name_names_that_administrator(env, pool):
    """Admin → Users → review: the applicant signed up under a name an administrator has."""
    storage = env.state.services.storage
    lead = await make_account(storage, "lead@example.edu", admission="approved", admin=True)
    async with pool.acquire() as conn:
        await conn.execute(
            "UPDATE agent_local_accounts SET user_name = 'Grace Hopper' WHERE id = $1", lead
        )
    async with _client(env) as http:
        signed_up = await _sign_up(
            http, "grace@elsewhere.edu", user_name="grace hopper", use_case="Research"
        )
        assert signed_up.status_code == 200, signed_up.text
        waiting = await http.get("/v1/admin/accounts", params={"status": "pending"}, headers=_ADMIN)
        (applicant,) = waiting.json()["accounts"]
        assert applicant["same_name"] == {
            "total": 1,
            "accounts": [
                {
                    "id": lead,
                    "label": "lead@example.edu",
                    "provider_email": None,
                    "is_admin": True,
                }
            ],
        }
        one = await http.get(f"/v1/admin/accounts/{applicant['id']}", headers=_ADMIN)
        assert one.json()["same_name"] == applicant["same_name"]
        # Only an application waiting for review is compared.
        named = await http.get(f"/v1/admin/accounts/{lead}", headers=_ADMIN)
        assert named.json()["same_name"] is None


async def test_administrator_mail_previews_tests_and_sends_to_its_audience(env):
    storage = env.state.services.storage
    mailer = env.state.services.account_mailer
    await make_account(storage, "reader@example.edu", admission="approved")
    await make_account(storage, "waiter@example.edu", admission="pending")
    await make_account(storage, "sender@example.edu", admission="approved", admin=True)
    message = {
        "subject": "Upgrade tonight",
        "body_markdown": "Agent will be **down** for an hour. <script>x</script>",
        "target_statuses": ["active"],
        "target_admissions": ["approved"],
    }
    async with _client(env) as http:
        preview = await http.post("/v1/admin/account-mail/preview", json=message, headers=_ADMIN)
        assert preview.status_code == 200, preview.text
        assert preview.json()["recipient_count"] == 2
        assert "<strong>down</strong>" in preview.json()["html"]
        assert "<script>" not in preview.json()["html"]
        no_address = await http.post("/v1/admin/account-mail/test", json=message, headers=_ADMIN)
        assert no_address.json()["detail"]["error"]["type"] == "no_address"
        assert (await _login(http, "sender@example.edu")).status_code == 200
        tested = await http.post("/v1/admin/account-mail/test", json=message)
        assert tested.status_code == 200 and mailer.last("broadcast").to == "sender@example.edu"
        created = await http.post("/v1/admin/account-mail", json=message, headers=_ADMIN)
        assert created.status_code == 201 and created.json()["recipient_count"] == 2
        assert await send_due_broadcasts(storage, mailer) == 1
        delivered = {mail.to for mail in mailer.sent if mail.kind == "broadcast"}
        assert delivered == {"reader@example.edu", "sender@example.edu"}
        detail = await http.get(f"/v1/admin/account-mail/{created.json()['id']}", headers=_ADMIN)
        assert detail.json()["broadcast"]["status"] == "sent"
        cancel = await http.delete(f"/v1/admin/account-mail/{created.json()['id']}", headers=_ADMIN)
        assert cancel.status_code == 409


async def test_teams_of_a_deleted_owner_are_handed_over_before_it_is_erased(env, pool):
    """Review N3: the refusal names the team, and the administrator can act on it."""
    storage = env.state.services.storage
    owner = await make_account(storage, "team-owner@example.edu", admission="approved")
    member = await make_account(storage, "team-member@example.edu", admission="approved")
    async with pool.acquire() as conn, conn.transaction():
        await conn.execute(
            "INSERT INTO agent_teams (id, name, owner_user_id, created_by_user_id, "
            "create_request_key) VALUES ('team-lab', 'Lab', $1, $1, 'k')",
            owner,
        )
        await conn.execute(
            "INSERT INTO agent_team_members (team_id, user_id, role) VALUES "
            "('team-lab', $1, 'admin'), ('team-lab', $2, 'member')",
            owner,
            member,
        )
    async with _client(env) as http:
        assert (await _admin(http, env, owner, "delete")).status_code == 200
        await enforce_ended_access(storage)
        blocked = await http.post(
            f"/v1/admin/accounts/{owner}/erase", json={"confirm": owner}, headers=_ADMIN
        )
        assert blocked.status_code == 409
        assert blocked.json()["detail"]["error"]["type"] == "team_transfer_required"
        assert "Lab (team-lab)" in blocked.json()["detail"]["error"]["message"]
        teams = await http.get(f"/v1/admin/accounts/{owner}/teams", headers=_ADMIN)
        assert teams.json() == {
            "teams": [
                {
                    "id": "team-lab",
                    "name": "Lab",
                    "revision": 1,
                    "members": [
                        {"user_id": member, "role": "member", "label": "team-member@example.edu"}
                    ],
                    "ineligible_members": 0,
                }
            ]
        }
        handed = await http.post(
            f"/v1/admin/accounts/{owner}/teams/team-lab/transfer",
            json={"user_id": member},
            headers=_ADMIN,
        )
        assert handed.status_code == 200 and handed.json() == {"teams": []}
        erased = await http.post(
            f"/v1/admin/accounts/{owner}/erase", json={"confirm": owner}, headers=_ADMIN
        )
        assert erased.status_code == 200, erased.text
    team = await storage.teams.get_team(member, "team-lab")
    assert team.owner_user_id == member


@pytest.mark.parametrize("action", ["suspend", "revoke", "delete"])
async def test_a_closed_accounts_team_goes_only_to_a_member_who_can_use_agent(env, action):
    """A new owner who cannot act for the team would leave it stuck a second time."""
    storage = env.state.services.storage
    owner, member, other = [
        await make_account(storage, f"{name}@example.edu", admission="approved")
        for name in ("team-owner", "team-member", "team-other")
    ]
    team = await new_team(storage, owner=owner)
    for user in (member, other):
        await join(storage, team.id, user, owner=owner)
    async with _client(env) as http:
        for account, done in ((member, action), (owner, "delete")):
            assert (await _admin(http, env, account, done)).status_code == 200
        (listed,) = (await http.get(f"/v1/admin/accounts/{owner}/teams", headers=_ADMIN)).json()[
            "teams"
        ]
        assert [entry["user_id"] for entry in listed["members"]] == [other]
        assert listed["ineligible_members"] == 1
        transfer = f"/v1/admin/accounts/{owner}/teams/{team.id}/transfer"
        refused = await http.post(transfer, json={"user_id": member}, headers=_ADMIN)
        assert refused.status_code == 409, refused.text
        assert refused.json()["detail"]["error"]["type"] == "owner_not_admitted"
        handed = await http.post(transfer, json={"user_id": other}, headers=_ADMIN)
        assert handed.status_code == 200, handed.text
    assert (await storage.teams.get_team(other, team.id)).owner_user_id == other


async def test_a_team_only_closed_accounts_are_in_goes_with_the_last_of_them(env):
    """No member can take it over; erasing the other member lets its owner be erased."""
    storage = env.state.services.storage
    owner = await make_account(storage, "team-owner@example.edu", admission="approved")
    member = await make_account(storage, "team-member@example.edu", admission="approved")
    team = await new_team(storage, owner=owner)
    await join(storage, team.id, member, owner=owner)

    async def erase(http, account: str) -> Any:
        return await http.post(
            f"/v1/admin/accounts/{account}/erase", json={"confirm": account}, headers=_ADMIN
        )

    async with _client(env) as http:
        for account in (member, owner):
            assert (await _admin(http, env, account, "delete")).status_code == 200
        await enforce_ended_access(storage)
        listed = (await http.get(f"/v1/admin/accounts/{owner}/teams", headers=_ADMIN)).json()
        assert [(t["members"], t["ineligible_members"]) for t in listed["teams"]] == [([], 1)]
        blocked = await erase(http, owner)
        assert blocked.json()["detail"]["error"]["type"] == "team_transfer_required"
        for account in (member, owner):
            erased = await erase(http, account)
            assert erased.status_code == 200, erased.text
        assert erased.json()["deleted_teams"] == [team.id]


async def test_the_team_pages_say_when_its_owner_may_no_longer_use_agent(env, pool):
    """Admin → Users → Teams: a team whose owner was suspended says so, by the owner's account."""
    storage = env.state.services.storage
    owner = await make_account(storage, "lab-owner@example.edu", admission="approved")
    member = await make_account(storage, "lab-member@example.edu", admission="approved")
    async with pool.acquire() as conn, conn.transaction():
        await conn.execute(
            "INSERT INTO agent_teams (id, name, owner_user_id, created_by_user_id, "
            "create_request_key) VALUES ('team-lab', 'Lab', $1, $1, 'k')",
            owner,
        )
        await conn.execute(
            "INSERT INTO agent_team_members (team_id, user_id, role) VALUES "
            "('team-lab', $1, 'admin'), ('team-lab', $2, 'member')",
            owner,
            member,
        )
    async with _client(env) as http:

        async def owners() -> list[tuple[str, str | None]]:
            listed = await http.get("/v1/admin/teams", headers=_ADMIN)
            assert listed.status_code == 200, listed.text
            return [(team["id"], team["owner_standing"]) for team in listed.json()["teams"]]

        assert await owners() == [("team-lab", "active")]
        assert (await _admin(http, env, owner, "suspend")).status_code == 200
        assert (await _admin(http, env, member, "revoke")).status_code == 200
        assert await owners() == [("team-lab", "suspended")]
        page = await http.get("/v1/admin/teams/team-lab", headers=_ADMIN)
        assert page.json()["team"]["owner_standing"] == "suspended"
        assert [(m["user_id"], m["role"], m["standing"]) for m in page.json()["members"]] == [
            (owner, "owner", "suspended"),
            (member, "member", "access_withdrawn"),
        ]


async def test_mail_the_transport_would_refuse_is_refused_before_it_is_queued(env, monkeypatch):
    """Review N8: a Tencent SES template bound is reported at preview, not by every recipient."""
    await make_account(env.state.services.storage, "reader@example.edu", admission="approved")
    monkeypatch.setenv("AGENT_LOCAL_EMAIL_PROVIDER", "tencent_ses")
    monkeypatch.setenv("AGENT_TENCENT_SES_TEMPLATE_NOTICE", "7")
    short = {
        "subject": "Short",
        "body_markdown": "Back soon.",
        "target_statuses": ["active"],
        "target_admissions": ["approved"],
    }
    long = short | {"body_markdown": "A long update. " * 80}
    async with _client(env) as http:
        fits = await http.post("/v1/admin/account-mail/preview", json=short, headers=_ADMIN)
        assert fits.json()["delivery_problem"] is None
        preview = await http.post("/v1/admin/account-mail/preview", json=long, headers=_ADMIN)
        assert preview.status_code == 200 and preview.json()["recipient_count"] == 1
        assert "800 bytes" in preview.json()["delivery_problem"]
        created = await http.post("/v1/admin/account-mail", json=long, headers=_ADMIN)
        assert created.status_code == 422
        assert created.json()["detail"]["error"]["type"] == "undeliverable_message"
        listed = await http.get("/v1/admin/account-mail", headers=_ADMIN)
        assert listed.json()["total"] == 0
        # Review N7: a deleted account is no audience at all.
        deleted = await http.post(
            "/v1/admin/account-mail/preview",
            json=short | {"target_statuses": ["deleted"]},
            headers=_ADMIN,
        )
        assert deleted.status_code == 422

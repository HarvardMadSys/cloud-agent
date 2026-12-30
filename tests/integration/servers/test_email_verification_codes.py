"""The six-digit code in a verification mail, end to end over HTTP and real Postgres.

Whoever signs up on a laptop and reads the mail on a phone can type the code
on the laptop instead of opening the link there. The code proves the mailbox
as the link does, and the same people may use it (AUTH-3): the browser that
signed the account up, a browser signed in to it, or whoever gives its
password. It lives and dies with its link, and five checks end it. An
account may enter twenty wrong codes in its life, across every mail and day,
and a listed administrator address, or one whose domain the approval policy
approves automatically, is proven by its link alone. Mail is
captured in memory; no outside service is reached.
"""

from __future__ import annotations

import re
from typing import Any

import pytest
import pytest_asyncio
from httpx import ASGITransport, AsyncClient
from tests.support.local_accounts import LOCAL_SECRET
from tests.support.saved_settings import save_settings
from tests.support.services import use_services

from cloud_agent import settings
from cloud_agent.accounts import config, tokens
from cloud_agent.storage.assembly import Storage

pytestmark = [pytest.mark.dbtest, pytest.mark.asyncio]

_WEB = "https://agents.example/agents"
_EMAIL = "Code.Person@Example.edu"
_PASSWORD = "Correct1Horse"


class _Mailer:
    configured = True
    carries_codes = True

    def __init__(self) -> None:
        self.sent: list[Any] = []

    async def send(self, mail: Any) -> bool:
        self.sent.append(mail)
        return True

    def _verification(self) -> Any:
        return next(mail for mail in reversed(self.sent) if mail.kind == "verify_email")

    def code(self) -> str:
        code = self._verification().code
        assert re.fullmatch(r"[0-9]{6}", code), code
        return str(code)

    def token(self) -> str:
        link = self._verification().link
        match = re.fullmatch(re.escape(_WEB) + r"/verify-email#token=([A-Za-z0-9_-]{43})", link)
        assert match, link
        return match.group(1)


@pytest_asyncio.fixture
async def env(pool, monkeypatch):
    monkeypatch.setenv(config.ENV_LOCAL_SESSION_SECRET, LOCAL_SECRET)
    monkeypatch.setenv(config.ENV_WEB_BASE_URL, _WEB)
    from cloud_agent.app import create_app

    app = create_app()
    storage = Storage(pool)
    use_services(app, storage=storage, account_mailer=_Mailer())
    async with _browser(app, "203.0.113.9") as http:
        yield http, app


def _browser(app: Any, address: str = "203.0.113.10") -> AsyncClient:
    """A browser on the internet, with cookies of its own."""
    return AsyncClient(
        transport=ASGITransport(app=app, client=(address, 40001)),
        base_url="https://test",
        follow_redirects=False,
    )


async def _sign_up(http: AsyncClient, password: str = _PASSWORD) -> None:
    response = await http.post(
        "/v1/auth/signup", json={"email": _EMAIL, "password": password, "accepted_tos": True}
    )
    assert response.status_code == 200, response.text


async def _enter(http: AsyncClient, code: str, **extra: Any) -> Any:
    return await http.post(
        "/v1/auth/verify-email/code", json={"email": _EMAIL.lower(), "code": code, **extra}
    )


async def _login(http: AsyncClient, password: str = _PASSWORD) -> Any:
    return await http.post("/v1/auth/login", json={"identifier": _EMAIL, "password": password})


def _refusal(response: Any) -> str:
    return str(response.json()["detail"]["error"]["type"])


def _other(code: str, step: int) -> str:
    return f"{(int(code) + step) % 1_000_000:06d}"


async def _a_day_passes(pool: Any) -> None:
    """Move every limit window and mailed link a day and more into the past.

    The daily limits reopen, and the links expire far enough back that the
    next mail sweeps them away, with the checks counted on them.
    """
    async with pool.acquire() as conn:
        await conn.execute(
            "UPDATE agent_local_auth_rate_limits SET "
            "window_start = window_start - INTERVAL '1 day 1 hour', "
            "window_end = window_end - INTERVAL '1 day 1 hour'"
        )
        await conn.execute(
            "UPDATE agent_local_auth_tokens SET "
            "created_at = created_at - INTERVAL '3 days', "
            "expires_at = expires_at - INTERVAL '3 days'"
        )


async def test_the_code_verifies_the_address_in_the_browser_that_signed_up(env):
    http, app = env
    assert (await http.get("/v1/auth/options")).json()["email_code"] is True
    await _sign_up(http)
    mailer = app.state.services.account_mailer
    code, token = mailer.code(), mailer.token()
    assert (await _login(http)).status_code == 403
    verified = await _enter(http, code)
    assert verified.status_code == 200, verified.text
    assert verified.json() == {"ok": True}
    assert verified.headers["cache-control"] == "no-store"
    signed_in = await _login(http)
    assert signed_in.status_code == 200, signed_in.text
    # The code was its link's: both are spent.
    assert _refusal(await http.post("/v1/auth/verify-email", json={"token": token})) == (
        "invalid_token"
    )
    assert _refusal(await _enter(http, code)) == "invalid_code"
    # The address is proven, as by the link.
    record = await app.state.services.storage.local_accounts.get_account(signed_in.json()["id"])
    assert record is not None and record.email_verified and record.email_proven


async def test_elsewhere_the_code_needs_the_password_and_a_refusal_spends_nothing(env):
    """AUTH-3 as for the link: the mailbox's holder cannot prove it for a stranger."""
    stranger, app = env
    await _sign_up(stranger, "Stranger1Pass")
    code = app.state.services.account_mailer.code()
    async with _browser(app) as holder:
        for _ in range(6):
            refused = await _enter(holder, code)
            assert refused.status_code == 403
            assert _refusal(refused) == "verification_needs_password"
        guessed = await _enter(holder, code, password=_PASSWORD)
        assert guessed.status_code == 400 and _refusal(guessed) == "wrong_password"
    unverified = await _login(stranger, "Stranger1Pass")
    assert _refusal(unverified) == "email_not_verified"
    # Six refusals and a wrong password checked the code not once.
    async with _browser(app, "203.0.113.11") as laptop:
        verified = await _enter(laptop, code, password="Stranger1Pass")
        assert verified.status_code == 200, verified.text


async def test_a_browser_refused_sign_in_for_the_unverified_address_takes_the_code(env):
    """Signed up on one device, the owner signs in on another and types the code there."""
    http, app = env
    await _sign_up(http)
    code = app.state.services.account_mailer.code()
    async with _browser(app) as laptop:
        assert _refusal(await _enter(laptop, code)) == "verification_needs_password"
        assert _refusal(await _login(laptop)) == "email_not_verified"
        verified = await _enter(laptop, code)
        assert verified.status_code == 200, verified.text
        assert (await _login(laptop)).status_code == 200


async def test_five_wrong_codes_end_the_code_and_its_link_still_works(env):
    http, app = env
    await _sign_up(http)
    mailer = app.state.services.account_mailer
    code, token = mailer.code(), mailer.token()
    for step in range(1, 6):
        wrong = await _enter(http, _other(code, step))
        assert wrong.status_code == 400 and _refusal(wrong) == "invalid_code"
    assert _refusal(await _enter(http, code)) == "invalid_code"
    followed = await http.post("/v1/auth/verify-email", json={"token": token})
    assert followed.status_code == 200, followed.text
    assert (await _login(http)).status_code == 200


async def test_a_resent_mail_supersedes_the_code_and_following_the_link_ends_it(env, monkeypatch):
    http, app = env
    codes = iter(["111111", "222222", "333333"])
    monkeypatch.setattr(tokens, "new_email_code", lambda: next(codes))
    mailer = app.state.services.account_mailer
    await _sign_up(http)
    assert mailer.code() == "111111"
    resent = await http.post("/v1/auth/resend-verification", json={"email": _EMAIL})
    assert resent.status_code == 200
    assert mailer.code() == "222222"
    assert _refusal(await _enter(http, "111111")) == "invalid_code"
    await http.post("/v1/auth/resend-verification", json={"email": _EMAIL})
    followed = await http.post("/v1/auth/verify-email", json={"token": mailer.token()})
    assert followed.status_code == 200, followed.text
    assert _refusal(await _enter(http, "333333")) == "invalid_code"


async def test_an_address_without_an_account_answers_as_one_entered_elsewhere(env):
    """Nothing tells a stranger whether an address has an account."""
    http, app = env
    await _sign_up(http)
    code = app.state.services.account_mailer.code()
    async with _browser(app) as stranger:
        answers = []
        for email in (_EMAIL, "nobody@example.edu"):
            for extra in ({}, {"password": "Wrong1Horse"}):
                response = await stranger.post(
                    "/v1/auth/verify-email/code", json={"email": email, "code": code, **extra}
                )
                answers.append((response.status_code, response.json()))
    assert answers[0] == answers[2] and answers[1] == answers[3]
    assert [status for status, _ in answers] == [403, 400, 403, 400]
    # The account's code was never checked.
    assert (await _enter(http, code)).status_code == 200


async def test_an_account_checks_ten_codes_a_day(env):
    http, app = env
    await _sign_up(http)
    mailer = app.state.services.account_mailer
    for _ in range(2):
        code = mailer.code()
        for step in range(1, 6):
            assert _refusal(await _enter(http, _other(code, step))) == "invalid_code"
        await http.post("/v1/auth/resend-verification", json={"email": _EMAIL})
    limited = await _enter(http, mailer.code())
    assert limited.status_code == 429 and _refusal(limited) == "rate_limited"
    # The link still works.
    followed = await http.post("/v1/auth/verify-email", json={"token": mailer.token()})
    assert followed.status_code == 200, followed.text


async def test_a_deployment_whose_mail_shows_no_code_takes_none(env):
    http, app = env
    app.state.services.account_mailer.carries_codes = False
    assert (await http.get("/v1/auth/options")).json()["email_code"] is False
    await _sign_up(http)
    refused = await _enter(http, app.state.services.account_mailer.code())
    assert refused.status_code == 404 and _refusal(refused) == "email_code_unavailable"
    assert (await _login(http)).status_code == 403


async def test_twenty_wrong_codes_in_an_accounts_life_leave_only_the_link(env, pool):
    """A resend and a new day give no more guesses once twenty have been wrong."""
    http, app = env
    await _sign_up(http)
    mailer = app.state.services.account_mailer
    for day in range(2):
        if day:
            await _a_day_passes(pool)
        for mail in range(2):
            if day or mail:
                resent = await http.post("/v1/auth/resend-verification", json={"email": _EMAIL})
                assert resent.status_code == 200
            code = mailer.code()
            for step in range(1, 6):
                wrong = await _enter(http, _other(code, step))
                assert wrong.status_code == 400 and _refusal(wrong) == "invalid_code"
    await _a_day_passes(pool)
    resent = await http.post("/v1/auth/resend-verification", json={"email": _EMAIL})
    assert resent.status_code == 200
    async with pool.acquire() as conn:
        # The links the wrong codes were checked against are gone.
        assert await conn.fetchval("SELECT count(*) FROM agent_local_auth_tokens") == 1
    refused = await _enter(http, mailer.code())
    assert refused.status_code == 403 and _refusal(refused) == "email_link_required"
    assert _refusal(await _login(http)) == "email_not_verified"
    # The refusal spent nothing: the link of the same mail proves the address.
    followed = await http.post("/v1/auth/verify-email", json={"token": mailer.token()})
    assert followed.status_code == 200, followed.text
    assert (await _login(http)).status_code == 200


async def test_an_administrator_address_is_proven_by_its_link_alone(env, monkeypatch):
    """Proving a listed address makes an administrator, which no guessable code may do."""
    http, app = env
    mailer = app.state.services.account_mailer
    await _sign_up(http)
    code = mailer.code()
    # Listed after its mail went out: the code it showed proves nothing.
    monkeypatch.setenv("AGENT_LOCAL_ADMIN_EMAILS", _EMAIL.lower())
    refused = await _enter(http, code)
    assert refused.status_code == 403 and _refusal(refused) == "email_link_required"
    assert _refusal(await _login(http)) == "email_not_verified"
    # Its mail from now on shows no code, only the link.
    assert (
        await http.post("/v1/auth/resend-verification", json={"email": _EMAIL})
    ).status_code == 200
    assert mailer._verification().code == ""
    followed = await http.post("/v1/auth/verify-email", json={"token": mailer.token()})
    assert followed.status_code == 200, followed.text
    signed_in = await _login(http)
    assert signed_in.status_code == 200, signed_in.text
    record = await app.state.services.storage.local_accounts.get_account(signed_in.json()["id"])
    assert record is not None and record.is_admin


async def test_an_address_whose_domain_approves_automatically_is_proven_by_its_link_alone(
    env, monkeypatch
):
    """Proving it approves the account: many sign-ups on the domain get no guesses."""
    http, app = env
    mailer = app.state.services.account_mailer
    storage = app.state.services.storage
    by_domain = {**settings.initial_settings(), "accounts.approval_policy": "domains"}
    await save_settings(storage, monkeypatch, {**by_domain, "accounts.signup_domains": "other.edu"})
    # Its domain not listed, proving it approves nothing: the mail shows a code.
    await _sign_up(http)
    code = mailer.code()
    # Listed after its mail went out: the code it showed proves nothing.
    listed = {**by_domain, "accounts.signup_domains": "example.edu"}
    await save_settings(storage, monkeypatch, listed)
    refused = await _enter(http, code)
    assert refused.status_code == 403 and _refusal(refused) == "email_link_required"
    assert _refusal(await _login(http)) == "email_not_verified"
    # Its mail from now on shows no code, only the link, which approves it.
    assert (
        await http.post("/v1/auth/resend-verification", json={"email": _EMAIL})
    ).status_code == 200
    assert mailer._verification().code == ""
    followed = await http.post("/v1/auth/verify-email", json={"token": mailer.token()})
    assert followed.status_code == 200, followed.text
    signed_in = await _login(http)
    assert signed_in.status_code == 200, signed_in.text
    assert signed_in.json()["agent_access"]["allowed"] is True


async def test_an_open_domain_policy_keeps_its_code(env, monkeypatch):
    """With no domain listed every account is approved unproven: a code proves it as before."""
    http, app = env
    by_domain = {**settings.initial_settings(), "accounts.approval_policy": "domains"}
    await save_settings(app.state.services.storage, monkeypatch, by_domain)
    await _sign_up(http)
    code = app.state.services.account_mailer.code()
    assert code
    entered = await _enter(http, code)
    assert entered.status_code == 200, entered.text

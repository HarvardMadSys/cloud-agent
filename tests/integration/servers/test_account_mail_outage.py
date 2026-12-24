"""Sign-up mail while the mail server is out, over HTTP and Postgres with the SMTP mailer."""

from __future__ import annotations

import asyncio

import pytest
import pytest_asyncio
from httpx import ASGITransport, AsyncClient
from tests.support.local_accounts import LOCAL_SECRET, act, finish_termination
from tests.support.smtp_server import TRY_LATER, smtp_server

from cloud_agent.accounts import config, mail_retries
from cloud_agent.accounts.directory import LocalOwnerDirectory
from cloud_agent.accounts.mail import SmtpAccountMailer
from cloud_agent.api import auth
from cloud_agent.storage.assembly import Storage

pytestmark = [pytest.mark.dbtest, pytest.mark.asyncio]

_EMAIL = "person@school.edu"
_SIGN_UP = {"email": _EMAIL, "password": "Correct1Horse", "accepted_tos": True}


@pytest.fixture
def smtp(monkeypatch):
    with smtp_server(monkeypatch) as server:
        yield server


@pytest_asyncio.fixture
async def app(pool, monkeypatch, smtp):
    monkeypatch.setenv(config.ENV_LOCAL_SESSION_SECRET, LOCAL_SECRET)
    monkeypatch.setenv(config.ENV_WEB_BASE_URL, "https://agents.example/agents")
    from cloud_agent.app import create_app

    app = create_app()
    storage = Storage(pool)
    app.state.storage = storage
    app.state.owners = LocalOwnerDirectory(storage.local_accounts)
    app.state.account_mailer = SmtpAccountMailer()
    yield app
    if (retries := getattr(app.state, "mail_retries", None)) is not None:
        retries.close()


@pytest_asyncio.fixture
async def http(app):
    async with AsyncClient(
        transport=ASGITransport(app=app, client=("203.0.113.9", 40001)), base_url="https://test"
    ) as client:
        yield client


@pytest.fixture
def retry(app, monkeypatch):
    """Ends the pauses between the attempts, and waits until each mail is settled."""
    ended = asyncio.Event()

    async def pause(_delay: float) -> None:
        await ended.wait()

    monkeypatch.setattr(mail_retries, "_pause", pause)

    async def settle() -> None:
        ended.set()
        async with asyncio.timeout(20):
            while app.state.mail_retries._waiting:
                await asyncio.sleep(0.01)

    return settle


async def _verify(http, text: str) -> None:
    code = text.split("Your verification code is:")[1].split()[0]
    verified = await http.post("/v1/auth/verify-email/code", json={"email": _EMAIL, "code": code})
    assert verified.status_code == 200, verified.text


async def test_mail_the_server_takes_on_a_later_try_is_delivered(http, smtp, retry):
    smtp.answers = [TRY_LATER, TRY_LATER]
    assert (await http.post("/v1/auth/signup", json=_SIGN_UP)).status_code == 200
    assert smtp.delivered == []
    await retry()
    assert [recipient for recipient, _text in smtp.delivered] == [_EMAIL]
    assert smtp.recipients == [_EMAIL] * 3


async def test_after_an_outage_only_the_latest_link_arrives(http, smtp, retry):
    """The hour's allowance is spent by then, and the one mail that comes holds a working code."""
    smtp.answers = [TRY_LATER] * 3
    assert (await http.post("/v1/auth/signup", json=_SIGN_UP)).status_code == 200
    for _ in range(2):
        again = await http.post("/v1/auth/resend-verification", json={"email": _EMAIL})
        assert again.status_code == 200
    refused = await http.post("/v1/auth/resend-verification", json={"email": _EMAIL})
    assert refused.status_code == 429
    assert smtp.delivered == []
    await retry()
    ((recipient, text),) = smtp.delivered
    assert recipient == _EMAIL
    await _verify(http, text)


async def test_a_link_voided_during_its_first_attempt_is_not_sent_later(http, smtp, retry):
    smtp.answers = ["hold"]
    first = asyncio.create_task(http.post("/v1/auth/signup", json=_SIGN_UP))
    async with asyncio.timeout(20):
        while not smtp.recipients:
            await asyncio.sleep(0.01)
    again = await http.post("/v1/auth/resend-verification", json={"email": _EMAIL})
    assert again.status_code == 200
    ((_recipient, text),) = smtp.delivered
    smtp.released.set()
    assert (await first).status_code == 200
    await retry()
    assert len(smtp.delivered) == 1
    await _verify(http, text)


async def test_nothing_of_an_erased_account_is_mailed(http, app, smtp, retry, monkeypatch):
    monkeypatch.setenv("AGENT_LOCAL_SIGNUP_REQUIRE_EMAIL_VERIFICATION", "false")
    monkeypatch.setenv("AGENT_LOCAL_SIGNUP_ADMIN_NOTIFY", "true")
    monkeypatch.setenv("AGENT_LOCAL_SIGNUP_NOTIFY_EMAILS", "admin@school.edu")
    smtp.answers = [TRY_LATER] * 2
    application = {**_SIGN_UP, "use_case": "my thesis"}
    assert (await http.post("/v1/auth/signup", json=application)).status_code == 200
    forgot = await http.post("/v1/auth/forgot-password", json={"email": _EMAIL})
    assert forgot.status_code == 200
    assert sorted(smtp.recipients) == ["admin@school.edu", _EMAIL]
    storage = app.state.storage
    login = await storage.local_accounts.find_login("email", _EMAIL)
    await act(storage, login.account.id, "delete")
    await finish_termination(storage, login.account.id)
    await storage.local_accounts.erase_account(
        account_id=login.account.id, actor_id="admin-token", actor_account_id=None, admin_ip="t"
    )
    await retry()
    assert smtp.delivered == [] and len(smtp.recipients) == 2


async def test_refused_sign_ups_do_not_use_up_the_mailboxs_allowance(http, smtp, monkeypatch):
    human = False

    async def verify(_token, _ip) -> bool:
        return human

    monkeypatch.setattr(auth, "verify_captcha", verify)
    for _ in range(3):
        refused = await http.post("/v1/auth/signup", json=_SIGN_UP)
        assert refused.json()["detail"]["error"]["type"] == "captcha_failed"
    human = True
    weak = await http.post("/v1/auth/signup", json={**_SIGN_UP, "password": "short"})
    assert weak.json()["detail"]["error"]["type"] == "weak_password"
    assert smtp.recipients == []
    answer = await http.post("/v1/auth/signup", json=_SIGN_UP)
    assert answer.status_code == 200, answer.text
    assert smtp.recipients == [_EMAIL]


@pytest.mark.parametrize("client", ["203.0.113.9", "10.0.0.9"], ids=["address", "proxy"])
async def test_captcha_checks_stay_bounded_for_each_client(app, monkeypatch, client):
    """With the sign-up limits out of the way, so that the mail limit is what stops them."""
    monkeypatch.setattr(auth, "signup_rules", lambda _request: [])
    checks = 0

    async def verify(_token, _ip) -> bool:
        nonlocal checks
        checks += 1
        return False

    monkeypatch.setattr(auth, "verify_captcha", verify)
    limit = 10 if client.startswith("203") else 100
    async with AsyncClient(
        transport=ASGITransport(app=app, client=(client, 40001)), base_url="https://test"
    ) as http:
        for number in range(limit + 2):
            answer = await http.post(
                "/v1/auth/signup", json={**_SIGN_UP, "email": f"person{number}@school.edu"}
            )
            assert answer.status_code == (400 if number < limit else 429), number
    assert checks == limit


async def test_a_mailbox_gets_no_more_mail_than_before(http, smtp):
    """The limit is the mailbox's own, whoever asks."""
    for _ in range(3):
        assert (await http.post("/v1/auth/signup", json=_SIGN_UP)).status_code == 200
    assert (await http.post("/v1/auth/signup", json=_SIGN_UP)).status_code == 429
    assert len(smtp.delivered) == 3


async def test_an_international_domain_is_mailed_by_a_server_without_smtputf8(http, smtp):
    answer = await http.post("/v1/auth/signup", json={**_SIGN_UP, "email": "user@bücher.de"})
    assert answer.status_code == 200
    ((recipient, _text),) = smtp.delivered
    assert recipient == "user@xn--bcher-kva.de"

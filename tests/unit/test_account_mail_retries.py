"""Account mail is tried again after a failure that may pass, a few times and by nobody waiting."""

from __future__ import annotations

import asyncio
import logging
import smtplib
import socket
import ssl
import subprocess
import sys
import time

import httpx
import pytest
from tests.support.smtp_server import TRY_LATER, smtp_server

from cloud_agent.accounts import mail_retries
from cloud_agent.accounts.mail import AccountMail, SmtpAccountMailer
from cloud_agent.accounts.mail_retries import MailRetries
from cloud_agent.accounts.ses_tencent import TencentSesMailer

MAIL = AccountMail(kind="approved", to="person@school.edu", link="https://x/login")


@pytest.fixture
def smtp(monkeypatch):
    with smtp_server(monkeypatch) as server:
        yield server


@pytest.fixture
def at_once(monkeypatch):
    monkeypatch.setattr(mail_retries, "RETRY_DELAYS_S", (0.0, 0.0, 0.0))


class _Mailer:
    """Answers each attempt with the next of ``outcomes``, then accepts."""

    configured = carries_codes = True

    def __init__(self, *outcomes: bool | None) -> None:
        self.outcomes = list(outcomes)
        self.attempts: list[AccountMail] = []

    async def send(self, mail: AccountMail) -> bool | None:
        self.attempts.append(mail)
        return self.outcomes.pop(0) if self.outcomes else True


async def _settled(retries: MailRetries) -> None:
    """Wait for every message to be delivered or given up."""
    async with asyncio.timeout(10):
        while retries._waiting:
            await asyncio.sleep(0.001)


@pytest.mark.parametrize(
    ("answer", "delivered"),
    [(TRY_LATER, None), ("421 closing", None), ("550 no such user", False), ("553 no", False)],
)
async def test_only_a_4xx_answer_may_be_followed_by_another_attempt(smtp, answer, delivered):
    smtp.answers = [answer]
    assert await SmtpAccountMailer().send(MAIL) is delivered
    assert smtp.delivered == []


async def test_a_message_the_server_may_have_taken_is_not_sent_again(smtp):
    smtp.answers = ["drop"]
    assert await SmtpAccountMailer().send(MAIL) is False
    assert len(smtp.delivered) == 1


async def test_a_bad_goodbye_after_a_delivery_is_still_a_delivery(smtp):
    smtp.goodbye = "421 busy"
    assert await SmtpAccountMailer().send(MAIL) is True
    assert len(smtp.delivered) == 1


@pytest.mark.parametrize(
    ("error", "delivered"),
    [
        (ConnectionRefusedError(), None),
        (TimeoutError(), None),
        (socket.gaierror(-3, "no answer"), None),
        (smtplib.SMTPServerDisconnected("closed"), None),
        (smtplib.SMTPConnectError(421, b"busy"), None),
        (smtplib.SMTPAuthenticationError(454, b"later"), None),
        (smtplib.SMTPAuthenticationError(535, b"wrong password"), False),
        (smtplib.SMTPNotSupportedError("no SMTPUTF8"), False),
        (ssl.SSLCertVerificationError("wrong host"), False),
        (ValueError("a header it cannot write"), False),
    ],
    ids=lambda value: type(value).__name__ if isinstance(value, Exception) else str(value),
)
async def test_which_failures_may_pass(smtp, monkeypatch, error, delivered):
    def fail(_mail):
        raise error

    mailer = SmtpAccountMailer()
    monkeypatch.setattr(mailer, "_deliver", fail)
    assert await mailer.send(MAIL) is delivered


@pytest.mark.parametrize(
    ("answer", "delivered"),
    [
        (httpx.ConnectError("refused"), None),
        ("RequestLimitExceeded", None),
        ("RequestLimitExceeded.UinLimitExceeded", None),
        # The request may have been taken, and each one sent is paid.
        (httpx.ReadTimeout("late"), False),
        ("FailedOperation.FrequencyLimit", False),
        ("InvalidParameterValue.IllegalEmailAddress", False),
    ],
    ids=str,
)
def test_which_ses_failures_may_pass(monkeypatch, answer, delivered):
    for name, value in {
        "AGENT_TENCENT_CLOUD_SECRET_ID": "synthetic-id",
        "AGENT_TENCENT_CLOUD_SECRET_KEY": "synthetic-key",
        "AGENT_TENCENT_SES_FROM_EMAIL": "noreply@example.edu",
        "AGENT_TENCENT_SES_TEMPLATE_VERIFICATION": "11",
        "AGENT_TENCENT_SES_TEMPLATE_PASSWORD_RESET": "12",
    }.items():
        monkeypatch.setenv(name, value)

    def reply(_request: httpx.Request) -> httpx.Response:
        if isinstance(answer, Exception):
            raise answer
        return httpx.Response(200, json={"Response": {"Error": {"Code": answer}}})

    reset = AccountMail(kind="reset_password", to="person@school.edu", link="https://x/#token=t")
    assert TencentSesMailer(transport=httpx.MockTransport(reply)).send(reset) is delivered


async def test_the_first_attempt_is_not_held_by_the_ones_after_it(monkeypatch):
    monkeypatch.setattr(mail_retries, "RETRY_DELAYS_S", (3600.0,))
    mailer, retries = _Mailer(None), MailRetries()
    await asyncio.wait_for(retries.send(mailer, MAIL), 5)
    assert len(mailer.attempts) == 1 and len(retries._waiting) == 1
    retries.close()


async def test_attempts_end_with_the_first_definite_answer(at_once):
    for outcomes, attempts in [((None, None, True), 3), ((None, False), 2), ((False,), 1)]:
        mailer, retries = _Mailer(*outcomes), MailRetries()
        await retries.send(mailer, MAIL)
        await _settled(retries)
        assert len(mailer.attempts) == attempts


async def test_a_message_is_given_up_after_a_few_attempts_without_naming_anyone(at_once, caplog):
    caplog.set_level(logging.DEBUG)
    mailer, retries = _Mailer(*[None] * 50), MailRetries()
    await retries.send(mailer, MAIL)
    await _settled(retries)
    assert len(mailer.attempts) == 4
    assert "agent_account_mail_given_up kind=approved cause=attempts:4" in caplog.text
    assert "person@school.edu" not in caplog.text and "https://x" not in caplog.text


async def test_only_so_many_messages_wait(monkeypatch):
    monkeypatch.setattr(mail_retries, "MAX_WAITING", 3)
    mailer, retries = _Mailer(*[None] * 5), MailRetries()
    for _ in range(5):
        await retries.send(mailer, MAIL)
    assert len(retries._waiting) == 3
    retries.close()


@pytest.mark.parametrize(
    ("newer", "to", "left"),
    [
        ("verify_email", "person@school.edu", ["approved", "reset_password"]),
        ("reset_password", "person@school.edu", ["approved", "verify_email"]),
        # A second sign-up for the address voids the first one's link and mails a reset link.
        ("account_exists", "person@school.edu", ["approved"]),
        ("approved", "person@school.edu", ["approved", "reset_password", "verify_email"]),
        ("verify_email", "other@school.edu", ["approved", "reset_password", "verify_email"]),
    ],
)
async def test_a_newer_link_replaces_the_waiting_ones_it_makes_useless(newer, to, left):
    mailer, retries = _Mailer(None, None, None), MailRetries()
    for kind in ("approved", "verify_email", "reset_password"):
        await retries.send(mailer, AccountMail(kind=kind, to="person@school.edu"))
    await retries.send(mailer, AccountMail(kind=newer, to=to))
    assert sorted(mail.kind for mail in retries._waiting.values()) == left
    retries.close()


async def test_closing_drops_what_waits_and_says_so(caplog):
    mailer, retries = _Mailer(None), MailRetries()
    await retries.send(mailer, MAIL)
    retries.close()
    assert not retries._waiting and len(mailer.attempts) == 1
    assert "agent_account_mail_given_up kind=approved cause=shutdown" in caplog.text


_STOPS_DURING_AN_ATTEMPT = """
import asyncio
from cloud_agent.accounts import mail_retries
from cloud_agent.accounts.mail import AccountMail, SmtpAccountMailer

async def main():
    mail_retries.RETRY_DELAYS_S = (0.0,)
    retries, mailer = mail_retries.MailRetries(), SmtpAccountMailer()
    deliver, attempts = mailer._deliver, []
    def attempt(mail):
        attempts.append(mail)
        if len(attempts) == 1:
            raise ConnectionRefusedError
        deliver(mail)
    mailer._deliver = attempt
    await retries.send(mailer, AccountMail(kind="approved", to="a@school.edu"))
    async with asyncio.timeout(20):
        while len(attempts) < 2:
            await asyncio.sleep(0.01)
    await asyncio.sleep(0.2)
    retries.close()

asyncio.run(main())
print("stopped")
"""


def test_a_process_stops_while_an_attempt_hangs(monkeypatch):
    """A server that takes the connection and says nothing holds an attempt for ten seconds."""
    with socket.create_server(("127.0.0.1", 0)) as silent:
        monkeypatch.setenv("AGENT_SMTP_HOST", "127.0.0.1")
        monkeypatch.setenv("AGENT_SMTP_PORT", str(silent.getsockname()[1]))
        monkeypatch.setenv("AGENT_SMTP_FROM", "noreply@school.edu")
        monkeypatch.setenv("AGENT_SMTP_SECURITY", "none")
        process = subprocess.Popen(
            [sys.executable, "-c", _STOPS_DURING_AN_ATTEMPT], stdout=subprocess.PIPE, text=True
        )
        assert process.stdout is not None
        assert process.stdout.readline() == "stopped\n"
        closed = time.monotonic()
        assert process.wait(timeout=30) == 0
        assert time.monotonic() - closed < 5

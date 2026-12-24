"""Account email: links that prove a mailbox, and notices about the account.

A link's token is in the fragment, which a browser never sends, so it stays out of access logs; the
page posts it explicitly. Links use the configured ``AGENT_WEB_BASE_URL``, never a request's
``Host``. No recipient address, link or code is ever logged.
"""

from __future__ import annotations

import asyncio
import contextlib
import contextvars
import html
import smtplib
import ssl
import threading
from dataclasses import dataclass, field
from email.message import EmailMessage
from types import MappingProxyType
from typing import TYPE_CHECKING, Literal, Protocol

from cloud_agent.accounts.policy import ascii_domain
from cloud_agent.logging_utils import get_logger
from cloud_agent.settings import application_name, integer_setting, setting_env

if TYPE_CHECKING:
    from collections.abc import Callable, Mapping

logger = get_logger(__name__)

ENV_SMTP_HOST = "AGENT_SMTP_HOST"
ENV_SMTP_USERNAME = "AGENT_SMTP_USERNAME"
ENV_SMTP_PASSWORD = "AGENT_SMTP_PASSWORD"
ENV_SMTP_FROM = "AGENT_SMTP_FROM"
#: ``starttls`` (default), ``tls`` for implicit TLS, or ``none`` for a local relay.
ENV_SMTP_SECURITY = "AGENT_SMTP_SECURITY"

#: Anything else leaves mail unconfigured rather than falling back to plain SMTP.
SMTP_SECURITY_MODES = frozenset({"starttls", "tls", "none"})

_SMTP_TIMEOUT_S = 10.0

MailKind = Literal[
    "verify_email",
    "reset_password",
    "account_exists",
    "bind_email",
    "approved",
    "rejected",
    "new_application",
    "password_changed",
    "email_changed",
    "account_deleted",
    "account_reclaimed",
    "broadcast",
]


@dataclass(frozen=True)
class AccountMail:
    """One message to one recipient. ``link`` and ``code`` may be credentials: never log them.

    ``to`` has its domain in the ASCII form, which every mail server takes.
    """

    kind: MailKind
    to: str = field(repr=False)
    link: str = field(default="", repr=False)
    details: Mapping[str, str] = field(default_factory=dict, repr=False)
    code: str = field(default="", repr=False)

    def __post_init__(self) -> None:
        object.__setattr__(self, "details", MappingProxyType(dict(self.details)))
        name, at, domain = self.to.rpartition("@")
        object.__setattr__(self, "to", f"{name}{at}{ascii_domain(domain)}")


class AccountMailer(Protocol):
    """Delivers account mail; tests substitute a recorder."""

    @property
    def configured(self) -> bool:
        """Whether this deployment can send mail at all."""
        ...

    @property
    def carries_codes(self) -> bool:
        """Whether a verification mail it sends shows its code beside the link."""
        ...

    async def send(self, mail: AccountMail) -> bool | None:
        """Deliver one message, never raising: whether it was accepted.

        ``None`` for one that was not, by a failure another attempt may not meet.
        """
        ...


class HandoverInterrupted(Exception):
    """The connection broke while the message was handed over, so it may have been accepted."""


async def run_apart[T](work: Callable[[], T]) -> T:
    """``work`` on a thread of its own, which a process that stops does not wait for."""
    loop = asyncio.get_running_loop()
    done: asyncio.Future[T] = loop.create_future()
    context = contextvars.copy_context()

    def settle(result: T | None, error: BaseException | None) -> None:
        if done.done():
            return
        if error is not None:
            done.set_exception(error)
        else:
            done.set_result(result)  # type: ignore[arg-type]

    def run() -> None:
        result: T | None = None
        error: BaseException | None = None
        try:
            result = context.run(work)
        except BaseException as exc:
            error = exc
        with contextlib.suppress(RuntimeError):  # The loop has closed.
            loop.call_soon_threadsafe(settle, result, error)

    threading.Thread(target=run, name="account-mail", daemon=True).start()
    return await done


def _may_pass(error: Exception) -> bool:
    """Whether another attempt may succeed: a ``4xx`` answer, or a server not reached.

    Never after a ``5xx``, a certificate that does not verify or a message this server cannot
    take, nor where the message may have been accepted: it would arrive twice.
    """
    if isinstance(error, smtplib.SMTPRecipientsRefused):
        return all(400 <= code < 500 for code, _ in error.recipients.values())
    if isinstance(error, smtplib.SMTPResponseException):
        return 400 <= error.smtp_code < 500
    if isinstance(error, smtplib.SMTPServerDisconnected):
        return True
    return isinstance(error, OSError) and not isinstance(
        error, (smtplib.SMTPException, ssl.SSLError)
    )


def _verification_lines(site: str, link: str, code: str) -> list[str]:
    if not code:
        return [
            f"Welcome to {site}!",
            "Please verify your email address by visiting:",
            link,
            "This link will expire in 24 hours.",
            "If you didn't create an account, you can safely ignore this email.",
        ]
    return [
        f"Welcome to {site}!",
        "Your verification code is:",
        code,
        "Enter it in the browser you signed up with, or verify your email address by visiting:",
        link,
        "The code and the link expire in 24 hours. Never share the code with anyone.",
        "If you didn't create an account, you can safely ignore this email.",
    ]


def _lines(mail: AccountMail) -> tuple[str, list[str]]:
    link, details, site = mail.link, mail.details, application_name()
    if mail.kind == "verify_email":
        return f"Verify your {site} account", _verification_lines(site, link, mail.code)
    if mail.kind == "reset_password":
        return f"Reset your {site} password", [
            "Someone asked to reset the password for this email address.",
            "To choose a new password, visit:",
            link,
            "This link will expire in 1 hour and signs out every existing session.",
            "If you didn't ask for this, you can safely ignore this email.",
        ]
    if mail.kind == "account_exists":
        return f"Your {site} account", [
            f"Someone tried to sign up for {site} with this email address, "
            "which already has an account.",
            "If that was you, you can choose a new password here:",
            link,
            "This link will expire in 1 hour.",
            "If it wasn't you, you can safely ignore this email.",
        ]
    if mail.kind == "bind_email":
        return f"Confirm your new {site} email address", [
            f"Someone asked to use this address to sign in to a {site} account.",
            "To confirm it, visit:",
            link,
            "This link will expire in 24 hours. Until it is followed, the account keeps "
            "its current address.",
            "If you didn't ask for this, you can safely ignore this email.",
        ]
    return _notice_lines(site, mail.kind, link, details)


def _notice_lines(
    site: str, kind: str, link: str, details: Mapping[str, str]
) -> tuple[str, list[str]]:
    if kind == "approved":
        return f"Your {site} account has been approved", [
            f"Your {site} application has been approved by an administrator.",
            "You can now sign in and start using Agent:",
            link,
            f"If you did not register for {site}, please ignore this email.",
        ]
    if kind == "rejected":
        lines = [f"Unfortunately, your {site} application was not approved at this time."]
        if details.get("reason"):
            lines.append(f"Reason: {details['reason']}")
        lines.append("If you believe this was a mistake, please contact the administrator.")
        return f"Your {site} application update", lines
    if kind == "new_application":
        lines = [
            f"A new {site} account is waiting for approval.",
            f"Account: {details.get('account', '')}",
        ]
        if details.get("user_name"):
            lines.append(f"Name: {details['user_name']}")
        if details.get("purpose"):
            lines.append(f"Use case: {details['purpose']}")
        lines += ["Review it here:", link]
        return f"New {site} application", lines
    if kind == "password_changed":
        verb = "set" if details.get("first_password") == "true" else "changed"
        return f"Your {site} password was {verb}", [
            f"The password of your {site} account was just {verb}. Other devices have "
            "been signed out.",
            "If this wasn't you, reset your password at once and contact the administrator.",
        ]
    if kind == "email_changed":
        return f"Your {site} email address was changed", [
            f"Your {site} account now signs in with {details.get('new_email', '')} instead "
            "of this address, which no longer receives its password resets.",
            "If this wasn't you, contact the administrator at once.",
        ]
    if kind == "account_reclaimed":
        return f"Your {site} account is yours again", [
            f"Your new password is set. This address joined {site} while email "
            "verification was off, so anyone could have signed it up; what was entered at "
            "sign-up (the name, the Terms acceptance, the language and the application text) "
            "has been cleared, any phone number or linked sign-in service removed, any agent "
            "sign-in kept for the account's chats forgotten, and any session signed out.",
            "If you were waiting for Agent access, apply again from the waiting list. Agent "
            "work already in the account stays; if it is not yours, contact the administrator.",
        ]
    return f"Your {site} account has been deleted", [
        f"Your {site} account was deleted at your request, and it can no longer sign in.",
        "If this wasn't you, contact the administrator at once.",
    ]


def render(mail: AccountMail) -> tuple[str, str, str]:
    """Return ``(subject, text, html)`` for one message; administrator mail arrives rendered."""
    if mail.kind == "broadcast":
        details = mail.details
        return details.get("subject", ""), details.get("text", ""), details.get("html", "")
    subject, lines = _lines(mail)
    text = "\n\n".join(lines) + "\n"
    paragraphs = "".join(_paragraph(line, mail) for line in lines)
    body = (
        '<html><body style="font-family: Arial, sans-serif; line-height: 1.6; color: #333;">'
        f'<div style="max-width: 600px; margin: 0 auto; padding: 20px;">{paragraphs}</div>'
        "</body></html>"
    )
    return subject, text, body


def _paragraph(line: str, mail: AccountMail) -> str:
    """One line as HTML: the link as a link, the code large enough to read off a phone."""
    if mail.link and line == mail.link:
        return f'<p><a href="{html.escape(line, quote=True)}">{html.escape(line)}</a></p>'
    if mail.code and line == mail.code:
        return (
            '<p style="font-size: 28px; font-weight: bold; letter-spacing: 6px;">'
            f"{html.escape(line)}</p>"
        )
    return f"<p>{html.escape(line)}</p>"


class SmtpAccountMailer:
    """SMTP delivery from ``AGENT_SMTP_*``, read when each message is sent."""

    carries_codes = True

    @property
    def configured(self) -> bool:
        """Host, sender and a known security mode; credentials are optional for a relay."""
        return bool(_env(ENV_SMTP_HOST) and _env(ENV_SMTP_FROM)) and _security() is not None

    async def send(self, mail: AccountMail) -> bool | None:
        """Deliver on a thread of its own; log only the kind on failure."""
        if not self.configured:
            logger.warning(
                "agent_account_mail_unconfigured",
                extra={"event": "agent_account_mail_unconfigured", "kind": mail.kind},
            )
            return False
        try:
            await run_apart(lambda: self._deliver(mail))
        except Exception as exc:
            logger.warning(
                "agent_account_mail_failed kind=%s cause=%s",
                mail.kind,
                type(exc).__name__,
                extra={
                    "event": "agent_account_mail_failed",
                    "kind": mail.kind,
                    "cause": type(exc).__name__,
                },
            )
            return None if _may_pass(exc) else False
        return True

    def _deliver(self, mail: AccountMail) -> None:
        subject, text, body = render(mail)
        message = EmailMessage()
        message["From"] = _env(ENV_SMTP_FROM)
        message["To"] = mail.to
        message["Subject"] = subject
        message.set_content(text)
        message.add_alternative(body, subtype="html")
        host = _env(ENV_SMTP_HOST)
        security = _security()
        if security is None:
            raise ValueError("AGENT_SMTP_SECURITY must be starttls, tls or none")
        port = integer_setting("accounts.smtp_port") or (465 if security == "tls" else 587)
        context = ssl.create_default_context()
        smtp: smtplib.SMTP
        if security == "tls":
            smtp = smtplib.SMTP_SSL(host, port, timeout=_SMTP_TIMEOUT_S, context=context)
        else:
            smtp = smtplib.SMTP(host, port, timeout=_SMTP_TIMEOUT_S)
        accepted = False
        try:
            with smtp:
                if security == "starttls":
                    smtp.starttls(context=context)
                username = _env(ENV_SMTP_USERNAME)
                if username:
                    smtp.login(username, setting_env(ENV_SMTP_PASSWORD) or "")
                _hand_over(smtp, message)
                accepted = True
        except (OSError, smtplib.SMTPException):
            # A server that has the message may still say goodbye badly.
            if not accepted:
                raise


def _hand_over(smtp: smtplib.SMTP, message: EmailMessage) -> None:
    try:
        smtp.send_message(message)
    except OSError as exc:
        # Every other ``SMTPException`` is the server's answer, or came before the message left.
        if isinstance(exc, smtplib.SMTPException) and not isinstance(
            exc, smtplib.SMTPServerDisconnected
        ):
            raise
        raise HandoverInterrupted from exc


def _security() -> str | None:
    value = (_env(ENV_SMTP_SECURITY) or "starttls").lower()
    return value if value in SMTP_SECURITY_MODES else None


def _env(name: str) -> str:
    return (setting_env(name) or "").strip()

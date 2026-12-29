"""Which transport delivers account mail: SMTP or Tencent SES.

``accounts.email_provider`` is read on every message, and there is no fallback between transports.
"""

from __future__ import annotations

from typing import TYPE_CHECKING

from cloud_agent.accounts.mail import SmtpAccountMailer
from cloud_agent.accounts.mail_threads import hand_over
from cloud_agent.accounts.ses_tencent import TencentSesMailer, template_refusal
from cloud_agent.logging_utils import get_logger
from cloud_agent.settings import text_setting

if TYPE_CHECKING:
    from cloud_agent.accounts.mail import AccountMail

logger = get_logger(__name__)


def _transport() -> SmtpAccountMailer | TencentSesMailer | None:
    name = text_setting("accounts.email_provider").strip() or "smtp"
    if name == "smtp":
        return SmtpAccountMailer()
    return TencentSesMailer() if name == "tencent_ses" else None


def delivery_refusal(mail: AccountMail) -> str | None:
    """Why the selected transport would refuse this message outright, or ``None``."""
    return template_refusal(mail) if isinstance(_transport(), TencentSesMailer) else None


def mail_sender() -> str | None:
    """The address account mail comes from now, or ``None`` while none is set."""
    transport = _transport()
    return (transport.sender or None) if transport is not None else None


class DeliveryMailer:
    """The account mailer the settings select, chosen again for every message."""

    @property
    def configured(self) -> bool:
        """Whether the selected transport has everything it needs."""
        transport = _transport()
        return transport is not None and transport.configured

    @property
    def carries_codes(self) -> bool:
        """Whether the selected transport shows a verification mail's code."""
        transport = _transport()
        return transport is not None and transport.carries_codes

    async def send(self, mail: AccountMail) -> bool | None:
        """Deliver one message through the selected transport (``AccountMailer.send``)."""
        transport = _transport()
        if transport is None:
            return False
        if isinstance(transport, SmtpAccountMailer):
            return await transport.send(mail)
        try:
            return await hand_over(mail, lambda: transport.send(mail))
        except Exception as exc:
            logger.warning(
                "agent_account_mail_failed kind=%s cause=%s",
                mail.kind,
                type(exc).__name__,
                extra={"event": "agent_account_mail_failed", "kind": mail.kind},
            )
            return False

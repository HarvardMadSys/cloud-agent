"""Which transport delivers account mail: SMTP or Tencent SES.

Adapted from HybridInference ``utils/delivery.py`` and ``utils/email.py``
``send_email`` at ``8b49872d1dcbed5c4bc8132b026b6740c3437aa7`` (MIT License,
Copyright (c) 2026 Harvard SEAS). ``accounts.email_provider`` names the
transport, read on every message so an administrator's change applies at
once; ``smtp`` is built in and the default, ``tencent_ses`` is the Tencent
Cloud template transport, and any other name delivers nothing. There is no
fallback between transports.
"""

from __future__ import annotations

import asyncio
from typing import TYPE_CHECKING

from cloud_agent.accounts.mail import SmtpAccountMailer
from cloud_agent.logging_utils import get_logger
from cloud_agent.settings import text_setting

if TYPE_CHECKING:
    from cloud_agent.accounts.mail import AccountMail

logger = get_logger(__name__)


def _provider() -> str:
    return text_setting("accounts.email_provider").strip() or "smtp"


def delivery_refusal(mail: AccountMail) -> str | None:
    """Why the selected transport would refuse this message outright, or ``None``.

    Only Tencent SES refuses by shape (its approved templates and their size
    bound); SMTP takes any message.
    """
    if _provider() != "tencent_ses":
        return None
    from cloud_agent.accounts.ses_tencent import template_refusal

    return template_refusal(mail)


class DeliveryMailer:
    """The account mailer the settings select, chosen again for every message."""

    @property
    def configured(self) -> bool:
        """Whether the selected transport has everything it needs."""
        name = _provider()
        if name == "smtp":
            return SmtpAccountMailer().configured
        if name == "tencent_ses":
            from cloud_agent.accounts.ses_tencent import TencentSesMailer

            return TencentSesMailer().configured
        return False

    @property
    def carries_codes(self) -> bool:
        """Whether the selected transport shows a verification mail's code."""
        name = _provider()
        if name == "smtp":
            return SmtpAccountMailer.carries_codes
        if name == "tencent_ses":
            from cloud_agent.accounts.ses_tencent import TencentSesMailer

            return TencentSesMailer().carries_codes
        return False

    async def send(self, mail: AccountMail) -> bool:
        """Deliver one message through the selected transport; ``False`` on failure."""
        name = _provider()
        if name == "smtp":
            return await SmtpAccountMailer().send(mail)
        if name != "tencent_ses":
            return False
        from cloud_agent.accounts.ses_tencent import TencentSesMailer

        try:
            return bool(await asyncio.to_thread(TencentSesMailer().send, mail))
        except Exception as exc:
            logger.warning(
                "agent_account_mail_failed kind=%s cause=%s",
                mail.kind,
                type(exc).__name__,
                extra={"event": "agent_account_mail_failed", "kind": mail.kind},
            )
            return False


__all__ = ["DeliveryMailer", "delivery_refusal"]

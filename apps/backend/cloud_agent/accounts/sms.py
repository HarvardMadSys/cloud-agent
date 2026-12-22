"""Text-message delivery of phone verification codes.

Phone sign-in needs ``accounts.sms_enabled`` and a configured ``accounts.sms_provider``. A
provider's ``send_code`` is synchronous and runs on a worker thread. Provider errors can carry
credentials or the code, so only a bounded code is logged.
"""

from __future__ import annotations

from typing import Protocol

from cloud_agent.settings import boolean_setting, text_setting


class SmsSender(Protocol):
    """Delivers one verification code; tests substitute a recorder."""

    @property
    def configured(self) -> bool:
        """Whether every setting the provider needs is present."""
        ...

    def send_code(self, phone: str, code: str) -> bool:
        """Deliver one code; whether the provider accepted it. Never raises."""
        ...


def configured_sender() -> SmsSender | None:
    """The provider the settings select, or ``None`` when it is ``none``."""
    if text_setting("accounts.sms_provider") != "tencent":
        return None
    from cloud_agent.accounts.sms_tencent import TencentSms

    return TencentSms()


def sms_enabled(sender: SmsSender | None) -> bool:
    """Whether phone sign-in is switched on and its provider is configured."""
    return boolean_setting("accounts.sms_enabled") and sender is not None and sender.configured

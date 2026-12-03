"""Text-message delivery of phone verification codes.

Adapted from HybridInference ``utils/sms.py`` and ``utils/delivery.py`` at
``8b49872d1dcbed5c4bc8132b026b6740c3437aa7`` (MIT License, Copyright (c) 2026
Harvard SEAS). Phone sign-in needs an explicit opt-in
(``accounts.sms_enabled``) and a configured provider: ``accounts.sms_provider``
is ``tencent``, the one built in, or ``none``, which disables delivery.

A provider's ``send`` is synchronous and runs on a worker thread. It returns
whether the provider accepted the message, never raising: provider errors can
carry credentials or the code, so only a bounded code is ever logged.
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


__all__ = ["SmsSender", "configured_sender", "sms_enabled"]

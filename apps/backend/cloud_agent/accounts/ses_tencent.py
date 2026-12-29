"""Tencent Cloud SES delivery of account mail through approved templates.

SES sends only templates its operator had approved, so each kind of mail maps to one and passes
HTML-escaped variables, never markup; a kind without its own goes through ``notice`` with its text
body. A verification mail shows its code only through ``verification_code``.
"""

from __future__ import annotations

import html
import json
import re
from bisect import bisect_left
from typing import TYPE_CHECKING

from cloud_agent.accounts.mail import render
from cloud_agent.accounts.tencent_cloud import (
    TencentCloudError,
    call_tencent_cloud,
    credentials_configured,
)
from cloud_agent.logging_utils import get_logger
from cloud_agent.settings import application_name, integer_setting, text_setting

if TYPE_CHECKING:
    import httpx

    from cloud_agent.accounts.mail import AccountMail

logger = get_logger(__name__)

#: Tencent SES documents this bound on the serialized template variables.
TEMPLATE_DATA_LIMIT_BYTES = 800
_SENDER = re.compile(r"[^\s<>@]+@[^\s<>@]+\.[^\s<>@]+")

#: The free text of a person's that a message carries: an application's use case and the reason
#: for a refusal. Only these are shortened to fit; the console and the waiting list hold them whole.
_FREE_TEXT = ("purpose", "reason")

#: The approved template each kind of mail is sent through.
TEMPLATE_FOR_KIND = {
    "verify_email": "verification",
    "bind_email": "verification",
    "reset_password": "password_reset",
    "account_exists": "password_reset",
    "approved": "approval",
    "rejected": "rejection",
    "new_application": "admin_signup",
}


def _template_id(template: str) -> int:
    return integer_setting(f"accounts.tencent_ses_template_{template}")


def _template(mail: AccountMail) -> str:
    """The approved template a message goes through."""
    if mail.kind == "verify_email" and mail.code and _template_id("verification_code"):
        return "verification_code"
    return TEMPLATE_FOR_KIND.get(mail.kind, "notice")


def _data(mail: AccountMail, template: str) -> dict[str, str]:
    site = application_name()
    if template == "notice":
        return {"site_name": site, "body": render(mail)[1]}
    data = {"site_name": site, "link": mail.link}
    if template == "verification_code":
        data["code"] = mail.code
    data.update({key: value for key, value in mail.details.items() if key != "html"})
    return data


def _template_data(mail: AccountMail, template: str) -> str:
    """The template's variables as SES takes them, the free text cut where they do not fit."""
    data = _data(mail, template)
    encoded = _encoded(data)
    name = next((name for name in _FREE_TEXT if data.get(name)), None)
    if _fits(encoded) or name is None:
        return encoded
    text = data[name]

    def cut(length: int) -> str:
        return _encoded({**data, name: text[:length].rstrip() + "…"})

    # Escapes and wide characters make no fixed number of characters fit.
    too_long = bisect_left(range(len(text)), True, key=lambda length: not _fits(cut(length)))
    return cut(too_long - 1) if too_long else encoded


def _encoded(data: dict[str, str]) -> str:
    return json.dumps(
        {key: html.escape(value, quote=True) for key, value in data.items()},
        ensure_ascii=False,
        separators=(",", ":"),
    )


def _fits(encoded: str) -> bool:
    return len(encoded.encode("utf-8")) <= TEMPLATE_DATA_LIMIT_BYTES


def template_refusal(mail: AccountMail) -> str | None:
    """Why SES would refuse this message before sending it, or ``None``.

    Administrator mail is told this when it is previewed and created, not by every recipient
    failing.
    """
    template = _template(mail)
    if not _template_id(template):
        return (
            f"Tencent SES has no approved {template} template configured "
            f"(accounts.tencent_ses_template_{template}) to send this message through."
        )
    size = len(_template_data(mail, template).encode("utf-8"))
    if size > TEMPLATE_DATA_LIMIT_BYTES:
        return (
            f"Tencent SES sends this message through its {template} template, whose variables "
            f"are limited to {TEMPLATE_DATA_LIMIT_BYTES} bytes; this one needs {size}. Shorten "
            "it, or deliver account mail by SMTP (Admin → Settings → Accounts → Email "
            "transport)."
        )
    return None


class TencentSesMailer:
    """``SendEmail`` with one approved template per kind of account mail."""

    def __init__(self, transport: httpx.BaseTransport | None = None) -> None:
        self._transport = transport

    @property
    def configured(self) -> bool:
        """Credentials, an approved sender and the verification and reset templates."""
        return bool(
            credentials_configured()
            and _SENDER.fullmatch(text_setting("accounts.tencent_ses_from_email").strip())
            and _template_id("verification")
            and _template_id("password_reset")
        )

    @property
    def carries_codes(self) -> bool:
        """Whether a template approved with the verification code is configured."""
        return bool(_template_id("verification_code"))

    @property
    def sender(self) -> str:
        """The address mail comes from, with its name if it has one; empty if none is set."""
        address = text_setting("accounts.tencent_ses_from_email").strip()
        name = text_setting("accounts.tencent_ses_from_name").strip()
        return f"{name} <{address}>" if name and address else address

    def send(self, mail: AccountMail) -> bool | None:
        """Deliver one message (``AccountMailer.send``)."""
        template = _template(mail)
        template_id = _template_id(template)
        if not self.configured or not template_id:
            logger.warning(
                "agent_ses_template_unavailable template=%s",
                template,
                extra={"event": "agent_ses_template_unavailable"},
            )
            return False
        data = _template_data(mail, template)
        name = text_setting("accounts.tencent_ses_from_name").strip()
        too_long = not _fits(data)
        if too_long or any(char in name for char in "\r\n:<>"):
            cause = "too_long" if too_long else "sender_name"
            logger.warning(
                "agent_ses_message_refused kind=%s cause=%s",
                mail.kind,
                cause,
                extra={"event": "agent_ses_message_refused", "kind": mail.kind, "cause": cause},
            )
            return False
        try:
            result = call_tencent_cloud(
                "ses",
                "SendEmail",
                "2020-10-02",
                text_setting("accounts.tencent_ses_region").strip(),
                {
                    "FromEmailAddress": self.sender,
                    "Destination": [mail.to],
                    "Subject": render(mail)[0],
                    "Template": {"TemplateID": template_id, "TemplateData": data},
                    "TriggerType": 1,
                    "Unsubscribe": "0",
                },
                transport=self._transport,
            )
        except TencentCloudError as error:
            logger.warning(
                "agent_ses_send_failed code=%s", error, extra={"event": "agent_ses_send_failed"}
            )
            return None if error.may_pass else False
        return bool(result.get("MessageId"))

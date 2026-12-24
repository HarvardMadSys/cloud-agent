"""Sign-up policy: who may register, and who is approved without waiting.

``manual`` (the default) approves nobody. ``domains`` approves every verified account while the
domain list is empty, otherwise only a proven email on a listed domain.
"""

from __future__ import annotations

import re
from typing import TYPE_CHECKING

from email_validator import EmailNotValidError, validate_email

from cloud_agent.settings import boolean_setting, text_setting

if TYPE_CHECKING:
    from cloud_agent.ports.accounts import LocalAccountRepository

#: Disposable and reserved mail domains refused at sign-up.
BLOCKED_EMAIL_DOMAINS: frozenset[str] = frozenset(
    {
        "example.com",
        "example.org",
        "example.net",
        "test.com",
        "test.org",
        "mailinator.com",
        "guerrillamail.com",
        "guerrillamail.net",
        "tempmail.com",
        "tempmail.net",
        "10minutemail.com",
        "yopmail.com",
        "trashmail.com",
        "throwawaymail.com",
        "fakeinbox.com",
        "getairmail.com",
        "dispostable.com",
        "maildrop.cc",
    }
)

#: RFC 2606 reserved top-level domains, which never receive real mail.
_RESERVED_TLDS: tuple[str, ...] = (".test", ".example", ".invalid", ".localhost")

_DOMAIN = re.compile(r"[a-z0-9]([a-z0-9-]*[a-z0-9])?(\.[a-z0-9]([a-z0-9-]*[a-z0-9])?)+")

#: The audit actor of an approval the policy made.
POLICY_ACTOR = "signup-policy"


def ascii_domain(domain: str) -> str:
    """An international domain in its ``xn--`` form; any other text unchanged."""
    if domain.isascii():
        return domain
    try:
        return validate_email(f"a@{domain}", check_deliverability=False).ascii_domain or domain
    except EmailNotValidError:
        return domain


def email_domain(email: str) -> str:
    """The domain of a normalized address, lowercased and ASCII; empty when there is none."""
    return ascii_domain(email.rsplit("@", 1)[1].strip().lower()) if "@" in email else ""


def is_email_domain_blocked(email: str) -> bool:
    """Whether an address uses a disposable or reserved domain."""
    domain = email_domain(email)
    if not domain:
        return False
    if domain in BLOCKED_EMAIL_DOMAINS:
        return True
    return any(domain == tld[1:] or domain.endswith(tld) for tld in _RESERVED_TLDS)


def parse_signup_domain(raw: str) -> tuple[str, bool]:
    """``(domain, is_wildcard)`` for an administrator's entry, or :class:`ValueError`.

    ``*.example.edu`` is a wildcard matching subdomains only. An international domain is
    returned in its ``xn--`` form, as :func:`email_domain` returns an address's.
    """
    value = raw.strip().lower().rstrip(".")
    wildcard = value.startswith("*.")
    if wildcard:
        value = value[2:]
    value = ascii_domain(value)
    if "*" in value or not _DOMAIN.fullmatch(value) or len(value) > 253:
        raise ValueError("Enter a domain such as example.edu or *.example.edu.")
    return value, wildcard


def require_email_verification() -> bool:
    """Whether a new email account must prove its address before it is verified."""
    return boolean_setting("accounts.require_email_verification")


def approval_policy() -> str:
    """``manual`` or ``domains``."""
    value = text_setting("accounts.approval_policy")
    return value if value in ("manual", "domains") else "manual"


def admin_notify_enabled() -> bool:
    """Whether administrators are mailed about an application waiting for approval."""
    return boolean_setting("accounts.signup_admin_notify")


def notify_recipients() -> list[str]:
    """The configured new-application recipients; empty means every administrator."""
    raw = text_setting("accounts.signup_notify_emails")
    return list(dict.fromkeys(item.strip() for item in raw.split(",") if item.strip()))


def admin_emails() -> set[str]:
    """The configured administrator addresses, lowercased (``accounts.admin_emails``)."""
    raw = text_setting("accounts.admin_emails")
    return {item.strip().lower() for item in raw.split(",") if item.strip()}


def terms_url() -> str:
    """Where the Terms of Service are published, or empty."""
    return text_setting("accounts.terms_url").strip()


async def approves_automatically(
    accounts: LocalAccountRepository, email: str | None, *, proven: bool
) -> bool:
    """Whether the policy approves an account with this email (or none) once verified.

    An email accepted unproven because email verification is off says nothing about who holds the
    mailbox, so a listed domain does not approve it.
    """
    if approval_policy() != "domains":
        return False
    empty, allowed = await accounts.signup_domain_policy(email_domain(email or ""))
    return empty or (bool(email) and proven and allowed)

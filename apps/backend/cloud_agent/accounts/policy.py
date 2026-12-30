"""Sign-up policy: who may register, and who is approved without waiting.

``manual`` (the default) approves nobody. ``domains`` approves every verified account while the
domain list is empty, otherwise only a proven email on a listed domain.
"""

from __future__ import annotations

from cloud_agent.domain.signup_domains import (
    SIGNUP_DOMAINS,
    ascii_domain,
    domain_entries,
    lists_domain,
)
from cloud_agent.settings import boolean_setting, text_setting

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

#: The audit actor of an approval the policy made.
POLICY_ACTOR = "signup-policy"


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


def require_email_verification() -> bool:
    """Whether a new email account must prove its address before it is verified."""
    return boolean_setting("accounts.require_email_verification")


def approval_policy() -> str:
    """``manual`` or ``domains``."""
    value = text_setting("accounts.approval_policy")
    return value if value in ("manual", "domains") else "manual"


def signup_domains() -> list[str]:
    """The entries of the domain list, which only the ``domains`` policy reads."""
    return domain_entries(text_setting(SIGNUP_DOMAINS))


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


def approves_automatically(email: str | None, *, proven: bool) -> bool:
    """Whether the policy approves an account with this email (or none) once verified.

    An email accepted unproven because email verification is off says nothing about who holds the
    mailbox, so a listed domain does not approve it.
    """
    if approval_policy() != "domains":
        return False
    return not signup_domains() or (proven and on_listed_domain(email))


def on_listed_domain(email: str | None) -> bool:
    """Whether the domain list names the domain of this address."""
    return bool(email) and lists_domain(signup_domains(), email_domain(email or ""))

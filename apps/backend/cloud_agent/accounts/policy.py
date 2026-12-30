"""Sign-up policy: who may register, and who is approved without waiting.

``manual`` (the default) approves nobody. ``domains`` approves every verified account while the
domain list is empty, otherwise only a proven email on a listed domain.
"""

from __future__ import annotations

from typing import TYPE_CHECKING, Any

from cloud_agent.domain.sign_in_provider import KEY_APPROVE
from cloud_agent.domain.signup_domains import (
    SIGNUP_DOMAINS,
    SignupPolicy,
    domain_entries,
    email_domain,
)
from cloud_agent.settings import boolean_setting, saved_values, text_setting

if TYPE_CHECKING:
    from collections.abc import Mapping

_APPROVAL_POLICY = "accounts.approval_policy"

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
#: The audit actor of an approval that ``sign_in_provider.approve_new_accounts`` gives.
PROVIDER_ACTOR = "sign-in-provider"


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
    """``manual`` or ``domains``, as this process has read it: for display alone.

    What decides on an account is :func:`signup_policy`.
    """
    value = text_setting(_APPROVAL_POLICY)
    return value if value in ("manual", "domains") else "manual"


def signup_policy(saved: Mapping[str, Any]) -> SignupPolicy:
    """The policy in ``saved``, the stored values of the settings as they were just read.

    This process may have read them five seconds ago, or longer while the database failed, and a
    domain that was removed since must let nobody in. Without values it approves nobody.
    """
    read = (_APPROVAL_POLICY, SIGNUP_DOMAINS)
    values, _problems = saved_values({key: saved[key] for key in read if key in saved})
    return SignupPolicy(
        by_domain=values[_APPROVAL_POLICY] == "domains",
        entries=tuple(domain_entries(str(values[SIGNUP_DOMAINS]))),
    )


def provider_approves(saved: Mapping[str, Any]) -> bool:
    """Whether ``saved``, read as for :func:`signup_policy`, approves the provider's new accounts."""
    values, _problems = saved_values(
        {KEY_APPROVE: saved[KEY_APPROVE]} if KEY_APPROVE in saved else {}
    )
    return bool(values[KEY_APPROVE])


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

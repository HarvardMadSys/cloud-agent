"""The account system's deployment settings.

Cloud Agent has one account system, in its own database.
"""

from __future__ import annotations

import os
from functools import lru_cache
from urllib.parse import urlsplit

from cryptography.hazmat.primitives import hashes
from cryptography.hazmat.primitives.kdf.hkdf import HKDF

from cloud_agent.settings import setting_env

#: Signs nothing and is shared with nothing: every session, email token and
#: abuse-counter key is a keyed hash under a purpose-specific key derived from
#: it.
ENV_LOCAL_SESSION_SECRET = "AGENT_LOCAL_SESSION_SECRET"

#: The web app's public origin and base path. Mail links are built from this
#: alone, never from a request's ``Host`` or forwarding headers.
ENV_WEB_BASE_URL = "AGENT_WEB_BASE_URL"

MIN_SECRET_BYTES = 32

#: The session cookie. ``__Host-`` binds it to this host over HTTPS.
LOCAL_SESSION_COOKIE = "__Host-cloud_agent_local_session"
#: The plain-HTTP development name, used only where the cookie is not Secure.
LOCAL_SESSION_COOKIE_INSECURE = "cloud_agent_local_session"

#: ``0``, ``false`` or ``no`` drops ``Secure`` from the session and device
#: cookies, for plain-HTTP development only.
ENV_SESSION_COOKIE_SECURE = "AGENT_SESSION_COOKIE_SECURE"


def session_cookie_is_secure() -> bool:
    """Whether the session and device cookies carry ``Secure``, as by default."""
    raw = (setting_env(ENV_SESSION_COOKIE_SECURE) or "").strip().lower()
    return raw not in ("0", "false", "no")


def local_session_ttl_s() -> int:
    """The configured lifetime of a new local session, in seconds."""
    from cloud_agent.settings import integer_setting

    return integer_setting("accounts.session_ttl_days") * 24 * 60 * 60


#: How long an emailed link stays usable.
VERIFY_EMAIL_TTL_S = 24 * 60 * 60
RESET_PASSWORD_TTL_S = 60 * 60
#: Checks a verification mail's code allows, right or wrong, before it matches
#: nothing more. Its link still works.
EMAIL_CODE_MAX_ATTEMPTS = 5
#: Wrong codes an account may enter over its whole life, across every mail.
#: Past this, no code verifies the account's address: only its link does.
#: A resend supersedes the code and the daily limit reopens, so without it a
#: wrong code could be retried ten a day for as long as the account lasts.
EMAIL_CODE_MAX_FAILURES = 20


class LocalAuthNotConfigured(RuntimeError):
    """A setting the account system needs is missing or unsafe."""


def _local_secret() -> bytes:
    secret = (os.environ.get(ENV_LOCAL_SESSION_SECRET) or "").strip()
    if len(secret.encode()) < MIN_SECRET_BYTES:
        raise LocalAuthNotConfigured(
            f"{ENV_LOCAL_SESSION_SECRET} must be set to at least {MIN_SECRET_BYTES} bytes; "
            "generate one with `openssl rand -base64 32`"
        )
    return secret.encode()


@lru_cache(maxsize=32)
def _derived(secret: bytes, purpose: str) -> bytes:
    return HKDF(
        algorithm=hashes.SHA256(),
        length=32,
        salt=None,
        info=f"cloud-agent/local-accounts/{purpose}/v1".encode(),
    ).derive(secret)


def derived_key(purpose: str) -> bytes:
    """A 256-bit key for one purpose, derived from the local session secret.

    Raises:
        LocalAuthNotConfigured: The secret is missing, short or reused.
    """
    return _derived(_local_secret(), purpose)


def check_local_configuration() -> None:
    """Refuse to start without the account system's secret.

    Raises:
        LocalAuthNotConfigured: Something the account system needs is unusable.
    """
    _local_secret()


def signup_flag_enabled() -> bool:
    """Whether an administrator left public sign-up on (``accounts.signup_enabled``)."""
    from cloud_agent.settings import boolean_setting

    return boolean_setting("accounts.signup_enabled")


def mail_web_base_url(*, allow_http: bool) -> str:
    """The configured web base for emailed links, without a trailing slash.

    Raises:
        LocalAuthNotConfigured: Unset, relative, carrying a query or fragment,
            or plain HTTP where the session cookie is Secure.
    """
    raw = (setting_env(ENV_WEB_BASE_URL) or "").strip().rstrip("/")
    try:
        parts = urlsplit(raw)
    except ValueError:
        parts = None
    schemes = ("https", "http") if allow_http else ("https",)
    if (
        parts is None
        or parts.scheme not in schemes
        or not parts.hostname
        or parts.query
        or parts.fragment
        or parts.username
        or parts.password
    ):
        raise LocalAuthNotConfigured(
            f"{ENV_WEB_BASE_URL} must be this deployment's absolute "
            f"{' or '.join(schemes)} web address to send account email"
        )
    return raw


__all__ = [
    "EMAIL_CODE_MAX_ATTEMPTS",
    "EMAIL_CODE_MAX_FAILURES",
    "ENV_LOCAL_SESSION_SECRET",
    "ENV_SESSION_COOKIE_SECURE",
    "ENV_WEB_BASE_URL",
    "LOCAL_SESSION_COOKIE",
    "LOCAL_SESSION_COOKIE_INSECURE",
    "RESET_PASSWORD_TTL_S",
    "VERIFY_EMAIL_TTL_S",
    "LocalAuthNotConfigured",
    "check_local_configuration",
    "derived_key",
    "local_session_ttl_s",
    "mail_web_base_url",
    "session_cookie_is_secure",
    "signup_flag_enabled",
]

"""Sign-up cookies: recognize the browser that signed an account up.

A verification link proves the mailbox, not that whoever follows it chose the
account's password. Whoever signs up first with somebody else's address keeps
the password they chose; were the address's holder to follow the link, the
address would be proven for that account, and its creator would sign in to an
account the administrator address list or the sign-up domain list trusts. So a
link is redeemed only by the account's own (``POST /v1/auth/verify-email``):
the browser that signed it up, a browser signed in to it, or whoever gives its
password. This cookie is how the browser that signed up is recognized, so the
usual sign-up, followed by the link in the same browser, asks for nothing more.

A sign-up that mails a verification link gives the browser an entry: for the
account it made, the HMAC-SHA256 of a fixed label and the account's id under a
key derived from ``AGENT_LOCAL_SESSION_SECRET`` for this use alone; for an
address that already had an account, 32 random bytes, so the cookie, as the
answer, says nothing about who signed up before. A sign-in refused only
because the account's address is unverified gives the browser the account's
entry too: it proved the password, which is what the link would ask for there,
and the refusal sends the owner to the link. Each entry is 43 base64url
characters; the cookie keeps up to :data:`MAX_ENTRIES`, newest first, joined
by ``.``. An entry the backend did not issue, or one for another account, is
passed over silently.

An entry carries no authority on its own: it only lets the link mailed to the
account's address be followed in that browser. Nothing revokes one; it expires
with the cookie (:data:`LIFETIME_SECONDS`), and changing the local secret
invalidates every entry.
"""

from __future__ import annotations

import base64
import hashlib
import hmac
import re
import secrets
from typing import TYPE_CHECKING

from cloud_agent.accounts.config import (
    LocalAuthNotConfigured,
    derived_key,
    session_cookie_is_secure,
)

if TYPE_CHECKING:
    from collections.abc import Mapping

    from starlette.responses import Response

#: Entries one cookie keeps: as many accounts as one browser may hold.
MAX_ENTRIES = 5
#: How long the cookie lasts after the sign-up that set it: a link resent
#: within the week opens in that browser as the first one does.
LIFETIME_SECONDS = 7 * 24 * 60 * 60
#: ``Path=/`` as the device cookie: the API's prefix is not known here.
COOKIE_PATH = "/"
#: ``__Host-`` wherever the cookie is ``Secure``, as the session cookie.
COOKIE_NAME = "__Host-cloud_agent_signup"
COOKIE_NAME_INSECURE = "cloud_agent_signup"

_LABEL = b"cloud-agent/signup-binding/v1\x00"
_ENTRY_BYTES = 32
_ENTRY = re.compile(r"[A-Za-z0-9_-]{43}")


def cookie_name() -> str:
    """The name the cookie is set and read under on this deployment."""
    return COOKIE_NAME if session_cookie_is_secure() else COOKIE_NAME_INSECURE


def _key() -> bytes | None:
    try:
        return derived_key("signup-binding")
    except LocalAuthNotConfigured:
        return None


def _encode(raw: bytes) -> str:
    return base64.urlsafe_b64encode(raw).rstrip(b"=").decode("ascii")


def _entry(key: bytes, account_id: str) -> str:
    return _encode(hmac.new(key, _LABEL + account_id.encode(), hashlib.sha256).digest())


def _entries(value: str | None) -> list[str]:
    if not value:
        return []
    return [
        text
        for text in value.split(".", MAX_ENTRIES)[:MAX_ENTRIES]
        if _ENTRY.fullmatch(text) is not None
    ]


def signed_up_here(cookies: Mapping[str, str], account_id: str) -> bool:
    """Whether the request's cookie holds the entry of a sign-up that made the account."""
    value = cookies.get(cookie_name())
    key = _key() if value else None
    if key is None:
        return False
    expected = _entry(key, account_id)
    matched = False
    for entry in _entries(value):
        matched |= hmac.compare_digest(expected, entry)
    return matched


def remember_signup(
    response: Response, account_id: str | None, cookies: Mapping[str, str] | None
) -> None:
    """Set the cookie with a fresh entry ahead of the browser's others.

    ``account_id`` is the account the sign-up made, or ``None`` when its
    address already had one: the entry is then random, of the same form, so
    the response is the same either way. Nothing is set without the key.
    """
    key = _key()
    if key is None:
        return
    fresh = (
        _entry(key, account_id)
        if account_id is not None
        else _encode(secrets.token_bytes(_ENTRY_BYTES))
    )
    kept = [entry for entry in _entries((cookies or {}).get(cookie_name())) if entry != fresh]
    response.set_cookie(
        cookie_name(),
        ".".join([fresh, *kept][:MAX_ENTRIES]),
        max_age=LIFETIME_SECONDS,
        path=COOKIE_PATH,
        secure=session_cookie_is_secure(),
        httponly=True,
        samesite="lax",
    )


__all__ = [
    "COOKIE_NAME",
    "COOKIE_NAME_INSECURE",
    "COOKIE_PATH",
    "LIFETIME_SECONDS",
    "MAX_ENTRIES",
    "cookie_name",
    "remember_signup",
    "signed_up_here",
]

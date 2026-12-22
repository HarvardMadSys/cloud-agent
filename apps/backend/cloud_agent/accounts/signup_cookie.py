"""Sign-up cookies: recognize the browser that signed an account up.

A verification link proves the mailbox, not who chose the account's password: somebody may sign up
with another's address and wait for its holder to follow the link. So a link is redeemed only by the
browser that signed up, a browser signed in to the account, or whoever gives its password (``POST
/v1/auth/verify-email``).

An entry is the HMAC of the account's id, or random bytes for an address that already had an
account, so the cookie says nothing about who signed up before. It carries no other authority and
expires with the cookie.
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

#: As many accounts as one browser may hold.
MAX_ENTRIES = 5
#: A link resent within the week opens in that browser as the first one does.
LIFETIME_SECONDS = 7 * 24 * 60 * 60
#: The API's prefix is not known here.
COOKIE_PATH = "/"
#: ``__Host-`` wherever the cookie is ``Secure``.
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

    ``account_id`` is ``None`` when the address already had an account: the entry is then random, of
    the same form, so the response is the same either way.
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

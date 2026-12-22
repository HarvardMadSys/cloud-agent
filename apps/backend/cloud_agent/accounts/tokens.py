"""Opaque account credentials: session cookies, emailed tokens and codes, admin tokens, account ids.

A session is a random value the database knows only by its keyed hash. It is
not a JWT and carries no claims, so it cannot be mistaken for a worker token
(``ajt.``), and nothing in it is an authorization cache: every request reads
the account afresh. A named admin token (``caat1.``) is the same: random, kept
only by its keyed hash, and read afresh on every request.
"""

from __future__ import annotations

import hashlib
import hmac
import re
import secrets
import time
from typing import TypeGuard

from cloud_agent.accounts.config import derived_key

#: The local session's recognisable shape: a version prefix and 256 random bits.
SESSION_PREFIX = "cals1."
_SESSION_SHAPE = re.compile(r"cals1\.[A-Za-z0-9_-]{43}")

#: A browser's cookie value names the browser session holding its signed-in
#: accounts. It has the local session's shape: the cookie keeps its name, its
#: attributes and its value's form. Each account's own session value is never
#: handed out; it is kept only by its hash, under a different key.
BROWSER_PREFIX = SESSION_PREFIX

#: A named admin token: a prefix of its own, so a scanner finds a leaked one
#: (``tests/unit/test_no_committed_credentials.py``), and 256 random bits.
ADMIN_TOKEN_PREFIX = "caat1."
_ADMIN_TOKEN_SHAPE = re.compile(r"caat1\.[A-Za-z0-9_-]{43}")

#: An emailed token: 256 random bits, URL-safe, no prefix.
_EMAIL_TOKEN_SHAPE = re.compile(r"[A-Za-z0-9_-]{43}")
#: The code a verification mail shows beside its link: six decimal digits.
_EMAIL_CODE_SHAPE = re.compile(r"[0-9]{6}")

_CROCKFORD = "0123456789ABCDEFGHJKMNPQRSTVWXYZ"


def new_session_token() -> str:
    """Return a fresh local session value."""
    return SESSION_PREFIX + secrets.token_urlsafe(32)


def looks_like_session_token(value: str | None) -> bool:
    """Whether a presented value has the local session's shape."""
    return bool(value) and _SESSION_SHAPE.fullmatch(value or "") is not None


def new_browser_token() -> str:
    """Return a fresh browser cookie value."""
    return BROWSER_PREFIX + secrets.token_urlsafe(32)


def looks_like_browser_token(value: str | None) -> bool:
    """Whether a presented value may name a browser: the local session's shape."""
    return looks_like_session_token(value)


def browser_hash(token: str) -> bytes:
    """Hash a browser cookie value for lookup."""
    return keyed_hash("browser", token)


def new_admin_token() -> str:
    """Return a fresh named admin token. It is shown once and kept only by its hash."""
    return ADMIN_TOKEN_PREFIX + secrets.token_urlsafe(32)


def looks_like_admin_token(value: str | None) -> TypeGuard[str]:
    """Whether a presented value carries the named admin token's prefix.

    Structural only: it decides that the credential is resolved as an admin
    token, so a malformed one is refused as one rather than tried as a session.
    """
    return value is not None and value.startswith(ADMIN_TOKEN_PREFIX)


def admin_token_hash(token: str) -> bytes | None:
    """The keyed hash a named admin token is stored by; ``None`` for a malformed one."""
    if _ADMIN_TOKEN_SHAPE.fullmatch(token) is None:
        return None
    return keyed_hash("admin-token", token)


#: What the admin-token key's fingerprint is an HMAC of. It cannot be a
#: token, so no stored hash shares its value.
_ADMIN_TOKEN_KEY_LABEL = b"cloud-agent/admin-token/key-fingerprint/v1"
#: Bytes of the fingerprint kept: enough to tell one key from the next.
ADMIN_TOKEN_KEY_FINGERPRINT_BYTES = 8


def admin_token_key_fingerprint() -> bytes:
    """A short fingerprint of the key :func:`admin_token_hash` uses now.

    An HMAC of a fixed label under that key, cut to 8 bytes: a token stored
    with another fingerprint was hashed before ``AGENT_LOCAL_SESSION_SECRET``
    was rotated, and no request can present it any more. It reveals nothing
    of the key.
    """
    digest = hmac.new(derived_key("admin-token"), _ADMIN_TOKEN_KEY_LABEL, hashlib.sha256).digest()
    return digest[:ADMIN_TOKEN_KEY_FINGERPRINT_BYTES]


def phone_hash(phone: str) -> bytes:
    """Hash a canonical phone number: codes are keyed by it, never by the number."""
    return keyed_hash("phone", phone)


def phone_code_hash(phone: str, purpose: str, account_id: str | None, code: str) -> bytes:
    """Bind a six-digit code to its number, purpose and account, under a key of its own.

    Domain separation keeps a code for one purpose or account from verifying
    another, and the key keeps a leaked table from enumerating the codes.
    """
    return keyed_hash(
        "phone-code", "\x00".join(("phone-otp-v1", phone, purpose, account_id or "", code))
    )


def new_email_token() -> str:
    """Return a fresh single-use token for a verification or reset link."""
    return secrets.token_urlsafe(32)


def looks_like_email_token(value: str | None) -> bool:
    """Whether a presented value has an emailed token's shape."""
    return bool(value) and _EMAIL_TOKEN_SHAPE.fullmatch(value or "") is not None


def new_email_code() -> str:
    """Return a fresh six-digit code for a verification mail."""
    return f"{secrets.randbelow(1_000_000):06d}"


def looks_like_email_code(value: str | None) -> bool:
    """Whether a presented value has a verification code's shape."""
    return bool(value) and _EMAIL_CODE_SHAPE.fullmatch(value or "") is not None


def email_code_hash(account_id: str, code: str) -> bytes:
    """Bind a verification mail's code to its account, under a key of its own.

    The key keeps a leaked table from enumerating the codes, and the account
    keeps one account's code from matching another's.
    """
    return keyed_hash("email-code", "\x00".join(("email-otp-v1", account_id, code)))


def keyed_hash(purpose: str, value: str) -> bytes:
    """The 32-byte keyed hash the database stores in place of ``value``."""
    return hmac.new(derived_key(purpose), value.encode(), hashlib.sha256).digest()


def session_hash(token: str) -> bytes:
    """Hash a session value for lookup."""
    return keyed_hash("session", token)


def email_token_hash(token: str) -> bytes:
    """Hash an emailed token for lookup."""
    return keyed_hash("email-token", token)


def rate_limit_key(bucket: str, value: str) -> bytes:
    """Hash an abuse-counter key; raw emails and addresses are never stored."""
    return keyed_hash("rate-limit", f"{bucket}\x00{value}")


def new_account_id() -> str:
    """Mint a ULID: 48 bits of milliseconds, then 80 random bits, Crockford base32."""
    value = (int(time.time() * 1000) << 80) | secrets.randbits(80)
    chars = []
    for _ in range(26):
        chars.append(_CROCKFORD[value & 31])
        value >>= 5
    return "".join(reversed(chars))


def new_session_id() -> str:
    """A non-secret handle for one session row."""
    return secrets.token_hex(16)


__all__ = [
    "ADMIN_TOKEN_KEY_FINGERPRINT_BYTES",
    "ADMIN_TOKEN_PREFIX",
    "BROWSER_PREFIX",
    "SESSION_PREFIX",
    "admin_token_hash",
    "admin_token_key_fingerprint",
    "browser_hash",
    "email_code_hash",
    "email_token_hash",
    "keyed_hash",
    "looks_like_admin_token",
    "looks_like_browser_token",
    "looks_like_email_code",
    "looks_like_email_token",
    "looks_like_session_token",
    "new_account_id",
    "new_admin_token",
    "new_browser_token",
    "new_email_code",
    "new_email_token",
    "new_session_id",
    "new_session_token",
    "phone_code_hash",
    "phone_hash",
    "rate_limit_key",
    "session_hash",
]

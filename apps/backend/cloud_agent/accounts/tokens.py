"""Opaque account credentials: random values the database knows only by their keyed hashes.

They carry no claims: every request reads the account or token afresh.
"""

from __future__ import annotations

import hashlib
import hmac
import re
import secrets
import time
from typing import TypeGuard

from cloud_agent.accounts.config import derived_key

#: A version prefix and 256 random bits.
SESSION_PREFIX = "cals1."
_SESSION_SHAPE = re.compile(r"cals1\.[A-Za-z0-9_-]{43}")


#: A prefix of its own, so a scanner finds a leaked one
#: (``tests/unit/test_no_committed_credentials.py``).
ADMIN_TOKEN_PREFIX = "caat1."
_ADMIN_TOKEN_SHAPE = re.compile(r"caat1\.[A-Za-z0-9_-]{43}")

_EMAIL_TOKEN_SHAPE = re.compile(r"[A-Za-z0-9_-]{43}")
_EMAIL_CODE_SHAPE = re.compile(r"[0-9]{6}")

_CROCKFORD = "0123456789ABCDEFGHJKMNPQRSTVWXYZ"


def new_session_token() -> str:
    """Return a fresh account session value, kept only by its hash and never handed out."""
    return SESSION_PREFIX + secrets.token_urlsafe(32)


def looks_like_session_token(value: str | None) -> bool:
    """Whether a presented value has the local session's shape."""
    return bool(value) and _SESSION_SHAPE.fullmatch(value or "") is not None


def new_browser_token() -> str:
    """Return a fresh cookie value, naming the browser session that holds its accounts."""
    return SESSION_PREFIX + secrets.token_urlsafe(32)


def browser_hash(token: str) -> bytes:
    """Hash a browser cookie value for lookup."""
    return keyed_hash("browser", token)


def new_admin_token() -> str:
    """Return a fresh named admin token, shown once."""
    return ADMIN_TOKEN_PREFIX + secrets.token_urlsafe(32)


def looks_like_admin_token(value: str | None) -> TypeGuard[str]:
    """Whether a presented value carries the named admin token's prefix.

    A malformed one is then refused as an admin token rather than tried as a session.
    """
    return value is not None and value.startswith(ADMIN_TOKEN_PREFIX)


def admin_token_hash(token: str) -> bytes | None:
    """The keyed hash a named admin token is stored by; ``None`` for a malformed one."""
    if _ADMIN_TOKEN_SHAPE.fullmatch(token) is None:
        return None
    return keyed_hash("admin-token", token)


#: The fingerprint's label cannot be a token, so no stored hash shares its value.
_ADMIN_TOKEN_KEY_LABEL = b"cloud-agent/admin-token/key-fingerprint/v1"
#: Bytes of the fingerprint kept: enough to tell one key from the next.
ADMIN_TOKEN_KEY_FINGERPRINT_BYTES = 8


def admin_token_key_fingerprint() -> bytes:
    """A short fingerprint of the key :func:`admin_token_hash` uses now.

    A token stored with another one was hashed before ``AGENT_LOCAL_SESSION_SECRET`` was rotated.
    """
    digest = hmac.new(derived_key("admin-token"), _ADMIN_TOKEN_KEY_LABEL, hashlib.sha256).digest()
    return digest[:ADMIN_TOKEN_KEY_FINGERPRINT_BYTES]


def phone_hash(phone: str) -> bytes:
    """Hash a canonical phone number: codes are keyed by it, never by the number."""
    return keyed_hash("phone", phone)


def phone_code_hash(phone: str, purpose: str, account_id: str | None, code: str) -> bytes:
    """Bind a six-digit code to its number, purpose and account, under a key of its own.

    The key keeps a leaked table from enumerating the codes.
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
    """Bind a verification mail's code to its account, under a key of its own."""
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

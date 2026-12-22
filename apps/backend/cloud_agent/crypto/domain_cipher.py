"""Keys for encrypting stored credentials, one per domain, from one server secret.

A ciphertext of one domain cannot be decrypted, or planted, as another's.
"""

from __future__ import annotations

import base64
import hashlib
import os

from cryptography.fernet import Fernet


def domain_fernet(secret: str, domain: bytes) -> Fernet:
    """The authenticated cipher for ``domain``, derived from ``secret``."""
    digest = hashlib.sha256(domain + b"\0" + secret.encode("utf-8")).digest()
    return Fernet(base64.urlsafe_b64encode(digest))


def settings_root_key() -> str:
    """The secret that saved settings are encrypted under: ``AGENT_SETTINGS_ENCRYPTION_KEY``."""
    return os.environ.get("AGENT_SETTINGS_ENCRYPTION_KEY") or ""

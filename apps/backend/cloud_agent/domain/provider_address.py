"""The address of a provider that a credential was entered for, and goes to."""

from __future__ import annotations

from urllib.parse import urlsplit


def provider_address(value: str | None) -> str:
    """The address written one way, to compare it with another; "" for none.

    The host is in lower case, and there is no default port and no slash at the end.
    """
    value = (value or "").strip().rstrip("/")
    try:
        url = urlsplit(value)
        host, port = url.hostname, url.port
    except ValueError:
        return value
    if url.scheme != "https" or not host or any(char in value for char in "@?#"):
        return value
    named = f"[{host}]" if ":" in host else host
    return f"https://{named}{'' if port in (None, 443) else f':{port}'}{url.path}"

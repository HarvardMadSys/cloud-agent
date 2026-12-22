"""The secret this deployment sends the sign-in provider, and what must not hold it.

A provider may keep models for this deployment alone. An owner's key works from any
program, so it serves them only to a request that also carries this secret,
``model_sign_in.secret``. While that is set, for every owner connection on the
provider's origin, the control plane's own calls carry the secret and turns are
relayed: neither the key nor the secret enters the sandbox. The secret goes to that
one origin and nowhere else.

See "Models the provider keeps for this deployment" in ``docs/developer/operations.md``.
"""

from __future__ import annotations

from typing import TYPE_CHECKING
from urllib.parse import urlsplit

from cloud_agent.domain.model_sign_in import KEY_BASE_URL, KEY_SECRET
from cloud_agent.settings import text_setting

if TYPE_CHECKING:
    import httpx

SECRET_HEADER = "X-Application-Secret"

_Origin = tuple[str, str, int]


def _origin(url: str) -> _Origin | None:
    """The scheme, host and port ``url`` names; ``None`` unless it is a plain HTTPS URL."""
    try:
        parts = urlsplit(url)
        port = parts.port
    except ValueError:
        return None
    if parts.scheme != "https" or not parts.hostname or parts.username or parts.password:
        return None
    return parts.scheme, parts.hostname.lower(), port or 443


def _configured() -> tuple[_Origin, str] | None:
    """The sign-in provider's origin and the secret it is sent; ``None`` while either is unset."""
    secret = text_setting(KEY_SECRET).strip()
    origin = _origin(text_setting(KEY_BASE_URL).strip())
    if not secret or origin is None:
        return None
    return origin, secret


def secret_headers(url: str) -> dict[str, str]:
    """The header a request to ``url`` carries the secret in; empty for any other origin."""
    configured = _configured()
    if configured is None or _origin(url) != configured[0]:
        return {}
    return {SECRET_HEADER: configured[1]}


def keeps_key_from_sandbox(base_url: str) -> bool:
    """Whether a turn on an owner connection to ``base_url`` is relayed."""
    return bool(secret_headers(base_url))


async def add_secret(request: httpx.Request) -> None:
    """An ``httpx`` request hook: add the secret to a request bound for the provider.

    Decided from the URL about to be dialled, so no caller can send it elsewhere.
    The client it is installed on follows no redirects.
    """
    for name, value in secret_headers(str(request.url)).items():
        request.headers[name] = value


__all__ = ["SECRET_HEADER", "add_secret", "keeps_key_from_sandbox", "secret_headers"]

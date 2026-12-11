"""The secret this deployment sends the sign-in provider, and what must not hold it.

A provider may keep some of its models for this deployment alone. It cannot
tell this deployment's requests by the owner's key: the owner can read their
own key at the provider, and a sandbox on an owner connection holds it, so the
same key works from any other program. The provider therefore issues the
deployment a secret, and serves those models only to a request that carries
both the owner's key and the secret (``X-Application-Secret``).

An administrator saves it as ``model_sign_in.secret``. While it is set, two
things follow for every owner connection whose Base URL is on the sign-in
provider's origin (``model_sign_in.base_url``), however the connection was
made:

- **The control plane sends the secret with its own calls**: verification, the
  model listing and the reasoning-level read (:func:`add_secret`, on the
  client those calls share). One listing goes without it on purpose: the
  second of the two that find which models the provider keeps for this
  deployment (``application.kept_models``), which compares what the key is
  listed with the secret and without it.
- **A turn on the connection is relayed.** The member's CLI is launched at the
  host's model relay with its residency's placeholder, exactly as on a
  connection the deployment provides, and the relay adds the owner's key and
  the secret (``api.model_relay``). Neither enters the sandbox: a sandbox that
  held the secret could send it out, and then it would prove nothing.

The secret goes to that one origin and nowhere else. It names the deployment,
which the provider already knows from the sign-in callback's host, and says
nothing of who the owner is here (AGENTS.md § 5).

With the setting empty, nothing here applies: every owner connection hands
its key to its own turn's sandbox as before.

See "Models the provider keeps for this deployment" in ``docs/developer/operations.md``.
"""

from __future__ import annotations

from typing import TYPE_CHECKING
from urllib.parse import urlsplit

from cloud_agent.domain.model_sign_in import KEY_BASE_URL, KEY_SECRET
from cloud_agent.settings import text_setting

if TYPE_CHECKING:
    import httpx

#: The request header the secret travels in.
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
    """Whether a turn on an owner connection to ``base_url`` is relayed.

    True while the secret is set and ``base_url`` is on the sign-in provider's
    origin. The same predicate as :func:`secret_headers`, so a connection is
    relayed exactly when its requests need the secret added.
    """
    return bool(secret_headers(base_url))


async def add_secret(request: httpx.Request) -> None:
    """An ``httpx`` request hook: add the secret to a request bound for the provider.

    Decided from the URL about to be dialled, so no caller can send it
    elsewhere, and none leaves it out but by asking for a client without the
    hook (the kept-model read's second listing). The client it is installed on
    follows no redirects.
    """
    for name, value in secret_headers(str(request.url)).items():
        request.headers[name] = value


__all__ = ["SECRET_HEADER", "add_secret", "keeps_key_from_sandbox", "secret_headers"]

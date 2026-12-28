"""Refuse cross-site writes that ride on the session cookie.

``SameSite=Lax`` keeps the cookie off a cross-*site* POST but not off one from a
sibling host of the same site. This checks what the browser says, in the order
Go's ``net/http.CrossOriginProtection`` uses:

- A safe method passes, except the GETs that change state (:data:`STATE_CHANGING_GETS`).
- ``Sec-Fetch-Site: same-origin`` or ``none`` passes; any other value only with an
  ``Origin`` this deployment serves its web app from or, on pgAdmin's own paths, pgAdmin.
- Without it (an older browser, or plain HTTP), ``Origin`` must be one of those or
  the request's own ``Host``.
- With neither header the request did not come from a page, and passes.

Only requests carrying the session cookie are checked, since a bearer credential
is not ambient; and ``/v1/auth/*`` always, or a cross-site sign-in could put an
attacker's account in the victim's browser.

A plain ASGI middleware, so the event streams behind it are not buffered.
"""

from __future__ import annotations

import re
from typing import TYPE_CHECKING
from urllib.parse import urlsplit

from starlette.datastructures import Headers
from starlette.requests import cookie_parser

from cloud_agent.accounts.config import (
    LOCAL_SESSION_COOKIE,
    LOCAL_SESSION_COOKIE_INSECURE,
    session_cookie_is_secure,
)
from cloud_agent.api.admin_database import PGADMIN_PATH
from cloud_agent.api.errors import error_response
from cloud_agent.logging_utils import get_logger
from cloud_agent.settings import setting_env

if TYPE_CHECKING:
    from starlette.types import ASGIApp, Receive, Scope, Send

logger = get_logger(__name__)

_SAFE_METHODS = frozenset({"GET", "HEAD", "OPTIONS"})

#: The GETs that change state: they may start a chat's stopped container, or
#: record an environment action's outcome. ``tests/unit/test_cross_site_guard.py``
#: finds every such route and checks that it is here.
STATE_CHANGING_GETS = re.compile(
    r"/v1/agent/(?:"
    r"jobs/[^/]+/(?:files|files/image|files/download|files/restore|workspace/archive"
    r"|artifacts/images|terminals|terminals/[^/]+/stream|git|git/metadata|git/file)"
    r"|environment-action-runs/[^/]+"
    r")"
)

#: ``Sec-Fetch-Site`` values that name this origin, or no page at all.
_FIRST_PARTY = frozenset({"same-origin", "none"})

#: The proxy's paths, the only ones pgAdmin's pages write to.
_PGADMIN_PREFIX = f"{PGADMIN_PATH}/"

_DEFAULT_PORTS = {"http": 80, "https": 443}

_SESSION_COOKIES = (LOCAL_SESSION_COOKIE, LOCAL_SESSION_COOKIE_INSECURE)

_ALWAYS_CHECKED_PREFIX = "/v1/auth/"


def _origin(url: str) -> str | None:
    """Reduce a URL to the origin a browser would send for it."""
    try:
        parts = urlsplit(url.strip())
        port = parts.port
    except ValueError:
        return None
    if parts.scheme not in _DEFAULT_PORTS or not parts.hostname:
        return None
    host = parts.hostname.lower()
    if ":" in host:
        host = f"[{host}]"
    if port is not None and port != _DEFAULT_PORTS[parts.scheme]:
        host = f"{host}:{port}"
    return f"{parts.scheme}://{host}"


def trusted_origins(path: str) -> set[str]:
    """The origins of this deployment's pages that write to ``path``.

    Read per request: both are saved settings.
    """
    saved = [setting_env("AGENT_WEB_BASE_URL")]
    if path.startswith(_PGADMIN_PREFIX):
        saved.append(setting_env("AGENT_PGADMIN_PUBLIC_URL"))
    return {origin for url in saved if (origin := _origin(url or "")) is not None}


def first_party(headers: Headers, path: str) -> bool:
    """Whether a request to ``path`` came from a page that may write there, or from no browser."""
    site = headers.get("sec-fetch-site", "").strip().lower()
    if site in _FIRST_PARTY:
        return True
    origin = headers.get("origin", "").strip()
    if not site and not origin:
        return True
    if origin and _origin(origin) in trusted_origins(path):
        return True
    if site or not origin:
        return False
    host = headers.get("host", "").strip()
    presented = _origin(origin)
    if not host or presented is None:
        return False
    # The whole origin: such a browser treats http:// and https:// of one host as
    # one site. The request's own scheme is not trustworthy behind a proxy, so a
    # ``Secure`` cookie is what says the page must be HTTPS.
    schemes = ("https",) if session_cookie_is_secure() else ("https", "http")
    return presented in {_origin(f"{scheme}://{host}") for scheme in schemes}


def _carries_session(headers: Headers) -> bool:
    """Whether the request sends the session cookie, under either name."""
    raw = "; ".join(headers.getlist("cookie"))
    if not raw:
        return False
    cookies = cookie_parser(raw)
    return any(cookies.get(name) for name in _SESSION_COOKIES)


class CrossSiteWriteGuard:
    """Refuse a cookie-authenticated unsafe request a browser says came from elsewhere."""

    def __init__(self, app: ASGIApp) -> None:
        """Wrap the application this guards."""
        self.app = app

    async def __call__(self, scope: Scope, receive: Receive, send: Send) -> None:
        """Pass the request on, or answer 403 before it reaches any route."""
        if scope["type"] != "http" or (
            scope["method"] in _SAFE_METHODS
            and STATE_CHANGING_GETS.fullmatch(str(scope.get("path", ""))) is None
        ):
            await self.app(scope, receive, send)
            return
        headers = Headers(scope=scope)
        path = str(scope.get("path", ""))
        checked = path.startswith(_ALWAYS_CHECKED_PREFIX)
        if (not checked and not _carries_session(headers)) or first_party(headers, path):
            await self.app(scope, receive, send)
            return
        logger.warning(
            "agent_cross_site_request_refused",
            extra={
                "event": "agent_cross_site_request_refused",
                "method": scope["method"],
                "path": path,
                "fetch_site": headers.get("sec-fetch-site", "") or "absent",
            },
        )
        response = error_response(
            403, "cross_site_request", "This request came from another site and was refused."
        )
        await response(scope, receive, send)

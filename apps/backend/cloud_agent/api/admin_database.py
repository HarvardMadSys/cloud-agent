"""Serve the operator's pgAdmin behind the current Agent admin permission.

The upstream is always a pgAdmin service the deployment names, never a caller-selected URL.
pgAdmin keeps its own login and CSRF protection; neither an Agent credential nor an asserted
user header crosses the proxy.
"""

from __future__ import annotations

import os
import re
from dataclasses import dataclass
from http.cookies import SimpleCookie
from pathlib import Path
from typing import TYPE_CHECKING
from urllib.parse import SplitResult, quote, urljoin, urlsplit, urlunsplit

import httpx
from fastapi import Depends, HTTPException, Request, Response
from pydantic import BaseModel, EmailStr, Field, SecretStr, field_validator
from starlette.concurrency import run_in_threadpool
from starlette.responses import JSONResponse, RedirectResponse

from cloud_agent import settings
from cloud_agent.api._admin_router import admin_router
from cloud_agent.api._held_answers import RelayedAnswer
from cloud_agent.api.deps import (
    get_client_ip,
    get_storage,
    log_admin_action,
    require_store,
    verify_admin_access,
)
from cloud_agent.application.configuration import use_saved_settings
from cloud_agent.deployment.pgadmin_setup import initialize_pgadmin
from cloud_agent.outbound.clients import AddressPolicy, outbound_client
from cloud_agent.settings import setting_env

if TYPE_CHECKING:
    from cloud_agent.storage.assembly import Storage

router = admin_router("/v1/admin", tags=["admin-database"])

PGADMIN_PATH = "/v1/admin/pgadmin"
# COMPAT(remove-after=2027-03-31): the setup in the dashboard saved a public URL with this ending.
_FORMER_PGADMIN_PATH = "/admin/agent/pgadmin"
#: The service the ``pgadmin`` Compose profile runs; it needs no declaration.
BUNDLED_PGADMIN_URL = "http://pgadmin:5050"
#: Deployment variables that name another pgAdmin service. Saved settings never
#: reach the process environment, so only the operator can add one.
_DEPLOYMENT_PGADMIN_ENV = ("AGENT_PGADMIN_URL", "AGENT_PGADMIN_BOOTSTRAP_URL")
_DEFAULT_PORTS = {"http": 80, "https": 443}
_SESSION_COOKIE = "pga4_session"
_COOKIES = {_SESSION_COOKIE, "remember_token"}

#: Added to every proxied response. pgAdmin shares the Agent's own origin and needs inline
#: scripts, so these directives, enforced beside its own policy, leave scripts alone;
#: :func:`_isolation` adds the policy that keeps its requests under its own path.
_SECURITY_HEADERS = (
    (b"content-security-policy", b"frame-ancestors 'self'; object-src 'none'; base-uri 'self'"),
    (b"x-frame-options", b"SAMEORIGIN"),
    (b"x-content-type-options", b"nosniff"),
)
_REPLACED_HEADERS = {
    "cache-control",
    "cross-origin-opener-policy",
    "x-frame-options",
    "x-content-type-options",
}
_REQUEST_HEADERS = {
    "accept",
    "accept-language",
    "content-type",
    "origin",
    "referer",
    "x-pga-csrftoken",
    "x-requested-with",
}
_HOP_HEADERS = {
    "connection",
    "keep-alive",
    "proxy-authenticate",
    "proxy-authorization",
    "te",
    "trailer",
    "transfer-encoding",
    "upgrade",
    "server",
}
#: A host name a browser reads as it is spelled: dot-separated labels of ASCII
#: letters, digits and hyphens. The last label is not a number, because a
#: browser reads a host that ends in one as an IPv4 address in any notation.
_PLAIN_HOST = re.compile(r"(?:[a-z0-9-]+\.)*(?![0-9]+\Z|0x[0-9a-f]*\Z)[a-z0-9-]+")
#: Escapes that a browser (a dot) or a proxy in front of the Agent (a dot, a
#: slash or a backslash) may decode before it resolves dot segments.
_ESCAPED_SEPARATOR = re.compile(r"%(?:2e|2f|5c)", re.IGNORECASE)


@dataclass(frozen=True)
class PgAdminConfig:
    """Validated deployment addresses, with no credentials."""

    upstream: httpx.URL
    public_url: str
    public_path: str
    host: str
    scheme: str


class DatabaseTools(BaseModel):
    """Whether the configured pgAdmin is reachable, and where to open it."""

    enabled: bool
    available: bool
    url: str | None = None
    setup_required: bool = False
    #: The private pgAdmin address to save again: setup was done, and its setting cleared since.
    restore_url: str | None = None


class PgAdminSetup(BaseModel):
    """The first administrator chooses credentials for pgAdmin's own login."""

    email: EmailStr = Field(max_length=254)
    password: SecretStr = Field(min_length=12, max_length=256)

    @field_validator("email")
    @classmethod
    def safe_email(cls, value: str) -> str:
        """Keep the address compatible with the native container's initialization."""
        if "'" in value or "\\" in value:
            raise ValueError("Use an email address without quotes or backslashes.")
        return value

    @field_validator("password")
    @classmethod
    def single_line_password(cls, value: SecretStr) -> SecretStr:
        """A file-based bootstrap password must not lose trailing line breaks."""
        if any(character in value.get_secret_value() for character in "\r\n\0"):
            raise ValueError("Use a password without line breaks.")
        return value


def setup_root() -> Path | None:
    """Return only the operator-configured setup volume, never a browser path."""
    value = (os.environ.get("AGENT_PGADMIN_BOOTSTRAP_DIR") or "").strip()
    if not value:
        return None
    root = Path(value)
    if not root.is_absolute():
        raise HTTPException(status_code=503, detail="pgAdmin setup storage is unavailable.")
    return root


def _service(url: httpx.URL) -> tuple[str, str, int | None]:
    """Name the service a URL reaches by scheme, host and effective port."""
    return url.scheme, url.host, url.port or _DEFAULT_PORTS.get(url.scheme)


def deployment_pgadmin_services() -> set[tuple[str, str, int | None]]:
    """Return the pgAdmin services the deployment itself names.

    The private pgAdmin address is an admin-editable setting; unbounded, the proxy would forward
    from the control plane's network to any private service it can reach. The environment is
    read directly, never through saved settings, because only the operator sets it.
    """
    services = set()
    for value in (BUNDLED_PGADMIN_URL, *map(os.environ.get, _DEPLOYMENT_PGADMIN_ENV)):
        try:
            if value and value.strip():
                services.add(_service(httpx.URL(value.strip())))
        except httpx.InvalidURL:
            continue
    return services


def pgadmin_config(*, bootstrap: bool = False) -> PgAdminConfig | None:
    """The saved (or bootstrap) pgAdmin addresses; 503, without their contents, when unusable."""
    upstream = (
        (
            os.environ.get("AGENT_PGADMIN_BOOTSTRAP_URL")
            if bootstrap
            else setting_env("AGENT_PGADMIN_URL")
        )
        or ""
    ).strip()
    if not upstream:
        return None
    public = (setting_env("AGENT_PGADMIN_PUBLIC_URL") or "").strip().rstrip("/")
    if bootstrap and not public:
        public = (os.environ.get("AGENT_PGADMIN_BOOTSTRAP_PUBLIC_URL") or "").strip().rstrip("/")
    if not public:
        web = (setting_env("AGENT_WEB_BASE_URL") or "").strip().rstrip("/")
        public = f"{web}/api{PGADMIN_PATH}" if web else ""
    if public.endswith(_FORMER_PGADMIN_PATH):
        public = public.removesuffix(_FORMER_PGADMIN_PATH) + PGADMIN_PATH
    try:
        origin = urlsplit(upstream)
        target = urlsplit(public)
        if (
            origin.scheme not in {"http", "https"}
            or not origin.hostname
            or origin.username is not None
            or origin.password is not None
            or origin.path not in {"", "/"}
            or origin.query
            or origin.fragment
            or target.scheme not in {"http", "https"}
            or not target.hostname
            or target.username is not None
            or target.password is not None
            or not target.path.endswith(PGADMIN_PATH)
            or target.query
            or target.fragment
        ):
            raise ValueError("invalid pgAdmin addresses")
        _ = origin.port, target.port
        config = PgAdminConfig(
            upstream=httpx.URL(upstream),
            public_url=public,
            public_path=target.path,
            host=target.netloc,
            scheme=target.scheme,
        )
    except (ValueError, httpx.InvalidURL):
        raise HTTPException(
            status_code=503,
            detail="Check AGENT_PGADMIN_URL and the public pgAdmin URL configuration.",
        ) from None
    # Compared as httpx parsed it, since that parse is the one the proxy dials.
    if _service(config.upstream) not in deployment_pgadmin_services():
        raise HTTPException(
            status_code=503,
            detail=(
                f'Set "pgAdmin, private address" to {BUNDLED_PGADMIN_URL}, or to a pgAdmin address '
                "set in AGENT_PGADMIN_URL or AGENT_PGADMIN_BOOTSTRAP_URL for this deployment."
            ),
        )
    return config


def pgadmin_client() -> httpx.AsyncClient:
    """Use the deployment's private network and leave long queries streaming."""
    return outbound_client(
        AddressPolicy.CODE_NAMED,
        trust_env=False,
        timeout=httpx.Timeout(3600, connect=5, pool=5),
    )


async def pgadmin_available(config: PgAdminConfig) -> bool:
    """Check the fixed private service without sharing any browser credentials."""
    try:
        async with pgadmin_client() as client:
            ping = await client.get(config.upstream.copy_with(path="/misc/ping"), timeout=5)
            return ping.status_code == 200
    except httpx.HTTPError:
        return False


def _headers(request: Request, config: PgAdminConfig) -> dict[str, str]:
    headers = {name: value for name, value in request.headers.items() if name in _REQUEST_HEADERS}
    headers.update(
        {
            "host": config.host,
            "x-script-name": config.public_path,
            "x-scheme": config.scheme,
            "x-forwarded-proto": config.scheme,
            "accept-encoding": "identity",
        }
    )
    cookies: SimpleCookie = SimpleCookie()
    for name in _COOKIES:
        if name in request.cookies:
            cookies[name] = request.cookies[name]
    if cookies:
        headers["cookie"] = cookies.output(header="", sep=";").strip()
    return headers


def _cookie(header: str, config: PgAdminConfig) -> list[tuple[bytes, bytes]]:
    cookies: SimpleCookie = SimpleCookie()
    cookies.load(header)
    result = []
    for name, value in cookies.items():
        if name not in _COOKIES:
            continue
        value["path"] = f"{config.public_path}/"
        value["domain"] = ""
        value["httponly"] = True
        value["secure"] = config.scheme == "https"
        value["samesite"] = "Lax"
        result.append((b"set-cookie", value.OutputString().encode("latin-1")))
    return result


def _within(path: str, prefix: str) -> bool:
    return path == prefix or path.startswith(f"{prefix}/")


def _without_dot_segments(path: str) -> str:
    """Resolve the ``.`` and ``..`` segments of an absolute path, as RFC 3986 does."""
    segments: list[str] = []
    for segment in path.split("/")[1:]:
        if segment == "..":
            if segments:
                segments.pop()
        elif segment != ".":
            segments.append(segment)
    if path.endswith(("/.", "/..")):
        segments.append("")
    return "/" + "/".join(segments)


def _elsewhere(target: SplitResult, config: PgAdminConfig) -> bool:
    """Whether a browser can read ``target`` only as another host's address.

    A browser decodes an escaped host, maps an international one and reads a number as an IPv4
    address, so a host not plainly spelled is treated as this one.
    """
    host = target.hostname or ""
    ours = {urlsplit(config.public_url).hostname, config.upstream.host}
    return _PLAIN_HOST.fullmatch(host) is not None and host not in ours


def _location(location: str, config: PgAdminConfig, requested: str) -> str:
    """Keep a redirect to this origin under the pgAdmin path.

    After a redirect, CSP checks the next address's scheme, host and port but not its path, so
    the policy of :func:`_isolation` holds only while every redirect stays under the pgAdmin
    path. The address is read as the browser reads it: resolved against ``requested`` and
    without dot segments. One outside the path, or that a browser or a proxy could read another
    way, becomes pgAdmin's root. An address on another host passes unchanged: CSP refuses it by
    its host.
    """
    root = f"{config.public_path}/"
    if "\\" in location:
        return root
    try:
        written, target = urlsplit(location), urlsplit(urljoin(requested, location))
    except ValueError:
        return root
    if _elsewhere(target, config):
        return location
    if not written.path.startswith("/"):
        path = target.path
    elif _within(written.path, config.public_path):
        path = written.path
    else:
        path = f"{config.public_path}{written.path}"
    if not path.startswith("/"):
        # A bare origin, or another scheme's address such as ``mailto:x``.
        return root
    path = _without_dot_segments(path)
    rest = path.removeprefix(config.public_path)
    if not _within(path, config.public_path) or _ESCAPED_SEPARATOR.search(rest):
        return root
    return urlunsplit(("", "", path, target.query, target.fragment))


def _isolation(config: PgAdminConfig) -> list[tuple[bytes, bytes]]:
    """Confine pgAdmin's pages to the pgAdmin path of the origin they share.

    The administrator's session cookie authorizes every admin route of this origin, so a script
    in a pgAdmin page could call them. This policy keeps pgAdmin's fetches, form posts, frames
    and workers under its path, and COOP denies it a handle on a page it opens. It narrows that
    reach; only a separate origin removes it.
    """
    host = config.host
    if host.isascii() and not host.startswith("["):
        # A CSP path ends at ";" or ",", so those are escaped.
        path = quote(config.public_path, safe="/%:@!$&'()*+=-._~")
        page = f"{config.scheme}://{host}{path}/"
        sockets = f"{'wss' if config.scheme == 'https' else 'ws'}://{host}{path}/"
        connect = f"{page} {sockets}"
    else:
        # A CSP host cannot spell an IP literal or an IDN; keep the origin bound.
        page = connect = "'self'"
    policy = (
        f"connect-src {connect} blob: data:; form-action {page}; "
        f"frame-src {page} blob: data:; worker-src {page} blob:"
    )
    return [
        (b"content-security-policy", policy.encode("latin-1")),
        (b"cross-origin-opener-policy", b"same-origin"),
    ]


def _answer_headers(
    upstream: httpx.Response, config: PgAdminConfig, requested: str
) -> list[tuple[bytes, bytes]]:
    """The headers of pgAdmin's answer to the page at ``requested``, and the proxy's own."""
    excluded = _HOP_HEADERS | {
        value.strip().lower() for value in upstream.headers.get("connection", "").split(",")
    }
    headers = []
    for name, value in upstream.headers.multi_items():
        # pgAdmin's own Content-Security-Policy is kept and enforced beside ours.
        if name in excluded or name in _REPLACED_HEADERS:
            continue
        if name == "set-cookie":
            headers.extend(_cookie(value, config))
        else:
            if name == "location":
                value = _location(value, config, requested)
            headers.append((name.encode("latin-1"), value.encode("latin-1")))
    return [
        *headers,
        (b"cache-control", b"no-store"),
        *_SECURITY_HEADERS,
        *_isolation(config),
    ]


def _refusal(status_code: int, detail: str) -> JSONResponse:
    """Answer for pgAdmin without becoming a page that could borrow the session.

    A pgAdmin page may frame the proxy's own answers; sandboxed, such a document has an opaque
    origin and offers that page no same-origin window to make requests from.
    """
    return JSONResponse(
        {"detail": detail},
        status_code=status_code,
        headers={"Cache-Control": "no-store", "Content-Security-Policy": "sandbox"},
    )


def _restore_url(root: Path | None) -> str | None:
    """The deployment's own pgAdmin, once set up, while no setting names it."""
    if root is None or not (root / "email").exists():
        return None
    try:
        bootstrap = pgadmin_config(bootstrap=True)
    except HTTPException:
        return None
    return str(bootstrap.upstream).rstrip("/") if bootstrap is not None else None


@router.get("/database-tools", response_model=DatabaseTools)
async def database_tools(_admin: str = Depends(verify_admin_access)) -> DatabaseTools:
    """Show a launch link only while the private service answers its health ping."""
    config = pgadmin_config()
    root = setup_root()
    bootstrap = (
        pgadmin_config(bootstrap=True)
        if root is not None and not (root / "email").exists()
        else None
    )
    if config is None:
        if bootstrap is not None and not await pgadmin_available(bootstrap):
            return DatabaseTools(enabled=True, available=False, setup_required=True)
        return DatabaseTools(enabled=False, available=False, restore_url=_restore_url(root))
    available = await pgadmin_available(config)
    return DatabaseTools(
        enabled=True,
        available=available,
        url=f"{config.public_url}/" if available else None,
        setup_required=bool(
            not available
            and bootstrap is not None
            and _service(bootstrap.upstream) == _service(config.upstream)
        ),
    )


@router.post("/database-tools/setup", response_model=DatabaseTools, status_code=202)
async def setup_pgadmin(
    body: PgAdminSetup,
    request: Request,
    admin: str = Depends(verify_admin_access),
    store: Storage | None = Depends(get_storage),
) -> DatabaseTools:
    """Initialize once; existing accounts and password changes remain in pgAdmin."""
    root, bootstrap = setup_root(), pgadmin_config(bootstrap=True)
    if bootstrap is None or root is None:
        raise HTTPException(status_code=503, detail="pgAdmin setup is not configured.")
    config = pgadmin_config()
    if config is not None and _service(config.upstream) != _service(bootstrap.upstream):
        raise HTTPException(
            status_code=409, detail="A different pgAdmin service is configured in Admin Settings."
        )
    if (root / "email").exists():
        raise HTTPException(status_code=409, detail="pgAdmin has already been set up.")
    origin = request.headers.get("origin")
    if origin and origin != urlunsplit((bootstrap.scheme, bootstrap.host, "", "", "")):
        raise HTTPException(status_code=403, detail="Open pgAdmin setup from the admin dashboard.")
    if await pgadmin_available(bootstrap):
        raise HTTPException(status_code=409, detail="pgAdmin has already been set up.")
    # Saved before the volume is written, so a database failure leaves nothing half done and a
    # failed write can be retried.
    if config is None:
        storage = require_store(store)
        changes = settings.encode_changes(
            {
                "pgadmin_url": str(bootstrap.upstream).rstrip("/"),
                "pgadmin_public_url": bootstrap.public_url,
            }
        )
        revision, encoded = await storage.settings.update_settings(
            changes, actor_id=admin, admin_ip=get_client_ip(request)
        )
        use_saved_settings(revision, encoded)
    try:
        await run_in_threadpool(
            initialize_pgadmin, root, str(body.email), body.password.get_secret_value()
        )
    except FileExistsError:
        raise HTTPException(status_code=409, detail="pgAdmin has already been set up.") from None
    except OSError:
        await log_admin_action(
            store,
            get_client_ip(request),
            "agent.database.pgadmin.setup",
            actor_id=admin,
            success=False,
        )
        raise HTTPException(
            status_code=503, detail="pgAdmin setup storage is unavailable."
        ) from None
    await log_admin_action(
        store, get_client_ip(request), "agent.database.pgadmin.setup", actor_id=admin, success=True
    )
    return DatabaseTools(enabled=True, available=False)


@router.get("/pgadmin", include_in_schema=False)
async def pgadmin_redirect(_admin: str = Depends(verify_admin_access)) -> RedirectResponse:
    """Normalize the launch URL before pgAdmin resolves relative paths."""
    config = pgadmin_config()
    if config is None:
        raise HTTPException(status_code=503, detail="pgAdmin is not configured.")
    return RedirectResponse(
        f"{config.public_url}/", status_code=307, headers={"Cache-Control": "no-store"}
    )


@router.api_route(
    "/pgadmin/{path:path}",
    methods=["GET", "HEAD", "POST", "PUT", "PATCH", "DELETE", "OPTIONS"],
    include_in_schema=False,
)
async def pgadmin_proxy(
    path: str,
    request: Request,
    admin: str = Depends(verify_admin_access),
    store: Storage | None = Depends(get_storage),
) -> Response:
    """Authorize every pgAdmin page, asset, upload, and SQL request."""
    try:
        config = pgadmin_config()
    except HTTPException as refused:
        return _refusal(refused.status_code, refused.detail)
    if config is None:
        return _refusal(503, "pgAdmin is not configured.")
    if any(segment in {".", ".."} for segment in re.split(r"[/\\]", path)):
        # A browser resolves dot segments before it sends a request, so this one came another
        # way; the upstream URL would resolve it into another pgAdmin page.
        return _refusal(404, "pgAdmin has no page at this address.")
    try:
        # copy_with retains the configured host even for a path beginning with //.
        url = config.upstream.copy_with(path=f"/{path}", query=request.url.query.encode())
    except httpx.InvalidURL:
        return _refusal(404, "pgAdmin has no page at this address.")
    client = pgadmin_client()
    try:
        upstream = await client.send(
            client.build_request(
                request.method,
                url,
                headers=_headers(request, config),
                content=request.stream() if request.method not in {"GET", "HEAD"} else None,
            ),
            stream=True,
        )
    except httpx.HTTPError:
        await client.aclose()
        return _refusal(503, "pgAdmin is temporarily unavailable.")
    except BaseException:
        await client.aclose()
        raise

    async def close() -> None:
        try:
            await upstream.aclose()
        finally:
            await client.aclose()

    response = RelayedAnswer(
        upstream.aiter_raw(), status_code=upstream.status_code, headers={}, on_end=close
    )
    try:
        requested = f"{config.public_url}/{quote(path)}?{request.url.query}"
        response.raw_headers = _answer_headers(upstream, config, requested)
        # A request with no pgAdmin session cookie starts a new session wherever it lands, so it
        # is recorded as well as opening the root.
        new_session = _SESSION_COOKIE not in request.cookies
        if new_session or (not path and request.method == "GET"):
            await log_admin_action(
                store,
                get_client_ip(request),
                "agent.database.pgadmin.open",
                details={"pgadmin_session": "new" if new_session else "existing"},
                actor_id=admin,
                success=upstream.status_code < 400,
            )
    except BaseException:
        await response.close()
        raise
    return response

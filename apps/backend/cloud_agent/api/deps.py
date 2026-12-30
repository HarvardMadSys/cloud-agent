"""Dependencies the routers ask for: the services of their listener, and authentication.

**Every decision below fails closed.** An unset secret, an unreadable account
store, an unconfigured store: each is a refusal, never a pass.
"""

from __future__ import annotations

import hmac
import os
from typing import TYPE_CHECKING, Any, TypeVar

from fastapi import Depends, Header, HTTPException, Request

from cloud_agent.accounts.directory import OwnerDirectoryError
from cloud_agent.api._database_unavailable import RETRY_AFTER_SECONDS
from cloud_agent.api.client_address import EDGE, forwarded_address, is_local
from cloud_agent.api.errors import AgentConfigurationError, error_detail, typed_error
from cloud_agent.domain.admin_tokens import SHARED_ADMIN_TOKEN_ACTOR
from cloud_agent.logging_utils import get_logger
from cloud_agent.outbound.addresses import look_up_for
from cloud_agent.settings import boolean_setting, number_setting
from cloud_agent.source_control.source_control_runtime import (
    GitHubAppSource,
    GitHubAppState,
    SourceControlRuntime,
    SourceControlUnavailable,
)
from cloud_agent.workers.process_services import (
    ListenerServices,
    MainServices,
    SourceControlServices,
    services_of,
)

#: Whatever a surface narrowed the store to; this only removes the ``None``.
_StoreT = TypeVar("_StoreT")

if TYPE_CHECKING:
    import httpx

    from cloud_agent.accounts.directory import LocalOwnerDirectory
    from cloud_agent.domain.account_records import BrowserState, SessionOwner
    from cloud_agent.domain.agent_access import AgentAccess
    from cloud_agent.domain.source_control import LoadStatus
    from cloud_agent.storage.assembly import Storage
    from cloud_agent.workers.job_event_signal import JobEventSignal
    from cloud_agent.workers.owner_change_signal import OwnerChangeSignal
    from cloud_agent.workers.work_signal import WorkSignal


# The providers that only read a service are ``async def``: FastAPI runs a plain
# ``def`` dependency in its threadpool. Code that calls one instead of depending on
# it uses the plain ``def`` beside it.


def app_storage(request: Request) -> Storage | None:
    """What :func:`get_storage` provides, for a caller outside ``Depends``."""
    return services_of(request.app, ListenerServices).storage


async def get_storage(request: Request) -> Storage | None:
    """The assembled storage layer, if configured; a handler annotates it as ``Storage``."""
    return app_storage(request)


def app_owner_directory(request: Request) -> LocalOwnerDirectory:
    """What :func:`get_owner_directory` provides, for a caller outside ``Depends``."""
    return services_of(request.app, ListenerServices).owners


async def get_owner_directory(request: Request) -> LocalOwnerDirectory:
    """The account directory every owner check reads."""
    return app_owner_directory(request)


def app_http_client(request: Request) -> httpx.AsyncClient:
    """The process's shared outbound connection pool."""
    return services_of(request.app, ListenerServices).http


async def get_work_signal(request: Request) -> WorkSignal:
    """The signal idle hosts wait on."""
    return services_of(request.app, MainServices).work_signal


async def get_job_event_signal(request: Request) -> JobEventSignal:
    """The wake-ups owners' event streams wait on."""
    return services_of(request.app, MainServices).job_event_signal


async def get_owner_change_signal(request: Request) -> OwnerChangeSignal:
    """The per-owner change sets tabs' change streams read."""
    return services_of(request.app, MainServices).owner_change_signal


async def get_source_control(request: Request) -> SourceControlRuntime:
    """The process's source-control runtime, in the listeners that act on GitHub or GitLab."""
    return services_of(request.app, SourceControlServices).source_control


def source_control_unavailable(provider: str) -> HTTPException:
    """The 503 while a configured provider cannot be loaded; the reason is in the ERROR log.

    It must not read as "not configured" or "no access", which nothing here can fix.
    """
    name = {"github": "GitHub", "gitlab": "GitLab"}.get(provider, provider)
    return HTTPException(
        status_code=503,
        detail=error_detail(
            "source_control_unavailable",
            f"{name} is temporarily unavailable. Please try again shortly.",
            provider=provider,
        ),
        headers={"Retry-After": str(int(number_setting("github_reload_interval_s")))},
    )


# Plain ``def``, on the threadpool: reading one can reload its provider under a lock.


async def get_github_app(
    source_control: SourceControlRuntime | None = Depends(get_source_control),
) -> GitHubAppSource | None:
    """Where a chat's next turn asks for the GitHub App, which may be unavailable just now."""
    return None if source_control is None else source_control.github


def get_agent_app_credentials(
    source_control: SourceControlRuntime | None = Depends(get_source_control),
) -> Any | None:
    """The GitHub App credential minter, if configured.

    A configured App that could not be loaded is a 503: ``None`` would send every
    caller down the no-App path. A route that must still answer takes
    :func:`get_github_app_state`.
    """
    if source_control is None:
        return None
    try:
        return source_control.github.get()
    except SourceControlUnavailable as exc:
        raise source_control_unavailable(exc.provider) from exc


def get_github_app_state(
    source_control: SourceControlRuntime | None = Depends(get_source_control),
) -> GitHubAppState:
    """The App's credentials and load status in one reading, never a 503.

    For surfaces that describe the state. Read separately, a reload in between could
    pair ``None`` with ``ready``.
    """
    if source_control is None:
        return GitHubAppState(credentials=None, load_status="unconfigured")
    return source_control.github.state()


def get_agent_gitlab_oauth(
    source_control: SourceControlRuntime | None = Depends(get_source_control),
) -> Any | None:
    """The GitLab.com OAuth client; ``None`` when unconfigured or not loaded."""
    return None if source_control is None else source_control.gitlab.client


def get_gitlab_load_status(
    source_control: SourceControlRuntime | None = Depends(get_source_control),
    gitlab_oauth: Any | None = Depends(get_agent_gitlab_oauth),
) -> LoadStatus:
    """GitLab's load status; saved settings that change GitLab's configuration load it again."""
    if source_control is not None:
        return source_control.gitlab.load_status
    return "ready" if gitlab_oauth is not None else "unconfigured"


# ── Agent permissions ──────────────────────────────────────────────────


async def resolve_agent_access(owners: Any, user_id: str) -> AgentAccess:
    """Read the account's current Agent permissions, with no session or role fallback.

    An account that cannot sign in is a denial; a store that cannot answer is a 503.
    """
    try:
        return await owners.agent_access(user_id)
    except OwnerDirectoryError:
        get_logger(__name__).warning(
            "agent_access_unavailable",
            extra={"event": "agent_access_unavailable", "user_id": user_id},
        )
        raise HTTPException(
            status_code=503,
            detail="Cannot confirm Agent access; try again shortly.",
            headers={"Retry-After": str(RETRY_AFTER_SECONDS)},
        ) from None


async def require_agent_access(
    owners: Any, user_id: str, permission: str = "agent.use"
) -> AgentAccess:
    """Require an explicit current permission before accessing Agent data."""
    return require_permission(await resolve_agent_access(owners, user_id), permission)


def require_permission(decision: AgentAccess, permission: str = "agent.use") -> AgentAccess:
    """The decision, or a 403 when it does not grant ``permission``."""
    if not decision.permits(permission):
        raise HTTPException(
            status_code=403,
            detail=(
                "Agent administration has not been granted for this account."
                if permission == "agent.admin"
                else "Agent access has not been granted for this account."
            ),
        )
    return decision


#: The prefix :func:`cloud_agent.tokens.mint_worker_token` mints; a test pins the two.
AGENT_TOKEN_PREFIX = "ajt."

ENV_ADMIN_TOKEN = "ADMIN_TOKEN"


def looks_like_agent_token(api_key: str | None) -> bool:
    """Whether a credential has a worker token's shape; not a validation."""
    return bool(api_key and api_key.startswith(AGENT_TOKEN_PREFIX))


#: An operator has to act, so a waiting host's claims come no more often than its heartbeats.
HOST_KEY_RETRY_AFTER_SECONDS = 30


def credentials_unverifiable(kind: str, *, retry_after: int = RETRY_AFTER_SECONDS) -> HTTPException:
    """The 503 for a ``kind`` credential, possibly good, while the deployment has no signing key."""
    return typed_error(
        503,
        "credentials_unverifiable",
        f"This deployment cannot verify {kind} credentials at the moment. Try again shortly.",
        **{"Retry-After": str(retry_after)},
    )


def bearer_token(authorization: str | None, *, any_case: bool = False) -> str | None:
    """The bearer credential in an ``Authorization`` header, if any.

    ``any_case`` is for the relays a CLI in a sandbox calls with a header it spells itself.
    """
    scheme, _, credential = (authorization or "").partition(" ")
    if scheme != "Bearer" and not (any_case and scheme.lower() == "bearer"):
        return None
    return credential.strip() or None


async def get_current_user(
    request: Request,
    authorization: str | None = Header(None),
    storage: Any = Depends(get_storage),
) -> dict[str, Any]:
    """Verify the account session a request presents."""
    owner = await local_session_owner(request, authorization, storage)
    if owner is not None:
        look_up_for(owner.account.id)
        return {"user_id": owner.account.id, "authenticated": True}
    from cloud_agent.accounts.session_cookie import presented_local_token

    if presented_local_token(request.cookies, bearer_token(authorization)) is None:
        raise HTTPException(status_code=401, detail="Missing authentication token.")
    raise HTTPException(status_code=401, detail="Invalid authentication token.")


async def verify_admin_access(
    request: Request,
    authorization: str | None = Header(None),
    owners: Any = Depends(get_owner_directory),
    storage: Any = Depends(get_storage),
) -> str:
    """Admit ``ADMIN_TOKEN``, a named admin token its scope allows, or an ``agent.admin`` session.

    ``ADMIN_TOKEN`` is the operator's recovery door, and every use of it is recorded, once
    per request: ``AdmittedBodyRoute`` asks before the body and the route asks again, which
    checks anyone else anew (:func:`check_caller_anew`).
    """
    admitted: str | None = getattr(request.state, "admitted_admin", None)
    if admitted is None:
        admitted = await _admit_admin(request, authorization, owners, storage)
        request.state.admitted_admin = admitted
    return admitted


async def _admit_admin(
    request: Request, authorization: str | None, owners: Any, storage: Any
) -> str:
    from cloud_agent.accounts.tokens import looks_like_admin_token
    from cloud_agent.api import admin_token_access

    presented = bearer_token(authorization)
    configured = (os.environ.get(ENV_ADMIN_TOKEN) or "").strip()
    # Bytes: ``compare_digest`` raises on a non-ASCII ``str``.
    if configured and presented and hmac.compare_digest(presented.encode(), configured.encode()):
        await admin_token_access.note_shared_token_use(request, storage)
        return SHARED_ADMIN_TOKEN_ACTOR
    if looks_like_admin_token(presented):
        return await admin_token_access.admit_named_token(request, presented, owners, storage)
    user = await get_current_user(request, authorization, storage)
    await require_agent_access(owners, user["user_id"], "agent.admin")
    return f"admin:{user['user_id']}"


#: The account a tab is showing: a request is refused with 409 once the browser's
#: active account is another. Streams, which cannot set a header, use the query.
LOCAL_ACCOUNT_HEADER = "x-agent-account"
LOCAL_ACCOUNT_QUERY = "agent_account"


def pinned_local_account(request: Request) -> str | None:
    """The account the request says it acts as, if it names one."""
    from urllib.parse import parse_qs

    value = request.headers.get(LOCAL_ACCOUNT_HEADER)
    if not value:
        query = parse_qs((request.scope.get("query_string") or b"").decode("latin-1"))
        value = (query.get(LOCAL_ACCOUNT_QUERY) or [""])[0]
    return value.strip() or None


def check_caller_anew(request: Request) -> None:
    """Forget who was admitted, so that the next check reads the session and account again.

    For whoever admitted the caller and then waited, during which either may have ended. The
    session must still be of the same account: another tab can switch the browser's. The use of
    ``ADMIN_TOKEN`` is recorded and nothing withdraws it meanwhile, so it stays admitted.
    """
    kept = getattr(request.state, "local_session", None)
    if kept is not None and kept[1] is not None:
        request.state.confirmed_account = kept[1].account.id
    request.state.local_session = None
    if getattr(request.state, "admitted_admin", None) != SHARED_ADMIN_TOKEN_ACTOR:
        request.state.admitted_admin = None


def refuse_switched_account(request: Request, browser: BrowserState) -> None:
    """409 when the request pins, or was first admitted as, an account that is not active now."""
    pinned = pinned_local_account(request) or getattr(request.state, "confirmed_account", None)
    if pinned is not None and pinned != browser.active_account_id:
        raise typed_error(
            409,
            "account_switched",
            "This browser switched to another account. Reload to continue.",
        )


async def local_session_owner(
    request: Request, authorization: str | None, storage: Any = None
) -> SessionOwner | None:
    """The live account session a request presents, by cookie or a bearer of its shape.

    One read per request, kept in ``request.state.local_session``. Whoever waits on the caller
    or the clock clears it before asking again (:func:`check_caller_anew`, ``owner_stream_guard``):
    ``require_agent_owner`` takes the account's permissions from it. 503 when the store cannot
    be read; 409 ``account_switched`` when the request pins an account that is not the browser's
    active one.
    """
    from cloud_agent.accounts.session_cookie import presented_local_token

    token = presented_local_token(request.cookies, bearer_token(authorization))
    if token is None:
        return None
    kept = getattr(request.state, "local_session", None)
    if kept is not None and kept[0] == token:
        return kept[1]
    owner = await _read_local_session(request, token, storage)
    request.state.local_session = (token, owner)
    return owner


async def _read_local_session(
    request: Request, token: str, storage: Any = None
) -> SessionOwner | None:
    from cloud_agent.accounts.config import LocalAuthNotConfigured
    from cloud_agent.accounts.tokens import browser_hash, looks_like_session_token
    from cloud_agent.domain.account_records import SessionOwner
    from cloud_agent.domain.accounts import may_sign_in

    if not looks_like_session_token(token):
        return None
    storage = require_store(storage if storage is not None else app_storage(request))
    try:
        owner = None
        browser = await storage.local_accounts.browser_state(browser_hash(token))
        request.state.local_browser = browser
        if browser is not None:
            refuse_switched_account(request, browser)
            member = browser.member(browser.active_account_id)
            if member is not None and member.session_live:
                owner = SessionOwner(
                    session_id=member.session_id,
                    account=member.account,
                    session_started_at=member.session_started_at,
                )
    except HTTPException:
        raise
    except LocalAuthNotConfigured:
        raise AgentConfigurationError() from None
    except Exception:
        get_logger(__name__).warning(
            "agent_local_session_unavailable",
            exc_info=True,
            extra={"event": "agent_local_session_unavailable"},
        )
        raise HTTPException(
            status_code=503,
            detail="Cannot confirm your session; try again shortly.",
            headers={"Retry-After": str(RETRY_AFTER_SECONDS)},
        ) from None
    if owner is None or not may_sign_in(owner.account):
        return None
    return owner


async def require_local_admission(request: Request, user_id: str) -> None:
    """Refuse an identity-only route to an account without ``agent.use``."""
    await require_agent_access(app_owner_directory(request), user_id)


def _believes_forwarded(peer: str) -> bool:
    """Whether to believe ``X-Forwarded-For`` from ``peer``: the shipped edge, or any if told to."""
    if boolean_setting("trust_proxy_headers"):
        return True
    address = forwarded_address(peer)
    return address is not None and is_local(address) and EDGE.include(address)


def get_client_ip(request: Request) -> str:
    """The best-effort originating client IP of a request.

    The socket peer, unless it is a proxy whose ``X-Forwarded-For`` is believed.
    Only the **rightmost** entry then counts, repeated header lines joined in order:
    the nearest proxy wrote it, and everything to its left arrived from the caller.
    It is normalized as an address, since it keys the per-address sign-in limits, and
    one that names no address falls back to the peer. ``X-Real-IP`` is never read: the
    proxy may pass it through untouched.
    """
    client = getattr(request, "client", None)
    peer = getattr(client, "host", None) or "unknown"
    forwarded = request.headers.getlist("x-forwarded-for")
    if forwarded and _believes_forwarded(peer):
        nearest_hop = forwarded_address(",".join(forwarded).split(",")[-1].strip())
        if nearest_hop:
            return nearest_hop
    return peer


async def log_admin_action(
    store: Storage | None,
    admin_ip: str,
    action: str,
    details: dict[str, Any] | None = None,
    success: bool = True,
    *,
    actor_id: str,
) -> None:
    """Append one admin action to the audit trail; ``details`` must never hold a credential.

    **Never raises.** The action has already happened, so a failed audit write must
    not report it as failed.
    """
    if store is None:
        return
    try:
        await store.audit.record_admin_action(
            action=action,
            actor_id=actor_id,
            admin_ip=admin_ip,
            details=details,
            success=success,
        )
    except Exception:
        get_logger(__name__).warning(
            "agent_admin_audit_write_failed",
            exc_info=True,
            extra={"event": "agent_admin_audit_write_failed", "action": action},
        )


def require_store(store: _StoreT | None) -> _StoreT:
    """Return the store, or fail with a 503 when there is no database."""
    if store is None:
        raise typed_error(503, "unavailable", "Agent jobs require a configured database.")
    return store


async def get_required_storage(store: Storage | None = Depends(get_storage)) -> Storage:
    """The storage layer, or a 503 before the request's body is checked."""
    return require_store(store)

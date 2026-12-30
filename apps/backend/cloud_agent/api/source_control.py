"""Source-control integrations, scoped to the calling user: what is connected, and connecting it."""

from __future__ import annotations

import asyncio
import contextlib
import time
from typing import TYPE_CHECKING, Any, Literal
from weakref import WeakValueDictionary

import httpx
from fastapi import APIRouter, Depends, HTTPException, Query
from pydantic import ValidationError

from cloud_agent.api._owner_auth import require_agent_owner
from cloud_agent.api._sensitive_routes import never_cached
from cloud_agent.api.deps import (
    get_agent_app_credentials,
    get_agent_gitlab_oauth,
    get_github_app_state,
    get_gitlab_load_status,
    get_storage,
    require_store,
)
from cloud_agent.api.errors import typed_error
from cloud_agent.domain.source_control import REPO_PATTERN, LoadStatus
from cloud_agent.logging_utils import get_logger
from cloud_agent.schemas.integrations import (
    ConnectOutcomeRequest,
    ConnectOutcomeResponse,
    CreateGitHubRepositoryRequest,
    CreateGitHubRepositoryResponse,
    GitHubConnectionResponse,
    OAuthConnectRequest,
    RepoBranchesResponse,
    SourceControlAccount,
    SourceControlIntegrationsResponse,
    SourceControlProviderResponse,
    SourceControlRepository,
    WithheldRepositories,
)
from cloud_agent.settings import setting_env
from cloud_agent.source_control.entitlement import (
    ListedRepositories,
    list_repositories,
    repos_for_user,
    require_entitled_repo,
)
from cloud_agent.source_control.github_app import (
    GitHubAppError,
    RepositoryCreationError,
    UserAuthorizationRevoked,
)
from cloud_agent.source_control.github_refusals import sign_on_address
from cloud_agent.source_control.github_user_token import (
    UserTokenUnavailable,
    connected_elsewhere,
    forget_revoked_token,
    user_access_token,
)
from cloud_agent.source_control.source_control import (
    GitLabAuthorizationRevoked,
    GitLabOAuthClient,
    OAuthStateError,
    SourceControlError,
    connection_saved,
    consume_oauth_state,
    github_authorization_url,
    github_connect_configured,
    issue_oauth_state,
    note_connection_saved,
)
from cloud_agent.source_control.source_control_runtime import (
    GitHubAppState,  # noqa: TC001 — FastAPI resolves them.
)
from cloud_agent.source_control.token_renewal import when_unlocked

if TYPE_CHECKING:
    from collections.abc import Awaitable, Callable
    from contextlib import AbstractAsyncContextManager

    from cloud_agent.source_control.account_sessions import (
        GitHubAccountSession,
        GitLabAccountSession,
    )
    from cloud_agent.storage.assembly import Storage


router = APIRouter(prefix="/v1/agent", dependencies=[Depends(never_cached)])

logger = get_logger("cloud_agent.api.routes")


#: How long a connection change waits for its turn: under the minute after which a proxy in front
#: of the service may give up, so that the answer still reaches the owner.
_TURN_WAIT_S = 30.0
#: How long the answer to a disconnect waits for one provider's repositories. A token that is due
#: may wait far longer to be renewed, and its renewal goes on without this answer.
_LISTING_WAIT_S = 10.0
#: The same for GitHub's repositories as the page opens, which reads again while they are listed.
_PAGE_LISTING_WAIT_S = 5.0
#: The same for the answer to a connect: the connection is saved, and its owner is waiting to be
#: told so. The next page lists the repositories itself.
_CONNECT_LISTING_WAIT_S = 2.0
#: Each owner's connection changes in this process, by provider: they are made in the order they
#: came, so a disconnect that waited never undoes a connect begun after it.
_CHANGES: WeakValueDictionary[tuple[str, str], asyncio.Lock] = WeakValueDictionary()


def _busy(advice: str, **headers: str) -> HTTPException:
    """The refusal of a change whose turn did not come."""
    return typed_error(
        503,
        "source_control_busy",
        f"Earlier connection changes are still in progress. Nothing was changed. {advice}",
        **headers,
    )


def _connect_busy() -> HTTPException:
    """Without ``Retry-After``: the one-time state is used, so only a new authorization helps."""
    return _busy("Start connecting again in a minute.")


def _disconnect_busy() -> HTTPException:
    return _busy("Try again in a minute.", **{"Retry-After": "60"})


async def _in_turn[S, T](
    provider: str,
    user_id: str,
    try_lock: Callable[..., AbstractAsyncContextManager[S | None]],
    change: Callable[[S], Awaitable[T]],
    *,
    busy: HTTPException,
) -> T:
    """Make one connection change holding the owner's account lock, or refuse it as ``busy``.

    A request that waits for its turn holds no database connection, so one whose client left
    while it waited keeps nothing from the others.
    """
    give_up_at = time.monotonic() + _TURN_WAIT_S
    earlier = _CHANGES.setdefault((provider, user_id), asyncio.Lock())
    try:
        await asyncio.wait_for(earlier.acquire(), _TURN_WAIT_S)
    except TimeoutError:
        raise busy from None
    try:
        return await when_unlocked(
            lambda: try_lock(user_id=user_id),
            change,
            wait_s=max(0.0, give_up_at - time.monotonic()),
            busy=busy,
        )
    finally:
        earlier.release()


def _oauth_error(exc: Exception) -> HTTPException:
    """Map OAuth failures to a stable response without leaking credentials."""
    if isinstance(exc, OAuthStateError):
        message = str(exc)
        error_type = "oauth_state_invalid"
    else:
        message = "The source-control authorization could not be completed. Please try again."
        error_type = "source_control_connect_failed"
    return typed_error(400, error_type, message)


@router.post("/repositories", response_model=CreateGitHubRepositoryResponse, status_code=201)
async def create_github_repository(
    body: CreateGitHubRepositoryRequest,
    user: dict[str, Any] = Depends(require_agent_owner),
    store: Storage | None = Depends(get_storage),
    app_credentials: Any = Depends(get_agent_app_credentials),
) -> CreateGitHubRepositoryResponse:
    """Create an initialized personal repository and check existing Agent access."""
    source_control = require_store(store).source_control
    if app_credentials is None or not github_connect_configured(app_credentials):
        raise typed_error(
            503, "github_not_configured", "GitHub repository creation is not configured."
        )
    user_id = user["user_id"]
    try:
        token = await user_access_token(
            user_id, store=source_control, app_credentials=app_credentials
        )
    except (GitHubAppError, UserTokenUnavailable, SourceControlError, httpx.RequestError) as exc:
        raise typed_error(
            503,
            "github_unavailable",
            "Your GitHub connection is temporarily unavailable. Try again later.",
        ) from exc
    if token is None:
        raise typed_error(
            409, "github_reconnect_required", "Connect GitHub before creating a repository."
        )
    try:
        created = await app_credentials.create_personal_repository(
            token.value, name=body.name, description=body.description, private=body.private
        )
        result = CreateGitHubRepositoryResponse(
            repo=created["full_name"],
            web_url=created["html_url"],
            default_branch=created["default_branch"],
            accessible=False,
        )
    except UserAuthorizationRevoked as exc:
        await forget_revoked_token(user_id, token, store=source_control)
        app_credentials.forget_user(user_id)
        raise typed_error(
            409, "github_reconnect_required", "Reconnect GitHub before creating a repository."
        ) from exc
    except RepositoryCreationError as exc:
        errors = {
            "forbidden": (
                403,
                "repository_create_forbidden",
                "GitHub denied repository creation. The GitHub App needs Repository creation write permission (or Administration write); accept its updated permissions or contact your administrator.",
            ),
            "already_exists": (
                409,
                "repository_already_exists",
                "A repository with this name already exists in your GitHub account. Choose another name or add the existing repository.",
            ),
            "invalid": (
                422,
                "repository_create_invalid",
                "GitHub rejected the repository details. Check the name and description and try again.",
            ),
            "unavailable": (
                503,
                "repository_creation_unavailable",
                "GitHub is temporarily limiting repository creation. Try again later.",
            ),
        }
        error = errors.get(exc.reason)
        if error is not None:
            raise typed_error(*error) from exc
        raise typed_error(
            503,
            "repository_creation_unavailable",
            "The repository creation result could not be confirmed. Check your GitHub repositories before trying again.",
        ) from exc
    except (ValidationError, KeyError, TypeError) as exc:
        raise typed_error(
            503,
            "repository_creation_unavailable",
            "The repository creation result could not be confirmed. Check your GitHub repositories before trying again.",
        ) from exc
    # Creating a repository does not grant this App access to it.
    app_credentials.forget_user(user_id)
    try:
        await require_entitled_repo(
            result.repo, user_id, store=source_control, app_credentials=app_credentials
        )
        # An operator allowlist can authorize a repository the App does not cover, and checkout
        # needs that coverage.
        await app_credentials.installation_id_for(result.repo)
    except Exception:
        # Creation succeeded: a failed status lookup must not invite another POST.
        pass
    else:
        result.accessible = True
    logger.info(
        "agent_github_repository_created",
        extra={"event": "agent_github_repository_created", "accessible": result.accessible},
    )
    return result


async def _connect_github_for_user(
    *,
    body: OAuthConnectRequest,
    user_id: str,
    store: Storage,
    app_credentials: Any,
) -> GitHubConnectionResponse:
    await consume_oauth_state(
        store.source_control,
        state=body.state,
        user_id=user_id,
        provider="github",
    )
    # GitHub revokes a user's whole App authorization, not one token: serialized before the code
    # is exchanged, so a concurrent disconnect cannot revoke the just-minted grant.
    profile, installations = await _in_turn(
        "github",
        user_id,
        store.source_control.try_serialize_github_account,
        lambda account_store: _complete_github_connection(
            body=body,
            user_id=user_id,
            account_store=account_store,
            app_credentials=app_credentials,
        ),
        busy=_connect_busy(),
    )
    # After the account lock released its connection, so a one-connection pool cannot deadlock.
    await note_connection_saved(
        store.source_control, state=body.state, user_id=user_id, provider="github"
    )
    install_url = await _own_install_url(
        store,
        user_id=user_id,
        installed=any(
            installation.get("account_id") == profile["id"] for installation in installations
        ),
    )
    repos: list[str] = []
    with contextlib.suppress(TimeoutError):
        async with asyncio.timeout(_CONNECT_LISTING_WAIT_S):
            repos = await repos_for_user(
                user_id, store=store.source_control, app_credentials=app_credentials
            )
    return GitHubConnectionResponse(
        connections=await store.source_control.list_repo_grants(user_id=user_id),
        repos=repos,
        install_url=install_url,
    )


async def _own_install_url(store: Storage, *, user_id: str, installed: bool) -> str | None:
    """GitHub's install page, unless the App is ``installed`` on the user's own account.

    A member of an organization that has it would otherwise never learn their own repositories
    need it.
    """
    page = (setting_env("AGENT_GITHUB_APP_INSTALL_URL") or "").strip()
    if installed or not page:
        return None
    state = await issue_oauth_state(store.source_control, user_id=user_id, provider="github")
    return github_authorization_url(page, state=state)


async def _complete_github_connection(
    *,
    body: OAuthConnectRequest,
    user_id: str,
    account_store: GitHubAccountSession,
    app_credentials: Any,
) -> tuple[dict[str, Any], list[dict[str, Any]]]:
    """Complete GitHub OAuth while the user's whole-grant lock is held."""
    tokens = await app_credentials.exchange_user_code(body.code)
    profile = await app_credentials.user_profile(tokens.access_token)
    installations = await app_credentials.installations_for_user(tokens.access_token)
    # Recorded even with no installation: the user has connected, and lacks only repository
    # access. The encrypted token is kept because GitHub is asked as them later (the relay, the
    # goal controller).
    cipher = app_credentials.cipher
    await account_store.connect_github_account(
        user_id=user_id,
        github_user_id=profile["id"],
        login=profile["login"],
        installations=installations,
        connected_to=app_credentials.api_address,
        access_token_ciphertext=cipher.encrypt(tokens.access_token),
        access_expires_at=tokens.access_expires_at,
        refresh_token_ciphertext=(
            cipher.encrypt(tokens.refresh_token) if tokens.refresh_token else None
        ),
        refresh_expires_at=tokens.refresh_expires_at,
    )
    app_credentials.forget_user(user_id)
    logger.info(
        "agent_github_connected",
        extra={"event": "agent_github_connected", "installations": len(installations)},
    )
    return profile, installations


async def _complete_gitlab_connection(
    *,
    code: str,
    verifier: str,
    user_id: str,
    account_store: GitLabAccountSession,
    gitlab_oauth: GitLabOAuthClient,
) -> tuple[int, dict[str, Any], list[dict[str, Any]]]:
    """Complete GitLab OAuth while this user's provider lock is held."""
    token = await gitlab_oauth.exchange_code(code, verifier)
    profile = await gitlab_oauth.verify_user(token["access_token"])
    projects = await gitlab_oauth.list_projects(token["access_token"])
    previous_connection = await account_store.get_gitlab_connection(user_id=user_id)
    connection_id = await account_store.upsert_gitlab_connection(
        user_id=user_id,
        external_user_id=profile["id"],
        username=profile["username"],
        display_name=profile.get("name"),
        web_url=profile.get("web_url"),
        access_token_ciphertext=gitlab_oauth.cipher.encrypt(token["access_token"]),
        refresh_token_ciphertext=gitlab_oauth.cipher.encrypt(token["refresh_token"]),
        expires_at=gitlab_oauth.token_expiry(token),
    )
    if previous_connection is not None:
        try:
            await gitlab_oauth.revoke(
                gitlab_oauth.cipher.decrypt(previous_connection["access_token_ciphertext"])
            )
        except Exception:
            logger.warning("agent_gitlab_previous_token_revoke_failed", exc_info=True)
    return connection_id, profile, projects


def _withheld_repositories(
    listed: ListedRepositories, app_credentials: Any
) -> list[WithheldRepositories]:
    """The organizations that keep repositories from the user, as the web page is told of them."""
    found = []
    for withheld in listed.withheld:
        organization = withheld.organization
        signs_on = withheld.reason == "single_sign_on" and app_credentials.serves_github_com
        found.append(
            WithheldRepositories(
                organization=organization,
                reason=withheld.reason,
                sign_on_url=sign_on_address(organization) if signs_on and organization else None,
            )
        )
    return found


async def _source_control_providers(
    *,
    user_id: str,
    store: Storage,
    app_credentials: Any | None,
    gitlab_oauth: GitLabOAuthClient | None,
    github_load_status: LoadStatus,
    gitlab_load_status: LoadStatus,
    github_wait_s: float,
    gitlab_wait_s: float | None = None,
) -> list[SourceControlProviderResponse]:
    """Build user-scoped provider status with no credential material.

    An unavailable provider has no client, so it offers no connect link, while the user's own
    connections still come from their records. GitLab is answered without its repositories when they
    take longer than ``gitlab_wait_s``; GitHub's go on being read after ``github_wait_s``.
    """
    github_install_url = (setting_env("AGENT_GITHUB_APP_INSTALL_URL") or "").strip()
    github_configured = github_connect_configured(app_credentials)
    github_connect_url = None
    github_error = None
    if github_configured and app_credentials is not None:
        try:
            state = await issue_oauth_state(
                store.source_control, user_id=user_id, provider="github"
            )
            github_connect_url = app_credentials.user_authorization_url(state)
        except (GitHubAppError, SourceControlError) as exc:
            github_configured = False
            github_error = str(exc)

    grants = await store.source_control.list_repo_grants(user_id=user_id)
    github_account = await store.source_control.get_github_account(user_id=user_id)
    # Connected is a connection GitHub can still be asked about as the user; whether any
    # repository came with it is a separate question.
    github_connected = bool(github_account and github_account.get("access_token_ciphertext"))
    # The only route to adding or removing the App's repositories. A changed installation comes
    # back through the same callback, so it carries a state, separate from the connect one so
    # that following one link cannot invalidate the other.
    github_manage_url = None
    if github_configured and github_connected:
        try:
            manage_state = await issue_oauth_state(
                store.source_control, user_id=user_id, provider="github"
            )
            github_manage_url = github_authorization_url(github_install_url, state=manage_state)
        except SourceControlError as exc:
            # Not a connection error, but an operator needs to hear why the management link is
            # missing.
            logger.warning(
                "agent_github_manage_url_unavailable",
                extra={"event": "agent_github_manage_url_unavailable", "reason": str(exc)},
            )

    listed = await list_repositories(
        user_id,
        store=store.source_control,
        app_credentials=app_credentials,
        env={"AGENT_REPO_ALLOWLIST": ""},
        wait_s=github_wait_s,
    )
    github_error_code: Literal["unreachable", "reconnect"] | None = None
    reconnect_reason: Literal["address_changed"] | None = None
    if (
        github_account
        and github_connected
        and app_credentials is not None
        and connected_elsewhere(github_account, app_credentials)
        and github_error is None
    ):
        github_error_code = "reconnect"
        reconnect_reason = "address_changed"
        github_error = "The address of GitHub changed on this site. Reauthorize GitHub."
    elif github_connected and listed.reconnect and github_error is None:
        github_error_code = "reconnect"
        github_error = "GitHub access has ended. Reauthorize GitHub."
    elif (
        github_connected
        and not (listed.complete or listed.reading or listed.withheld)
        and github_error is None
    ):
        github_error_code = "unreachable"
        github_error = "GitHub repositories are temporarily unavailable."
    return [
        SourceControlProviderResponse(
            provider="github",
            configured=github_configured,
            connected=github_connected,
            connect_url=github_connect_url,
            manage_url=github_manage_url,
            capabilities=["Agent checkout", "branch discovery", "pull requests as you"],
            accounts=[
                SourceControlAccount(
                    id=str(grant["installation_id"]),
                    label=grant.get("account_login") or f"Installation {grant['installation_id']}",
                )
                for grant in grants
            ],
            repositories=[
                SourceControlRepository(
                    id=repo,
                    name=repo,
                    web_url=f"https://github.com/{repo}",
                )
                for repo in listed.names
            ],
            error=github_error,
            error_code=github_error_code,
            reconnect_reason=reconnect_reason,
            withheld=_withheld_repositories(listed, app_credentials) if github_connected else [],
            repositories_reading=github_connected and listed.reading,
            load_status=github_load_status,
        ),
        await _gitlab_provider(
            user_id=user_id,
            store=store,
            gitlab_oauth=gitlab_oauth,
            load_status=gitlab_load_status,
            listing_wait_s=gitlab_wait_s,
        ),
    ]


async def _gitlab_provider(
    *,
    user_id: str,
    store: Storage,
    gitlab_oauth: GitLabOAuthClient | None,
    load_status: LoadStatus,
    listing_wait_s: float | None,
) -> SourceControlProviderResponse:
    """The user's GitLab connection and its projects."""
    connection = await store.source_control.get_gitlab_connection(user_id=user_id)
    projects: list[dict[str, Any]] = []
    error = None
    error_code: Literal["unreachable", "reconnect"] | None = None
    connect_url = None
    if gitlab_oauth is not None:
        try:
            connect_url = await gitlab_oauth.authorization_url(
                store.source_control, user_id=user_id
            )
            if connection:
                async with asyncio.timeout(listing_wait_s):
                    projects = await gitlab_oauth.projects_for_connection(
                        store.source_control, connection
                    )
        except GitLabAuthorizationRevoked:
            error = "GitLab access has ended. Reauthorize GitLab."
            error_code = "reconnect"
        except (SourceControlError, TimeoutError):
            if connection:
                error = "GitLab repositories are temporarily unavailable."
                error_code = "unreachable"
            else:
                error = "GitLab authorization is temporarily unavailable."
    return SourceControlProviderResponse(
        provider="gitlab",
        configured=gitlab_oauth is not None,
        connected=connection is not None,
        connect_url=connect_url,
        capabilities=["project discovery"],
        accounts=(
            [
                SourceControlAccount(
                    id=str(connection["id"]),
                    label=connection["username"],
                    web_url=connection.get("web_url"),
                )
            ]
            if connection
            else []
        ),
        repositories=[SourceControlRepository(**project) for project in projects],
        error=error,
        error_code=error_code,
        load_status=load_status,
    )


@router.get("/integrations", response_model=SourceControlIntegrationsResponse)
async def list_source_control_integrations(
    user: dict[str, Any] = Depends(require_agent_owner),
    store: Storage | None = Depends(get_storage),
    github: GitHubAppState = Depends(get_github_app_state),
    gitlab_oauth: GitLabOAuthClient | None = Depends(get_agent_gitlab_oauth),
    gitlab_load_status: LoadStatus = Depends(get_gitlab_load_status),
) -> SourceControlIntegrationsResponse:
    """Return configured and connected state for source control."""
    job_store = require_store(store)
    return SourceControlIntegrationsResponse(
        providers=await _source_control_providers(
            user_id=user["user_id"],
            store=job_store,
            app_credentials=github.credentials,
            gitlab_oauth=gitlab_oauth,
            github_load_status=github.load_status,
            gitlab_load_status=gitlab_load_status,
            github_wait_s=_PAGE_LISTING_WAIT_S,
        ),
    )


@router.post("/integrations/github/connect", response_model=GitHubConnectionResponse)
async def connect_github_integration(
    body: OAuthConnectRequest,
    user: dict[str, Any] = Depends(require_agent_owner),
    store: Storage | None = Depends(get_storage),
    app_credentials: Any | None = Depends(get_agent_app_credentials),
) -> GitHubConnectionResponse:
    """Complete a GitHub App authorization protected by one-time state."""
    job_store = require_store(store)
    if app_credentials is None:
        raise HTTPException(status_code=503, detail="GitHub App is not configured")
    try:
        return await _connect_github_for_user(
            body=body,
            user_id=user["user_id"],
            store=job_store,
            app_credentials=app_credentials,
        )
    except HTTPException:
        raise
    except Exception as exc:
        if not isinstance(exc, (OAuthStateError, SourceControlError)):
            logger.warning("agent_github_connect_failed", exc_info=True)
        raise _oauth_error(exc) from exc


@router.post("/integrations/gitlab/connect", response_model=SourceControlProviderResponse)
async def connect_gitlab_integration(
    body: OAuthConnectRequest,
    user: dict[str, Any] = Depends(require_agent_owner),
    store: Storage | None = Depends(get_storage),
    gitlab_oauth: GitLabOAuthClient | None = Depends(get_agent_gitlab_oauth),
) -> SourceControlProviderResponse:
    """Verify a GitLab user and persist only encrypted, refreshable tokens."""
    job_store = require_store(store)
    if gitlab_oauth is None:
        raise HTTPException(status_code=503, detail="GitLab OAuth is not configured")
    try:
        verifier = await consume_oauth_state(
            job_store.source_control,
            state=body.state,
            user_id=user["user_id"],
            provider="gitlab",
            cipher=gitlab_oauth.cipher,
        )
        if verifier is None:
            raise OAuthStateError("The source-control authorization expired or is invalid.")
        connection_id, profile, projects = await _in_turn(
            "gitlab",
            user["user_id"],
            job_store.source_control.try_serialize_gitlab_account,
            lambda account_store: _complete_gitlab_connection(
                code=body.code,
                verifier=verifier,
                user_id=user["user_id"],
                account_store=account_store,
                gitlab_oauth=gitlab_oauth,
            ),
            busy=_connect_busy(),
        )
    except HTTPException:
        raise
    except Exception as exc:
        if not isinstance(exc, (OAuthStateError, SourceControlError)):
            logger.warning("agent_gitlab_connect_failed", exc_info=True)
        raise _oauth_error(exc) from exc
    await note_connection_saved(
        job_store.source_control, state=body.state, user_id=user["user_id"], provider="gitlab"
    )
    logger.info("agent_gitlab_connected", extra={"event": "agent_gitlab_connected"})
    return SourceControlProviderResponse(
        provider="gitlab",
        load_status="ready",
        configured=True,
        connected=True,
        capabilities=["project discovery"],
        accounts=[
            SourceControlAccount(
                id=str(connection_id), label=profile["username"], web_url=profile.get("web_url")
            )
        ],
        repositories=[SourceControlRepository(**project) for project in projects],
    )


@router.post("/integrations/connect/outcome", response_model=ConnectOutcomeResponse)
async def read_connect_outcome(
    body: ConnectOutcomeRequest,
    user: dict[str, Any] = Depends(require_agent_owner),
    store: Storage | None = Depends(get_storage),
) -> ConnectOutcomeResponse:
    """Say whether one authorization was saved, for a page its connect answer did not reach.

    A POST, so that the state stays out of the address and of access logs. It asks no provider.
    """
    job_store = require_store(store)
    user_id = user["user_id"]
    source_control = job_store.source_control
    if not await connection_saved(
        source_control, state=body.state, user_id=user_id, provider=body.provider
    ):
        return ConnectOutcomeResponse(saved=False)
    if body.provider == "gitlab":
        return ConnectOutcomeResponse(saved=True)
    connections = await source_control.list_repo_grants(user_id=user_id)
    account = await source_control.get_github_account(user_id=user_id)
    login = str(account["login"]).casefold() if account else ""
    return ConnectOutcomeResponse(
        saved=True,
        connections=connections,
        install_url=await _own_install_url(
            job_store,
            user_id=user_id,
            installed=any(
                str(entry.get("account_login") or "").casefold() == login for entry in connections
            ),
        ),
    )


@router.delete(
    "/integrations/gitlab/connections/{connection_id}",
    response_model=SourceControlIntegrationsResponse,
)
async def disconnect_gitlab_integration(
    connection_id: int,
    user: dict[str, Any] = Depends(require_agent_owner),
    store: Storage | None = Depends(get_storage),
    github: GitHubAppState = Depends(get_github_app_state),
    gitlab_oauth: GitLabOAuthClient | None = Depends(get_agent_gitlab_oauth),
    gitlab_load_status: LoadStatus = Depends(get_gitlab_load_status),
) -> SourceControlIntegrationsResponse:
    """Conditionally remove the local credential and revoke its original token."""
    job_store = require_store(store)

    async def disconnect(account_store: GitLabAccountSession) -> None:
        connection = await account_store.delete_gitlab_connection(
            user_id=user["user_id"], connection_id=connection_id
        )
        if connection is None:
            raise HTTPException(status_code=404, detail="No such GitLab connection")
        if gitlab_oauth is not None:
            try:
                await gitlab_oauth.revoke(
                    gitlab_oauth.cipher.decrypt(connection["access_token_ciphertext"])
                )
            except Exception:
                # Reconnect stays behind the lock until the old token's best-effort revocation
                # completes.
                logger.warning("agent_gitlab_revoke_failed", exc_info=True)

    await _in_turn(
        "gitlab",
        user["user_id"],
        job_store.source_control.try_serialize_gitlab_account,
        disconnect,
        busy=_disconnect_busy(),
    )
    return SourceControlIntegrationsResponse(
        providers=await _source_control_providers(
            user_id=user["user_id"],
            store=job_store,
            app_credentials=github.credentials,
            gitlab_oauth=gitlab_oauth,
            github_load_status=github.load_status,
            gitlab_load_status=gitlab_load_status,
            github_wait_s=_LISTING_WAIT_S,
            gitlab_wait_s=_LISTING_WAIT_S,
        ),
    )


@router.delete(
    "/integrations/github/connections/{installation_id}",
    response_model=GitHubConnectionResponse,
)
async def disconnect_github_integration(
    installation_id: int,
    user: dict[str, Any] = Depends(require_agent_owner),
    store: Storage | None = Depends(get_storage),
    github: GitHubAppState = Depends(get_github_app_state),
) -> GitHubConnectionResponse:
    """Drop only the authenticated user's GitHub installation grant."""
    job_store = require_store(store)
    await job_store.source_control.revoke_repo_grant(
        user_id=user["user_id"], installation_id=installation_id
    )
    if github.credentials is not None:
        github.credentials.forget_user(user["user_id"])
    return GitHubConnectionResponse(
        connections=await job_store.source_control.list_repo_grants(user_id=user["user_id"]),
        repos=await repos_for_user(
            user["user_id"], store=job_store.source_control, app_credentials=github.credentials
        ),
    )


@router.delete("/integrations/github", response_model=SourceControlIntegrationsResponse)
async def disconnect_github_account(
    user: dict[str, Any] = Depends(require_agent_owner),
    store: Storage | None = Depends(get_storage),
    github: GitHubAppState = Depends(get_github_app_state),
    gitlab_oauth: GitLabOAuthClient | None = Depends(get_agent_gitlab_oauth),
    gitlab_load_status: LoadStatus = Depends(get_gitlab_load_status),
) -> SourceControlIntegrationsResponse:
    """Forget this user's GitHub connection: the account, its token, every grant.

    GitHub is also asked to withdraw the authorization, best effort.
    """
    job_store = require_store(store)
    credentials = github.credentials

    async def disconnect(account_store: GitHubAccountSession) -> None:
        account = await account_store.disconnect_github_account(user_id=user["user_id"])
        if credentials is not None:
            # The request would take the token to an address that it was not made at.
            if (
                account is not None
                and account.get("access_token_ciphertext")
                and not connected_elsewhere(account, credentials)
            ):
                try:
                    await credentials.revoke_user_authorization(
                        credentials.cipher.decrypt(account["access_token_ciphertext"])
                    )
                except Exception:
                    # The local disconnect stands. The lock is held so a live reconnect cannot
                    # mint a grant that this revoke removes.
                    logger.warning("agent_github_revoke_failed", exc_info=True)
            credentials.forget_user(user["user_id"])

    await _in_turn(
        "github",
        user["user_id"],
        job_store.source_control.try_serialize_github_account,
        disconnect,
        busy=_disconnect_busy(),
    )
    logger.info("agent_github_disconnected", extra={"event": "agent_github_disconnected"})
    return SourceControlIntegrationsResponse(
        providers=await _source_control_providers(
            user_id=user["user_id"],
            store=job_store,
            app_credentials=credentials,
            gitlab_oauth=gitlab_oauth,
            github_load_status=github.load_status,
            gitlab_load_status=gitlab_load_status,
            github_wait_s=_LISTING_WAIT_S,
            gitlab_wait_s=_LISTING_WAIT_S,
        ),
    )


@router.get("/branches", response_model=RepoBranchesResponse)
async def list_repo_branches(
    repo: str = Query(..., description="owner/name", pattern=REPO_PATTERN, max_length=140),
    user: dict[str, Any] = Depends(require_agent_owner),
    store: Storage | None = Depends(get_storage),
    app_credentials: Any | None = Depends(get_agent_app_credentials),
) -> RepoBranchesResponse:
    """List a repository's branches, for the composer's branch picker.

    Entitlement first: this reads through the platform's own installation, so without the check
    it would enumerate any covered repository.
    """
    job_store = require_store(store)
    await require_entitled_repo(
        repo, user["user_id"], store=job_store.source_control, app_credentials=app_credentials
    )
    if app_credentials is None:
        return RepoBranchesResponse()
    try:
        found = await app_credentials.branches_for_repo(repo)
    except Exception:
        logger.warning("agent_branches_unavailable", extra={"event": "agent_branches_unavailable"})
        return RepoBranchesResponse()
    return RepoBranchesResponse(
        default=found.get("default"),
        branches=found.get("branches", []),
        truncated=found.get("truncated", False),
    )

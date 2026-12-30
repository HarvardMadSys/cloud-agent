"""GitHub App credentials for checkout, entitlement and the GitHub relay.

The App's private key signs a ten-minute JWT, which is exchanged for an
installation token: valid one hour, scoped to the repositories the user
installed the App on, and revoked by uninstalling it.
"""

from __future__ import annotations

import asyncio
import json as json_module
import math
import re
import time
from collections import OrderedDict
from contextlib import asynccontextmanager
from dataclasses import dataclass, field
from datetime import UTC, datetime, timedelta
from typing import TYPE_CHECKING, Any
from urllib.parse import quote, urlencode

import httpx
import jwt

from cloud_agent.domain.github_app_key import key_text, load_app_key
from cloud_agent.domain.provider_address import provider_address
from cloud_agent.domain.source_control import github_api_url_is_usable, is_ref_name
from cloud_agent.logging_utils import get_logger
from cloud_agent.outbound.clients import AddressPolicy, outbound_client
from cloud_agent.settings import SETTINGS_BY_KEY, number_setting
from cloud_agent.source_control.github_cache import RepositoryCache
from cloud_agent.source_control.github_refusals import (
    Withheld,
    lacks_permission,
    organizations_left_out,
    withheld_by,
    withheld_message,
)
from cloud_agent.source_control.repository_listings import RepositoryListings
from cloud_agent.source_control.source_control import (
    SourceControlCipher,
)

if TYPE_CHECKING:
    from collections.abc import AsyncIterator

logger = get_logger(__name__)

GITHUB_API = str(SETTINGS_BY_KEY["github_api_url"].default)
_GITHUB_OAUTH = "https://github.com/login/oauth"

# GitHub refuses an App JWT that lives over ten minutes; nine leaves room for clock skew.
_JWT_TTL_S = 540
# Refresh early so a job never starts with a token that expires mid-push.
_TOKEN_REFRESH_MARGIN_S = 300
# Installing the App again gives a repository a new installation id.
_INSTALLATION_TTL_S = 300.0
# Holder-scoped tokens have one slot per resident conversation.
_INSTALLATION_TOKEN_CACHE_MAX = 4096
# What the token endpoint answers for an installation that is gone (404), refused for this
# repository (422), or with the JWT refused (401).
_STALE_INSTALLATION_STATUSES = frozenset({401, 404, 422})
# Targeted checks accept a repository name from each job request.
_USER_REPOSITORY_PERMISSIONS_MAX = 4096
# How long a repository that passed every check is not asked about again. The panels of one page read
# a workspace several times within seconds; access that GitHub took away ends this much later.
_VERIFIED_REPOSITORY_S = 15.0
# A branch list holds at most 1,000 names, as a user's repository list does: eleven requests of an
# installation's hourly 5,000 at the most.
_BRANCH_PAGE_SIZE = 100
_BRANCH_PAGES_MAX = 10
# How long the pages after the first may take together, since the branch picker waits for them.
_BRANCH_PAGES_WAIT_S = 5.0
_COMMIT_SHA = re.compile(r"^[0-9a-fA-F]{7,64}$")
# The refresh token itself is finished. GitHub sends its own code with HTTP 200; `invalid_grant` is
# the OAuth standard's, sent with 400. Any other refusal says nothing about the user's grant.
_REVOKED_REFRESH_ERRORS = frozenset({"bad_refresh_token", "invalid_grant"})


_API_HEADERS = {"Accept": "application/vnd.github+json", "X-GitHub-Api-Version": "2022-11-28"}


def _headers(token: str) -> dict[str, str]:
    return {"Authorization": f"Bearer {token}", **_API_HEADERS}


def _rate_limit_wait(response: httpx.Response) -> float | None:
    """Seconds GitHub asks a rate-limited caller to wait; ``None`` if it did not refuse for that.

    GitHub answers both its primary and its secondary limit with 403 or 429.
    ``Retry-After``, or an exhausted ``X-RateLimit-Remaining`` with its reset
    time, says how long. A refusal that says so only in its message waits
    ``0.0``, which leaves the delay to the caller.
    """
    if response.status_code not in (403, 429):
        return None
    if retry_after := response.headers.get("retry-after", "").strip():
        try:
            seconds = float(retry_after)
        except ValueError:
            return 0.0
        return max(seconds, 0.0) if math.isfinite(seconds) else 0.0
    if response.headers.get("x-ratelimit-remaining") == "0":
        try:
            reset = float(response.headers.get("x-ratelimit-reset", ""))
        except ValueError:
            return 0.0
        return max(reset - time.time(), 0.0) if math.isfinite(reset) else 0.0
    if response.status_code == 429:
        return 0.0
    try:
        payload = response.json()
    except ValueError:
        return None
    message = payload.get("message") if isinstance(payload, dict) else None
    return 0.0 if isinstance(message, str) and "rate limit" in message.lower() else None


def _branch_pages(first: httpx.Response) -> int:
    """How many pages a branch list has, as the ``Link`` header of its first page says."""
    if "next" not in first.links:
        return 1
    last = httpx.URL(first.links.get("last", {}).get("url", "")).params.get("page", "")
    # A list that goes on without saying how far is taken to go past the bound.
    return int(last) if last.isdecimal() else _BRANCH_PAGES_MAX + 1


def _branch_names(response: httpx.Response) -> list[str]:
    return [item["name"] for item in response.json() if item.get("name")]


class GitHubAppError(Exception):
    """App credentials cannot be obtained, or GitHub refused a call."""

    def __init__(
        self,
        message: str,
        *,
        status: int | None = None,
        retry_after_s: float | None = None,
        withheld: Withheld | None = None,
        lacks_permission: bool = False,
    ) -> None:
        super().__init__(message)
        self.status = status
        self.retry_after_s = retry_after_s
        #: What GitHub withholds, for a refusal that says so.
        self.withheld = withheld
        #: GitHub said that the App's installation has not approved what was asked for.
        self.lacks_permission = lacks_permission


class GitHubApiUrlUnusable(GitHubAppError):
    """The configured GitHub API URL is not one the App's credentials may be sent to."""


class UserAuthorizationRevoked(GitHubAppError):
    """GitHub no longer honours this user's token: the user has to connect again.

    Settled: retrying cannot change it, and the stored token is forgotten.
    """


class AccessWithheld(GitHubAppError):
    """GitHub withholds what the user's token asked for until something changes there.

    Settled, and no refusal of the user's access. ``repositories`` are those that a list did hold,
    and ``organizations`` the ids of those it lacks, where GitHub gave them. ``None`` is a refusal
    of everything asked for, not a list with something missing.
    """

    def __init__(
        self,
        withheld: Withheld,
        *,
        repositories: tuple[str, ...] = (),
        organizations: frozenset[int] | None = None,
    ) -> None:
        super().__init__(f"GitHub withholds this: {withheld.reason}", withheld=withheld)
        self.reason = withheld.reason
        self.repositories = repositories
        self.organizations = organizations


class RepositoryCreationError(GitHubAppError):
    """A safe repository-creation failure, including an uncertain outcome."""

    def __init__(self, reason: str, *, status: int | None = None) -> None:
        super().__init__(f"GitHub repository creation failed: {reason}", status=status)
        self.reason = reason


@dataclass(frozen=True)
class UserTokens:
    """A user's token, and how to renew it.

    An App that does not expire user tokens returns only an access token.
    """

    access_token: str
    access_expires_at: datetime | None = None
    refresh_token: str | None = None
    refresh_expires_at: datetime | None = None


def _user_tokens(body: dict[str, Any]) -> UserTokens:
    now = datetime.now(UTC)

    def at(seconds: Any) -> datetime | None:
        return now + timedelta(seconds=int(seconds)) if isinstance(seconds, int) else None

    return UserTokens(
        access_token=str(body["access_token"]),
        access_expires_at=at(body.get("expires_in")),
        refresh_token=body.get("refresh_token") or None,
        refresh_expires_at=at(body.get("refresh_token_expires_in")),
    )


class AppNotInstalled(GitHubAppError):
    """The App does not cover this repository.

    A settled answer, unlike an outage: a caller may carry on without a
    credential, since a public repository clones anonymously.
    """


@dataclass(frozen=True)
class ReachedInstallations:
    """The installations GitHub lists for a user."""

    #: The id of the account of each, by the installation's.
    accounts: dict[int, int]
    #: The organizations the list lacks until their single sign-on; empty if GitHub gives no id,
    #: ``None`` for a whole list.
    left_out: frozenset[int] | None
    #: The installations on the account of a person, which has no single sign-on.
    personal: frozenset[int] = frozenset()


class InstallationRefused(GitHubAppError):
    """GitHub refuses the App a token for a repository it is installed on.

    A settled answer, unlike an outage: somebody has to change it on GitHub. The message is
    written for the owner of a chat.
    """

    def __init__(self, repo: str, refusal: GitHubAppError, *, on_github_com: bool = True) -> None:
        owner = repo.partition("/")[0]
        super().__init__(
            withheld_message(repo, refusal.withheld, on_github_com=on_github_com)
            if refusal.withheld is not None
            else f"GitHub refuses the GitHub App access to {repo!r}. Whoever manages {owner!r} on "
            "GitHub has to check the App's installation there, and approve the permissions it "
            "asks for.",
            status=refusal.status,
        )


class RepositoryMoved(AppNotInstalled):
    """GitHub redirects this name: its repository was renamed or transferred.

    Never followed when a credential is minted. The deployment allowlist and an
    installation token's scope name repositories, and the new owner may have
    another repository under the old short name. ``repository_id`` is what the
    redirect names, or ``None`` when it does not name a repository of this API.
    """

    def __init__(self, repo: str, repository_id: int | None) -> None:
        super().__init__(f"{repo} was renamed or moved on GitHub", status=301)
        self.repository_id = repository_id


class _Redirected(GitHubAppError):
    """GitHub answered with a redirect, which is not followed."""

    def __init__(self, message: str, *, status: int, location: str) -> None:
        super().__init__(message, status=status)
        self.location = location


class CommitNotOnBranch(GitHubAppError):
    """A commit exists in the repository's object store but not in a branch's history.

    GitHub serves any object of a repository's network by hash, a fork's pull
    request head among them. The message is safe to show.
    """


@dataclass(frozen=True)
class AppConfig:
    """The App's identity. The private key never leaves this process."""

    app_id: str
    private_key: str
    api_base: str = GITHUB_API

    client_id: str = ""
    client_secret: str = ""

    _parsed_key: Any = field(default=None, compare=False, repr=False)

    def signing_key(self) -> Any:
        """Return the parsed private key, parsing the PEM at most once.

        PyJWT re-validates a PEM string on every call (~43 ms against ~0.7 ms with a
        parsed key), on the event loop of the claim path. A settings change replaces
        the whole config, so a rotated key is never served from this memo.
        """
        if self._parsed_key is None:
            try:
                object.__setattr__(
                    self,
                    "_parsed_key",
                    load_app_key(self.private_key),
                )
            except Exception as exc:
                raise GitHubAppError(f"could not parse the App private key: {exc}") from exc
        return self._parsed_key

    @classmethod
    def from_env(cls, env: dict[str, str]) -> AppConfig | None:
        """Build from the environment; None when the App is not configured.

        Raises when a configured App cannot be used: an unreadable key file, or an
        API URL its credentials may not be sent to.
        """
        app_id = (env.get("AGENT_GITHUB_APP_ID") or "").strip()
        key = env.get("AGENT_GITHUB_APP_PRIVATE_KEY") or ""
        if not key and (path := env.get("AGENT_GITHUB_APP_PRIVATE_KEY_PATH")):
            try:
                with open(path, encoding="utf-8") as handle:
                    key = handle.read()
            except OSError as exc:
                raise GitHubAppError(f"cannot read App private key at {path}: {exc}") from exc
        key = key_text(key)
        if not app_id or not key:
            return None
        api_base = (env.get("AGENT_GITHUB_API", GITHUB_API) or "").strip()
        if not github_api_url_is_usable(api_base):
            # The settings editor refuses such a value; the environment read before settings load
            # does not pass it.
            raise GitHubApiUrlUnusable(
                "AGENT_GITHUB_API must be an https:// URL without a user name, password, "
                "query or fragment"
            )
        return cls(
            app_id=app_id,
            private_key=key,
            api_base=api_base,
            client_id=(env.get("AGENT_GITHUB_APP_CLIENT_ID") or "").strip(),
            client_secret=(env.get("AGENT_GITHUB_APP_CLIENT_SECRET") or "").strip(),
        )


def build_app_jwt(config: AppConfig, *, now: int | None = None) -> str:
    """Sign the short-lived JWT that proves App identity."""
    issued = int(now if now is not None else time.time())
    try:
        return jwt.encode(
            {
                # Backdated by a minute: GitHub rejects a token whose iat is in
                # the future, and a slightly fast clock is common.
                "iat": issued - 60,
                "exp": issued + _JWT_TTL_S,
                "iss": config.app_id,
            },
            config.signing_key(),
            algorithm="RS256",
        )
    except GitHubAppError:
        raise
    except Exception as exc:
        raise GitHubAppError(f"could not sign the App JWT: {exc}") from exc


@dataclass
class _CachedToken:
    """One installation's token and when it stops being usable."""

    token: str
    expires_at: float


class GitHubAppCredentials:
    """Mints and caches installation tokens, and speaks for the App to GitHub."""

    def __init__(
        self,
        config: AppConfig,
        *,
        timeout_s: float | None = None,
        client: httpx.AsyncClient | None = None,
    ) -> None:
        self._config = config
        self._timeout_override = timeout_s
        self._tokens: OrderedDict[tuple[int, str], _CachedToken] = OrderedDict()
        self._installations = RepositoryCache[str, int]("installations")
        #: The listings of users' repositories in flight.
        self.listings = RepositoryListings()
        #: Per user, per set of connected installations.
        self._user_repositories = RepositoryCache[
            tuple[str, tuple[int, ...]], tuple[list[str], tuple[Withheld, ...]]
        ]("user_repositories")
        #: Successful bounded listings of one installation: positive witnesses, never denials.
        self._user_installation_repositories = RepositoryCache[tuple[str, int], list[str]](
            "user_installation_repositories"
        )
        self._user_repository_permissions = RepositoryCache[tuple[str, int, str], bool](
            "user_repository_permissions", max_size=_USER_REPOSITORY_PERMISSIONS_MAX
        )
        #: Per user, their connected installations and old name: the present name of a repository
        #: they may push to. Never a refusal.
        self._moved_repositories = RepositoryCache[tuple[str, tuple[int, ...], str], str](
            "moved_repositories", max_size=_USER_REPOSITORY_PERMISSIONS_MAX
        )
        self._verified_repositories = RepositoryCache[tuple[str, tuple[int, ...], str], bool](
            "verified_repositories", max_size=_USER_REPOSITORY_PERMISSIONS_MAX
        )
        self._cipher: SourceControlCipher | None = None
        self._client = client
        self._owned: httpx.AsyncClient | None = None
        self._active_http = 0
        self._retired = False
        self._loop: asyncio.AbstractEventLoop | None = None
        self._retire_task: asyncio.Task[None] | None = None

    @asynccontextmanager
    async def _http(self, *, timeout_s: float | None = None) -> AsyncIterator[httpx.AsyncClient]:
        """Yield a client for one GitHub call, reusing this object's own.

        Repository checks run on interactive paths, so they must not pay a TLS
        handshake each. The client is created on first use because it binds to the
        running loop.
        """
        effective_timeout_s = self.request_timeout_s if timeout_s is None else timeout_s
        # Retirement from another thread marshals cache cleanup back to this loop.
        self._loop = asyncio.get_running_loop()
        if self._client is not None:
            yield self._client
            return
        # A call that began before an admin replaced this configuration finishes on a temporary
        # pool; the shared one closes with its last caller.
        if self._retired:
            async with outbound_client(
                AddressPolicy.CODE_NAMED, timeout=effective_timeout_s
            ) as client:
                yield client
            return
        if self._owned is None:
            self._owned = outbound_client(AddressPolicy.CODE_NAMED, timeout=effective_timeout_s)
        else:
            self._owned.timeout = httpx.Timeout(effective_timeout_s)
        self._active_http += 1
        try:
            yield self._owned
        finally:
            self._active_http -= 1
            if self._retired and not self._active_http:
                await self.aclose()

    def retire(self) -> None:
        """Release this configuration's pool after its current calls finish."""
        self._retired = True
        loop = self._loop
        if loop is None or loop.is_closed():
            self._clear_tokens()
            return
        try:
            running_loop = asyncio.get_running_loop()
        except RuntimeError:
            running_loop = None
        if running_loop is loop:
            self._retire_on_loop()
        else:
            try:
                loop.call_soon_threadsafe(self._retire_on_loop)
            except RuntimeError:
                # The loop closed, so nothing on it can touch the cache any more.
                self._clear_tokens()

    @property
    def request_timeout_s(self) -> float:
        """Effective deadline used for the next provider request."""
        if self._timeout_override is not None:
            return self._timeout_override
        return number_setting("github_request_timeout_s")

    def _retire_on_loop(self) -> None:
        self._clear_tokens()
        if not self._active_http and self._owned is not None:
            self._retire_task = asyncio.create_task(self.aclose())

    async def aclose(self) -> None:
        """Release the client this object created; a borrowed one is left open."""
        self._clear_tokens()
        owned, self._owned = self._owned, None
        if owned is not None:
            await owned.aclose()

    def _discard_token(self, key: tuple[int, str]) -> None:
        cached = self._tokens.pop(key, None)
        if cached is not None:
            cached.token = ""

    def _clear_tokens(self) -> None:
        for cached in self._tokens.values():
            cached.token = ""
        self._tokens.clear()

    def _prune_tokens(self, now: float) -> None:
        for key in [key for key, cached in self._tokens.items() if cached.expires_at <= now]:
            self._discard_token(key)

    def _remember_token(self, key: tuple[int, str], cached: _CachedToken) -> None:
        self._discard_token(key)
        self._tokens[key] = cached
        while len(self._tokens) > _INSTALLATION_TOKEN_CACHE_MAX:
            _, evicted = self._tokens.popitem(last=False)
            evicted.token = ""

    @property
    def cipher(self) -> SourceControlCipher:
        """The key users' GitHub tokens are stored under, the same as GitLab's."""
        if self._cipher is None:
            self._cipher = SourceControlCipher()
        return self._cipher

    @property
    def user_authorization_configured(self) -> bool:
        """Whether the App can exchange a browser authorization code."""
        return bool(self._config.client_id and self._config.client_secret)

    def user_authorization_url(self, state: str) -> str:
        """Start GitHub's user OAuth flow, independently of App installation.

        The installation URL never calls back when the App is already installed.
        """
        if not self.user_authorization_configured:
            raise GitHubAppError("the GitHub App's user authorization is not configured")
        query = urlencode({"client_id": self._config.client_id, "state": state})
        return f"{_GITHUB_OAUTH}/authorize?{query}"

    async def _request(
        self, method: str, path: str, *, token: str, json: dict[str, Any] | None = None
    ) -> dict[str, Any]:
        async with self._http() as client:
            response = await client.request(
                method,
                f"{self._config.api_base}{path}",
                headers=_headers(token),
                json=json,
            )
        if response.status_code >= 400:
            # The body may name the repository but never the token.
            raise GitHubAppError(
                f"GitHub {method} {path} failed ({response.status_code}): {response.text[:200]}",
                status=response.status_code,
                retry_after_s=_rate_limit_wait(response),
                withheld=withheld_by(response),
                lacks_permission=lacks_permission(response),
            )
        if response.status_code >= 300:
            raise _Redirected(
                f"GitHub {method} {path} was redirected ({response.status_code})",
                status=response.status_code,
                location=response.headers.get("location", ""),
            )
        return response.json()

    async def installation_id_for(self, repo: str, *, fresh: bool = False) -> int:
        """Return the installation covering ``owner/name``, or raise :class:`AppNotInstalled`.

        A renamed or transferred repository raises its subclass :class:`RepositoryMoved`.
        ``fresh`` bypasses the cache when the id serves as an authorization fence.
        """
        if not fresh:
            cached = self._installations.get(repo, ttl=_INSTALLATION_TTL_S)
            if cached is not None:
                return cached
        endpoint = _repository_endpoint(repo)
        try:
            body = await self._request(
                "GET",
                f"{endpoint}/installation",
                token=build_app_jwt(self._config),
            )
        except _Redirected as exc:
            raise RepositoryMoved(repo, self._redirected_repository(exc.location)) from exc
        except GitHubAppError as exc:
            # Only 404 is the settled "not installed here"; the rest are outages.
            if exc.status == 404:
                raise AppNotInstalled(f"no App installation covers {repo}", status=404) from exc
            raise
        installation_id = body.get("id")
        if not isinstance(installation_id, int):
            raise AppNotInstalled(f"no App installation covers {repo}")
        self._installations.remember(repo, installation_id, ttl=_INSTALLATION_TTL_S)
        return installation_id

    def _redirected_repository(self, location: str) -> int | None:
        """The repository id in a redirected installation lookup, on this same API only."""
        prefix = f"{self._config.api_base.rstrip('/')}/repositories/"
        found = re.fullmatch(rf"{re.escape(prefix)}([0-9]{{1,18}})/installation", location)
        return int(found[1]) if found else None

    async def moved_repository_name(
        self, user_token: str, repository_id: int, installation_ids: tuple[int, ...]
    ) -> str | None:
        """The present ``owner/name`` of a moved repository this user may still push to.

        ``None`` unless one of ``installation_ids`` covers it and GitHub reports the user's
        push permission. Both are asked by id, so both answers are about one repository.
        """
        endpoint = f"/repositories/{repository_id}"
        try:
            body = await self._request(
                "GET", f"{endpoint}/installation", token=build_app_jwt(self._config)
            )
        except GitHubAppError as exc:
            if exc.status == 404:
                return None
            raise
        if body.get("id") not in installation_ids:
            return None
        found = await self._pushable_repository(user_token, endpoint)
        if found is None:
            return None
        name = found.get("full_name")
        if not isinstance(name, str) or not name:
            raise GitHubAppError("GitHub returned no name for a moved repository")
        return name

    async def token_for(
        self,
        repo: str,
        *,
        permissions: dict[str, str] | None = None,
    ) -> str:
        """Return a live installation token for one repository, and no other.

        ``permissions`` narrows it further: without them it carries every App permission.

        An installation that refuses to mint is looked up afresh once: the App may
        have been installed again under a new id. A refusal that waiting does not
        end raises :class:`InstallationRefused`.
        """

        async def mint() -> tuple[int, str, bool]:
            installation_id = await self.installation_id_for(repo)
            token, minted = await self._token_in_scope(
                installation_id,
                permissions=permissions,
                repository=repo,
            )
            return installation_id, token, minted

        try:
            installation_id, token, minted = await mint()
        except AppNotInstalled:
            raise
        except GitHubAppError as exc:
            if exc.status not in _STALE_INSTALLATION_STATUSES:
                if (settled := self._settled_refusal(repo, exc)) is not None:
                    raise settled from exc
                raise
            self.forget(repo)
            try:
                installation_id, token, minted = await mint()
            except GitHubAppError as retry_exc:
                if retry_exc.status == 404 and not isinstance(retry_exc, AppNotInstalled):
                    raise AppNotInstalled(
                        f"no App installation covers {repo}", status=404
                    ) from retry_exc
                if (settled := self._settled_refusal(repo, retry_exc)) is not None:
                    raise settled from retry_exc
                raise
        if minted:
            logger.info(
                "agent_github_app_token_minted",
                extra={
                    "event": "agent_github_app_token_minted",
                    "repo": repo,
                    "installation_id": installation_id,
                    "permissions": sorted(permissions or ()) or "inherited",
                },
            )
        return token

    def _settled_refusal(self, repo: str, refusal: GitHubAppError) -> InstallationRefused | None:
        """``refusal`` of a token as one that waiting does not end, or ``None`` if it may.

        Only for what GitHub names: a withheld repository, as of a suspended installation, and a
        permission that was not approved. Any other 403 or 422 may be a passing one, such as abuse
        detection or something on the way to GitHub.
        """
        named = refusal.withheld is not None or refusal.lacks_permission
        if refusal.retry_after_s is not None or not named:
            return None
        return InstallationRefused(repo, refusal, on_github_com=self.serves_github_com)

    async def _token_in_scope(
        self,
        installation_id: int,
        *,
        permissions: dict[str, str] | None,
        repository: str,
    ) -> tuple[str, bool]:
        """Return a token for one installation and scope, and whether it is new.

        The cache key names the same permissions and repository that shape the
        request, so a narrowed token never shares a slot with a wider one.
        """
        scope_key = json_module.dumps({"p": permissions, "r": repository}, sort_keys=True)
        token_key = (installation_id, scope_key)
        now = time.time()
        self._prune_tokens(now)
        cached = self._tokens.get(token_key)
        if not self._retired and cached and cached.expires_at - _TOKEN_REFRESH_MARGIN_S > now:
            self._tokens.move_to_end(token_key)
            return cached.token, False

        payload: dict[str, Any] = {"repositories": [repository.partition("/")[2]]}
        if permissions:
            payload["permissions"] = permissions
        body = await self._request(
            "POST",
            f"/app/installations/{installation_id}/access_tokens",
            token=build_app_jwt(self._config),
            json=payload,
        )
        token = body.get("token")
        if not token:
            raise GitHubAppError("GitHub returned no installation token")
        now = time.time()
        try:
            expires_at = datetime.fromisoformat(body.get("expires_at") or "").timestamp()
        except ValueError:
            expires_at = now + 3600
        self._prune_tokens(now)
        if not self._retired and expires_at > now:
            self._remember_token(token_key, _CachedToken(token=token, expires_at=expires_at))
        return token, True

    async def _token_endpoint(self, grant: dict[str, str], *, timeout_s: float) -> httpx.Response:
        async with self._http(timeout_s=timeout_s) as client:
            return await client.post(
                f"{_GITHUB_OAUTH}/access_token",
                headers={"Accept": "application/json"},
                data={
                    "client_id": self._config.client_id,
                    "client_secret": self._config.client_secret,
                    **grant,
                },
                timeout=timeout_s,
            )

    async def exchange_user_code(self, code: str) -> UserTokens:
        """Trade the callback's code for a token that speaks *as the user*."""
        if not self.user_authorization_configured:
            raise GitHubAppError(
                "the GitHub App's client id and secret are not configured, so the "
                "connect flow cannot verify who is connecting"
            )
        response = await self._token_endpoint({"code": code}, timeout_s=self.request_timeout_s)
        if response.status_code >= 400:
            raise GitHubAppError(f"GitHub refused the code exchange ({response.status_code})")
        body = response.json()
        if not body.get("access_token"):
            # GitHub returns 200 with an error body for a spent or wrong code.
            raise GitHubAppError(f"GitHub returned no user token: {body.get('error', 'unknown')}")
        return _user_tokens(body)

    async def refresh_user_token(
        self, refresh_token: str, *, timeout_s: float | None = None
    ) -> UserTokens:
        """Spend a refresh token for a new pair. Each refresh token works once.

        Only an answer about the refresh token itself raises
        :class:`UserAuthorizationRevoked`; after any other failure the stored
        tokens stay and the next caller tries again.
        """
        response = await self._token_endpoint(
            {"grant_type": "refresh_token", "refresh_token": refresh_token},
            timeout_s=self.request_timeout_s if timeout_s is None else timeout_s,
        )
        status = response.status_code
        try:
            body = response.json() if status < 500 else {}
        except ValueError:
            body = {}
        if not isinstance(body, dict):
            body = {}
        if status < 400 and body.get("access_token"):
            return _user_tokens(body)
        error = body.get("error")
        if status in (200, 400) and isinstance(error, str) and error in _REVOKED_REFRESH_ERRORS:
            raise UserAuthorizationRevoked(f"GitHub refused the refresh token: {error}")
        detail = f"{status}: {error}" if isinstance(error, str) and error else str(status)
        raise GitHubAppError(f"GitHub could not refresh the user token ({detail})", status=status)

    async def revoke_user_authorization(self, access_token: str) -> None:
        """Withdraw the user's authorization of the App, and every token it issued."""
        async with self._http() as client:
            response = await client.request(
                "DELETE",
                f"{self._config.api_base}/applications/{self._config.client_id}/grant",
                auth=(self._config.client_id, self._config.client_secret),
                headers=_API_HEADERS,
                json={"access_token": access_token},
            )
        if response.status_code >= 400 and response.status_code != 404:
            raise GitHubAppError(
                f"GitHub did not revoke the authorization ({response.status_code})",
                status=response.status_code,
            )

    def cached_user_repositories(
        self, user_id: str, installation_ids: tuple[int, ...]
    ) -> list[str] | None:
        """This user's repositories if read within the last minute, else ``None``."""
        cached = self.cached_user_listing(user_id, installation_ids)
        return cached[0] if cached is not None else None

    def cached_user_listing(
        self, user_id: str, installation_ids: tuple[int, ...]
    ) -> tuple[list[str], tuple[Withheld, ...]] | None:
        """The same, with what GitHub withheld from that answer."""
        cached = self._user_repositories.get(
            (user_id, installation_ids),
            ttl=number_setting("github_repository_cache_s"),
        )
        return (list(cached[0]), cached[1]) if cached is not None else None

    def remember_user_repositories(
        self,
        user_id: str,
        installation_ids: tuple[int, ...],
        repositories: list[str],
        withheld: tuple[Withheld, ...] = (),
    ) -> None:
        """Keep one user's answer for the next minute's reads."""
        self._user_repositories.remember(
            (user_id, installation_ids),
            (list(repositories), withheld),
            ttl=number_setting("github_repository_cache_s"),
        )

    def retry_listing(self, user_id: str) -> None:
        """Let the next read ask GitHub again where the last one failed, or found some withheld.

        A user who has signed in to an organization asks this way. A whole answer stays.
        """
        self.listings.retry(user_id)
        for key in [key for key in self._user_repositories if key[0] == user_id]:
            cached = self.cached_user_listing(*key)
            if cached is not None and cached[1]:
                self._user_repositories.pop(key)

    def cached_user_installation_repositories(
        self, user_id: str, installation_id: int
    ) -> list[str] | None:
        """Return one recent bounded installation listing."""
        cached = self._user_installation_repositories.get(
            (user_id, installation_id),
            ttl=number_setting("github_repository_cache_s"),
        )
        return list(cached) if cached is not None else None

    def remember_user_installation_repositories(
        self, user_id: str, installation_id: int, repositories: list[str]
    ) -> None:
        """Remember one successful bounded listing for picker reuse."""
        self._user_installation_repositories.remember(
            (user_id, installation_id),
            list(repositories),
            ttl=number_setting("github_repository_cache_s"),
        )

    def cached_user_repository_permission(
        self, user_id: str, installation_id: int, repo: str
    ) -> bool | None:
        """Return a recent targeted permission answer, including a refusal."""
        return self._user_repository_permissions.get(
            (user_id, installation_id, repo.casefold()),
            ttl=number_setting("github_repository_cache_s"),
        )

    def remember_user_repository_permission(
        self, user_id: str, installation_id: int, repo: str, allowed: bool
    ) -> None:
        """Remember one targeted answer without treating it as a full listing."""
        key = (user_id, installation_id, repo.casefold())
        self._user_repository_permissions.remember(
            key,
            allowed,
            ttl=number_setting("github_repository_cache_s"),
        )

    @property
    def api_address(self) -> str:
        """Where requests go, as a user's account keeps it beside the token."""
        return provider_address(self._config.api_base)

    @property
    def serves_github_com(self) -> bool:
        """Whether the user tokens held here are github.com's, and not another GitHub server's."""
        return self.api_address == GITHUB_API

    def cached_moved_repository(
        self, user_id: str, installation_ids: tuple[int, ...], repo: str
    ) -> str | None:
        """The present name this user's repository was recently found under, if it was."""
        return self._moved_repositories.get(
            (user_id, installation_ids, repo.casefold()),
            ttl=number_setting("github_repository_cache_s"),
        )

    def remember_moved_repository(
        self, user_id: str, installation_ids: tuple[int, ...], repo: str, name: str
    ) -> None:
        """Remember where ``repo`` is now, once the user was found able to push to it there."""
        self._moved_repositories.remember(
            (user_id, installation_ids, repo.casefold()),
            name,
            ttl=number_setting("github_repository_cache_s"),
        )

    def recently_verified_repository(
        self, user_id: str, installation_ids: tuple[int, ...], repo: str
    ) -> bool:
        """Whether this repository passed every check for this user a moment ago."""
        key = (user_id, installation_ids, repo.casefold())
        return self._verified_repositories.get(key, ttl=_VERIFIED_REPOSITORY_S) is True

    def remember_verified_repository(
        self, user_id: str, installation_ids: tuple[int, ...], repo: str
    ) -> None:
        """Remember for a moment that ``repo`` passed every check. A refusal is never kept here."""
        key = (user_id, installation_ids, repo.casefold())
        self._verified_repositories.remember(key, True, ttl=_VERIFIED_REPOSITORY_S)

    def forget_user(self, user_id: str) -> None:
        """Drop a user's remembered answer, when their connection changed.

        A listing in flight began before the change, so it ends, and remembers nothing.
        """
        self.listings.forget(user_id)
        caches: tuple[RepositoryCache[Any, Any], ...] = (
            self._user_repositories,
            self._user_installation_repositories,
            self._user_repository_permissions,
            self._moved_repositories,
            self._verified_repositories,
        )
        for cache in caches:
            for key in [key for key in cache if key[0] == user_id]:
                cache.pop(key)

    async def create_personal_repository(
        self, user_token: str, *, name: str, description: str, private: bool
    ) -> dict[str, str]:
        """Create an initialized repository in the authorizing user's account.

        A user token and GitHub's personal-account endpoint select the owner;
        neither an installation credential nor an owner supplied by the browser
        can do so. This write is sent once. If the response is lost, callers
        must check GitHub before trying again rather than risk another write.
        """
        try:
            async with self._http() as client:
                response = await client.post(
                    f"{self._config.api_base}/user/repos",
                    headers=_headers(user_token),
                    json={
                        "name": name,
                        "description": description,
                        "private": private,
                        "auto_init": True,
                    },
                )
        except httpx.RequestError as exc:
            raise RepositoryCreationError("uncertain") from exc
        status = response.status_code
        if status == 401:
            raise UserAuthorizationRevoked("GitHub refused the user's token", status=status)
        if status == 429 or (
            status == 403
            and (
                response.headers.get("x-ratelimit-remaining") == "0"
                or "retry-after" in response.headers
            )
        ):
            raise RepositoryCreationError("unavailable", status=status)
        if status in (403, 404):
            raise RepositoryCreationError("forbidden", status=status)
        if status in (400, 422):
            try:
                body = response.json()
            except ValueError:
                body = {}
            errors = body.get("errors", []) if isinstance(body, dict) else []
            duplicate = isinstance(errors, list) and any(
                isinstance(error, dict)
                and error.get("resource") == "Repository"
                and error.get("field") == "name"
                and (
                    error.get("code") == "already_exists"
                    or (
                        error.get("code") == "custom"
                        and str(error.get("message", "")).lower().startswith("name already exists")
                    )
                )
                for error in errors
            )
            raise RepositoryCreationError(
                "already_exists" if duplicate else "invalid", status=status
            )
        if status != 201:
            raise RepositoryCreationError("uncertain", status=status)
        try:
            body = response.json()
        except ValueError as exc:
            raise RepositoryCreationError("uncertain", status=status) from exc
        fields = ("full_name", "html_url", "default_branch")
        if not isinstance(body, dict) or any(
            not isinstance(body.get(field), str) or not body[field] for field in fields
        ):
            raise RepositoryCreationError("uncertain", status=status)
        return {field: body[field] for field in fields}

    async def writable_repositories_for_user(
        self, user_token: str, installation_id: int
    ) -> list[str]:
        """The repositories of one installation this user may push to.

        Asked as the user: the installation's own token lists repositories this
        user was never given. An installation the user can no longer reach
        contributes nothing; a rate limit is an error, because an empty answer
        would be remembered as the settled one. An installation whose repositories
        GitHub withholds raises :class:`AccessWithheld`.
        """
        try:
            entries, left_out = await self._user_entries(
                user_token,
                f"/user/installations/{installation_id}/repositories",
                "repositories",
                f"could not list the user's repositories in installation {installation_id}",
            )
        except GitHubAppError as exc:
            if exc.status == 401:
                raise UserAuthorizationRevoked("GitHub refused the user's token") from exc
            if exc.status in (403, 404) and exc.retry_after_s is None:
                if exc.withheld is not None:
                    raise AccessWithheld(exc.withheld) from exc
                return []
            raise
        names = [
            entry["full_name"]
            for entry in entries
            if entry.get("full_name") and (entry.get("permissions") or {}).get("push")
        ]
        if left_out is not None:
            raise AccessWithheld(
                Withheld("single_sign_on"), repositories=tuple(names), organizations=left_out
            )
        return names

    async def _user_entries(
        self, user_token: str, path: str, key: str, failure: str
    ) -> tuple[list[dict[str, Any]], frozenset[int] | None]:
        """Every entry of one list endpoint, asked as the user; bounded to 1000.

        With them, what :func:`organizations_left_out` says of all its pages.
        """
        entries: list[dict[str, Any]] = []
        left_out: frozenset[int] | None = None
        async with self._http() as client:
            for page in range(1, 11):
                response = await client.get(
                    f"{self._config.api_base}{path}",
                    params={"per_page": 100, "page": page},
                    headers=_headers(user_token),
                )
                if response.status_code >= 400:
                    raise GitHubAppError(
                        f"{failure} ({response.status_code})",
                        status=response.status_code,
                        retry_after_s=_rate_limit_wait(response),
                        withheld=withheld_by(response),
                    )
                if (lacking := organizations_left_out(response)) is not None:
                    left_out = lacking | (left_out or frozenset())
                found = response.json().get(key, [])
                entries.extend(found)
                if len(found) < 100:
                    break
        return entries, left_out

    async def user_can_push_repository(self, user_token: str, repo: str) -> bool:
        """Whether GitHub says this user can push to one exact repository.

        A plain 403 or 404 is a settled refusal; rate limits and malformed answers
        are unavailable checks, never denials. Where GitHub withholds the repository
        until something changes there, :class:`AccessWithheld` says why.
        """
        return await self._pushable_repository(user_token, _repository_endpoint(repo)) is not None

    async def _pushable_repository(self, user_token: str, endpoint: str) -> dict[str, Any] | None:
        """What GitHub tells this user of a repository they can push to, else ``None``."""
        async with self._http() as client:
            response = await client.get(
                f"{self._config.api_base}{endpoint}",
                headers=_headers(user_token),
            )
        status = response.status_code
        if status == 401:
            raise UserAuthorizationRevoked("GitHub refused the user's token", status=status)
        wait = _rate_limit_wait(response)
        if wait is None and status in (403, 404):
            if (withheld := withheld_by(response)) is not None:
                raise AccessWithheld(withheld)
            return None
        if status >= 400:
            raise GitHubAppError(
                f"could not read the user's permission for {endpoint} ({status})",
                status=status,
                retry_after_s=wait,
            )
        try:
            body = response.json()
        except ValueError as exc:
            raise GitHubAppError(f"GitHub returned no permissions for {endpoint}") from exc
        permissions = body.get("permissions") if isinstance(body, dict) else None
        if not isinstance(permissions, dict) or not isinstance(permissions.get("push"), bool):
            raise GitHubAppError(f"GitHub returned no permissions for {endpoint}")
        return body if permissions["push"] else None

    async def is_public_repository(self, user_token: str, repo: str) -> bool:
        """Whether GitHub, asked as this user, says that everyone may read the repository."""
        async with self._http() as client:
            response = await client.get(
                f"{self._config.api_base}{_repository_endpoint(repo)}",
                headers=_headers(user_token),
            )
        status = response.status_code
        if status == 401:
            raise UserAuthorizationRevoked("GitHub refused the user's token", status=status)
        if status != 200:
            raise GitHubAppError(f"could not read whether {repo} is public ({status})")
        try:
            body = response.json()
        except ValueError as exc:
            raise GitHubAppError(f"GitHub returned no repository for {repo}") from exc
        return isinstance(body, dict) and body.get("private") is False

    async def user_profile(self, user_token: str) -> dict[str, Any]:
        """Return ``{"id", "login"}`` for the GitHub user a token speaks as."""
        async with self._http() as client:
            response = await client.get(
                f"{self._config.api_base}/user",
                headers=_headers(user_token),
            )
        if response.status_code >= 400:
            raise GitHubAppError(f"could not read the GitHub user ({response.status_code})")
        body = response.json()
        user_id, login = body.get("id"), body.get("login")
        if not isinstance(user_id, int) or not isinstance(login, str) or not login:
            raise GitHubAppError("GitHub returned no user for the authorization")
        return {"id": user_id, "login": login}

    async def installations_for_user(self, user_token: str) -> list[dict[str, Any]]:
        """List every installation this user can reach.

        The connect flow makes a user's grants exactly this list.
        """
        entries, _left_out = await self._installation_entries(user_token)
        return [
            {
                "installation_id": entry["id"],
                "account_login": (entry.get("account") or {}).get("login"),
                # The account's id, not its login: a login can be renamed, and
                # this is compared with the user's own.
                "account_id": (entry.get("account") or {}).get("id"),
            }
            for entry in entries
            if isinstance(entry.get("id"), int)
        ]

    async def reached_installations(self, user_token: str) -> ReachedInstallations:
        """The accounts of the user's installations, and what GitHub leaves out of their list."""
        try:
            entries, left_out = await self._installation_entries(user_token)
        except GitHubAppError as exc:
            if exc.status == 401:
                raise UserAuthorizationRevoked("GitHub refused the user's token") from exc
            if exc.status in (403, 404) and exc.retry_after_s is None:
                # A refusal is settled here as it is for the repositories of one installation.
                return ReachedInstallations({}, None)
            raise
        accounts = {entry.get("id"): entry.get("account") or {} for entry in entries}
        return ReachedInstallations(
            {
                installation: account["id"]
                for installation, account in accounts.items()
                if isinstance(installation, int) and isinstance(account.get("id"), int)
            },
            left_out,
            frozenset(
                installation
                for installation, account in accounts.items()
                if isinstance(installation, int) and account.get("type") == "User"
            ),
        )

    async def _installation_entries(
        self, user_token: str
    ) -> tuple[list[dict[str, Any]], frozenset[int] | None]:
        return await self._user_entries(
            user_token,
            "/user/installations",
            "installations",
            "could not read the user's installations",
        )

    async def branches_for_repo(self, repo: str) -> dict[str, Any]:
        """Return ``{"default": name, "branches": [...], "truncated": bool}`` for one repository.

        The default branch comes first. ``truncated`` says that the repository may have branches
        that are not listed: it has more pages than are read, or GitHub did not give one of them
        in time.
        """
        endpoint = f"{self._config.api_base}{_repository_endpoint(repo)}"
        token = await self.token_for(repo, permissions={"contents": "read"})
        headers = _headers(token)
        async with self._http() as client:

            async def listed(page: int) -> httpx.Response:
                return await client.get(
                    f"{endpoint}/branches",
                    params={"per_page": _BRANCH_PAGE_SIZE, "page": page},
                    headers=headers,
                )

            async def further(page: int) -> list[str] | None:
                try:
                    async with asyncio.timeout(_BRANCH_PAGES_WAIT_S):
                        response = await listed(page)
                except (httpx.RequestError, TimeoutError):
                    return None
                return _branch_names(response) if response.status_code < 400 else None

            meta, first = await asyncio.gather(client.get(endpoint, headers=headers), listed(1))
            if meta.status_code >= 400 or first.status_code >= 400:
                raise GitHubAppError(f"could not read branches for {repo}")
            pages = _branch_pages(first)
            rest = await asyncio.gather(
                *(further(page) for page in range(2, min(pages, _BRANCH_PAGES_MAX) + 1))
            )
        truncated = pages > _BRANCH_PAGES_MAX or None in rest
        names = set(_branch_names(first)).union(*(found or [] for found in rest))
        default = meta.json().get("default_branch")
        # A repository with no commit names a default branch that does not exist yet.
        if default and truncated:
            names.add(default)
        ordered = ([default] if default in names else []) + sorted(names - {default})
        return {"default": default, "branches": ordered, "truncated": truncated}

    async def resolve_ref(self, repo: str, ref: str) -> str:
        """Resolve a branch (or any ref) to the commit sha it points at.

        ``ref`` is the requester's text: only a name git accepts is sent, encoded.
        """
        endpoint = _repository_endpoint(repo)
        if not is_ref_name(ref):
            raise GitHubAppError(f"{ref!r} is not a valid Git ref name")
        token = await self.token_for(repo, permissions={"contents": "read"})
        async with self._http() as client:
            response = await client.get(
                f"{self._config.api_base}{endpoint}/commits/{quote(ref, safe='/')}",
                headers=_headers(token),
            )
        if response.status_code >= 400:
            raise GitHubAppError(f"could not resolve {ref!r} in {repo}")
        sha = response.json().get("sha")
        if not isinstance(sha, str) or not sha:
            raise GitHubAppError(f"GitHub returned no commit for {ref!r} in {repo}")
        return sha

    async def require_commit_on_branch(
        self, repo: str, sha: str, *, branch: str | None = None
    ) -> str:
        """Confirm ``sha`` is in the history of a branch of ``repo``; return that branch.

        A hash alone would let a submission start from any object GitHub serves for
        the repository, such as a fork's pull request head. When ``branch`` is none
        or not a branch of this repository, the default branch is the anchor.
        Comparing the tip with the commit answers ``behind`` or ``identical``
        exactly when the commit is an ancestor of the tip.
        """
        if not _COMMIT_SHA.fullmatch(sha or ""):
            raise GitHubAppError(f"base commit must be a commit sha, got {sha!r}")
        base_url = f"{self._config.api_base}{_repository_endpoint(repo)}"
        token = await self.token_for(repo, permissions={"contents": "read"})
        headers = _headers(token)

        async def branch_tip(client: httpx.AsyncClient, candidate: str) -> str | None:
            response = await client.get(
                f"{base_url}/branches/{quote(candidate, safe='/')}", headers=headers
            )
            if response.status_code == 404:
                return None
            if response.status_code >= 400:
                raise GitHubAppError(
                    f"could not read branch {candidate!r} in {repo}", status=response.status_code
                )
            commit = response.json().get("commit")
            tip = commit.get("sha") if isinstance(commit, dict) else None
            return tip if isinstance(tip, str) and _COMMIT_SHA.fullmatch(tip) else None

        async with self._http() as client:
            anchor = branch or ""
            tip = await branch_tip(client, anchor) if anchor else None
            if tip is None:
                meta = await client.get(base_url, headers=headers)
                if meta.status_code >= 400:
                    raise GitHubAppError(f"could not read {repo}", status=meta.status_code)
                default = meta.json().get("default_branch")
                if not isinstance(default, str) or not default:
                    raise GitHubAppError(f"GitHub returned no default branch for {repo}")
                anchor, tip = default, await branch_tip(client, default)
                if tip is None:
                    raise GitHubAppError(f"could not read branch {default!r} in {repo}")
            if tip.lower().startswith(sha.lower()):
                return anchor
            comparison = await client.get(
                f"{base_url}/compare/{tip}...{sha}", params={"per_page": 1}, headers=headers
            )
        refused = CommitNotOnBranch(
            f"commit {sha[:12]} is not in the history of branch {anchor!r} in {repo}"
        )
        if comparison.status_code in (404, 422):
            raise refused
        if comparison.status_code >= 400:
            raise GitHubAppError(
                f"could not compare {sha[:12]} with {anchor!r} in {repo}",
                status=comparison.status_code,
            )
        if comparison.json().get("status") not in ("behind", "identical"):
            raise refused
        return anchor

    async def repository_contents(
        self,
        repo: str,
        *,
        path: str = "",
        ref: str,
        allow_symbolic_ref: bool = False,
        max_response_bytes: int | None = None,
    ) -> dict[str, Any] | list[dict[str, Any]]:
        """Read one file or directory of a repository at a pinned commit.

        ``allow_symbolic_ref`` is for skill previews, which confirm the content's
        digest themselves.
        """
        if not allow_symbolic_ref and not _COMMIT_SHA.fullmatch(ref or ""):
            raise GitHubAppError("repository contents require a pinned commit sha")
        _repository_content_endpoint(repo, path)
        token = await self.token_for(repo, permissions={"contents": "read"})
        async with self._http() as client:
            return await read_repository_contents(
                client,
                api_base=self._config.api_base,
                repo=repo,
                path=path,
                ref=ref,
                token=token,
                max_response_bytes=max_response_bytes,
            )

    def forget(self, repo: str) -> None:
        """Drop cached state for a repo, e.g. after the App is uninstalled."""
        installation_id = self._installations.pop(repo)
        if installation_id is not None:
            for key in [k for k in self._tokens if k[0] == installation_id]:
                self._discard_token(key)


async def read_repository_contents(
    client: httpx.AsyncClient,
    *,
    api_base: str,
    repo: str,
    path: str,
    ref: str,
    token: str | None = None,
    max_response_bytes: int | None = None,
) -> dict[str, Any] | list[dict[str, Any]]:
    """Read a fixed GitHub Contents endpoint with optional bounded streaming."""
    endpoint = _repository_content_endpoint(repo, path)
    async with client.stream(
        "GET",
        f"{api_base}{endpoint}",
        params={"ref": ref},
        headers=_headers(token) if token else _API_HEADERS,
        follow_redirects=False,
    ) as response:
        if response.status_code != 200:
            raise GitHubAppError(
                f"could not read repository contents for {repo} ({response.status_code})",
                status=response.status_code,
            )
        data = bytearray()
        async for chunk in response.aiter_bytes():
            data.extend(chunk)
            if max_response_bytes is not None and len(data) > max_response_bytes:
                raise GitHubAppError("Repository content exceeds the allowed size")
    body = json_module.loads(data)
    if not isinstance(body, (dict, list)):
        raise GitHubAppError("GitHub returned malformed repository contents")
    return body


def _repository_endpoint(repo: str) -> str:
    owner, separator, name = repo.partition("/")
    if not owner or separator != "/" or not name or "/" in name:
        raise GitHubAppError(f"repo must be 'owner/name', got {repo!r}")
    return f"/repos/{quote(owner, safe='')}/{quote(name, safe='')}"


def _repository_content_endpoint(repo: str, path: str) -> str:
    endpoint = f"{_repository_endpoint(repo)}/contents"
    parts = path.split("/") if path else []
    if (len(path) >= 3 and path[0].isalpha() and path[1:3] == ":/") or any(
        not part
        or part in {".", ".."}
        or part.casefold() == ".git"
        or "\\" in part
        or "\x00" in part
        for part in parts
    ):
        raise GitHubAppError("repository content path is not a safe relative path")

    if parts:
        endpoint += "/" + "/".join(quote(part, safe="") for part in parts)
    return endpoint

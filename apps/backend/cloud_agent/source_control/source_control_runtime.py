"""Loading the source-control providers, and loading GitHub again after a failure.

A provider is ``unconfigured`` (the deployment does not use it),
``unavailable`` (configured, but this process could not load it) or ``ready``.
Nothing may read unavailable as unconfigured: an installed repository would be
called access denied, and a private one handed to an anonymous checkout.

A key file can be fixed in place, so a GitHub App that failed to load is loaded
again by whatever asks for it, at least ``github_reload_interval_s`` after the
last attempt. Admin settings are checked on each request; an explicitly
injected environment stays fixed.
"""

from __future__ import annotations

import asyncio
import threading
import time
from dataclasses import dataclass
from typing import TYPE_CHECKING, Any, Literal, Protocol
from weakref import WeakSet

from cloud_agent.logging_utils import get_logger
from cloud_agent.settings import number_setting, settings_environment
from cloud_agent.source_control.github_app import (
    AppConfig,
    GitHubApiUrlUnusable,
    GitHubAppCredentials,
    GitHubAppError,
    build_app_jwt,
)
from cloud_agent.source_control.github_user_token import drain_github_renewals
from cloud_agent.source_control.source_control import (
    ENV_ENCRYPTION_KEY,
    GitLabOAuthClient,
    GitLabOAuthConfig,
    SourceControlCipher,
    SourceControlError,
    drain_gitlab_rotations,
)

if TYPE_CHECKING:
    from collections.abc import Callable, Mapping

#: The deployment's log selection is on this name, not this module's.
logger = get_logger("cloud_agent.app")

LoadStatus = Literal["unconfigured", "unavailable", "ready"]


#: The one variable that says a deployment uses a GitHub App. The compose file always sets the key
#: path, to ``/dev/null`` when no App exists.
ENV_GITHUB_APP_ID = "AGENT_GITHUB_APP_ID"
_GITHUB_ENV_KEYS = (
    ENV_GITHUB_APP_ID,
    "AGENT_GITHUB_APP_PRIVATE_KEY",
    "AGENT_GITHUB_APP_PRIVATE_KEY_PATH",
    "AGENT_GITHUB_APP_CLIENT_ID",
    "AGENT_GITHUB_APP_CLIENT_SECRET",
    "AGENT_GITHUB_API",
)
_GITLAB_ENV_KEYS = (
    "AGENT_GITLAB_OAUTH_CLIENT_ID",
    "AGENT_GITLAB_OAUTH_CLIENT_SECRET",
    "AGENT_GITLAB_OAUTH_REDIRECT_URI",
    ENV_ENCRYPTION_KEY,
)


class SourceControlUnavailable(Exception):
    """A configured provider this process could not load, and is retrying.

    Not a ``RepoNotAllowed`` or ``SourceControlError``: every caller that catches
    one of those would turn a deployment fault into the user's problem.
    """

    def __init__(self, provider: str) -> None:
        super().__init__(f"{provider} is temporarily unavailable")
        self.provider = provider


class GitHubAppSource(Protocol):
    """Where a long-lived loop asks for the App's credentials, once per pass."""

    def get(self) -> GitHubAppCredentials | None:
        """Return the credentials, or ``None`` when no App is configured.

        Raises :class:`SourceControlUnavailable` when the App is configured and this
        process could not load it, after a new attempt if one is due.
        """
        ...


@dataclass(frozen=True)
class GitHubAppState:
    """One reading of the App: its credentials and the status they came with.

    Read apart they can disagree, when a reload finishes in between.
    """

    credentials: Any
    load_status: LoadStatus


class _LoadFailed(Exception):
    """Why one attempt to load the App failed, as a reason safe to log."""

    def __init__(self, reason: str) -> None:
        super().__init__(reason)
        self.reason = reason


class GitHubAppProvider:
    """The GitHub App's credentials, loaded again after a failure."""

    def __init__(
        self,
        env: Mapping[str, str] | None = None,
        *,
        clock: Callable[[], float] = time.monotonic,
        credentials_factory: Callable[[AppConfig], GitHubAppCredentials] = GitHubAppCredentials,
    ) -> None:
        self._dynamic = env is None
        self._env = dict(env) if env is not None else settings_environment()
        self._configured = bool((self._env.get(ENV_GITHUB_APP_ID) or "").strip())
        self._clock = clock
        self._credentials_factory = credentials_factory
        self._credentials: GitHubAppCredentials | None = None
        self._reason: str | None = None
        self._attempted_at: float | None = None
        self._unavailable_since: float | None = None
        self._closed = False
        # In-flight calls own their generation; shutdown closes the survivors.
        self._retired: WeakSet[GitHubAppCredentials] = WeakSet()
        # One attempt at a time, from request threads and the event loop alike; a caller that finds
        # one in progress does not wait for it.
        self._lock = threading.Lock()
        if self._configured:
            self._load()

    @property
    def _retry_interval_s(self) -> float:
        return number_setting("github_reload_interval_s")

    @property
    def load_status(self) -> LoadStatus:
        """This process's current answer; reading it never loads anything."""
        if not self._configured:
            return "unconfigured"
        return "ready" if self._credentials is not None else "unavailable"

    @property
    def request_timeout_s(self) -> float:
        """The loaded App's request timeout, or the setting it reads; loads nothing."""
        credentials = self._credentials
        if credentials is not None:
            return credentials.request_timeout_s
        return number_setting("github_request_timeout_s")

    def get(self) -> GitHubAppCredentials | None:
        """Return the credentials, or ``None`` when no App is configured.

        Raises :class:`SourceControlUnavailable` when the App is configured and this
        process could not load it, after a new attempt if one is due.
        """
        self._refresh_settings()
        credentials = self._credentials
        if credentials is not None or not self._configured:
            return credentials
        if not self._closed and self._due() and self._lock.acquire(blocking=False):
            try:
                if self._credentials is None and self._due():
                    self._load()
            finally:
                self._lock.release()
        credentials = self._credentials
        if credentials is None:
            raise SourceControlUnavailable("github")
        return credentials

    def _refresh_settings(self) -> None:
        if not self._dynamic or self._closed:
            return
        env = settings_environment()
        if all(env.get(key) == self._env.get(key) for key in _GITHUB_ENV_KEYS):
            return
        # A caller never gets the previous configuration while another thread replaces it.
        with self._lock:
            env = settings_environment()
            if all(env.get(key) == self._env.get(key) for key in _GITHUB_ENV_KEYS):
                return
            previous, self._credentials = self._credentials, None
            if previous is not None:
                previous.retire()
                self._retired.add(previous)
            self._env = env
            self._configured = bool((env.get(ENV_GITHUB_APP_ID) or "").strip())
            self._attempted_at = None
            self._reason = None
            self._unavailable_since = None
            if self._configured:
                self._load()

    def state(self) -> GitHubAppState:
        """Like :meth:`get`, answered as one consistent reading, never raised."""
        try:
            credentials = self.get()
        except SourceControlUnavailable:
            return GitHubAppState(credentials=None, load_status="unavailable")
        return GitHubAppState(
            credentials=credentials,
            load_status="ready" if credentials is not None else "unconfigured",
        )

    async def end_listings(self) -> None:
        """End the listings of users' repositories, which no request waits for any more."""
        current = [self._credentials] if self._credentials is not None else []
        for credentials in [*current, *self._retired]:
            await credentials.listings.aclose()

    async def aclose(self) -> None:
        """Close what the providers opened. GitLab opens a client per call."""
        self._closed = True
        credentials, self._credentials = self._credentials, None
        if credentials is not None:
            await credentials.aclose()
        retired, self._retired = list(self._retired), WeakSet()
        for previous in retired:
            await previous.aclose()

    def _due(self) -> bool:
        return (
            self._attempted_at is None
            or self._clock() - self._attempted_at >= self._retry_interval_s
        )

    def _load(self) -> None:
        self._attempted_at = self._clock()
        try:
            credentials = self._build()
        except _LoadFailed as failure:
            self._failed(failure.reason, failure.__cause__)
            return
        except Exception as exc:
            self._failed("unexpected", exc)
            return
        self._credentials = credentials
        self._recovered()

    def _build(self) -> GitHubAppCredentials:
        try:
            config = AppConfig.from_env(self._env)
        except GitHubApiUrlUnusable as exc:
            raise _LoadFailed("api_url_unusable") from exc
        except GitHubAppError as exc:
            # `from_env` raises otherwise only for a key file it could not read.
            reason = "key_file_unreadable" if isinstance(exc.__cause__, OSError) else "unexpected"
            raise _LoadFailed(reason) from exc
        if config is None:
            raise _LoadFailed("key_missing")
        try:
            # An unusable key fails here rather than at the first installation token.
            build_app_jwt(config)
        except GitHubAppError as exc:
            raise _LoadFailed("key_invalid") from exc
        return self._credentials_factory(config)

    def _failed(self, reason: str, exc: BaseException | None) -> None:
        if self._unavailable_since is None:
            self._unavailable_since = self._clock()
        # Once per reason, not every thirty seconds.
        if reason == self._reason:
            return
        self._reason = reason
        logger.error(
            "source_control_load_failed",
            extra={
                "event": "source_control_load_failed",
                "provider": "github",
                "reason": reason,
                "retry_in_seconds": self._retry_interval_s,
            },
            # Holds the key file's path and the OS error, never the key itself.
            exc_info=exc,
        )

    def _recovered(self) -> None:
        if self._unavailable_since is not None:
            logger.info(
                "source_control_load_recovered",
                extra={
                    "event": "source_control_load_recovered",
                    "provider": "github",
                    "unavailable_seconds": round(self._clock() - self._unavailable_since, 1),
                },
            )
        self._reason = None
        self._unavailable_since = None


class GitLabOAuthLoad:
    """GitLab OAuth, refreshed from saved settings when used."""

    def __init__(self, env: Mapping[str, str] | None = None) -> None:
        self._dynamic = env is None
        self._env = dict(env) if env is not None else settings_environment()
        self._lock = threading.Lock()
        self._client: GitLabOAuthClient | None = None
        self._load_status: LoadStatus = "unconfigured"
        self._load(self._env)

    @property
    def client(self) -> GitLabOAuthClient | None:
        """Return the client built from the current saved provider configuration."""
        self._refresh_settings()
        return self._client

    @property
    def load_status(self) -> LoadStatus:
        """Return the current configuration's load result."""
        self._refresh_settings()
        return self._load_status

    @property
    def request_timeout_s(self) -> float:
        """The current client's request timeout, or the setting it reads; loads nothing."""
        client = self._client
        if client is not None:
            return client.request_timeout_s
        return number_setting("gitlab_request_timeout_s")

    def _refresh_settings(self) -> None:
        if not self._dynamic:
            return
        env = settings_environment()
        if all(env.get(key) == self._env.get(key) for key in _GITLAB_ENV_KEYS):
            return
        with self._lock:
            env = settings_environment()
            if all(env.get(key) == self._env.get(key) for key in _GITLAB_ENV_KEYS):
                return
            self._env = env
            self._load(env)

    def _load(self, env: Mapping[str, str]) -> None:
        self._client = None
        self._load_status = "unconfigured"
        try:
            config = GitLabOAuthConfig.from_env(dict(env))
            if config is None:
                return
            self._client = GitLabOAuthClient(
                config, cipher=SourceControlCipher(env.get(ENV_ENCRYPTION_KEY, ""))
            )
            self._load_status = "ready"
        except Exception as exc:
            self._load_status = "unavailable"
            logger.error(
                "source_control_load_failed",
                extra={
                    "event": "source_control_load_failed",
                    "provider": "gitlab",
                    "reason": (
                        "invalid_configuration"
                        if isinstance(exc, SourceControlError)
                        else "unexpected"
                    ),
                },
                exc_info=True,
            )


class SourceControlRuntime:
    """Both providers, which the lifespan builds once for each listener that needs them."""

    def __init__(self, *, github: GitHubAppProvider, gitlab: GitLabOAuthLoad) -> None:
        self.github = github
        self.gitlab = gitlab

    @classmethod
    def from_env(cls, env: Mapping[str, str] | None = None) -> SourceControlRuntime:
        """Load saved provider settings, or an explicitly fixed environment."""
        return cls(github=GitHubAppProvider(env), gitlab=GitLabOAuthLoad(env))

    async def drain_token_rotations(self) -> None:
        """Wait, for at most a request timeout, for the token rotations in flight here.

        Shutdown calls this before it closes the App's client and the database
        pool: a provider may already have spent a single-use refresh token, and only
        the rotation's fenced write keeps the tokens that came back. The timeout
        bounds the provider call in which a rotation spends the token. The listings
        end first, as one could start another rotation.
        """
        await self.github.end_listings()
        started = time.monotonic()
        (
            (gitlab_drained, gitlab_abandoned),
            (github_drained, github_abandoned),
        ) = await asyncio.gather(
            drain_gitlab_rotations(timeout_s=self.gitlab.request_timeout_s),
            drain_github_renewals(timeout_s=self.github.request_timeout_s),
        )
        if not (gitlab_drained or gitlab_abandoned or github_drained or github_abandoned):
            return
        log = logger.warning if gitlab_abandoned or github_abandoned else logger.info
        log(
            "source_control_token_rotations_drained",
            extra={
                "event": "source_control_token_rotations_drained",
                "gitlab_drained": gitlab_drained,
                "gitlab_abandoned": gitlab_abandoned,
                "github_drained": github_drained,
                "github_abandoned": github_abandoned,
                "waited_s": round(time.monotonic() - started, 3),
            },
        )

    async def aclose(self) -> None:
        """Close what the providers opened. GitLab opens a client per call."""
        await self.github.aclose()

"""Which repositories a job may target.

The requester chooses the repository and the platform mints the token, so
without this check a user could have any repository the App is installed on
cloned into their own sandbox. A repository passes on either ground:

- the user's own GitHub connection: GitHub, asked as them, says they can push;
- the deployment allowlist (``AGENT_REPO_ALLOWLIST``), which opens the listed
  repositories to every user admitted to Cloud Agent.

The check runs when a job or follow-up is created and again before every
credential is minted or used, so a row written while access was wider cannot
produce a token now. Both grounds fail closed.
"""

from __future__ import annotations

import asyncio
import re
from dataclasses import dataclass
from typing import TYPE_CHECKING, Any, Protocol

from cloud_agent.domain.errors import Refused, Unavailable
from cloud_agent.domain.source_control import REPO_PATTERN
from cloud_agent.logging_utils import get_logger
from cloud_agent.settings import setting_env
from cloud_agent.source_control.github_app import (
    AccessWithheld,
    AppNotInstalled,
    ReachedInstallations,
    RepositoryMoved,
    UserAuthorizationRevoked,
)
from cloud_agent.source_control.github_refusals import Withheld, withheld_message
from cloud_agent.source_control.github_user_token import (
    ADDRESS_CHANGED,
    UserTokenStore,
    address_changed,
    forget_revoked_token,
    user_access_token,
)
from cloud_agent.source_control.repository_listings import Listing
from cloud_agent.source_control.source_control import SourceControlError

if TYPE_CHECKING:
    from collections.abc import Awaitable, Callable, Sequence

    from cloud_agent.source_control.github_app import GitHubAppCredentials
    from cloud_agent.source_control.github_user_token import LiveUserToken

logger = get_logger(__name__)

# Always `fullmatch`: the pattern ends in `$`, which `match` also lets match
# before a final newline, so `owner/name\n` would pass as `owner/name`.
_REPO_RE = re.compile(REPO_PATTERN)

_ALLOWLIST_VAR = "AGENT_REPO_ALLOWLIST"
_INSTALLATION_LOOKUP_CONCURRENCY = 8
#: How many repositories of one conversation are checked at the same time.
_REPOSITORY_CHECK_CONCURRENCY = 5
#: How long a listing is waited for while the last one can be shown: most end within it.
_WAIT_WITH_LAST_S = 1.0
#: How long the user's installations are waited for. They only tell of a single sign-on, and the
#: repositories are held back meanwhile, so this is shorter than any page waits for its first list.
_REACHED_WAIT_S = 3.0


class _EntitlementStore(UserTokenStore, Protocol):
    """What the check asks of ``Storage.source_control``."""

    async def list_repo_grants(self, *, user_id: str) -> list[dict[str, Any]]: ...


class RepoNotAllowed(Refused):
    """A job names a repository this deployment will not work on."""

    def __init__(self, message: str) -> None:
        super().__init__("forbidden", "repo_not_allowed", message)


class RepoAccessUnavailable(Unavailable):
    """Repository access cannot currently be verified; retry without granting it.

    Its ``str`` is ``reason``, for callers that word the outage themselves. An owner is
    answered with ``message``, which never holds it.
    """

    def __init__(self, reason: str) -> None:
        super().__init__(
            "repo_access_unavailable",
            "Repository access is temporarily unavailable. Please try again.",
            retry_after_seconds=30,
        )
        self.args = (reason,)


class GitHubReconnectRequired(RepoNotAllowed):
    """The user connected GitHub, but GitHub can no longer be asked as them."""


class RepoRenamed(RepoNotAllowed):
    """The repository was renamed or transferred, and the user may push to it where it is now.

    Raised only once the repository behind GitHub's redirect passed the checks the old name
    would have: one of the user's installations covers it, and GitHub reports their push
    permission. The workspace of a chat that started under the old name therefore stays open to
    its owner. Nothing else accepts the old name: credentials and the GitHub relay go by name.
    """

    def __init__(self, repo: str, name: str, *, project: str | None = None) -> None:
        self.repo = repo
        self.name = name
        remedy = (
            f"Start a new chat with {name!r}."
            if project is None
            else f"Edit the project {project!r}: replace {repo!r} with {name!r}, then start a new "
            "chat in it."
        )
        super().__init__(
            f"{repo!r} is now {name!r} on GitHub. {remedy} A chat that started under the old name "
            "cannot continue, but its files, changes and terminals stay open."
        )


class RepoWithheld(RepoNotAllowed):
    """GitHub keeps the repository from the user until something changes there.

    The message says what: the organization's single sign-on, its IP allow list, or an App
    that it suspended.
    """


def allowed_repos(env: dict[str, str] | None = None) -> list[str]:
    """The configured allowlist, lowercased: ``owner/name`` entries, or ``owner/*``."""
    raw = (env.get(_ALLOWLIST_VAR) if env is not None else setting_env(_ALLOWLIST_VAR)) or ""
    return [entry.strip().lower() for entry in raw.split(",") if entry.strip()]


def repo_is_allowed(repo: str, env: dict[str, str] | None = None) -> bool:
    """Whether ``repo`` is one this deployment is configured to work on."""
    if not _REPO_RE.fullmatch(repo or ""):
        return False
    candidate = repo.lower()
    owner = candidate.split("/", 1)[0]
    return any(entry == candidate or entry == f"{owner}/*" for entry in allowed_repos(env))


async def _connected_repos(
    user_id: str, *, store: _EntitlementStore, app_credentials: GitHubAppCredentials
) -> Listing:
    """List the user's verified repositories, asking GitHub where no recent answer is kept.

    GitHub is asked *as the user*: an installation's own token lists every
    repository it covers, which would offer an outside collaborator on one
    repository all the others.
    """
    grants = await store.list_repo_grants(user_id=user_id)
    last = app_credentials.listings.last(user_id)
    if not grants and last is not None and last.repositories:
        app_credentials.listings.forget(user_id)
    installation_ids = tuple(sorted(int(grant["installation_id"]) for grant in grants))
    cached = app_credentials.cached_user_listing(user_id, installation_ids)
    if cached is not None:
        names, known = cached
        return Listing(set(names), reconnect=False, complete=not known, withheld=known)
    token = await user_access_token(user_id, store=store, app_credentials=app_credentials)
    if token is None:
        app_credentials.listings.forget(user_id)
        return Listing(set(), reconnect=bool(grants), complete=True)
    semaphore = asyncio.Semaphore(_INSTALLATION_LOOKUP_CONCURRENCY)

    async def repositories(installation_id: int) -> list[str]:
        cached_one = app_credentials.cached_user_installation_repositories(user_id, installation_id)
        if cached_one is not None:
            return list(cached_one)
        async with semaphore:
            names = await app_credentials.writable_repositories_for_user(
                token.value, installation_id
            )
        app_credentials.remember_user_installation_repositories(user_id, installation_id, names)
        return names

    async def installations() -> ReachedInstallations | UserAuthorizationRevoked:
        # Asked each time too: the grants hold what GitHub listed when the user connected, and
        # nothing of an organization it left out then. The repositories do not depend on it.
        try:
            async with asyncio.timeout(_REACHED_WAIT_S):
                return await app_credentials.reached_installations(token.value)
        except UserAuthorizationRevoked as exc:
            return exc
        except Exception as exc:
            logger.warning(
                "agent_github_installations_unavailable",
                extra={
                    "event": "agent_github_installations_unavailable",
                    "reason": type(exc).__name__,
                },
            )
            return ReachedInstallations({}, None)

    reached, results = await asyncio.gather(
        installations(),
        asyncio.gather(
            *(repositories(installation_id) for installation_id in installation_ids),
            return_exceptions=True,
        ),
    )
    if isinstance(reached, UserAuthorizationRevoked) or any(
        isinstance(result, UserAuthorizationRevoked) for result in results
    ):
        await forget_revoked_token(user_id, token, store=store)
        app_credentials.forget_user(user_id)
        return Listing(set(), reconnect=True, complete=True)
    logins = {int(grant["installation_id"]): grant.get("account_login") for grant in grants}
    repos: set[str] = set()
    refused: dict[int, AccessWithheld] = {}
    failed = False
    for installation_id, result in zip(installation_ids, results, strict=True):
        if isinstance(result, AccessWithheld):
            repos.update(name for name in result.repositories if _REPO_RE.fullmatch(name))
            refused[installation_id] = result
            continue
        if isinstance(result, BaseException):
            if isinstance(result, asyncio.CancelledError):
                raise result
            # One unreachable installation must not hide the others, nor be remembered as a
            # complete answer.
            failed = True
            logger.warning(
                "agent_github_user_repositories_unavailable",
                extra={"event": "agent_github_user_repositories_unavailable"},
            )
            continue
        repos.update(name for name in result if _REPO_RE.fullmatch(name or ""))
    if failed:
        # An outage is told before what is withheld. It passes, and the next answer has the rest.
        return Listing(repos, reconnect=False, complete=False)
    withheld = _withheld_from(refused, logins, reached)
    listing = Listing(repos, reconnect=False, complete=not withheld, withheld=withheld)
    app_credentials.remember_user_repositories(user_id, installation_ids, sorted(repos), withheld)
    app_credentials.listings.remember(user_id, listing)
    return listing


def _withheld_from(
    refused: dict[int, AccessWithheld],
    logins: dict[int, str | None],
    reached: ReachedInstallations,
) -> tuple[Withheld, ...]:
    """What GitHub withholds, given its refusals by installation and the installations it lists.

    GitHub may give a partial list of one installation the ids of other organizations. Those are
    not that installation's to report. One that the list of installations left out as well is known
    by no name.
    """
    withheld = []
    unidentified = 0
    hidden = reached.left_out is not None
    unnamed = set(reached.left_out or ()) - set(reached.accounts.values())
    for installation_id, refusal in refused.items():
        if not _is_its_own(installation_id, refusal, reached):
            unnamed |= (refusal.organizations or frozenset()) - set(reached.accounts.values())
            hidden = hidden or not refusal.organizations
            continue
        unidentified += installation_id not in reached.accounts
        organization = logins[installation_id] or f"Installation {installation_id}"
        withheld.append(Withheld(refusal.reason, organization))
    # A grant of an installation that GitHub no longer lists may be one of these.
    if len(unnamed) > unidentified or (hidden and not withheld):
        withheld.append(Withheld("single_sign_on"))
    return tuple(withheld)


def _is_its_own(
    installation_id: int, refusal: AccessWithheld, reached: ReachedInstallations
) -> bool:
    """Whether the account of the installation is the one that withholds something."""
    if refusal.reason != "single_sign_on":
        return True
    if installation_id in reached.personal:
        return False
    if refusal.organizations is None:
        return True
    account = reached.accounts.get(installation_id)
    if account is None:
        # Whose account it is, is not known. The list of installations never lacks a person's own.
        return bool(refusal.organizations & (reached.left_out or frozenset()))
    return not refusal.organizations or account in refusal.organizations


async def _connected_repo(
    repo: str,
    user_id: str,
    *,
    store: _EntitlementStore,
    app_credentials: GitHubAppCredentials,
) -> tuple[bool, bool, bool]:
    """Verify one target in constant upstream work.

    It passes only when the App installation covering it is one the user saved
    *and* GitHub reports the user's push permission. Repository-list caches are
    positive witnesses only: listings are bounded and may lag.
    """
    grants = await store.list_repo_grants(user_id=user_id)
    if not grants:
        return False, False, True
    installation_ids = tuple(sorted(int(grant["installation_id"]) for grant in grants))
    cached = app_credentials.cached_user_repositories(user_id, installation_ids)
    if cached is not None and any(name.casefold() == repo.casefold() for name in cached):
        return True, False, True
    if app_credentials.recently_verified_repository(user_id, installation_ids, repo):
        return True, False, True
    answer = await _ask_for_repo(
        repo, user_id, installation_ids, store=store, app_credentials=app_credentials
    )
    if answer[0]:
        app_credentials.remember_verified_repository(user_id, installation_ids, repo)
    return answer


async def _ask_for_repo(
    repo: str,
    user_id: str,
    installation_ids: tuple[int, ...],
    *,
    store: _EntitlementStore,
    app_credentials: GitHubAppCredentials,
) -> tuple[bool, bool, bool]:
    """Answer :func:`_connected_repo` from GitHub, for a user with these installations."""
    token = await user_access_token(user_id, store=store, app_credentials=app_credentials)
    if token is None:
        if await address_changed(user_id, store=store, app_credentials=app_credentials):
            raise GitHubReconnectRequired(ADDRESS_CHANGED)
        return False, True, True
    moved_to = app_credentials.cached_moved_repository(user_id, installation_ids, repo)
    if moved_to is not None:
        raise RepoRenamed(repo, moved_to)
    try:
        # Not the cached id: reinstalling the App creates a new installation while the user's
        # authorization can remain valid.
        installation_id = await app_credentials.installation_id_for(repo, fresh=True)
    except RepositoryMoved as moved:
        return await _moved_repo(
            repo,
            moved.repository_id,
            user_id,
            token=token,
            installation_ids=installation_ids,
            store=store,
            app_credentials=app_credentials,
        )
    except AppNotInstalled:
        return False, False, True
    except Exception:
        return False, False, False
    if installation_id not in installation_ids:
        return False, False, True

    cached_installation = app_credentials.cached_user_installation_repositories(
        user_id, installation_id
    )
    if cached_installation is not None and any(
        name.casefold() == repo.casefold() for name in cached_installation
    ):
        return True, False, True
    cached_permission = app_credentials.cached_user_repository_permission(
        user_id, installation_id, repo
    )
    if cached_permission is not None:
        return bool(cached_permission), False, True
    try:
        allowed = await app_credentials.user_can_push_repository(token.value, repo)
    except AccessWithheld as exc:
        raise _withheld(repo, exc, app_credentials) from exc
    except UserAuthorizationRevoked:
        await forget_revoked_token(user_id, token, store=store)
        app_credentials.forget_user(user_id)
        return False, True, True
    except Exception:
        return False, False, False
    app_credentials.remember_user_repository_permission(user_id, installation_id, repo, allowed)
    return allowed, False, True


def _withheld(
    repo: str, exc: AccessWithheld, app_credentials: GitHubAppCredentials
) -> RepoWithheld:
    assert exc.withheld is not None
    return RepoWithheld(
        withheld_message(repo, exc.withheld, on_github_com=app_credentials.serves_github_com)
    )


async def _moved_repo(
    repo: str,
    repository_id: int | None,
    user_id: str,
    *,
    token: LiveUserToken,
    installation_ids: tuple[int, ...],
    store: _EntitlementStore,
    app_credentials: GitHubAppCredentials,
) -> tuple[bool, bool, bool]:
    """Answer as :func:`_connected_repo` for a name GitHub redirects: never authorized.

    Raises :class:`RepoRenamed` when the user may push to the repository where it is now.
    """
    if repository_id is None:
        return False, False, True
    try:
        name = await app_credentials.moved_repository_name(
            token.value, repository_id, installation_ids
        )
    except AccessWithheld as exc:
        raise _withheld(repo, exc, app_credentials) from exc
    except UserAuthorizationRevoked:
        await forget_revoked_token(user_id, token, store=store)
        app_credentials.forget_user(user_id)
        return False, True, True
    except Exception:
        return False, False, False
    if name is None:
        return False, False, True
    app_credentials.remember_moved_repository(user_id, installation_ids, repo, name)
    raise RepoRenamed(repo, name)


@dataclass(frozen=True)
class ListedRepositories:
    """The repositories a user may target, as far as GitHub could be asked."""

    names: list[str]
    #: GitHub answered for every installation. When false, a repository that is missing here may
    #: still be the user's.
    complete: bool = True
    #: Not complete only because the listing is still running: ``names`` and ``withheld`` have what
    #: the last settled one found, and a later call finds more.
    reading: bool = False
    #: The user's connection no longer works, and waiting does not mend it: they have to connect
    #: GitHub again.
    reconnect: bool = False
    #: Not complete only because these organizations keep their repositories back, each with the reason.
    #: Waiting does not mend it.
    withheld: tuple[Withheld, ...] = ()


async def list_repositories(
    user_id: str,
    *,
    store: _EntitlementStore | None = None,
    app_credentials: GitHubAppCredentials | None = None,
    env: dict[str, str] | None = None,
    wait_s: float | None = None,
) -> ListedRepositories:
    """Every repository this user may target, from the connection and the allowlist.

    GitHub is given ``wait_s`` to answer, and at most a second where the last list can be shown
    meanwhile. After that the list is still being read: a later call joins that listing, or finds
    how it ended.
    """
    # A wildcard is a rule, not a repository to list. Keyed without case, as GitHub compares names,
    # and spelled as GitHub spells them.
    repos: dict[str, str] = {
        entry.casefold(): entry for entry in allowed_repos(env) if not entry.endswith("/*")
    }
    if store is None or app_credentials is None:
        return ListedRepositories(sorted(repos.values()))
    reading = False
    last = app_credentials.listings.last(user_id)
    if last is not None and wait_s is not None:
        wait_s = min(wait_s, _WAIT_WITH_LAST_S)
    try:
        async with asyncio.timeout(wait_s):
            listing = await app_credentials.listings.read(
                user_id,
                lambda: _connected_repos(user_id, store=store, app_credentials=app_credentials),
            )
    except SourceControlError:
        logger.warning(
            "agent_github_user_token_unreadable",
            extra={"event": "agent_github_user_token_unreadable"},
        )
        return ListedRepositories(sorted(repos.values()), reconnect=True)
    except Exception as exc:
        listing = Listing(set(), reconnect=False, complete=False)
        reading = isinstance(exc, TimeoutError) and app_credentials.listings.running(user_id)
        if not reading:
            # The token could not be renewed, or GitHub took too long.
            logger.warning(
                "agent_github_user_repositories_unavailable",
                extra={
                    "event": "agent_github_user_repositories_unavailable",
                    "reason": type(exc).__name__,
                },
            )
    shown = last if reading and last is not None else listing
    repos.update((name.casefold(), name) for name in shown.repositories)
    return ListedRepositories(
        sorted(repos.values()),
        complete=listing.complete,
        reading=reading,
        reconnect=listing.reconnect,
        withheld=shown.withheld,
    )


async def repos_for_user(
    user_id: str,
    *,
    store: _EntitlementStore | None = None,
    app_credentials: GitHubAppCredentials | None = None,
    env: dict[str, str] | None = None,
) -> list[str]:
    """The names of :func:`list_repositories`, for a caller that says nothing of what is missing."""
    listed = await list_repositories(user_id, store=store, app_credentials=app_credentials, env=env)
    return listed.names


async def require_entitled_repo(
    repo: str,
    user_id: str,
    *,
    store: _EntitlementStore | None = None,
    app_credentials: GitHubAppCredentials | None = None,
    env: dict[str, str] | None = None,
) -> None:
    """Verify access, distinguishing a definitive refusal from temporary unavailability.

    Raises :class:`RepoRenamed`, a refusal too, for the old name of a repository that the user
    may push to under its present one, and :class:`RepoWithheld` for one that GitHub keeps from
    them until something changes there.
    """
    if not _REPO_RE.fullmatch(repo or ""):
        raise RepoNotAllowed(f"repo must be 'owner/name', got {repo!r}")
    if repo_is_allowed(repo, env):
        return
    authorized = False
    reconnect = False
    complete = True
    if store is not None and app_credentials is not None:
        try:
            authorized, reconnect, complete = await _connected_repo(
                repo, user_id, store=store, app_credentials=app_credentials
            )
        except RepoNotAllowed:
            raise
        except SourceControlError:
            reconnect = True  # The stored token cannot be read.
        except Exception:
            raise RepoAccessUnavailable("Repository access is temporarily unavailable.") from None
    if authorized:
        return
    if not complete:
        raise RepoAccessUnavailable("Repository access is temporarily unavailable.")
    if reconnect:
        raise GitHubReconnectRequired(
            f"Reconnect GitHub to work on {repo!r}: repositories are now checked "
            "against your own GitHub access, which this connection cannot show."
        )
    raise RepoNotAllowed(
        f"You have not connected {repo!r} with access to push to it. Give the GitHub "
        "App access to that repository, or ask an operator to add it to this "
        "deployment's allowlist. If it was renamed or moved on GitHub, use its present name."
    )


async def refused_repositories(
    repos: Sequence[str], check: Callable[[str], Awaitable[None]]
) -> dict[str, RepoNotAllowed | RepoAccessUnavailable]:
    """What ``check`` says of each of a conversation's repositories that it does not pass.

    ``check`` is :func:`require_entitled_repo` for one owner. It asks GitHub, so the repositories
    are checked at the same time.
    """
    slots = asyncio.Semaphore(_REPOSITORY_CHECK_CONCURRENCY)

    async def refusal(repo: str) -> RepoNotAllowed | RepoAccessUnavailable | None:
        async with slots:
            try:
                await check(repo)
            except (RepoNotAllowed, RepoAccessUnavailable) as exc:
                return exc
        return None

    try:
        async with asyncio.TaskGroup() as group:
            checks = {repo: group.create_task(refusal(repo)) for repo in repos}
    except ExceptionGroup as failed:
        raise failed.exceptions[0] from failed
    found = {repo: task.result() for repo, task in checks.items()}
    return {repo: exc for repo, exc in found.items() if exc is not None}


async def require_repositories(
    repos: Sequence[str],
    check: Callable[[str], Awaitable[None]],
    *,
    project: str | None = None,
) -> None:
    """Require every one of a conversation's repositories, or raise what the first refused one says.

    A repository that is refused is told before one that could not be checked, which a retry may
    pass. In a ``project`` the advice is about the project.
    """
    refused = await refused_repositories(repos, check)
    if not refused:
        return
    reasons = list(refused.values())
    raise next(
        (project_refusal(exc, project) for exc in reasons if isinstance(exc, RepoNotAllowed)),
        reasons[0],
    )


def project_refusal(exc: RepoNotAllowed, project: str | None) -> RepoNotAllowed:
    """``exc`` with advice for a chat of ``project``, or as it is for a chat without one."""
    if project is None or isinstance(exc, GitHubReconnectRequired):
        return exc
    if isinstance(exc, RepoRenamed):
        return RepoRenamed(exc.repo, exc.name, project=project)
    kind = RepoWithheld if isinstance(exc, RepoWithheld) else RepoNotAllowed
    return kind(
        f"{exc} To go on without it, remove it from the project {project!r} and start a new chat "
        "there."
    )

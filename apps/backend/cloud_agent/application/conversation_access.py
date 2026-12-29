"""Whether a chat may go on for its owner: allowed, denied with a reason, or unknown.

While a chat waits, its owner can lose what it rests on: the use of Agent, a repository on GitHub,
or the team whose environment it has. So a step that goes on with a chat asks again, and gets its
answer here. What follows is the asker's to decide: the claim ends the turn of an owner who was
denied and queues it again when nobody could tell, and an open terminal goes on for a while.

Unknown is no verdict on the owner, and nothing may start on it. So who asks hands the answer to
:func:`require_allowed` before going on, whatever it did with a denied or an unknown one first. A
test refuses an ask without it.

An answer is not kept here: a withdrawal has to reach the background at once. The repositories are
asked at GitHub, so no transaction may be open meanwhile.
"""

from __future__ import annotations

from dataclasses import dataclass
from functools import partial
from typing import TYPE_CHECKING, Any

from cloud_agent.accounts.directory import OwnerDirectoryError
from cloud_agent.domain.errors import Refused
from cloud_agent.domain.projects import conversation_repositories
from cloud_agent.environments.environments import EnvironmentAccessRevoked, EnvironmentNotFound
from cloud_agent.source_control.entitlement import (
    RepoAccessUnavailable,
    RepoNotAllowed,
    refused_repositories,
    require_entitled_repo,
    require_repositories,
)

if TYPE_CHECKING:
    from collections.abc import Awaitable, Callable, Mapping, Sequence

    from cloud_agent.ports import SourceControlRepository
    from cloud_agent.ports.environments import EnvironmentBindingRepository

#: The sentence the request path gives for the same decision.
AGENT_ACCESS_WITHDRAWN = "Agent access has not been granted for this account."


class AgentAccessUnavailable(Exception):
    """The account directory could not confirm the owner's Agent access just now."""


@dataclass(frozen=True, slots=True)
class Allowed:
    """The owner has what was asked for."""


@dataclass(frozen=True, slots=True)
class Denied[Reason: Exception]:
    """The owner does not have it. ``reason`` tells them so, and is what to raise."""

    reason: Reason


@dataclass(frozen=True, slots=True)
class Unknown:
    """GitHub or the database did not say. ``reason`` is what to raise."""

    reason: Exception


type ConversationAccess[Reason: Exception] = Allowed | Denied[Reason] | Unknown


def require_allowed(access: ConversationAccess[Exception]) -> None:
    """Go on only with an answer that allows it; raise the reason of any other."""
    if not isinstance(access, Allowed):
        raise access.reason


async def account_access(owners: Any, user_id: str) -> ConversationAccess[Refused]:
    """Whether the account's current permissions grant this owner ``agent.use``.

    Denied too for an account that is unknown or cannot sign in.
    """
    if owners is None:
        return Unknown(AgentAccessUnavailable("no account directory is available to ask"))
    try:
        permissions = await owners.agent_access(user_id)
    except OwnerDirectoryError as exc:
        reason = AgentAccessUnavailable(str(exc))
        reason.__cause__ = exc
        return Unknown(reason)
    if permissions.permits("agent.use"):
        return Allowed()
    return Denied(Refused("forbidden", "agent_access_denied", AGENT_ACCESS_WITHDRAWN))


def _check(
    user_id: str, source_control: SourceControlRepository | None, app_credentials: Any | None
) -> Callable[[str], Awaitable[None]]:
    return partial(
        require_entitled_repo,
        user_id=user_id,
        store=source_control,
        app_credentials=app_credentials,
    )


async def repository_access(
    repos: Sequence[str],
    user_id: str,
    *,
    source_control: SourceControlRepository | None,
    app_credentials: Any | None,
    project: str | None = None,
) -> ConversationAccess[RepoNotAllowed]:
    """Whether the owner may work on every one of ``repos``.

    One that is denied is told before one that is unknown, which a retry may allow. In a
    ``project`` the advice is about the project.
    """
    check = _check(user_id, source_control, app_credentials)
    try:
        await require_repositories(repos, check, project=project)
    except RepoNotAllowed as exc:
        return Denied(exc)
    except RepoAccessUnavailable as exc:
        return Unknown(exc)
    return Allowed()


async def chat_repository_access(
    chat: Mapping[str, Any],
    user_id: str,
    *,
    source_control: SourceControlRepository | None,
    app_credentials: Any | None,
) -> ConversationAccess[RepoNotAllowed]:
    """Whether the owner may work on the chat's repository, or on each of its project's."""
    return await repository_access(
        conversation_repositories(chat),
        user_id,
        source_control=source_control,
        app_credentials=app_credentials,
        project=chat.get("project_name"),
    )


async def closed_repositories(
    repos: Sequence[str],
    user_id: str,
    *,
    source_control: SourceControlRepository | None,
    app_credentials: Any | None,
) -> dict[str, Denied[RepoNotAllowed] | Unknown]:
    """Every one of ``repos`` that is not allowed, for what needs only one of them."""
    refused = await refused_repositories(repos, _check(user_id, source_control, app_credentials))
    return {
        repo: Unknown(exc) if isinstance(exc, RepoAccessUnavailable) else Denied(exc)
        for repo, exc in refused.items()
    }


async def environment_access(
    bindings: EnvironmentBindingRepository, user_id: str, binding_id: str
) -> ConversationAccess[EnvironmentAccessRevoked | EnvironmentNotFound]:
    """Whether the owner may still use the chat's environment, which a team may own.

    What reads the environment's values does not ask this first: it has the membership checked in
    the transaction of the read.
    """
    try:
        await bindings.require_binding_access(user_id, binding_id)
    except (EnvironmentAccessRevoked, EnvironmentNotFound) as exc:
        return Denied(exc)
    except Exception as exc:
        return Unknown(exc)
    return Allowed()

"""Which of a conversation's repositories its owner may still see in the workspace.

A project's conversation has several, each in its own folder. One that GitHub no longer lets the
owner work on closes that folder and leaves the others open. What reaches every file at once, a
terminal, the whole download or a restore, needs all of them.
"""

from __future__ import annotations

from dataclasses import dataclass, replace
from typing import TYPE_CHECKING, Any, NoReturn

from cloud_agent.domain.errors import Refused
from cloud_agent.domain.projects import conversation_repositories
from cloud_agent.source_control.entitlement import (
    RepoAccessUnavailable,
    RepoNotAllowed,
    RepoRenamed,
    project_refusal,
    refused_repositories,
    require_entitled_repo,
)
from cloud_agent_shared.shared_protocol import CLOSED_REPOSITORIES_CAPABILITY
from cloud_agent_shared.workspace_browser import CLOSED_REPOSITORY_STATUS, repository_folders

if TYPE_CHECKING:
    from collections.abc import Mapping

    from cloud_agent.domain.execution import JobRow
    from cloud_agent.sandbox_manager.sandbox_manager_client import SandboxManagerError
    from cloud_agent_shared.workspace_browser import ClosedReason

_Refusal = RepoNotAllowed | RepoAccessUnavailable


def _reason(refusal: _Refusal) -> ClosedReason:
    return "access_unconfirmed" if isinstance(refusal, RepoAccessUnavailable) else "no_access"


def _raise(refusal: _Refusal, project: str | None, before: str = "") -> NoReturn:
    """Answer a refusal: 503 for one that a retry may pass, else 403 with what the owner can do."""
    if isinstance(refusal, RepoAccessUnavailable):
        raise refusal
    message = f"{before}{project_refusal(refusal, project)}"
    raise Refused("forbidden", "repo_not_allowed", message) from refusal


def _settled(refusals: Mapping[str, _Refusal]) -> _Refusal:
    """The refusal of what needs every repository: a settled one, which no retry mends, first."""
    settled = (exc for exc in refusals.values() if isinstance(exc, RepoNotAllowed))
    return next(settled, None) or next(iter(refusals.values()))


def _passing(refusals: Mapping[str, _Refusal]) -> _Refusal:
    """The refusal of what one repository would do for: one that a retry may pass first."""
    passing = (exc for exc in refusals.values() if isinstance(exc, RepoAccessUnavailable))
    return next(passing, None) or next(iter(refusals.values()))


@dataclass(frozen=True)
class WorkspaceRepositories:
    """The repositories of one workspace, and the refusal of each that is closed, by its folder."""

    entries: list[dict[str, Any]]
    closed: dict[str, _Refusal]
    project: str | None

    def require_open(self, path: str) -> None:
        """Refuse a path in a closed repository's folder, with that repository's own message."""
        refusal = self.closed.get(path.split("/", 1)[0])
        if refusal is not None:
            _raise(refusal, self.project)

    def require_led_open(self, exc: SandboxManagerError) -> None:
        """Answer the host's refusal of a path that led into a closed repository's folder."""
        if self.closed and exc.status_code == CLOSED_REPOSITORY_STATUS:
            _raise(_passing(self.closed), self.project)

    @property
    def closed_folders(self) -> dict[str, list[str]]:
        """What a file request tells the host, which finds where a path leads."""
        if not self.closed:
            return {}
        folders = [(str(entry["mount_path"]), str(entry["repo"])) for entry in self.entries]
        return {
            "closed": repository_folders(
                (folder, repo, folder in self.closed) for folder, repo in folders
            )
        }

    @property
    def git_mounts(self) -> list[dict[str, Any]] | None:
        """What a Git request tells the host of the project's repositories."""
        return [
            {**entry, "closed": _reason(self.closed[entry["mount_path"]])}
            if entry["mount_path"] in self.closed
            else entry
            for entry in self.entries
        ] or None

    def mark_closed(self, body: dict[str, Any]) -> dict[str, Any]:
        """Say in the listing of the workspace's own folder which repositories are closed."""
        if not self.closed or body.get("path") or not body.get("entries"):
            return body
        entries = [
            {**entry, "omitted_reason": _reason(self.closed[entry["path"]])}
            if entry["path"] in self.closed
            else entry
            for entry in body["entries"]
        ]
        return {**body, "entries": entries}


async def _refusals(
    *, job: JobRow, user: dict[str, Any], store: Any, app_credentials: Any | None
) -> dict[str, _Refusal]:
    """The refused repositories.

    One renamed or moved since the chat started is not refused to an owner who may still push to
    it: a workspace operation asks GitHub for nothing by name.
    """
    refused = await refused_repositories(
        conversation_repositories(job),
        lambda repo: require_entitled_repo(
            repo, user["user_id"], store=store.source_control, app_credentials=app_credentials
        ),
    )
    return {repo: exc for repo, exc in refused.items() if not isinstance(exc, RepoRenamed)}


async def _host_closes_folders(job: JobRow, store: Any) -> bool:
    sandbox: Mapping[str, Any] = job.get("thread_sandbox") or {}
    host = sandbox.get("host")
    return host is not None and await store.sandbox.host_advertises(
        host=str(host), capability=CLOSED_REPOSITORIES_CAPABILITY
    )


async def open_repositories(
    *, job: JobRow, user: dict[str, Any], store: Any, app_credentials: Any | None
) -> WorkspaceRepositories:
    """Recheck which of the workspace's repositories the owner may still access, at least one.

    A host that does not know of closed folders would serve them, so there every repository has to
    pass.
    """
    refused = await _refusals(job=job, user=user, store=store, app_credentials=app_credentials)
    project = job.get("project_name")
    if refused and len(refused) == len(conversation_repositories(job)):
        _raise(_passing(refused), project)
    if refused and not await _host_closes_folders(job, store):
        _raise(_settled(refused), project)
    repositories = every_repository(job)
    closed = {
        str(entry["mount_path"]): refused[entry["repo"]]
        for entry in repositories.entries
        if entry["repo"] in refused
    }
    return replace(repositories, closed=closed)


def every_repository(job: JobRow) -> WorkspaceRepositories:
    """The workspace's repositories, none of them closed, for a request that needs all."""
    entries = [dict(entry) for entry in job.get("thread_repositories") or []]
    return WorkspaceRepositories(entries, {}, job.get("project_name"))


async def require_every_repository(
    *, job: JobRow, user: dict[str, Any], store: Any, app_credentials: Any | None
) -> WorkspaceRepositories:
    """Recheck every repository, for what shows the whole workspace at once."""
    refused = await _refusals(job=job, user=user, store=store, app_credentials=app_credentials)
    if not refused:
        return every_repository(job)
    before = (
        "Terminals, the workspace download and restoring files reach every repository of this chat's "
        "project, and one of them is closed to you. "
        if len(conversation_repositories(job)) > 1
        else ""
    )
    _raise(_settled(refused), job.get("project_name"), before)
